"""Chat agent interface and built-in agent descriptors (Hermes, Qwen Code, and test-only Echo)."""
import http.client
import json
import os
import queue
import threading
import time
import urllib.error
import urllib.request

from . import chat_store, hermes, paths

MODES = ("ask", "edit", "full")
MODE_LABELS = {"ask": "Ask", "edit": "Edit", "full": "Full"}
# What a gateway that is down, restarting or answering nonsense can raise.
_GATEWAY_ERRORS = (urllib.error.URLError, http.client.HTTPException, OSError, ValueError)
LOST_CONTACT = "Lost contact with Hermes. The run may still be going on the gateway."


class Result(object):
    def __init__(self, ok, answer="", error="", status=None):
        self.ok = bool(ok)
        self.answer = answer
        self.error = error
        self.status = status


class Agent(object):
    name = ""
    label = ""
    needs_repo = False
    hidden = False
    modes = MODES  # what the user can choose from; () when the agent has nothing to choose

    def available(self, s):
        return True, ""

    def recover(self, turn):
        """A restart cut `turn` off. Clean up what may still be running outside Brumesse."""

    def run(self, ctx):
        raise NotImplementedError

    def approve(self, turn, request_id, choice):
        raise RuntimeError("%s does not use interactive approvals." % (self.label or self.name))


def _parse_hermes_env_selected(env_path):
    """Read only API_SERVER_KEY and API_SERVER_PORT from <HERMES_HOME>/.env."""
    out = {}
    try:
        with open(env_path, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
    except OSError:
        return out
    for raw in lines:
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k not in ("API_SERVER_KEY", "API_SERVER_PORT"):
            continue
        v = v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        out[k] = v
    return out


def _hermes_api_config():
    """Return (base_url, api_key) using os.environ first, then <HERMES_HOME>/.env."""
    key = os.environ.get("API_SERVER_KEY", "").strip()
    port_raw = os.environ.get("API_SERVER_PORT", "").strip()
    if not key or not port_raw:
        home = os.environ.get("HERMES_HOME") or paths.HERMES_HOME
        env_vals = _parse_hermes_env_selected(os.path.join(home, ".env"))
        if not key:
            key = env_vals.get("API_SERVER_KEY", "").strip()
        if not port_raw:
            port_raw = env_vals.get("API_SERVER_PORT", "").strip()
    port = 8642
    if port_raw:
        try:
            parsed = int(port_raw)
            if 1 <= parsed <= 65535:
                port = parsed
        except ValueError:
            pass
    return "http://127.0.0.1:%d" % port, key


def _build_approval_record(run_data, fallback_ev=None):
    """Normalize pending approval metadata from GET /v1/runs/{id} or approval.request SSE."""
    controls = []
    ctrl = None
    if isinstance(run_data, dict):
        controls = [c for c in (run_data.get("pending_controls") or []) if isinstance(c, dict)]
        for c in controls:
            if c.get("kind", "approval") == "approval":
                ctrl = c
                break
        if ctrl is None and controls:
            ctrl = controls[0]
    if ctrl is None and isinstance(fallback_ev, dict):
        ctrl = fallback_ev
        controls = [fallback_ev]
    if ctrl is None:
        return None
    prompt_id = ctrl.get("prompt_id") or ctrl.get("request_id") or ""
    if not prompt_id:
        return None
    gen = ctrl.get("execution_generation")
    if gen is None and isinstance(run_data, dict):
        gen = run_data.get("execution_generation", 0)
    try:
        gen = int(gen if gen is not None else 0)
    except (TypeError, ValueError):
        gen = 0
    return {
        "kind": ctrl.get("kind") or "approval",
        "prompt_id": prompt_id,
        "request_id": prompt_id,
        "execution_generation": gen,
        "command": ctrl.get("command") or "",
        "description": ctrl.get("description") or "",
        "choices": list(ctrl.get("choices") or ["once", "deny"]),
        "pending_controls": controls,
    }


def _safe_error_detail(data, raw_text, default_msg):
    """Extract a concise error message without leaking secrets."""
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            msg = err.get("message") or err.get("code")
            if msg:
                return str(msg)
        elif isinstance(err, str) and err.strip():
            return err.strip()
        msg = data.get("detail") or data.get("message")
        if isinstance(msg, str) and msg.strip():
            return msg.strip()
    if raw_text and len(raw_text.strip()) <= 300:
        return raw_text.strip()
    return default_msg


class HermesAgent(Agent):
    name = "hermes"
    label = "Hermes"
    needs_repo = False
    modes = ()

    def __init__(self, capabilities_timeout=1.5, request_timeout=15.0,
                 stream_open_timeout=15.0, poll_interval=2.0, stop_timeout=30.0,
                 retry_budget=120.0, retry_delay=2.0, delta_flush_interval=1.0,
                 lost_timeout=120.0, recover_timeout=3.0, db_path=None):
        self.capabilities_timeout = capabilities_timeout
        self.request_timeout = request_timeout
        self.stream_open_timeout = stream_open_timeout
        self.poll_interval = poll_interval
        self.stop_timeout = stop_timeout
        self.retry_budget = retry_budget
        self.retry_delay = retry_delay
        self.delta_flush_interval = delta_flush_interval
        self.lost_timeout = lost_timeout
        self.recover_timeout = recover_timeout
        self.db_path = db_path

    def _request_json(self, base_url, key, method, path, body=None, headers=None, timeout=None):
        url = base_url + path
        req_headers = {
            "Authorization": "Bearer " + key,
            "Accept": "application/json",
        }
        if headers:
            req_headers.update(headers)
        raw_body = None
        if body is not None:
            raw_body = json.dumps(body).encode("utf-8")
            req_headers["Content-Type"] = "application/json"
        req = urllib.request.Request(url, data=raw_body, headers=req_headers, method=method)
        eff_timeout = self.request_timeout if timeout is None else timeout
        try:
            with urllib.request.urlopen(req, timeout=eff_timeout) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw.strip() else None
                return resp.status, data, raw
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
            data = None
            if raw.strip():
                try:
                    data = json.loads(raw)
                except ValueError:
                    data = None
            return exc.code, data, raw

    def _sleep_cancelable(self, seconds, stop_check):
        deadline = time.monotonic() + max(0.0, seconds)
        while True:
            if stop_check and stop_check():
                return False
            rem = deadline - time.monotonic()
            if rem <= 0:
                return True
            time.sleep(min(0.1, rem))

    def _request_with_retry(self, base_url, key, method, path, body=None, headers=None, stop_check=None):
        deadline = time.monotonic() + max(0.0, self.retry_budget)
        while True:
            if stop_check and stop_check():
                return None, None, "stopped"
            status, data, raw = self._request_json(base_url, key, method, path, body=body, headers=headers)
            if status not in (429, 503):
                return status, data, raw
            rem = deadline - time.monotonic()
            if rem <= 0:
                return status, data, raw
            if not self._sleep_cancelable(min(self.retry_delay, rem), stop_check):
                return None, None, "stopped"

    def available(self, s):
        if not hermes.installed():
            return False, "Hermes is not installed on this machine."
        base_url, key = _hermes_api_config()
        if not key:
            return False, "Hermes API key is not configured (set API_SERVER_KEY in ~/.hermes/.env)."
        try:
            status, _, _ = self._request_json(
                base_url, key, "GET", "/v1/capabilities", timeout=self.capabilities_timeout
            )
        except _GATEWAY_ERRORS:
            return False, "Hermes API server is not reachable. Start the Hermes gateway first."
        if status in (401, 403):
            return False, "Hermes API rejected the configured key (HTTP %d)." % status
        if status != 200:
            return False, "Hermes API server returned HTTP %d on /v1/capabilities." % status
        return True, ""

    def _send_stop(self, base_url, key, run_id, timeout=None):
        try:
            self._request_json(base_url, key, "POST", "/v1/runs/%s/stop" % run_id, body={}, timeout=timeout)
        except _GATEWAY_ERRORS:
            pass

    def recover(self, turn):
        """The run goes on at the gateway without us: ask once to stop it, so that it doesn't work
        beside the next turn."""
        run_id = turn.get("run_id")
        base_url, key = _hermes_api_config()
        if run_id and key:
            self._send_stop(base_url, key, run_id, timeout=self.recover_timeout)

    def _sync_approval_from_run(self, ctx, base_url, key, run_id, fallback_ev=None):
        run_data = None
        try:
            status, data, _ = self._request_json(base_url, key, "GET", "/v1/runs/%s" % run_id)
            if status == 200 and isinstance(data, dict):
                run_data = data
        except _GATEWAY_ERRORS:
            pass
        rec = _build_approval_record(run_data, fallback_ev=fallback_ev)
        if rec is not None:
            ctx.set_approval(rec)
        return rec

    def _sse_reader(self, resp, q):
        data_lines = []
        try:
            while True:
                line_bytes = resp.readline()
                if not line_bytes:
                    break
                line = line_bytes.decode("utf-8", errors="replace").rstrip("\r\n")
                if not line:
                    if data_lines:
                        q.put(("data", "\n".join(data_lines)))
                        data_lines = []
                    continue
                if line.startswith(":"):
                    continue
                if line.startswith("data:"):
                    val = line[5:]
                    if val.startswith(" "):
                        val = val[1:]
                    data_lines.append(val)
            if data_lines:
                q.put(("data", "\n".join(data_lines)))
        except Exception as exc:
            q.put(("error", exc))
        finally:
            q.put(("eof", None))

    def _handle_event(self, ctx, base_url, key, run_id, ev, state):
        ev_type = ev.get("event")
        if ev_type == "message.delta":
            delta = ev.get("delta")
            if delta:
                state["deltas"].append(delta)
                if time.monotonic() - state["last_flush"] >= self.delta_flush_interval:
                    self._flush_deltas(ctx, state)
            return None
        if ev_type == "message.interim":
            txt = ev.get("text") or ev.get("delta") or ""
            if txt and not state["deltas"] and not state["streamed"]:
                ctx.emit("text", txt)
                state["streamed"].append(txt)
            return None
        if ev_type == "tool.started":
            self._flush_deltas(ctx, state)
            tool = ev.get("tool") or "tool"
            preview = ev.get("preview") or ""
            ctx.emit("tool", ("%s: %s" % (tool, preview)) if preview else tool)
            return None
        if ev_type == "tool.completed":
            tool = ev.get("tool") or "tool"
            dur = ev.get("duration")
            is_err = bool(ev.get("error"))
            preview = (ev.get("preview") or "").strip()
            status_tag = "error" if is_err else "ok"
            if dur is not None:
                msg = "%s (%s, %ss)" % (tool, status_tag, dur)
            else:
                msg = "%s (%s)" % (tool, status_tag)
            if preview:
                msg = "%s: %s" % (msg, preview)
            ctx.emit("tool_result", msg)
            return None
        if ev_type == "approval.request":
            self._flush_deltas(ctx, state)
            self._sync_approval_from_run(ctx, base_url, key, run_id, fallback_ev=ev)
            return None
        if ev_type == "approval.settled":
            ctx.set_approval(None)
            return None
        if ev_type == "run.completed":
            self._flush_deltas(ctx, state)
            ctx.set_approval(None)
            out = ev.get("output")
            if out is None:
                out = "".join(state["streamed"])
            elif out and not state["streamed"]:
                ctx.emit("text", out)
                state["streamed"].append(out)
            return Result(True, answer=out or "")
        if ev_type == "run.failed":
            self._flush_deltas(ctx, state)
            ctx.set_approval(None)
            ans = ev.get("output") or "".join(state["streamed"])
            return Result(False, answer=ans, error=ev.get("error") or "Hermes run failed.")
        if ev_type == "run.cancelled":
            self._flush_deltas(ctx, state)
            ctx.set_approval(None)
            ans = ev.get("output") or "".join(state["streamed"])
            return Result(False, answer=ans, status="stopped")
        if ev_type == "run.interrupted":
            self._flush_deltas(ctx, state)
            ctx.set_approval(None)
            ans = ev.get("output") or "".join(state["streamed"])
            return Result(
                False,
                answer=ans,
                error=ev.get("error") or "Hermes run was interrupted.",
                status="interrupted",
            )
        return None

    def _flush_deltas(self, ctx, state):
        if not state["deltas"]:
            return
        chunk = "".join(state["deltas"])
        state["deltas"].clear()
        state["last_flush"] = time.monotonic()
        if chunk:
            ctx.emit("text", chunk)
            state["streamed"].append(chunk)

    def _stream_run(self, ctx, base_url, key, run_id, state):
        req = urllib.request.Request(
            base_url + "/v1/runs/%s/events" % run_id,
            headers={
                "Authorization": "Bearer " + key,
                "Accept": "text/event-stream",
            },
            method="GET",
        )
        try:
            resp = urllib.request.urlopen(req, timeout=self.stream_open_timeout)
        except _GATEWAY_ERRORS:
            return None
        q = queue.Queue()
        t = threading.Thread(target=self._sse_reader, args=(resp, q), daemon=True)
        t.start()
        try:
            while True:
                if ctx.stopped():
                    if not state["stop_sent"]:
                        self._send_stop(base_url, key, run_id)
                        state["stop_sent"] = True
                        state["stop_sent_at"] = time.monotonic()
                    elif time.monotonic() - state["stop_sent_at"] >= self.stop_timeout:
                        self._flush_deltas(ctx, state)
                        return Result(False, answer="".join(state["streamed"]), status="stopped")
                if state["deltas"] and (time.monotonic() - state["last_flush"] >= self.delta_flush_interval):
                    self._flush_deltas(ctx, state)
                try:
                    kind, payload = q.get(timeout=0.1)
                except queue.Empty:
                    continue
                if kind in ("eof", "error"):
                    self._flush_deltas(ctx, state)
                    return None
                if kind == "data":
                    try:
                        ev = json.loads(payload)
                    except ValueError:
                        continue
                    if isinstance(ev, dict):
                        res = self._handle_event(ctx, base_url, key, run_id, ev, state)
                        if res is not None:
                            return res
        finally:
            try:
                resp.close()
            except Exception:
                pass
            t.join(timeout=1.0)

    def _poll_run(self, ctx, base_url, key, run_id, state):
        """Ask for the run until it ends. Without a usable answer for lost_timeout seconds the turn
        ends as interrupted, so a dead gateway can't hold the queue."""
        last_approval_key = None
        last_usable = time.monotonic()
        while True:
            if ctx.stopped():
                if not state["stop_sent"]:
                    self._send_stop(base_url, key, run_id)
                    state["stop_sent"] = True
                    state["stop_sent_at"] = time.monotonic()
                elif time.monotonic() - state["stop_sent_at"] >= self.stop_timeout:
                    return Result(False, answer="".join(state["streamed"]), status="stopped")
            try:  # one plain request: retrying here would hide a stop and a lost gateway
                status, data, raw = self._request_json(base_url, key, "GET", "/v1/runs/%s" % run_id)
            except _GATEWAY_ERRORS:
                status, data, raw = None, None, ""
            run_status = data.get("status") if status == 200 and isinstance(data, dict) else None
            if run_status and run_status != "unknown":
                last_usable = time.monotonic()
                if data.get("session_id"):
                    ctx.set_session(data["session_id"])
                if run_status == "waiting_for_approval":
                    rec = _build_approval_record(data)
                    if rec is not None:
                        ap_key = (rec["request_id"], rec["execution_generation"])
                        if ap_key != last_approval_key:
                            ctx.set_approval(rec)
                            last_approval_key = ap_key
                elif last_approval_key is not None and run_status in ("queued", "started", "running"):
                    ctx.set_approval(None)
                    last_approval_key = None
                if run_status == "completed":
                    ctx.set_approval(None)
                    out = data.get("output")
                    if out is None:
                        out = "".join(state["streamed"])
                    elif out and not state["streamed"]:
                        ctx.emit("text", out)
                        state["streamed"].append(out)
                    return Result(True, answer=out or "")
                if run_status == "failed":
                    ctx.set_approval(None)
                    ans = data.get("output") or "".join(state["streamed"])
                    return Result(False, answer=ans, error=data.get("error") or "Hermes run failed.")
                if run_status == "cancelled":
                    ctx.set_approval(None)
                    ans = data.get("output") or "".join(state["streamed"])
                    return Result(False, answer=ans, status="stopped")
                if run_status == "interrupted":
                    ctx.set_approval(None)
                    ans = data.get("output") or "".join(state["streamed"])
                    return Result(
                        False,
                        answer=ans,
                        error=data.get("error") or "Hermes run was interrupted.",
                        status="interrupted",
                    )
            elif status is not None and status not in (200, 429, 503):
                return Result(
                    False,
                    answer="".join(state["streamed"]),
                    error=_safe_error_detail(data, raw, "Hermes API returned HTTP %d." % status),
                )
            elif time.monotonic() - last_usable >= self.lost_timeout:
                return Result(False, answer="".join(state["streamed"]), status="interrupted", error=LOST_CONTACT)
            # Once a stop is sent, look more often: the answer is due any moment.
            pause = min(self.poll_interval, 0.5) if state["stop_sent"] else self.poll_interval
            deadline = time.monotonic() + pause
            while time.monotonic() < deadline and (state["stop_sent"] or not ctx.stopped()):
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))

    def run(self, ctx):
        if not hermes.installed():
            return Result(False, error="Hermes is not installed on this machine.")
        base_url, key = _hermes_api_config()
        if not key:
            return Result(False, error="Hermes API key is not configured (set API_SERVER_KEY in ~/.hermes/.env).")
        session_id = ctx.chat.get("session_id") or ("brumesse-" + ctx.chat["id"])
        try:
            status, data, raw = self._request_with_retry(
                base_url,
                key,
                "POST",
                "/v1/runs",
                body={"input": ctx.turn["prompt"], "session_id": session_id},
                headers={"Idempotency-Key": ctx.turn["id"]},
                stop_check=ctx.stopped,
            )
        except _GATEWAY_ERRORS:
            return Result(False, error="Hermes API server is not reachable. Start the Hermes gateway first.")
        if status is None:
            return Result(False, status="stopped")
        if status in (401, 403):
            return Result(False, error="Hermes API rejected the configured key (HTTP %d)." % status)
        if status in (429, 503):
            return Result(False, error="Hermes API is busy (HTTP %d) after retrying." % status)
        if status not in (200, 202) or not isinstance(data, dict) or not data.get("run_id"):
            return Result(False, error=_safe_error_detail(data, raw, "Failed to start Hermes run (HTTP %d)." % status))

        run_id = data["run_id"]
        ctx.set_run(run_id)
        ctx.set_session(session_id)
        state = {
            "deltas": [],
            "streamed": [],
            "last_flush": time.monotonic(),
            "stop_sent": False,
            "stop_sent_at": None,
        }
        res = self._stream_run(ctx, base_url, key, run_id, state)
        if res is not None:
            return res
        return self._poll_run(ctx, base_url, key, run_id, state)

    def approve(self, turn, request_id, choice):
        if choice not in ("once", "deny"):
            raise ValueError("choice must be 'once' or 'deny'")
        saved = turn.get("approval")
        run_id = turn.get("run_id")
        if not isinstance(saved, dict) or not run_id:
            raise RuntimeError("No pending approval on this turn.")
        saved_req_id = saved.get("request_id") or saved.get("prompt_id") or ""
        if not saved_req_id:
            raise RuntimeError("Saved approval record is missing prompt ID.")
        if request_id and request_id != saved_req_id:
            raise RuntimeError("Approval prompt ID does not match the current pending approval.")
        try:
            gen = int(saved["execution_generation"])
        except (KeyError, TypeError, ValueError):
            raise RuntimeError("Saved approval record is missing execution_generation.")
        base_url, key = _hermes_api_config()
        if not key:
            raise RuntimeError("Hermes API key is not configured (set API_SERVER_KEY in ~/.hermes/.env).")
        try:
            status, data, raw = self._request_json(
                base_url,
                key,
                "POST",
                "/v1/runs/%s/approval" % run_id,
                body={
                    "request_id": saved_req_id,
                    "execution_generation": gen,
                    "choice": choice,
                },
            )
        except _GATEWAY_ERRORS:
            raise RuntimeError("Could not reach Hermes API server to submit approval.")
        if status in (200, 202, 204):
            chat_store.set_turn_approval(turn["id"], None, db_path=self.db_path)
            return data if isinstance(data, dict) else {"status": "resolved", "request_id": saved_req_id}
        if status == 409:
            refreshed = None
            try:
                r_status, r_data, _ = self._request_json(base_url, key, "GET", "/v1/runs/%s" % run_id)
                if r_status == 200 and isinstance(r_data, dict):
                    refreshed = _build_approval_record(r_data)
            except _GATEWAY_ERRORS:
                pass
            chat_store.set_turn_approval(turn["id"], refreshed, db_path=self.db_path)
            raise RuntimeError("Approval prompt is out of date; refreshed current run state.")
        raise RuntimeError(_safe_error_detail(data, raw, "Hermes API rejected approval (HTTP %d)." % status))


class QwenAgent(Agent):
    name = "qwen"
    label = "Qwen Code"
    needs_repo = True

    def available(self, s):
        return False, "Qwen Code chat isn't built yet."

    def run(self, ctx):
        return Result(False, error="Qwen Code chat runner is not implemented yet.")


class EchoAgent(Agent):
    """Test-only agent (never listed by /api/chat)."""

    name = "echo"
    label = "Echo"
    needs_repo = False
    hidden = True

    _lock = threading.Lock()
    _waiters = {}  # turn_id -> {"event": Event, "request_id": str, "choice": str or None}

    def available(self, s):
        return True, ""

    def approve(self, turn, request_id, choice):
        if choice not in ("once", "deny"):
            raise ValueError("choice must be 'once' or 'deny'")
        approval = turn.get("approval") or {}
        if approval.get("request_id") != request_id:
            raise ValueError("unknown approval request")
        with self._lock:
            entry = self._waiters.get(turn["id"])
            if entry is not None:
                entry["choice"] = choice
                entry["event"].set()

    def run(self, ctx):
        prompt = ctx.turn["prompt"]
        ctx.set_session(ctx.chat.get("session_id") or ("echo-" + ctx.chat["id"]))
        if prompt.startswith("sleep:"):
            try:
                delay = max(0.0, min(10.0, float(prompt.split(":", 1)[1].strip())))
            except ValueError:
                delay = 0.2
            steps = max(1, int(delay / 0.02))
            for _ in range(steps):
                if ctx.stopped():
                    return Result(False, error="stopped")
                threading.Event().wait(0.02)
        elif prompt.startswith("approve:"):
            req_id = "req-1"
            cmd = prompt.split(":", 1)[1].strip() or "echo test"
            ev = threading.Event()
            with self._lock:
                self._waiters[ctx.turn["id"]] = {"event": ev, "request_id": req_id, "choice": None}
            ctx.set_approval({"request_id": req_id, "command": cmd})
            try:
                while not ev.wait(0.02):
                    if ctx.stopped():
                        return Result(False, error="stopped")
                with self._lock:
                    choice = self._waiters[ctx.turn["id"]]["choice"]
            finally:
                with self._lock:
                    self._waiters.pop(ctx.turn["id"], None)
                ctx.set_approval(None)
            if choice == "deny":
                ctx.emit("status", "Approval denied")
                return Result(False, error="denied")
        ctx.emit("text", prompt)
        return Result(True, answer=prompt)


AGENTS = {
    "hermes": HermesAgent(),
    "qwen": QwenAgent(),
    "echo": EchoAgent(),
}


def echo_enabled():
    return os.environ.get("BRUMESSE_TEST_ECHO") == "1"


def get_agent(name):
    return AGENTS.get(name)


def allowed_modes(s, agent):
    """The modes a new chat with this agent can use on this machine. Empty: nothing to choose."""
    return [{"id": m, "label": MODE_LABELS[m]} for m in agent.modes if m != "full" or s.get("chat_allow_full")]


def list_agents(s):
    out = []
    for a in AGENTS.values():
        if a.hidden and not echo_enabled():
            continue
        ok, why = a.available(s)
        out.append({"name": a.name, "label": a.label, "needs_repo": a.needs_repo,
                    "available": bool(ok), "reason": why, "modes": allowed_modes(s, a)})
    return out


def validate_new_chat(s, agent_name, repo_name, mode_name):
    """Validate agent, repo, and mode for creating a new chat; returns (agent, repo, mode)."""
    agent_name = str(agent_name or "").strip()
    agent = get_agent(agent_name)
    if agent is None or (agent.hidden and not echo_enabled()):
        raise ValueError("unknown agent")

    mode_name = str(mode_name or "").strip()
    if not agent.modes:
        if mode_name:
            raise ValueError("%s has no modes." % agent.label)
    else:
        mode_name = mode_name or "edit"
        if mode_name not in agent.modes:
            raise ValueError("unknown mode")
        if mode_name == "full" and not s.get("chat_allow_full"):
            raise ValueError("Full mode is disabled on this machine.")

    repo_name = str(repo_name or "").strip() or None
    repos = s.get("chat_repos") or {}
    if agent.needs_repo:
        if not repo_name or repo_name not in repos:
            raise ValueError("unknown repo")
    elif repo_name is not None:
        raise ValueError("%s does not use a repository." % agent.label)

    return agent_name, repo_name, mode_name

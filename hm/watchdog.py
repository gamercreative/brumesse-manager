"""The watchdog: keeps llama.cpp, Ollama and the Hermes gateway running once you started them.

This is supervision, as in systemd or Erlang: restart what failed, but give up when restarting
doesn't help. For each service, every WATCH_EVERY seconds:

  gone            restart it
  not answering   restart it after SILENT_MAX looks in a row. A server that says it is loading, or
                  that is still writing its log, is busy, not broken
  stopped         by you, here or in its own app: leave it alone
  MAX_TRIES restarts without HEALTHY_AFTER seconds of good health in between: give up and alert
"""
import os
import signal
import time
import urllib.error
import urllib.parse
import urllib.request

from . import alerts, chat_agents, hermes, llama, ollama, paths, supervise
from .config import settings
from .jobs import JOB
from .platform import P
from .util import stamp

WATCH_EVERY = 10
PROBE_TIMEOUT = 5
MAX_TRIES = 3
HEALTHY_AFTER = 600
MAX_GAP = 60  # no look for this long (the machine slept, or a job ran): count from zero again


def http_status(url):
    """The status code of a GET, or None without an answer. Any answer, an error too, means that
    the server is alive."""
    try:
        with urllib.request.urlopen(url, timeout=PROBE_TIMEOUT) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code
    except (OSError, ValueError, urllib.error.URLError):
        return None
    except Exception:  # http.client's own errors: half an answer is not an answer
        return None


class Service(object):
    """look(s) says how it is: ok, busy, silent, gone, stopped (cleanly, so on purpose), other
    (another program is in its place, so nothing here is ours to restart)."""
    key = label = None
    gone_max = 3    # looks: launchd and systemd get the chance to restart it first
    silent_max = 6  # looks of up to 15 s each: 60 to 90 s

    def __init__(self):
        self.reset()

    def reset(self):
        self.bad, self.seen, self.healthy_since, self.last_look, self.how = 0, False, None, None, None
        self.start_failed = False  # our own restart failed: it is down because of that, not of you

    def load(self):
        return supervise.load(self.key)

    def save(self, **changes):
        return supervise.save(self.key, **changes)

    def look(self, s):
        raise NotImplementedError

    def start(self, log, hung):
        raise NotImplementedError


class Llama(Service):
    key, label = "llama", "llama.cpp"
    gone_max = 1  # nothing else restarts it

    def reset(self):
        super().reset()
        self.log_size = None

    def load(self):
        return llama.load_state()

    def save(self, **changes):
        return llama.save_state(**changes)

    def look(self, s):
        rows, pid = llama.procs(), self.load().get("pid")
        mine = next((r for r in rows if r["pid"] == pid), None)
        if not rows:
            return "gone"
        if not mine or len(rows) > 1:
            return "other"  # a restart would stop every llama-server, and one of them is not ours
        host = llama.arg_value(mine["cmd"], "--host")
        port = llama.arg_value(mine["cmd"], "--port") or 8080
        code = http_status(llama.base_url(host, port) + "/health")
        before, self.log_size = self.log_size, _size(paths.LLAMA_LOG)
        if code == 503:
            return "busy"
        if code is not None:
            return "ok"
        return "busy" if before is not None and self.log_size != before else "silent"

    def start(self, log, hung):
        llama.start(log, restart=hung, name=self.load().get("preset"))


class Ollama(Service):
    key, label = "ollama", "Ollama"

    def look(self, s):
        if not ollama.server_pid():
            return "stopped" if P.service_failed("ollama") is False else "gone"
        host = urllib.parse.urlparse(s["ollama_api"]).hostname or ""
        if host not in ("127.0.0.1", "localhost", "::1"):
            return "ok"  # ollama_api is another machine, so it says nothing about this server
        if http_status(s["ollama_api"] + "/api/version") is not None:
            return "ok"
        f = ollama.foreign_server(s)
        return "other" if f and f["takes_api"] else "silent"

    def start(self, log, hung):
        ollama.start(log, restart=hung)


class Gateway(Service):
    key, label = "gateway", "Hermes gateway"
    silent_max = 12  # a restart ends the run it is working on, so be slower to judge

    def look(self, s):
        pid = hermes.gateway_state()["pid"]
        if not pid:
            return "stopped" if P.service_failed("hermes-gateway") is False else "gone"
        # Its API server is optional: silence only counts from a gateway that has answered before.
        if http_status(chat_agents._hermes_api_config()[0] + "/health") is not None:
            if self.load().get("answered") != pid:
                self.save(answered=pid)
            return "ok"
        return "silent" if self.load().get("answered") == pid else "ok"

    def start(self, log, hung):
        old = hermes.gateway_state()["pid"] if hung else None
        try:
            hermes.gateway_start(log, restart=hung)
        except RuntimeError as e:
            if not old:
                raise
            log("Hermes couldn't restart it: %s" % e)
        if old and hermes.gateway_state()["pid"] == old:
            log("The gateway (pid %d) doesn't react; force-killing it." % old)
            try:
                os.kill(old, signal.SIGKILL)
            except ProcessLookupError:
                pass
            for _ in range(20):
                if hermes.gateway_state()["pid"] != old:
                    break
                time.sleep(0.5)
            hermes.gateway_start(log)


SERVICES = [Llama(), Ollama(), Gateway()]


def _size(path):
    try:
        return os.path.getsize(path)
    except OSError:
        return 0


def _note(msg):
    """Also in the llama log, where you look when llama.cpp is down."""
    try:
        with open(paths.LLAMA_LOG, "a") as f:
            f.write("=== watchdog %s: %s\n" % (stamp(), msg))
    except OSError:
        pass


def tick(now=None):
    now = now or time.time()
    s = settings()
    for svc in SERVICES:
        if not s.get("watchdog") or JOB.running:  # a job may be starting or stopping it right now
            svc.bad = 0
            continue
        try:
            _check(svc, s, now)
        except Exception as e:  # trouble with one must not leave the others alone
            _note("error while checking %s: %s" % (svc.label, e))


def _check(svc, s, now):
    st, key = svc.load(), "watchdog:" + svc.key
    if not st.get("gave_up"):
        alerts.end(key)
    if not st.get("want"):
        return svc.reset()
    if svc.last_look is not None and not 0 <= now - svc.last_look <= MAX_GAP:
        svc.bad = 0
    svc.last_look = now
    how = svc.how = svc.look(s)
    if how in ("ok", "busy", "other"):
        svc.bad = 0
        if how == "ok":
            svc.seen, svc.start_failed = True, False
            svc.healthy_since = svc.healthy_since or now
            if st.get("tries") and now - svc.healthy_since >= HEALTHY_AFTER:
                svc.save(tries=0)
        return None
    svc.bad += 1
    if svc.bad < (svc.silent_max if how == "silent" else svc.gone_max):
        return None
    if how == "stopped" and not svc.start_failed:
        if svc.seen:  # else it hasn't run since Brumesse started, for example after a reboot
            svc.save(want=False)
            alerts.note(key, "%s was stopped" % svc.label, "Not from Brumesse, so it stays off until you start it.")
            svc.reset()
        return None
    if (st.get("tries") or 0) >= MAX_TRIES:
        return _give_up(svc, key)
    return _restart(svc, st, hung=how == "silent")


def _give_up(svc, key):
    svc.save(want=False, gave_up=True, tries=0)
    svc.reset()
    text = "Restarted %d times and it keeps failing, so Brumesse stopped trying. Look at its log, then start it again." % MAX_TRIES
    _note("%s: %s" % (svc.label, text))
    alerts.begin("watchdog:" + svc.key, "%s needs you" % svc.label, text, level="bad")


def _restart(svc, st, hung):
    why = "stopped answering" if hung else "stopped unexpectedly"

    def run(log):
        began = time.time()
        svc.save(tries=(st.get("tries") or 0) + 1,
                 restarts=[t for t in st.get("restarts") or [] if began - t < 86400] + [began])
        svc.reset()
        _note("%s %s; restarting it." % (svc.label, why))
        log("Watchdog: %s %s; restarting it." % (svc.label, why))
        try:
            svc.start(log, hung)
        except Exception:
            # Still wanted, so the next look counts this try too, unless you stopped it meanwhile.
            if (svc.load().get("stopped") or 0) < began:
                svc.save(want=True)
                svc.start_failed = True
            raise
        alerts.note("watchdog:" + svc.key, "%s was restarted" % svc.label, "It %s." % why)
    return JOB.start("watchdog: restart %s" % svc.label, run)  # refused while a job runs: next look


def status(s):
    """For the window: [{key, label, state, tone, restarts}]."""
    out = []
    for svc in SERVICES:
        st = svc.load()
        if not s.get("watchdog"):
            state, tone = "watchdog is off", ""
        elif st.get("gave_up"):
            state, tone = "gave up after %d restarts" % MAX_TRIES, "bad"
        elif not st.get("want"):
            state, tone = "not watched: not started from Brumesse", ""
        else:
            state, tone = {
                None: ("watching", "ok"), "ok": ("healthy", "ok"), "busy": ("busy", "ok"),
                "silent": ("no answer (%d of %d)" % (svc.bad, svc.silent_max), "warn"),
                "gone": ("not running", "warn"), "stopped": ("not running", ""),
                "other": ("another server is in its place", "warn")}[svc.how]
        out.append({"key": svc.key, "label": svc.label, "state": state, "tone": tone,
                    "restarts": len([t for t in st.get("restarts") or [] if time.time() - t < 86400])})
    return out

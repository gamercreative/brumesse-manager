"""macOS: sysctl, pmset, launchd, the Ollama and Hermes apps, and Apple silicon's unified memory."""
import os
import re
import shutil
import sqlite3
import subprocess
import time
from xml.sax.saxutils import escape

from ..util import run
from .base import Platform

OLLAMA_BUNDLE_ID = "com.electron.ollama"
HERMES_DESKTOP_BUNDLE_ID = "com.nousresearch.hermes"
GATEWAY_LABEL = "ai.hermes.gateway"
LOGIN_LABEL = "local.brumesse"
OLD_LOGIN_LABEL = "local.hermes.manager"

# Process patterns, anchored to the start of the command line (the executable path). Unanchored
# `pkill -f "Ollama.app/Contents"` also killed any shell or editor whose arguments merely
# mentioned that path. These are POSIX EREs that work for both pgrep/pkill and Python re.
RE_OLLAMA_APP_ANY = r"^[^ ]*/Ollama\.app/Contents/"
RE_OLLAMA_MAIN = r"^[^ ]*/Ollama\.app/Contents/MacOS/Ollama( |$)"
RE_OLLAMA_APP_SERVER = r"^[^ ]*/Ollama\.app/Contents/Resources/ollama serve( |$)"
RE_BRUMESSE_APP = r"^[^ ]*/Brumesse\.app/Contents/MacOS/Brumesse( |$)"
RE_HERMES_DESKTOP = r"^[^ ]*/Hermes\.app/Contents/MacOS/Hermes( |$)"

LOGIN_PLIST = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>%s</string>
  <key>ProgramArguments</key><array>
    <string>/usr/bin/open</string><string>-g</string><string>-j</string>
    <string>-a</string><string>%s</string>
    <string>--args</string><string>--hidden</string>
  </array>
  <key>RunAtLoad</key><true/>
</dict></plist>
"""


def _pid(pattern):
    code, out = run(["pgrep", "-f", pattern])
    return int(out.split()[0]) if code == 0 and out else None


def _admin(command):
    """Run one command as root through macOS's password prompt; raises with what went wrong."""
    script = 'do shell script "%s" with administrator privileges' % command
    code, out = run(["osascript", "-e", script], timeout=300)
    if code != 0:
        raise RuntimeError(out or "cancelled")


class Darwin(Platform):
    name = "darwin"
    os_label = "macOS"
    features = frozenset({"fans", "gpu_limit", "stay_awake", "hermes_desktop", "autostart", "notify"})
    init_name = "launchd"
    process_kinds = (("manager", r"^/.*\.app/Contents/MacOS/(Brumesse|HermesManager)$"),
                     ("ollama-app", RE_OLLAMA_MAIN),
                     ("hermes-desktop", RE_HERMES_DESKTOP))
    process_wrappers = ("/usr/bin/osascript",)
    memory_model = "unified"
    service_labels = {"ollama": "app"}

    def make_paths(self):
        lib = os.path.join(self.home, "Library")
        state = os.path.join(lib, "Application Support/Brumesse")
        return {
            "config": state,
            "state": state,
            "logs": os.path.join(lib, "Logs"),
            "ollama_models": os.environ.get("OLLAMA_MODELS") or os.path.join(self.home, ".ollama/models"),
            "ollama_log": os.path.join(self.home, ".ollama/logs/server.log"),
            "ollama_app_db": os.path.join(lib, "Application Support/Ollama/db.sqlite"),
            "app": os.path.join(self.home, "Applications/Brumesse.app"),
            "login_plist": os.path.join(lib, "LaunchAgents/%s.plist" % LOGIN_LABEL),
            "legacy_state": os.path.join(lib, "Application Support/HermesManager"),
            "legacy_login_plist": os.path.join(lib, "LaunchAgents/%s.plist" % OLD_LOGIN_LABEL),
            "bin": [os.path.join(self.home, ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
                    os.path.join(self.home, ".homebrew/bin")],
        }

    # ------------------------------------------------------------ the machine

    def machine_name(self):
        code, out = run(["scutil", "--get", "LocalHostName"], timeout=5)
        return out if code == 0 and out else super().machine_name()

    def total_ram_mb(self):
        code, out = run(["sysctl", "-n", "hw.memsize"], timeout=5)
        return int(out) // (1024 * 1024) if code == 0 and out.isdigit() else 0

    def machine_info(self):
        _, chip = run(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=5)
        _, model = run(["sysctl", "-n", "hw.model"], timeout=5)
        _, os_ver = run(["sw_vers", "-productVersion"], timeout=5)
        os_ver = os_ver if re.match(r"^\d", os_ver or "") else ""
        return {"cpu": chip if "not found" not in chip else "", "model": model if "not found" not in model else "",
                "os": "macOS %s" % os_ver if os_ver else "macOS", "ram_gb": self.total_ram_mb() // 1024,
                "memory": self.memory_model}

    def memory(self):
        _, mp = run(["memory_pressure", "-Q"], timeout=10)
        free = re.search(r"free percentage:\s*(\d+)%", mp)
        _, swap = run(["sysctl", "-n", "vm.swapusage"], timeout=5)
        used = re.search(r"used = ([\d.]+)M", swap)
        return {"total_mb": self.total_ram_mb(),
                "free_percent": int(free.group(1)) if free else None,
                "swap_used_mb": float(used.group(1)) if used else None}

    def model_memory_mb(self):
        """The GPU's share of unified memory (75% unless the limit was raised), minus room for
        macOS and compute buffers."""
        return max(0, int(self.total_ram_mb() * 0.75) - 2560)

    def gpu_limit_mb(self):
        _, gpu = run(["sysctl", "-n", "iogpu.wired_limit_mb"], timeout=5)
        return int(gpu) if gpu.isdigit() and int(gpu) > 0 else None

    def set_gpu_limit(self, mb):
        _admin("/usr/sbin/sysctl iogpu.wired_limit_mb=%d" % int(mb))

    def awake_state(self):
        """Stay-awake = `pmset disablesleep`: no sleep at all, also with the lid closed. The screen
        still turns off. It survives reboots."""
        _, out = run(["pmset", "-g"])
        m = re.search(r"SleepDisabled\s+(\d)", out)
        _, batt = run(["pmset", "-g", "batt"])
        pct = re.search(r"(\d+)%", batt)
        return {"on": bool(m and m.group(1) == "1"), "ac_power": "AC Power" in batt,
                "battery": int(pct.group(1)) if pct else None}

    def set_awake(self, on):
        _admin("/usr/bin/pmset -a disablesleep %d" % (1 if on else 0))

    # ------------------------------------------------------------ network

    def lan_ip(self):
        for iface in ("en0", "en1", "en2"):
            code, out = run(["ipconfig", "getifaddr", iface], timeout=3)
            if code == 0 and re.fullmatch(r"[\d.]+", out):
                return out
        return None

    def tailscale_exes(self):
        return ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale")

    def local_hostname(self, machine_name):
        return "%s.local" % machine_name

    # ------------------------------------------------------------ services

    def service_state(self, name):
        if name == "ollama":
            pid = _pid(RE_OLLAMA_APP_SERVER)
            return {"installed": True, "running": bool(pid), "pid": pid,
                    "loaded": bool(pid) or run(["pgrep", "-f", RE_OLLAMA_APP_ANY])[0] == 0}
        if name == "hermes-gateway":
            code, out = run(["launchctl", "print", "gui/%d/%s" % (os.getuid(), GATEWAY_LABEL)], timeout=10)
            if code != 0:
                plist = os.path.join(self.home, "Library/LaunchAgents/%s.plist" % GATEWAY_LABEL)
                return {"installed": os.path.exists(plist), "running": False, "loaded": False, "pid": None}
            pid = re.search(r"\bpid = (\d+)", out)
            state = re.search(r"\bstate = (\w+)", out)
            running = bool(pid) and bool(state and state.group(1) == "running")
            return {"installed": True, "running": running, "loaded": True,
                    "pid": int(pid.group(1)) if pid else None}
        if name == "hermes-desktop":
            pid = _pid(RE_HERMES_DESKTOP)
            return {"installed": True, "running": bool(pid), "loaded": bool(pid), "pid": pid}
        return super().service_state(name)

    def service_failed(self, name):
        if name == "ollama":  # the app without its server is a crash; quitting the app takes both
            return self.service_state(name)["loaded"]
        if name == "hermes-gateway":
            code, out = run(["launchctl", "print", "gui/%d/%s" % (os.getuid(), GATEWAY_LABEL)], timeout=10)
            if code != 0:
                return False  # unloaded: `hermes gateway stop`
            if re.search(r"last terminating signal = Terminated", out):
                return False  # asked to stop
            last = re.search(r"last exit code = (\d+)", out)
            return int(last.group(1)) != 0 if last else None
        return super().service_failed(name)

    def service(self, name, verb, env=None, log=print):
        if verb == "restart":
            self.service(name, "stop", log=log)
            return self.service(name, "start", env=env, log=log)
        if name == "ollama" and verb == "start":
            return self._ollama_start(env or {}, log)
        if name == "ollama" and verb == "stop":
            return self._ollama_stop()
        if name == "hermes-desktop" and verb == "start":
            ollama = shutil.which("ollama") or "/usr/local/bin/ollama"
            subprocess.Popen([ollama, "launch", "hermes-desktop"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL, start_new_session=True)
            return None
        if name == "hermes-desktop" and verb == "stop":
            run(["osascript", "-e", 'tell application id "%s" to quit' % HERMES_DESKTOP_BUNDLE_ID], timeout=20)
            return None
        return super().service(name, verb, env, log)

    def _ollama_start(self, env, log):
        """Open the Ollama app with `env`. `open` hands the app THIS process's environment, not
        launchd's, so the wanted settings are passed explicitly; "" means Ollama's default."""
        if env.get("OLLAMA_CONTEXT_LENGTH"):
            self._set_app_context(int(env["OLLAMA_CONTEXT_LENGTH"]), log)
        full = dict(os.environ)
        for k, v in env.items():
            if v:
                full[k] = v
            else:
                full.pop(k, None)
        run(["open", "-b", OLLAMA_BUNDLE_ID], env=full)

    def _ollama_stop(self):
        """Quit the whole app: its server only re-reads the environment when the app restarts."""
        run(["osascript", "-e", 'tell application id "%s" to quit' % OLLAMA_BUNDLE_ID], timeout=20)
        for _ in range(20):
            if run(["pgrep", "-f", RE_OLLAMA_APP_ANY])[0] != 0:
                break
            time.sleep(0.5)
        run(["pkill", "-f", RE_OLLAMA_APP_ANY])
        for _ in range(20):
            if not _pid(RE_OLLAMA_APP_SERVER):
                return
            time.sleep(0.5)
        run(["pkill", "-KILL", "-f", RE_OLLAMA_APP_ANY])  # a hung server doesn't react to anything less
        for _ in range(10):
            if not _pid(RE_OLLAMA_APP_SERVER):
                return
            time.sleep(0.5)
        raise RuntimeError("The Ollama app's server is still running after quitting the app")

    # The Ollama app stores its own settings (context slider, network exposure, ...) in SQLite and
    # starts its server with them, overriding OLLAMA_CONTEXT_LENGTH from launchctl. Hermes talks
    # to Ollama's OpenAI-compatible endpoint, which ignores the num_ctx Hermes sends, so this
    # value decides the context Hermes's requests really run at.
    def _app_context(self):
        try:
            con = sqlite3.connect("file:%s?mode=ro" % self.paths["ollama_app_db"], uri=True, timeout=2)
            try:
                row = con.execute("SELECT context_length FROM settings WHERE id = 1").fetchone()
            finally:
                con.close()
            return int(row[0]) if row else None
        except Exception:
            return None

    def _set_app_context(self, value, log):
        """Only while the app is quit, or it would overwrite the change on its next save."""
        if run(["pgrep", "-f", RE_OLLAMA_MAIN])[0] == 0:
            raise RuntimeError("Quit the Ollama app before changing its context setting")
        cur = self._app_context()
        if cur is None or cur == value:
            return
        con = sqlite3.connect(self.paths["ollama_app_db"], timeout=5)
        try:
            con.execute("UPDATE settings SET context_length = ? WHERE id = 1", (int(value),))
            con.commit()
        finally:
            con.close()
        log("Ollama app context setting: %s -> %s" % (cur, value))

    def service_env(self, name, keys):
        return {k: run(["launchctl", "getenv", k])[1] for k in keys}

    def set_service_env(self, name, env, log=print):
        for k, v in env.items():
            run(["launchctl", "setenv", k, v] if v else ["launchctl", "unsetenv", k])

    # ------------------------------------------------------------ desktop integration

    def autostart_state(self):
        found = os.path.isdir(self.paths["app"])
        return {"enabled": os.path.exists(self.paths["login_plist"]), "supported": True,
                "app": self.paths["app"], "app_found": found,
                "hint": "Brumesse opens in the menu bar, no window." if found else "Build the app first (./build-app.sh)."}

    def autostart(self, on, log=print):
        plist = self.paths["login_plist"]
        if on:
            if not os.path.isdir(self.paths["app"]):
                raise RuntimeError("Brumesse.app isn't in ~/Applications yet. Build it with ./build-app.sh first.")
            os.makedirs(os.path.dirname(plist), exist_ok=True)
            with open(plist, "w") as f:
                f.write(LOGIN_PLIST % (LOGIN_LABEL, escape(self.paths["app"])))
            log("Brumesse will open in the background (menu bar only) when you log in. macOS may show a "
                "“Background item added” notice.")
        else:
            if os.path.exists(plist):
                run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), LOGIN_LABEL)], timeout=10)
                os.remove(plist)
            log("Brumesse won't start at login any more.")

    def app_pid(self):
        return _pid(RE_BRUMESSE_APP)

    def open_app(self):
        """As at login: in the menu bar, without a window in front of your work."""
        code, out = run(["open", "-g", "-j", "-a", self.paths["app"], "--args", "--hidden"], timeout=20)
        if code != 0:
            raise RuntimeError(out or "open failed")

    def open_url(self, url):
        subprocess.Popen(["open", url])

    def notify(self, title, text):
        """The words travel as arguments, so nothing in them can become AppleScript."""
        code, out = run(["osascript", "-e", "on run argv",
                         "-e", "display notification (item 2 of argv) with title (item 1 of argv)",
                         "-e", "end run", title, text], timeout=10)
        if code != 0:
            raise RuntimeError(out or "osascript failed")

    def migrate(self, log=print):
        """Before 2.1 the app was called Hermes Manager: move its state and login item, once."""
        moved = []
        old, new = self.paths["legacy_state"], self.paths["state"]
        if os.path.isdir(old):
            os.makedirs(new, exist_ok=True)
            for name in os.listdir(old):
                src, dst = os.path.join(old, name), os.path.join(new, name)
                if not os.path.exists(dst):
                    shutil.move(src, dst)
                    moved.append(name)
            try:
                os.rmdir(old)  # only if nothing is left in it
            except OSError:
                pass
        if os.path.exists(self.paths["legacy_login_plist"]):
            run(["launchctl", "bootout", "gui/%d/%s" % (os.getuid(), OLD_LOGIN_LABEL)], timeout=10)
            os.remove(self.paths["legacy_login_plist"])
            with open(self.paths["login_plist"], "w") as f:
                f.write(LOGIN_PLIST % (LOGIN_LABEL, escape(self.paths["app"])))
            moved.append("login item")
        return moved


__all__ = ["Darwin", "NotSupported"]

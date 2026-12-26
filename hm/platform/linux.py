"""Linux (headless Ubuntu Server first): /proc, systemd, journald, ss. No GPU: models run in RAM.

Ollama is the `ollama` system unit its installer creates. Starting, stopping and changing its
environment need root, so they go through one small root-owned helper that sudo may run without
a password (install-linux.sh --ollama sets that up); Brumesse never stores or asks for a password.
Reading its state, environment and log needs no root.

llama-server runs in a transient systemd user unit (systemd-run --user), so restarting the
brumesse.service user unit can't take the model down with it.
"""
import glob
import json
import os
import re
import shlex
import socket

from ..util import Cached, run
from .base import Platform

OLLAMA_UNIT = "ollama.service"
SELF_UNIT = "brumesse.service"
HELPER = "/usr/local/lib/brumesse/ollama-helper"
SETUP_HINT = ("On this machine, run ./install-linux.sh --ollama once: it asks for your password and lets "
              "Brumesse run only %s with sudo (start, stop, restart, and Ollama's environment)." % HELPER)
# Interfaces that are never "the LAN address": VPNs, containers, bridges.
VIRTUAL_IF = re.compile(r"^(lo|tailscale|docker|br-|veth|virbr|wg|zt|tun|tap|cni|flannel)")


def _show(unit, user, *props):
    """`systemctl show` as a dict; {} when systemd can't answer (no user bus, no such unit)."""
    cmd = ["systemctl"] + (["--user"] if user else []) + ["show", unit, "--no-pager"]
    for p in props:
        cmd += ["-p", p]
    code, out = run(cmd, timeout=10)
    if code != 0:
        return {}
    return dict(line.split("=", 1) for line in out.splitlines() if "=" in line)


def _unit_state(unit, user):
    v = _show(unit, user, "LoadState", "ActiveState", "MainPID")
    pid = int(v.get("MainPID") or 0) or None
    active = v.get("ActiveState", "")
    return {"installed": v.get("LoadState") == "loaded", "running": active == "active" and bool(pid),
            "loaded": active in ("active", "activating", "deactivating", "reloading"), "pid": pid}


# What the kernel's sensor drivers are called -> the group the window shows (others: "Other").
HWMON_GROUPS = {"coretemp": "CPU", "k10temp": "CPU", "zenpower": "CPU", "cpu_thermal": "CPU",
                "amdgpu": "GPU", "nouveau": "GPU", "i915": "GPU", "xe": "GPU", "nvme": "SSD", "drivetemp": "SSD"}


class Linux(Platform):
    name = "linux"
    os_label = "Linux"
    features = frozenset({"autostart"})
    init_name = "systemd"
    memory_model = "cpu"
    service_labels = {"ollama": "systemd"}

    def __init__(self, home=None):
        super().__init__(home)
        self._autostart = Cached(self._autostart_state, 15)  # asked on every status poll

    def read(self, path):
        """A text file's contents, "" when it can't be read (tests replace this)."""
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                return f.read()
        except OSError:
            return ""

    def glob(self, pattern):
        return sorted(glob.glob(pattern))

    def make_paths(self):
        config = os.environ.get("XDG_CONFIG_HOME") or os.path.join(self.home, ".config")
        state = os.path.join(os.environ.get("XDG_STATE_HOME") or os.path.join(self.home, ".local/state"), "brumesse")
        # The official installer runs Ollama as the `ollama` user with its models under its home.
        system_models = "/usr/share/ollama/.ollama/models"
        return {
            "config": os.path.join(config, "brumesse"),
            "state": state,
            "logs": os.path.join(state, "logs"),
            "ollama_models": os.environ.get("OLLAMA_MODELS")
            or (system_models if os.path.isdir(system_models) else os.path.join(self.home, ".ollama/models")),
            "ollama_log": "journal:" + OLLAMA_UNIT,
            "manager_log": "journal-user:" + SELF_UNIT,
            "bin": [os.path.join(self.home, ".local/bin"), "/usr/local/bin", "/usr/bin"],
        }

    # ------------------------------------------------------------ the machine

    def machine_name(self):
        return socket.gethostname().split(".")[0]

    def _meminfo(self):
        return {k: int(v) for k, v in re.findall(r"^(\w+):\s+(\d+) kB", self.read("/proc/meminfo"), re.M)}

    def total_ram_mb(self):
        return self._meminfo().get("MemTotal", 0) // 1024

    def memory(self):
        m = self._meminfo()
        total, avail = m.get("MemTotal", 0), m.get("MemAvailable")
        swap = m.get("SwapTotal", 0) - m.get("SwapFree", 0) if "SwapTotal" in m else None
        return {"total_mb": total // 1024,
                "free_percent": int(round(avail * 100.0 / total)) if total and avail is not None else None,
                "swap_used_mb": round(swap / 1024.0, 2) if swap is not None else None}

    def machine_info(self):
        cpuinfo = self.read("/proc/cpuinfo")
        cpu = re.search(r"^(?:model name|Model|Hardware)\s*:\s*(.+)$", cpuinfo, re.M)
        threads = len(re.findall(r"^processor\s*:", cpuinfo, re.M))
        cpu = cpu.group(1).strip() if cpu else os.uname().machine
        if threads:
            cpu += " (%d threads)" % threads
        model = " ".join(self.read("/sys/class/dmi/id/%s" % f).strip() for f in ("sys_vendor", "product_name")).strip()
        pretty = re.search(r'^PRETTY_NAME="?([^"\n]*)"?$', self.read("/etc/os-release"), re.M)
        return {"cpu": cpu, "model": model, "os": pretty.group(1) if pretty else "Linux %s" % os.uname().release,
                "ram_gb": self.total_ram_mb() // 1024, "memory": self.memory_model}

    def temperatures(self):
        """/sys/class/hwmon: one folder per chip with its driver's `name`, and temp<N>_input in
        thousandths of a degree."""
        rows = []
        for path in self.glob("/sys/class/hwmon/hwmon*/temp*_input"):
            raw = self.read(path).strip()
            if not re.fullmatch(r"-?\d+", raw):
                continue  # a sensor that is asleep or missing answers with an error
            c = int(raw) / 1000.0
            if 5 < c < 130:  # unconnected sensors read nonsense
                chip = self.read(os.path.join(os.path.dirname(path), "name")).strip()
                rows.append({"group": HWMON_GROUPS.get(chip, "Other"), "c": round(c, 1)})
        return rows

    # ------------------------------------------------------------ network

    def lan_ip(self):
        """First global IPv4 address on a real interface that is up (not Tailscale, Docker, ...)."""
        code, out = run(["ip", "-j", "-4", "addr", "show", "scope", "global"], timeout=5)
        try:
            links = json.loads(out) if code == 0 else []
        except ValueError:
            links = []
        for link in links:
            if VIRTUAL_IF.match(link.get("ifname", "")) or link.get("operstate") not in ("UP", "UNKNOWN"):
                continue
            for a in link.get("addr_info", []):
                if a.get("family") == "inet" and a.get("local"):
                    return a["local"]
        return super().lan_ip()

    def default_runner_bind(self):
        return "tailscale"

    # ------------------------------------------------------------ services

    def gateway_unit(self):
        """Hermes names its user unit hermes-gateway, or hermes-gateway-<profile> when HERMES_HOME
        isn't ~/.hermes (the profile is that folder's name)."""
        home = os.path.realpath(os.environ.get("HERMES_HOME") or os.path.join(self.home, ".hermes"))
        if home == os.path.realpath(os.path.join(self.home, ".hermes")):
            return "hermes-gateway.service"
        return "hermes-gateway-%s.service" % os.path.basename(home).lstrip(".")

    def service_state(self, name):
        if name == "ollama":
            return _unit_state(OLLAMA_UNIT, user=False)
        if name == "hermes-gateway":
            return _unit_state(self.gateway_unit(), user=True)
        return super().service_state(name)

    def service_failed(self, name):
        unit, user = {"ollama": (OLLAMA_UNIT, False), "hermes-gateway": (self.gateway_unit(), True)}.get(name, (None, None))
        state = _show(unit, user, "ActiveState").get("ActiveState") if unit else None
        return {"failed": True, "inactive": False}.get(state)  # activating: systemd is on it

    def _helper(self, *args):
        if not os.path.exists(HELPER):
            raise RuntimeError("Brumesse can't control the ollama service yet. " + SETUP_HINT)
        code, out = run(["sudo", "-n", HELPER] + list(args), timeout=120)
        if code != 0:
            if "password" in out:
                raise RuntimeError("sudo asked for a password to run %s. %s" % (HELPER, SETUP_HINT))
            raise RuntimeError("%s %s failed: %s" % (HELPER, args[0], out.strip() or "no output"))
        return out

    def service(self, name, verb, env=None, log=print):
        if name == "ollama" and verb in ("start", "stop", "restart"):
            # The environment lives in the unit's drop-in (set_service_env), not in `env`.
            self._helper(verb)
            return None
        return super().service(name, verb, env, log)

    def service_env(self, name, keys):
        if name != "ollama":
            return super().service_env(name, keys)
        raw = _show(OLLAMA_UNIT, False, "Environment").get("Environment", "")
        try:
            pairs = shlex.split(raw)
        except ValueError:
            pairs = raw.split()
        env = dict(p.split("=", 1) for p in pairs if "=" in p)
        return {k: env.get(k, "") for k in keys}

    def set_service_env(self, name, env, log=print):
        if name != "ollama":
            return super().set_service_env(name, env, log)
        self._helper("env", *["%s=%s" % (k, v) for k, v in sorted(env.items())])
        log("Ollama's systemd drop-in updated.")

    def service_log_find(self, name, needle):
        """The line of the service's current run that mentions `needle` (from the journal)."""
        if name != "ollama":
            return super().service_log_find(name, needle)
        inv = _show(OLLAMA_UNIT, False, "InvocationID").get("InvocationID")
        if not inv:
            return None
        code, out = run(["journalctl", "_SYSTEMD_INVOCATION_ID=" + inv, "-o", "cat", "--no-pager",
                         "-g", re.escape(needle), "-n", "1"], timeout=10)
        lines = [l for l in out.splitlines() if needle in l] if code == 0 else []
        return lines[0] if lines else None

    def read_log(self, source, lines):
        """journal:<unit> (system) and journal-user:<unit> read the journal; anything else is a file."""
        if source.startswith(("journal:", "journal-user:")):
            kind, unit = source.split(":", 1)
            code, out = run(["journalctl"] + (["--user"] if kind == "journal-user" else [])
                            + ["-u", unit, "-n", str(int(lines)), "--no-pager", "-o", "short-iso"], timeout=15)
            # Without journal access journalctl still exits 0, printing "-- No entries --" and a hint.
            if code != 0 or not out.strip() or "No entries" in out or "No journal files" in out:
                return ("Can't read %s's journal (%s).\nIf it should have entries, add yourself to the "
                        "systemd-journal group: sudo usermod -aG systemd-journal $USER (then log in again)."
                        % (unit, out.strip().splitlines()[0] if out.strip() else "it's empty"))
            return out
        return super().read_log(source, lines)

    # ------------------------------------------------------------ processes

    def listeners(self, port=None, pids=None):
        """From `ss`. Without root, ss names only our own processes: another user's listener
        (the ollama user's server) comes back with pid None."""
        cmd = ["ss", "-Hltnp"] + (["sport", "=", ":%d" % int(port)] if port else [])
        _, out = run(cmd, timeout=10)
        rows, seen = [], set()
        for line in out.splitlines():
            c = line.split()
            if len(c) < 5 or c[0] != "LISTEN":
                continue
            host, _, lport = c[3].rpartition(":")
            host = host.split("%")[0]  # 127.0.0.53%lo
            family = "IPv6" if host.startswith("[") or host == "*" else "IPv4"
            address = "%s:%s" % ("*" if host in ("0.0.0.0", "[::]", "*") else host, lport)
            who = re.search(r'users:\(\("([^"]*)",pid=(\d+)', line)
            pid = int(who.group(2)) if who else None
            if pids and pid not in pids:
                continue
            key = (pid, family, address)
            if key not in seen:
                seen.add(key)
                rows.append({"pid": pid, "name": who.group(1) if who else "", "family": family, "address": address})
        return rows

    def spawn(self, unit, argv, log_path, cwd=None):
        """A transient user unit: outlives brumesse.service restarts, and systemd reaps it."""
        run(["systemctl", "--user", "reset-failed", unit + ".service"], timeout=10)  # an old failure keeps the name
        code, out = run(["systemd-run", "--user", "--unit=" + unit, "--collect", "--quiet",
                         "--working-directory=" + (cwd or self.home),
                         "-p", "StandardOutput=append:" + log_path, "-p", "StandardError=append:" + log_path,
                         "--"] + list(argv), timeout=30)
        if code != 0:
            raise RuntimeError("systemd-run couldn't start %s: %s" % (unit, out.strip() or "no output"))
        pid = int(_show(unit + ".service", True, "MainPID").get("MainPID") or 0)
        if not pid:
            raise RuntimeError("%s exited as soon as it started; see %s" % (unit, log_path))
        return pid

    # ------------------------------------------------------------ start at boot, and after a crash

    def came_back(self):
        """systemd counts its own restarts, and starts from 0 when you start the unit yourself."""
        v = _show(SELF_UNIT, True, "MainPID", "NRestarts")
        return v.get("MainPID") == str(os.getpid()) and v.get("NRestarts", "0") != "0"

    def autostart_state(self):
        return self._autostart()

    def _autostart_state(self):
        v = _show(SELF_UNIT, True, "LoadState", "UnitFileState")
        user = os.environ.get("USER") or os.path.basename(self.home)
        _, linger = run(["loginctl", "show-user", user, "-p", "Linger", "--value"], timeout=5)
        supported, linger = v.get("LoadState") == "loaded", linger.strip() == "yes"
        if not supported:
            hint = "Run ./install-linux.sh on this machine first."
        else:
            hint = "brumesse.service starts with your user session." + (
                "" if linger else " To start it at boot without logging in: sudo loginctl enable-linger $USER")
        return {"enabled": v.get("UnitFileState") == "enabled", "supported": supported, "linger": linger, "hint": hint}

    def autostart(self, on, log=print):
        st = self.autostart_state()
        if not st["supported"]:
            raise RuntimeError("There's no %s user unit yet. Run ./install-linux.sh on this machine." % SELF_UNIT)
        code, out = run(["systemctl", "--user", "enable" if on else "disable", SELF_UNIT], timeout=20)
        if code != 0:
            raise RuntimeError("systemctl --user %s %s failed: %s" % ("enable" if on else "disable", SELF_UNIT, out))
        self._autostart.t = 0
        log("Brumesse %s at login." % ("starts" if on else "no longer starts"))
        if on and not st["linger"]:
            log("To start it at boot without anyone logging in, run once: sudo loginctl enable-linger $USER")

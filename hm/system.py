"""The Mac itself: memory, GPU memory limit, stay-awake mode, network addresses."""
import re
import sys
import time

from .config import settings
from .registry import action
from .util import Cached, run


def _total_ram_mb():
    code, out = run(["sysctl", "-n", "hw.memsize"], timeout=5)
    return int(out) // (1024 * 1024) if code == 0 and out.isdigit() else 0


total_ram_mb = Cached(_total_ram_mb, 3600)


def _mac_info():
    _, chip = run(["sysctl", "-n", "machdep.cpu.brand_string"], timeout=5)
    _, model = run(["sysctl", "-n", "hw.model"], timeout=5)
    _, os_ver = run(["sw_vers", "-productVersion"], timeout=5)
    return {"chip": chip if "not found" not in chip else "", "model": model if "not found" not in model else "",
            "macos": os_ver if re.match(r"^\d", os_ver or "") else "", "ram_gb": total_ram_mb() // 1024}


mac_info = Cached(_mac_info, 3600)


def gpu_limit_mb():
    _, gpu = run(["sysctl", "-n", "iogpu.wired_limit_mb"], timeout=5)
    return int(gpu) if gpu.isdigit() and int(gpu) > 0 else None


def memory_info():
    _, mp = run(["memory_pressure", "-Q"], timeout=10)
    free = re.search(r"free percentage:\s*(\d+)%", mp)
    _, swap = run(["sysctl", "-n", "vm.swapusage"], timeout=5)
    used = re.search(r"used = ([\d.]+)M", swap)
    return {
        "total_mb": total_ram_mb(),
        "free_percent": int(free.group(1)) if free else None,
        "swap_used_mb": float(used.group(1)) if used else None,
        "gpu_limit_mb": gpu_limit_mb(),
    }


# ---------------------------------------------------------------- live metrics (macOS only)

def memory_pressure():
    """System memory pressure as macOS reports it: "normal", "warning" or "critical"."""
    if sys.platform != "darwin":
        return None
    try:
        code, out = run(["sysctl", "-n", "kern.memorystatus_vm_pressure_level"], timeout=5)
        return {1: "normal", 2: "warning", 4: "critical"}.get(int(out.strip())) if code == 0 else None
    except Exception:
        return None


def _swap_mb(text):
    """{"total_mb", "used_mb"} from `sysctl vm.swapusage` text; None if it does not parse."""
    vals = {}
    for key, num, unit in re.findall(r"(total|used)\s*=\s*([\d.]+)([KMGT])B?", text or ""):
        vals[key] = float(num) * {"K": 1 / 1024, "M": 1.0, "G": 1024.0, "T": 1024 * 1024}[unit]
    return {"total_mb": vals.get("total"), "used_mb": vals.get("used")} if vals else None


def swap():
    """Swap space in use, in megabytes."""
    if sys.platform != "darwin":
        return None
    try:
        code, out = run(["sysctl", "-n", "vm.swapusage"], timeout=5)
        return _swap_mb(out) if code == 0 else None
    except Exception:
        return None


_SWAP_LAST = None  # (monotonic time, swapins, swapouts) of the previous swap_rate() call


def swap_rate():
    """Swapins and swapouts per second since the previous call; None the first time."""
    global _SWAP_LAST
    if sys.platform != "darwin":
        return None
    try:
        code, out = run(["vm_stat"], timeout=5)
        if code != 0:
            return None
        counts = {}
        for name in ("Swapins", "Swapouts"):
            m = re.search(r"^%s:\s+(\d+)" % name, out, re.M)
            counts[name.lower()] = int(m.group(1)) if m else 0
        now = time.monotonic()
        last, _SWAP_LAST = _SWAP_LAST, (now, counts["swapins"], counts["swapouts"])
        if last is None or now <= last[0]:
            return None
        dt = now - last[0]
        return {"in_per_s": round((counts["swapins"] - last[1]) / dt, 1),
                "out_per_s": round((counts["swapouts"] - last[2]) / dt, 1)}
    except Exception:
        return None


def thermal():
    """Thermal state from `pmset -g therm`: "nominal" or the warning level macOS reports."""
    if sys.platform != "darwin":
        return None
    try:
        code, out = run(["pmset", "-g", "therm"], timeout=5)
        if code != 0:
            return None
        m = re.search(r"[Tt]hermal (?:warning|pressure) level\s*:?\s*(\d+)", out)
        return "thermal warning level %s" % m.group(1) if m else "nominal"
    except Exception:
        return None


def wanted_gpu_mb(s=None):
    s = s or settings()
    return total_ram_mb() * s["gpu_percent"] // 100 if s.get("gpu_percent") else 0


@action("gpu", scope="system", label="Set GPU memory limit")
def apply_gpu_limit(log):
    want = wanted_gpu_mb()
    _, cur = run(["sysctl", "-n", "iogpu.wired_limit_mb"])
    if cur == str(want):
        log("GPU memory limit already %s." % (("%d MB" % want) if want else "macOS default"))
        return
    log("Asking for your password to set the GPU memory limit to %s..."
        % (("%d MB" % want) if want else "macOS default"))
    script = 'do shell script "/usr/sbin/sysctl iogpu.wired_limit_mb=%d" with administrator privileges' % want
    code, out = run(["osascript", "-e", script], timeout=300)
    if code != 0:
        raise RuntimeError("GPU limit not changed: %s" % (out or "cancelled"))
    log("GPU memory limit set.")


# ---------------------------------------------------------------- stay awake

def awake_state():
    """Stay-awake = macOS `pmset disablesleep`: no sleep at all, also with the lid closed.
    The screen still turns off. It survives reboots."""
    _, out = run(["pmset", "-g"])
    m = re.search(r"SleepDisabled\s+(\d)", out)
    _, batt = run(["pmset", "-g", "batt"])
    pct = re.search(r"(\d+)%", batt)
    return {"on": bool(m and m.group(1) == "1"), "ac_power": "AC Power" in batt,
            "battery": int(pct.group(1)) if pct else None}


def set_awake(log, on):
    if awake_state()["on"] == on:
        log("Stay-awake mode is already %s." % ("on" if on else "off"))
        return
    log("Asking for your password to turn stay-awake mode %s..." % ("on" if on else "off"))
    script = ('do shell script "/usr/bin/pmset -a disablesleep %d" with administrator privileges'
              % (1 if on else 0))
    code, out = run(["osascript", "-e", script], timeout=300)
    if code != 0:
        raise RuntimeError("Sleep setting not changed: %s" % (out or "cancelled"))
    st = awake_state()
    if st["on"] != on:
        raise RuntimeError("macOS did not accept the change (pmset still reports SleepDisabled=%d)" % st["on"])
    if on:
        log("Stay-awake is on: the Mac keeps running with the lid closed; the screen still turns off. "
            "It stays on after a restart until you turn it off.")
        if not st["ac_power"]:
            log("Warning: running on battery (%s%%). Plug in, and don't put it in a bag while on." % st["battery"])
    else:
        log("Stay-awake is off: the Mac sleeps normally again.")


action("awake:on", scope="system", label="Stay awake on")(lambda log: set_awake(log, True))
action("awake:off", scope="system", label="Stay awake off")(lambda log: set_awake(log, False))


# ---------------------------------------------------------------- network addresses

def _lan_ip():
    for iface in ("en0", "en1", "en2"):
        code, out = run(["ipconfig", "getifaddr", iface], timeout=3)
        if code == 0 and re.fullmatch(r"[\d.]+", out):
            return out
    return None


def _tailscale_ip():
    for exe in ("tailscale", "/Applications/Tailscale.app/Contents/MacOS/Tailscale"):
        code, out = run([exe, "ip", "-4"], timeout=4)
        if code == 0:
            ip = out.splitlines()[0].strip() if out else ""
            if re.fullmatch(r"[\d.]+", ip):
                return ip
    return None


lan_ip = Cached(_lan_ip, 60)
tailscale_ip = Cached(_tailscale_ip, 120)


def bonjour_host():
    from .config import machine_name
    return "%s.local" % machine_name()


def addresses():
    """Ways another device can reach this Mac, best first."""
    out = []
    if tailscale_ip():
        out.append({"kind": "Tailscale", "host": tailscale_ip(), "note": "works anywhere your Macs are signed in"})
    if lan_ip():
        out.append({"kind": "Wi-Fi / LAN", "host": lan_ip(), "note": "same network; can change unless you set a static IP"})
    out.append({"kind": "Bonjour", "host": bonjour_host(), "note": "same network; follows IP changes"})
    return out

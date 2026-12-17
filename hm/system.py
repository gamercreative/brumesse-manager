"""The machine itself: memory, GPU memory limit, stay-awake mode, network addresses.
The platform does the OS work; this module adds the messages and the actions."""
from .config import machine_name, settings
from .platform import P
from .registry import action
from .util import Cached

total_ram_mb = Cached(lambda: P.total_ram_mb(), 3600)
machine_info = Cached(lambda: P.machine_info(), 3600)


def mac_info():
    """machine_info under the keys 2.2 windows read (chip, macos), so old and new machines can
    link to each other."""
    i = machine_info()
    return dict(i, chip=i["cpu"], macos=i["os"].replace("macOS ", "") if i["os"].startswith("macOS") else "")


def gpu_limit_mb():
    return P.gpu_limit_mb()


def memory_info():
    m = P.memory()
    m["gpu_limit_mb"] = P.gpu_limit_mb()
    return m


def wanted_gpu_mb(s=None):
    s = s or settings()
    return total_ram_mb() * s["gpu_percent"] // 100 if s.get("gpu_percent") and "gpu_limit" in P.features else 0


@action("gpu", scope="system", label="Set GPU memory limit", needs="gpu_limit")
def apply_gpu_limit(log):
    want = wanted_gpu_mb()
    if (P.gpu_limit_mb() or 0) == want:
        log("GPU memory limit already %s." % (("%d MB" % want) if want else "macOS default"))
        return
    log("Asking for your password to set the GPU memory limit to %s..."
        % (("%d MB" % want) if want else "macOS default"))
    try:
        P.set_gpu_limit(want)
    except RuntimeError as e:
        raise RuntimeError("GPU limit not changed: %s" % e)
    log("GPU memory limit set.")


# ---------------------------------------------------------------- stay awake

def awake_state():
    return P.awake_state()


def set_awake(log, on):
    if P.awake_state()["on"] == on:
        log("Stay-awake mode is already %s." % ("on" if on else "off"))
        return
    log("Asking for your password to turn stay-awake mode %s..." % ("on" if on else "off"))
    try:
        P.set_awake(on)
    except RuntimeError as e:
        raise RuntimeError("Sleep setting not changed: %s" % e)
    st = P.awake_state()
    if st["on"] != on:
        raise RuntimeError("macOS did not accept the change (pmset still reports SleepDisabled=%d)" % st["on"])
    if on:
        log("Stay-awake is on: the Mac keeps running with the lid closed; the screen still turns off. "
            "It stays on after a restart until you turn it off.")
        if not st["ac_power"]:
            log("Warning: running on battery (%s%%). Plug in, and don't put it in a bag while on." % st["battery"])
    else:
        log("Stay-awake is off: the Mac sleeps normally again.")


action("awake:on", scope="system", label="Stay awake on", needs="stay_awake")(lambda log: set_awake(log, True))
action("awake:off", scope="system", label="Stay awake off", needs="stay_awake")(lambda log: set_awake(log, False))


# ---------------------------------------------------------------- network addresses

lan_ip = Cached(lambda: P.lan_ip(), 60)
tailscale_ip = Cached(lambda: P.tailscale_ip(), 120)


def bonjour_host():
    """A name machines on the same network resolve, or None where the OS has no mDNS."""
    return P.local_hostname(machine_name())


def addresses():
    """Ways another machine can reach this one, best first."""
    out = []
    if tailscale_ip():
        out.append({"kind": "Tailscale", "host": tailscale_ip(), "note": "works anywhere your machines are signed in"})
    if lan_ip():
        out.append({"kind": "Wi-Fi / LAN", "host": lan_ip(), "note": "same network; can change unless you set a static IP"})
    if bonjour_host():
        out.append({"kind": "Bonjour", "host": bonjour_host(), "note": "same network; follows IP changes"})
    return out


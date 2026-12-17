"""Fans and temperatures (MacBook Pro; a fanless Air shows temperatures only).

Reading needs nothing special. Changing the fans needs root: the window runs
`manager.py fan-set auto|PERCENT` through the macOS password prompt, like the GPU memory limit.

Manual speeds are a share of each fan's own range: 0% = the fan's minimum, 100% = its maximum,
so a manual speed is never below what Apple allows. A manual speed stays until you choose
Automatic, or the Mac restarts or sleeps (the SMC then takes the fans back). The chips still
protect themselves: if they get hot at a low manual speed they slow down.
"""
import json
import os
import re
import shlex
import sys
import time

from . import paths
from .registry import ARG_RULES, action, page
from .smc import SMC, SMCError
from .util import read_json, run, write_json

page("fans", "Fans", "fan", 50, custom=True, needs="fans")

ARG_RULES["percent"] = re.compile(r"^(100|[1-9]?[0-9])$")
MIN_PERCENT = 30            # manual speeds below this help nobody and only add heat
FANS_STATE = os.path.join(paths.STATE_DIR, "fans.json")
GROUPS = [("CPU", ("Tp", "Te", "TC", "Tc")), ("GPU", ("Tg", "TG")), ("Memory", ("Tm", "TM")),
          ("SSD", ("TH",)), ("Battery", ("TB",)), ("Wi-Fi", ("TW",)), ("Case", ("Ts", "TS", "Ta", "TA"))]
_SENSORS = []


def _group(key):
    for name, prefixes in GROUPS:
        if key[:2] in prefixes:
            return name
    return "Other"


def _sensor_keys(smc):
    """Temperature keys this Mac has (found once per run: there are a few thousand SMC keys)."""
    if not _SENSORS:
        found = []
        for i in range(smc.key_count()):
            try:
                key = smc.key_at(i)
                if key.startswith("T") and smc.info(key)[1] in ("flt ", "sp78"):
                    found.append(key)
            except SMCError:
                continue
        _SENSORS.append(found)
    return _SENSORS[0]


def _fans(smc):
    n = int(smc.read("FNum") or 0) if smc.has("FNum") else 0
    out = []
    for i in range(n):
        f = {"id": i, "name": "Fan %d" % (i + 1) if n > 1 else "Fan"}
        for field, suffix in (("rpm", "Ac"), ("min", "Mn"), ("max", "Mx"), ("target", "Tg")):
            try:
                v = smc.read("F%d%s" % (i, suffix))
                f[field] = int(round(v)) if v is not None else None
            except SMCError:
                f[field] = None
        try:
            f["manual"] = smc.read("F%dMd" % i) == 1
        except SMCError:
            f["manual"] = None
        lo, hi = f.get("min"), f.get("max")
        f["percent"] = int(round(max(0, min(1, (f["rpm"] - lo) / float(hi - lo))) * 100)) \
            if f.get("rpm") is not None and lo is not None and hi and hi > lo else None
        out.append(f)
    return out


def status():
    try:
        smc = SMC()
    except (SMCError, OSError) as e:
        return {"available": False, "error": str(e), "fans": [], "groups": [], "sensors": []}
    with smc:
        fans = _fans(smc)
        sensors = []
        for key in _sensor_keys(smc):
            try:
                v = smc.read(key)
            except SMCError:
                continue
            if v is not None and 5 < v < 130:  # unused sensors read 0 or nonsense
                sensors.append({"key": key, "group": _group(key), "c": round(v, 1)})
        test_mode = smc.read("Ftst") if smc.has("Ftst") else None
    groups = []
    for name in [g[0] for g in GROUPS] + ["Other"]:
        vals = [s["c"] for s in sensors if s["group"] == name]
        if vals:
            groups.append({"name": name, "max": max(vals), "avg": round(sum(vals) / len(vals), 1), "count": len(vals)})
    return {"available": True, "fans": fans, "groups": groups, "sensors": sensors, "test_mode": test_mode,
            "last_set": read_json(FANS_STATE, None)}


# ---------------------------------------------------------------- changing them (root)

def apply_as_root(mode, percent=None):
    """Runs as root (manager.py fan-set). mode "auto", or "manual" with a percent of each fan's range."""
    if os.geteuid() != 0:
        raise RuntimeError("fan-set has to run as root; use the window or sudo")
    with SMC() as smc:
        n = int(smc.read("FNum") or 0) if smc.has("FNum") else 0
        if not n:
            raise RuntimeError("This Mac has no fans.")
        if mode == "auto":
            for i in range(n):
                if smc.has("F%dMd" % i):
                    smc.write("F%dMd" % i, 0)
            if smc.has("Ftst"):
                smc.write("Ftst", 0)
            return {"mode": "auto"}
        pct = max(MIN_PERCENT, min(100, int(percent)))
        if smc.has("Ftst"):
            # Apple Silicon: ask macOS's thermal manager to let go of the fans; it takes a moment
            smc.write("Ftst", 1)
        deadline = time.time() + 10
        for i in range(n):
            key = "F%dMd" % i
            if not smc.has(key):
                continue
            while True:
                try:
                    smc.write(key, 1)
                    if smc.read(key) == 1:
                        break
                except SMCError:
                    pass
                if time.time() > deadline:
                    raise RuntimeError("macOS didn't hand over fan %d; nothing was changed for it" % (i + 1))
                time.sleep(0.5)
        targets = []
        for i in range(n):
            lo, hi = smc.read("F%dMn" % i), smc.read("F%dMx" % i)
            rpm = lo + (hi - lo) * pct / 100.0
            smc.write("F%dTg" % i, rpm)
            targets.append(int(round(rpm)))
        return {"mode": "manual", "percent": pct, "targets": targets}


def _as_admin(args):
    cmd = " ".join(shlex.quote(a) for a in [sys.executable, os.path.join(paths.PROJECT_DIR, "manager.py")] + args)
    script = 'do shell script "%s" with administrator privileges' % cmd.replace("\\", "\\\\").replace('"', '\\"')
    code, out = run(["osascript", "-e", script], timeout=300)
    if code != 0:
        raise RuntimeError(out.strip().splitlines()[-1] if out.strip() else "cancelled")
    return out


def set_fans(log, mode, percent=None):
    st = status()
    if not st["available"]:
        raise RuntimeError("Can't read the fans: %s" % st.get("error"))
    if not st["fans"]:
        raise RuntimeError("This Mac has no fans.")
    log("Asking for your password to %s..." % ("give the fans back to macOS" if mode == "auto"
                                               else "set the fans to %d%%" % percent))
    _as_admin(["fan-set", "auto" if mode == "auto" else str(int(percent))])
    time.sleep(1.5)
    after = status()
    write_json(FANS_STATE, {"mode": mode, "percent": percent if mode != "auto" else None,
                            "time": time.strftime("%Y-%m-%d %H:%M")})
    for f in after["fans"]:
        log("%s: %s rpm now, target %s rpm, %s" % (f["name"], f.get("rpm"), f.get("target"),
                                                   "manual" if f.get("manual") else "automatic"))
    if mode != "auto" and not all(f.get("manual") for f in after["fans"]):
        raise RuntimeError("macOS kept control of the fans; this Mac or macOS version may not allow manual speeds.")
    log("Fans are %s." % ("automatic again" if mode == "auto" else "at %d%% until you choose Automatic or the Mac restarts" % percent))


action("fans:auto", scope="system", label="Fans automatic", needs="fans")(lambda log: set_fans(log, "auto"))
action("fans:set", scope="system", arg="percent", label="Set fan speed", needs="fans")(lambda log, pct: set_fans(log, "manual", int(pct)))


def cli_fan_set(argv):
    """manager.py fan-set auto|PERCENT (as root)."""
    if len(argv) != 1 or not (argv[0] == "auto" or ARG_RULES["percent"].match(argv[0])):
        print("usage: manager.py fan-set auto|PERCENT", file=sys.stderr)
        return 2
    try:
        res = apply_as_root("auto" if argv[0] == "auto" else "manual", None if argv[0] == "auto" else int(argv[0]))
    except (RuntimeError, SMCError) as e:
        print("fan-set: %s" % e, file=sys.stderr)
        return 1
    print(json.dumps(res))
    return 0

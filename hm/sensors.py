"""Temperatures of this machine, whatever it is: the SMC on a Mac, /sys on Linux.

read() -> {"groups": [{"name", "max", "avg", "count"}], "error": text or None}, hottest sensor of
each group first in importance: CPU, GPU, then the rest."""
from . import fans
from .platform import P
from .util import Cached


def _read():
    if "fans" in P.features:
        st = fans.status()
        return {"groups": st["groups"], "error": st.get("error")}
    by_name = {}
    for r in P.temperatures():
        by_name.setdefault(r["group"], []).append(r["c"])
    order = [g[0] for g in fans.GROUPS]
    names = sorted(by_name, key=lambda n: (order.index(n) if n in order else len(order), n))
    return {"groups": [{"name": n, "max": max(by_name[n]), "avg": round(sum(by_name[n]) / len(by_name[n]), 1),
                        "count": len(by_name[n])} for n in names],
            "error": None if by_name else "This machine reports no temperatures."}


read = Cached(_read, 5)


def hottest(reading, group):
    """The hottest sensor of a group in °C, or None."""
    return next((g["max"] for g in reading["groups"] if g["name"] == group), None)

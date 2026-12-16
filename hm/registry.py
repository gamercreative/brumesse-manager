"""Where engines plug in: status cards (components) and actions.

scope says who may use an action:
  "engine"  this machine, or a linked machine (the configurator) over the network
  "system"  this machine only: passwords, Hermes config, deleting files, login items, ...

needs names a platform feature (fans, gpu_limit, ...): without it nothing is registered, so the
card, its buttons, the terminal command and the remote capability all disappear together.
"""
import re

from .platform import P

ACTIONS = {}
COMPONENTS = []

# What an action's argument must look like (checked before anything runs).
ARG_RULES = {
    "ollama": re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,120}$"),
    "preset": re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._():-]{0,59}$"),
}


class Action(object):
    def __init__(self, name, fn, scope, arg, label):
        self.name, self.fn, self.scope, self.arg, self.label = name, fn, scope, arg, label

    def check_arg(self, value):
        rule = ARG_RULES.get(self.arg)
        return rule is None or bool(rule.match(value or ""))


def action(name, scope="system", arg=None, label=None, needs=None):
    """Register fn(log) or, with arg, fn(log, value) as an action the window can run."""
    def wrap(fn):
        if not needs or needs in P.features:
            ACTIONS[name] = Action(name, fn, scope, arg, label or name)
        return fn
    return wrap


def allowed(name, remote):
    a = ACTIONS.get(name)
    return bool(a) and (not remote or a.scope == "engine")


def caps(remote):
    return sorted(n for n in ACTIONS if allowed(n, remote))


class Component(object):
    def __init__(self, key, label, order, scope, icon, status):
        self.key, self.label, self.order, self.scope, self.icon, self.status = key, label, order, scope, icon, status


def component(key, label, order, scope="engine", icon=None, needs=None):
    """Register status(s) -> {"running": bool, "detail": str, ...} as an Overview card.
    The card's buttons run start:<key>, restart:<key> and stop:<key>."""
    def wrap(fn):
        if needs and needs not in P.features:
            return fn
        COMPONENTS[:] = [c for c in COMPONENTS if c.key != key]
        COMPONENTS.append(Component(key, label, order, scope, icon or key, fn))
        COMPONENTS.sort(key=lambda c: c.order)
        return fn
    return wrap

"""Where engines plug in: status cards (components) and actions.

scope says who may use an action:
  "engine"  this Mac, or a linked Mac (the configurator) over the network
  "system"  this Mac only: passwords, Hermes config, deleting files, login items, ...
"""
import re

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


def action(name, scope="system", arg=None, label=None):
    """Register fn(log) or, with arg, fn(log, value) as an action the window can run."""
    def wrap(fn):
        ACTIONS[name] = Action(name, fn, scope, arg, label or name)
        return fn
    return wrap


def allowed(name, remote):
    a = ACTIONS.get(name)
    return bool(a) and (not remote or a.scope == "engine")


def caps(remote):
    return sorted(n for n in ACTIONS if allowed(n, remote))


class Component(object):
    def __init__(self, key, label, order, scope, icon, status, watch=None):
        self.key, self.label, self.order, self.scope, self.icon, self.status = key, label, order, scope, icon, status
        self.watch = watch


def component(key, label, order, scope="engine", icon=None, watch=None):
    """Register status(s) -> {"running": bool, "detail": str, ...} as an Overview card.
    The card's buttons run start:<key>, restart:<key> and stop:<key>.
    watch is an optional hook watch(settings, log) the watchdog calls on every pass."""
    def wrap(fn):
        COMPONENTS[:] = [c for c in COMPONENTS if c.key != key]
        COMPONENTS.append(Component(key, label, order, scope, icon or key, fn, watch))
        COMPONENTS.sort(key=lambda c: c.order)
        return fn
    return wrap

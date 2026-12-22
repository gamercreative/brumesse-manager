"""Where engines plug in: status cards (components), actions, and the pages and panels the window
shows (the manifest).

scope says who may use an action:
  "engine"  this machine, or a linked machine (the configurator) over the network
  "system"  this machine only: passwords, Hermes config, deleting files, login items, ...

needs names a platform feature (fans, gpu_limit, ...): without it nothing is registered, so the
card, its buttons, the terminal command and the remote capability all disappear together.

Pages and panels are data only. A panel is a function returning JSON for one of the generic
renderers in ui/js/panels/ (PANEL_TYPES); a linked machine sends this data, never HTML or
JavaScript. A custom page (llama.cpp, Models, ...) is one whose JS ships with the window.
"""
import re

from .platform import P

ACTIONS = {}
COMPONENTS = []

# What an action's argument must look like (checked before anything runs).
ARG_RULES = {
    "ollama": re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,120}$"),
    "preset": re.compile(r"^[A-Za-z0-9][A-Za-z0-9 ._():-]{0,59}$"),
    "pid": re.compile(r"^[1-9][0-9]{0,9}$"),
}
ARG_NAMES = {"ollama": "Ollama model name", "preset": "preset name", "pid": "process id"}


class Action(object):
    def __init__(self, name, fn, scope, arg, label):
        self.name, self.fn, self.scope, self.arg, self.label = name, fn, scope, arg, label

    def check_arg(self, value):
        rule = ARG_RULES.get(self.arg)
        return rule is None or bool(rule.fullmatch(value or ""))  # match() would let "x\n" through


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


# ---------------------------------------------------------------- pages and panels (the manifest)

API_VERSION = 1
PANEL_TYPES = ("meter", "stats", "cards", "table", "form", "log", "actions", "chart")
ID = re.compile(r"^[a-z][a-z0-9_-]{0,31}$")  # page and panel ids: they end up in URLs and attributes
PAGES = {}
PANELS = []


def _check_id(what, value):
    if not isinstance(value, str) or not ID.fullmatch(value):
        raise ValueError("%s id %r: use lowercase letters, digits, - and _ (up to 32)" % (what, value))


class Page(object):
    def __init__(self, id, title, icon, order, scope, custom):
        self.id, self.title, self.icon, self.order, self.scope, self.custom = id, title, icon, order, scope, custom


def page(id, title, icon, order, scope="target", custom=False, needs=None):
    """Register a sidebar page. scope "target" follows the machine switch; "local" is always this
    machine. A custom page has its own JS in ui/js/pages/<id>.js; any other page is its panels."""
    _check_id("page", id)
    if not needs or needs in P.features:
        PAGES[id] = Page(id, title, icon, order, scope, custom)


class Panel(object):
    def __init__(self, page, id, type, title, order, data, actions, remote, refresh, save):
        self.page, self.id, self.type, self.title, self.order = page, id, type, title, order
        self.data, self.actions, self.remote, self.refresh, self.save = data, actions, remote, refresh, save


def panel(page_id, id, type, title, order, actions=(), remote=True, refresh=3, save=None, needs=None):
    """Register data(s, remote) -> dict as a panel of type `type` on page `page_id`.
    remote=False keeps it off linked machines; refresh is seconds between reloads (0: never).
    data returns None to hide the panel for now (nothing to say).
    A form's save(values) -> message stores what the user entered; forms are saved on this
    machine only (POST /api/form is not reachable remotely), so a linked machine's are read-only."""
    _check_id("panel", id)
    if type not in PANEL_TYPES:
        raise ValueError("panel %s: unknown type %r (one of %s)" % (id, type, ", ".join(PANEL_TYPES)))

    def wrap(fn):
        if not needs or needs in P.features:
            PANELS[:] = [p for p in PANELS if p.id != id]
            PANELS.append(Panel(page_id, id, type, title, order, fn, tuple(actions), remote, refresh, save))
            PANELS.sort(key=lambda p: p.order)
        return fn
    return wrap


def manifest(remote, machine, version):
    """What the window needs to build this machine's sidebar and pages."""
    pages = []
    for pg in sorted(PAGES.values(), key=lambda p: p.order):
        if remote and pg.scope == "local":
            continue
        panels = [{"id": p.id, "type": p.type, "title": p.title, "source": "/api/panel?id=" + p.id,
                   "refresh": p.refresh, "actions": [a for a in p.actions if allowed(a, remote)]}
                  for p in PANELS if p.page == pg.id and (p.remote or not remote)]
        if not pg.custom and not panels:
            continue
        pages.append({"id": pg.id, "title": pg.title, "icon": pg.icon, "scope": pg.scope, "order": pg.order,
                      "custom": pg.custom, "panels": panels})
    return {"api": API_VERSION, "os": P.name, "machine": machine, "version": version,
            "features": sorted(P.features), "pages": pages}


def panel_data(panel_id, s, remote):
    """(found, data). Hidden panels on a linked machine count as not found."""
    p = next((p for p in PANELS if p.id == panel_id), None)
    if not p or (remote and not p.remote):
        return False, None
    return True, p.data(s, remote)


def save_form(panel_id, values):
    p = next((p for p in PANELS if p.id == panel_id), None)
    if not p or not p.save:
        raise LookupError("no form %s here" % panel_id)
    return p.save(values)

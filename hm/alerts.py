"""Alerts: something needs you. Each has a key, so one problem gives one alert and one notification,
however often it is noticed. It ends by itself when the problem is over; Dismiss only hides it."""
import re
import sqlite3
import sys

from . import health_store as store
from .config import settings
from .platform import P
from .registry import ARG_NAMES, ARG_RULES, action

ARG_RULES["alert"] = re.compile(r"^[1-9][0-9]{0,9}$")
ARG_NAMES["alert"] = "alert"

LINKED = "link:"  # the key of an alert repeated from a linked machine (agents.py) starts with this
MAX_GAP = 120  # seconds without a reading (the machine slept): "for 5 minutes" starts again


def notify(title, text):
    """A notification from the OS, where it has them and the setting is on."""
    if "notify" not in P.features or not settings().get("notify"):
        return False
    try:
        P.notify(title, text)
        return True
    except RuntimeError as e:  # the alert is still in the window
        print("Brumesse: notification not shown: %s" % e, file=sys.stderr, flush=True)
        return False


def begin(key, title, text, level="warn"):
    """Open an alert, or refresh the text of the open one. Only a new one notifies."""
    if store.open_alert(key, level, title, text):
        notify(title, text)
        return True
    return False


def end(key):
    store.end_alert(key)


def note(key, title, text):
    """For the list only: it happened, and nobody has to do anything."""
    store.add_event(key, "info", title, text)


def active(remote=False):
    """What the window and the menu bar show: [{id, level, title, text}]. Never raises: the status
    must not depend on this file. A linked machine gets only this machine's own (remote=True): two
    machines linked both ways would otherwise repeat each other's alerts forever."""
    try:
        return [{k: a[k] for k in ("id", "level", "title", "text")} for a in store.open_alerts()
                if not (remote and a["key"].startswith(LINKED))]
    except sqlite3.Error as e:
        print("Brumesse: can't read the alerts: %s" % e, file=sys.stderr, flush=True)
        return []


class Level(object):
    """Follows one value against a limit. "high" only after it stayed past the limit for `hold`
    seconds, "normal" only once it is `margin` back on the good side; otherwise None (not sure yet).
    Without the margin, a value that hovers around the limit would alert again and again."""

    def __init__(self):
        self.since, self.last, self.high = None, None, False

    def update(self, value, limit, hold, margin, now, above=True):
        if self.last is not None and not 0 <= now - self.last <= MAX_GAP:
            self.since = None
        self.last = now
        if value is None:
            self.since = None
            return "high" if self.high else None
        past = value - limit if above else limit - value
        if past < -margin:
            self.since, self.high = None, False
            return "normal"
        if self.high:
            return "high"
        if past < 0:
            self.since = None
            return None
        self.since = now if self.since is None else self.since
        self.high = now - self.since >= hold
        return "high" if self.high else None


@action("alert:dismiss", scope="engine", arg="alert", label="Dismiss alert")
def dismiss(log, alert_id):
    if not store.dismiss(alert_id):
        raise RuntimeError("That alert is gone.")
    log("Dismissed. It comes back only if the problem ends and starts again.")


@action("notify:test", scope="system", label="Send a test notification", needs="notify")
def test_notification(log):
    P.notify("Brumesse", "Notifications work. This is how an alert looks.")
    log("Sent. If you saw nothing, allow notifications for Script Editor in System Settings, "
        "Notifications: macOS shows them under that name.")

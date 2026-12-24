"""Brumesse herself, after a crash. What counts as a crash: she ended, and nobody asked her to.

On Linux systemd restarts her (install-linux.sh). On a Mac she is two programs, and each looks
after the other:

  the server (manager.py serve) dies     Brumesse.app starts it again (app/main.swift)
  the app (window and menu bar) dies     the server, which keeps working, opens it again (here)

Quit Brumesse ends the server first, so nobody is left to bring her back. The limits are the
watchdog's, everywhere: 3 tries without 10 good minutes in between, then stop trying and say so.
"""
import os
import sqlite3
import sys
import threading
import time

from . import alerts
from .platform import P
from .watchdog import HEALTHY_AFTER, MAX_TRIES

LOOK_EVERY = 5
OPEN_TIMEOUT = 30  # seconds the app gets to appear after it was opened
KEY = "brumesse"


def _say(msg):
    print("Brumesse: %s" % msg, file=sys.stderr, flush=True)


def _alive(pid):
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def note_return():
    """The server is back after a crash: for the list of alerts, nobody has to do anything."""
    _say("back after she stopped unexpectedly.")
    try:
        alerts.note(KEY, "Brumesse was restarted", "She stopped unexpectedly. Models kept running, and "
                    "Start all wasn't run again. A chat job that was running then was cut off.")
    except sqlite3.Error as e:  # a note must not keep her from coming back
        _say("couldn't note it: %s" % e)


class AppWatch(object):
    """Follows the app that started this server, and opens it again when it is gone."""

    def __init__(self, pid):
        self.pid, self.tries, self.opened, self.gave_up = pid, 0, None, False

    def look(self, now=None):
        now = time.time() if now is None else now
        if _alive(self.pid):
            if self.tries and now - self.opened >= HEALTHY_AFTER:
                self.tries = 0
            return
        pid = P.app_pid()
        if pid:  # the one opened below, or by you
            self.pid = pid
            if self.gave_up:
                self.gave_up, self.tries = False, 0
                alerts.end(KEY)
            return
        if self.gave_up or (self.opened and 0 <= now - self.opened < OPEN_TIMEOUT):
            return
        if self.tries >= MAX_TRIES:
            self.gave_up = True
            _say("the app keeps closing; not opening it again.")
            alerts.begin(KEY, "Brumesse's window needs you", "It was opened again %d times and keeps closing, so "
                         "Brumesse stopped trying. She still looks after everything. Open the app yourself to "
                         "get the window back." % MAX_TRIES, level="bad")
            return
        self.tries, self.opened = self.tries + 1, now
        _say("the app closed unexpectedly; opening it again.")
        alerts.note(KEY, "Brumesse's app was opened again", "It closed unexpectedly. Nothing else stopped.")
        P.open_app()


def watch_app(pid):
    watch = AppWatch(pid)

    def loop():
        try:
            alerts.end(KEY)  # an app is there: what an earlier server said about it is over
        except sqlite3.Error as e:
            _say("couldn't end the old alert: %s" % e)
        while True:
            time.sleep(LOOK_EVERY)
            try:
                watch.look()
            except Exception as e:  # trouble with one look must not end the watch
                _say("error while looking for the app: %s" % e)
    threading.Thread(target=loop, daemon=True).start()

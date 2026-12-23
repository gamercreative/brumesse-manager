"""One background action at a time, with a log the window can poll."""
import threading
import time

CLI_ECHO = False


class Job(object):

    def __init__(self):
        self.lock = threading.Lock()
        self.name = None
        self.lines = []
        self.running = False
        self.ok = None
        self.finished = None
        self.history = []  # last finished jobs: name, ok, time

    def log(self, msg):
        for part in str(msg).splitlines() or [""]:
            self.lines.append(time.strftime("%H:%M:%S ") + part)
        if CLI_ECHO:
            print(msg, flush=True)

    def snapshot(self):
        return {"name": self.name, "running": self.running, "ok": self.ok,
                "lines": self.lines[-200:], "finished": self.finished, "history": self.history[-12:]}

    def start(self, name, fn):
        with self.lock:
            if self.running:
                return False
            self.name, self.lines, self.running, self.ok = name, [], True, None
        threading.Thread(target=self._run, args=(fn,), daemon=True).start()
        return True

    def _run(self, fn):
        try:
            fn(self.log)
            self.ok = True
            self.log("Done.")
        except Exception as e:  # report, don't crash the server
            self.ok = False
            self.log("Failed: %s" % e)
        finally:
            self.finished = time.time()
            self.history.append({"name": self.name, "ok": self.ok, "time": time.strftime("%H:%M")})
            del self.history[:-30]
            self.running = False  # last: from here on another job can start and take the name

    def wait(self):
        while self.running or self.ok is None:
            time.sleep(0.2)
        return self.ok


JOB = Job()

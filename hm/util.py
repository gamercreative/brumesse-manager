"""Small helpers shared by every module: commands, HTTP, files."""
import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.request


def run(cmd, timeout=60, env=None):
    """Run a command; return (exit code, combined output). Never raises."""
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           text=True, timeout=timeout, env=env)
    except FileNotFoundError:
        return 127, "%s: not found" % cmd[0]
    except subprocess.TimeoutExpired:
        return 124, "%s: timed out after %ss" % (cmd[0], timeout)
    except OSError as e:
        return 126, "%s: %s" % (cmd[0], e)
    return p.returncode, p.stdout.strip()


def http_json(url, body=None, timeout=5, headers=None, method=None):
    data = json.dumps(body).encode() if body is not None else None
    h = {"Content-Type": "application/json"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "null")


def bearer(key):
    return {"Authorization": "Bearer " + key} if key else {}


def get_json(url, key=None, timeout=1.5):
    req = urllib.request.Request(url, headers=bearer(key))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode() or "null")


def http_error_text(e):
    """A short, readable reason for a failed request."""
    if isinstance(e, urllib.error.HTTPError):
        try:
            body = json.loads(e.read().decode() or "{}")
            msg = body.get("error")
            if isinstance(msg, dict):
                msg = msg.get("message")
            if msg:
                return "%s (HTTP %d)" % (msg, e.code)
        except Exception:
            pass
        return "HTTP %d %s" % (e.code, e.reason)
    if isinstance(e, urllib.error.URLError):
        return str(e.reason)
    return str(e)


def tail(path, lines=200):
    if not os.path.exists(path):
        return ""
    with open(path, "rb") as f:
        f.seek(0, 2)
        size = f.tell()
        f.seek(max(0, size - lines * 400))
        data = f.read().decode("utf-8", "replace")
    return "\n".join(data.splitlines()[-lines:])


def read_json(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def write_json(path, data, private=False):
    """Atomic write; private files (keys) are readable by this user only."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    if private:  # 0600 from creation, so the key is never world-readable even briefly
        fd = os.open(tmp, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
    else:
        with open(tmp, "w") as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
            f.write("\n")
    os.replace(tmp, path)


def slug(text, keep=" ._-"):
    out = re.sub(r"[^A-Za-z0-9%s]+" % re.escape(keep), "-", str(text)).strip("-")
    return out or "item"


def stamp():
    return time.strftime("%Y-%m-%d %H:%M:%S")


class Cached(object):
    """Remember a slow lookup for `ttl` seconds."""

    def __init__(self, fn, ttl):
        self.fn, self.ttl, self.t, self.value = fn, ttl, 0.0, None

    def __call__(self):
        if time.time() - self.t > self.ttl:
            self.value, self.t = self.fn(), time.time()
        return self.value

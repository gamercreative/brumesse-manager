"""Test helpers: replace util.run everywhere with real captured command output."""
import contextlib
import os
import sys
import tempfile
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name)) as f:
        return f.read().strip()


class FakeRun(object):
    """Answers commands from a table of {command prefix tuple: (code, output)}.
    The longest matching prefix wins; anything unknown answers (1, "") and is recorded,
    so a test can assert no unexpected command ran (for example launchctl on Linux)."""

    def __init__(self, table):
        self.table = {tuple(k): v for k, v in table.items()}
        self.calls, self.unknown = [], []

    def __call__(self, cmd, timeout=60, env=None):
        cmd = [str(c) for c in cmd]
        self.calls.append(cmd)
        best = None
        for prefix, answer in self.table.items():
            if tuple(cmd[:len(prefix)]) == prefix and (best is None or len(prefix) > len(best[0])):
                best = (prefix, answer)
        if best is None:
            self.unknown.append(cmd)
            return 1, ""
        answer = best[1]
        return answer(cmd) if callable(answer) else answer


@contextlib.contextmanager
def patched_run(fake):
    """Patch `run` in every loaded hm module (they import it by name)."""
    patches = [mock.patch.object(m, "run", fake) for name, m in list(sys.modules.items())
               if name.startswith("hm") and getattr(m, "run", None) is not None and m.__name__ != "hm.util"]
    patches.append(mock.patch("hm.util.run", fake))
    from hm.util import Cached
    Cached.reset_all()  # nothing remembered from the real machine or another test
    for p in patches:
        p.start()
    try:
        yield fake
    finally:
        for p in reversed(patches):
            p.stop()
        Cached.reset_all()


@contextlib.contextmanager
def temp_config(data=None, machine="test-machine"):
    """Settings in a temp folder, read as machine `machine`. Yields the config path."""
    import json
    from hm import config, paths
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "config.json")
        if data is not None:
            with open(path, "w") as f:
                json.dump(data, f)
        with mock.patch.object(paths, "CONFIG_PATH", path), \
                mock.patch.object(paths, "LEGACY_CONFIG_PATH", os.path.join(d, "repo", "config.json")), \
                mock.patch.object(paths, "PROJECT_DIR", os.path.join(d, "repo")), \
                mock.patch.object(config, "machine_name", lambda: machine):
            yield path


@contextlib.contextmanager
def patched_platform(platform):
    """Make every loaded hm module see `platform` as P (they import it by name)."""
    patches = [mock.patch.object(m, "P", platform) for name, m in list(sys.modules.items())
               if name.startswith("hm") and getattr(m, "P", None) is not None]
    for p in patches:
        p.start()
    try:
        yield platform
    finally:
        for p in reversed(patches):
            p.stop()


def linux_platform(files=None, home="/home/me"):
    """A Linux backend that reads /proc, /etc and /sys from tests/fixtures/linux."""
    from hm.platform.linux import Linux
    table = {"/proc/meminfo": "linux/proc_meminfo.txt", "/proc/cpuinfo": "linux/proc_cpuinfo.txt",
             "/etc/os-release": "linux/os_release.txt",
             "/sys/class/dmi/id/sys_vendor": "linux/dmi_sys_vendor.txt",
             "/sys/class/dmi/id/product_name": "linux/dmi_product_name.txt"}
    table.update(files or {})

    class FixtureLinux(Linux):
        def read(self, path):
            return fixture(table[path]) + "\n" if path in table else ""
    return FixtureLinux(home=home)

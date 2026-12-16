"""Every file and folder the manager reads or writes, in one place."""
import os
import sys

HOME = os.path.expanduser("~")
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = os.path.join(PROJECT_DIR, "ui")

# Settings live outside the repo, so a git pull can never overwrite or delete them.
CONFIG_DIR = (os.path.join(HOME, "Library/Application Support/Brumesse") if sys.platform == "darwin"
              else os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.join(HOME, ".config"), "brumesse"))
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
LEGACY_CONFIG_PATH = os.path.join(PROJECT_DIR, "config.json")  # where settings lived until 2.3

# Per-Mac state: never synced between Macs (keys, which preset runs, benchmark history).
APP_NAME = "Brumesse"
STATE_DIR = os.path.join(HOME, "Library/Application Support/Brumesse")
LLAMA_STATE = os.path.join(STATE_DIR, "llama.json")
BENCH_PATH = os.path.join(STATE_DIR, "bench.json")
REMOTE_PATH = os.path.join(STATE_DIR, "remote.json")

LOG_DIR = os.path.join(HOME, "Library/Logs")
LLAMA_LOG = os.path.join(LOG_DIR, "llama-server.log")
MANAGER_LOG = os.path.join(LOG_DIR, "Brumesse.log")

HERMES_HOME = os.environ.get("HERMES_HOME", os.path.join(HOME, ".hermes"))
HERMES_CFG = os.path.join(HERMES_HOME, "config.yaml")
OLLAMA_MODELS = os.environ.get("OLLAMA_MODELS", os.path.join(HOME, ".ollama/models"))
OLLAMA_APP_DB = os.path.join(HOME, "Library/Application Support/Ollama/db.sqlite")
QWEN_SETTINGS = os.path.join(HOME, ".qwen/settings.json")

APP_PATH = os.path.join(HOME, "Applications/Brumesse.app")
LOGIN_LABEL = "local.brumesse"
LOGIN_PLIST = os.path.join(HOME, "Library/LaunchAgents/%s.plist" % LOGIN_LABEL)

# Before 2.1 the app was called Hermes Manager; migrate.py moves these over once.
OLD_STATE_DIR = os.path.join(HOME, "Library/Application Support/HermesManager")
OLD_LOGIN_LABEL = "local.hermes.manager"
OLD_LOGIN_PLIST = os.path.join(HOME, "Library/LaunchAgents/%s.plist" % OLD_LOGIN_LABEL)
OLD_APP_PATH = os.path.join(HOME, "Applications/Hermes Manager.app")

LOGS = {
    "llama": LLAMA_LOG,
    "ollama": os.path.join(HOME, ".ollama/logs/server.log"),
    "gateway": os.path.join(HERMES_HOME, "logs/gateway.log"),
    "gateway-errors": os.path.join(HERMES_HOME, "logs/gateway.error.log"),
    "hermes-errors": os.path.join(HERMES_HOME, "logs/errors.log"),
    "desktop": os.path.join(HERMES_HOME, "logs/desktop.log"),
    "manager": MANAGER_LOG,
}
REMOTE_LOGS = ("llama", "ollama")  # logs a linked Mac may read

# Apps started from Finder get a bare PATH; add the usual install locations.
os.environ["PATH"] = ":".join(
    [os.path.join(HOME, ".local/bin"), "/opt/homebrew/bin", "/usr/local/bin",
     os.path.join(HOME, ".homebrew/bin"), os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")])

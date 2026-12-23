"""Every file and folder the manager reads or writes, in one place. The platform says where each
kind of file belongs on this OS; this module only names them."""
import os

from .platform import P

HOME = P.home
PROJECT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UI_DIR = os.path.join(PROJECT_DIR, "ui")

# Settings live outside the repo, so a git pull can never overwrite or delete them.
CONFIG_DIR = P.paths["config"]
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")
LEGACY_CONFIG_PATH = os.path.join(PROJECT_DIR, "config.json")  # where settings lived until 2.3

# Per-machine state: never shared (keys, which preset runs, benchmark history).
STATE_DIR = P.paths["state"]
LLAMA_STATE = os.path.join(STATE_DIR, "llama.json")
SERVICES_STATE = os.path.join(STATE_DIR, "services.json")
HEALTH_DB = os.path.join(STATE_DIR, "health.db")
LOGBOOK_DB = os.path.join(STATE_DIR, "logbook.db")
BENCH_PATH = os.path.join(STATE_DIR, "bench.json")
REMOTE_PATH = os.path.join(STATE_DIR, "remote.json")
LINK_IDENTITY = os.path.join(STATE_DIR, "link-identity.pem")  # the runner's certificate and private key
CHAT_DB = os.path.join(STATE_DIR, "chat.db")
CHAT_WORKTREES = os.path.join(STATE_DIR, "chat-worktrees")

LOG_DIR = P.paths["logs"]
LLAMA_LOG = os.path.join(LOG_DIR, "llama-server.log")

HERMES_HOME = os.environ.get("HERMES_HOME", os.path.join(HOME, ".hermes"))
HERMES_CFG = os.path.join(HERMES_HOME, "config.yaml")
OLLAMA_MODELS = P.paths["ollama_models"]
QWEN_SETTINGS = os.path.join(HOME, ".qwen/settings.json")

# A log is a file, or a source the platform knows how to read (the systemd journal on Linux).
LOGS = {
    "llama": LLAMA_LOG,
    "ollama": P.paths["ollama_log"],
    "gateway": os.path.join(HERMES_HOME, "logs/gateway.log"),
    "gateway-errors": os.path.join(HERMES_HOME, "logs/gateway.error.log"),
    "hermes-errors": os.path.join(HERMES_HOME, "logs/errors.log"),
    "desktop": os.path.join(HERMES_HOME, "logs/desktop.log"),
    "manager": P.paths.get("manager_log") or os.path.join(LOG_DIR, "Brumesse.log"),
}
REMOTE_LOGS = ("llama", "ollama")  # logs a linked machine may read

# Apps started from Finder or systemd get a bare PATH; add the usual install locations.
os.environ["PATH"] = ":".join(P.paths["bin"] + [os.environ.get("PATH", "/usr/bin:/bin:/usr/sbin:/sbin")])

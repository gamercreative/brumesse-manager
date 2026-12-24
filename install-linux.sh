#!/usr/bin/env bash
# Install Brumesse on a Linux machine (tested target: Ubuntu Server, headless) as a systemd user
# service. Run it as the user who should own the models, from the repo folder:
#
#   ./install-linux.sh            the brumesse.service user unit (no sudo)
#   ./install-linux.sh --ollama   also let Brumesse start/stop Ollama and set its environment
#                                 (asks for your password once; installs a root-owned helper and a
#                                 sudo rule that allows only that helper)
#   ./install-linux.sh --uninstall
set -euo pipefail

REPO="$(cd "$(dirname "$0")" && pwd)"
UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
UNIT="$UNIT_DIR/brumesse.service"
HELPER=/usr/local/lib/brumesse/ollama-helper
SUDOERS=/etc/sudoers.d/brumesse-ollama
PY=/usr/bin/python3

say() { printf '%s\n' "$*"; }
die() { printf 'install-linux.sh: %s\n' "$*" >&2; exit 1; }

[ "$(uname -s)" = Linux ] || die "this is for Linux; on a Mac use ./build-app.sh"
[ "$(id -u)" != 0 ] || die "run it as your own user, not root (it asks for sudo only with --ollama)"
"$PY" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || die "needs Python 3.9 or newer at $PY"
systemctl --user show-environment >/dev/null 2>&1 \
  || die "no systemd user session (log in over SSH as $USER, or run: sudo loginctl enable-linger $USER, then log in again)"

if [ "${1:-}" = "--uninstall" ]; then
  systemctl --user disable --now brumesse.service 2>/dev/null || true
  rm -f "$UNIT"
  systemctl --user daemon-reload
  say "Removed the brumesse.service user unit. Your settings in ~/.config/brumesse stay."
  if [ -e "$HELPER" ] || [ -e "$SUDOERS" ]; then
    say "To remove the Ollama helper and its sudo rule too: sudo rm -f $SUDOERS $HELPER"
  fi
  exit 0
fi

mkdir -p "$UNIT_DIR"
cat > "$UNIT" <<EOF
[Unit]
Description=Brumesse (local model manager)
After=network-online.target
Wants=network-online.target
# After a crash: 3 restarts in half an hour, then stop trying. A clean stop stays a stop.
StartLimitIntervalSec=1800
StartLimitBurst=4

[Service]
WorkingDirectory=$REPO
ExecStart=$PY -B "$REPO/manager.py" serve
Environment=PYTHONUNBUFFERED=1
Restart=on-failure
RestartSec=5

[Install]
WantedBy=default.target
EOF
systemctl --user daemon-reload
systemctl --user enable brumesse.service >/dev/null
systemctl --user reset-failed brumesse.service 2>/dev/null || true  # your own start always counts as the first
systemctl --user restart brumesse.service
say "Installed and started brumesse.service (user unit: $UNIT)."

if [ "${1:-}" = "--ollama" ]; then
  systemctl cat ollama.service >/dev/null 2>&1 \
    || die "there's no ollama.service. Install Ollama first: https://ollama.com/download/linux"
  say "Installing $HELPER and a sudo rule that lets $USER run only that helper (asks for your password)..."
  sudo install -d -o root -g root -m 755 "$(dirname "$HELPER")"
  sudo install -o root -g root -m 755 "$REPO/linux/ollama-helper" "$HELPER"
  tmp="$(mktemp)"
  printf '# Brumesse: start/stop ollama.service and set its OLLAMA_* environment (see %s)\n%s ALL=(root) NOPASSWD: %s\n' \
    "$HELPER" "$USER" "$HELPER" > "$tmp"
  sudo visudo -cf "$tmp" >/dev/null || { rm -f "$tmp"; die "the sudo rule didn't validate; nothing was installed in sudoers.d"; }
  sudo install -o root -g root -m 440 "$tmp" "$SUDOERS"
  rm -f "$tmp"
  say "Done: Brumesse can now start and stop Ollama and apply its settings without a password."
fi

# What's left is the user's call: say it, don't do it.
if [ "$(loginctl show-user "$USER" -p Linger --value 2>/dev/null)" != yes ]; then
  say ""
  say "Brumesse only runs while you're logged in. To start it at boot (a headless server), run once:"
  say "  sudo loginctl enable-linger $USER"
fi
if ! id -nG | tr ' ' '\n' | grep -qx -e systemd-journal -e adm; then
  say ""
  say "To let Brumesse read Ollama's log (it shows the settings Ollama really started with):"
  say "  sudo usermod -aG systemd-journal $USER    (then log in again)"
fi
say ""
say "Next, to control this machine from your Mac (over Tailscale):"
say "  python3 $REPO/manager.py runner on"
say "  python3 $REPO/manager.py pair Air    # prints the address and pairing code to enter on the Mac called Air"

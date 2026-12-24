#!/usr/bin/env bash
# Crashes the real Brumesse on purpose, and sees her come back, stay away after a quit, and give up in the end.
# macOS: the app from build-app.sh. Linux: the service from install-linux.sh. It installs both and uses port
# 8765, so it is for CI's throwaway machines and refuses to run anywhere else.
set -euo pipefail
[ "${GITHUB_ACTIONS:-}" = true ] || { echo "comeback.sh: only for CI, it would replace your own Brumesse" >&2; exit 1; }
cd "$(dirname "$0")/../.."
MAC=; [ "$(uname -s)" = Darwin ] && MAC=1

server() { pgrep -f 'manager\.py serve' | head -n 1 || true; }
app() { pgrep -x Brumesse | head -n 1 || true; }
answers() { curl -fsS -m 2 -o /dev/null http://127.0.0.1:8765/ 2>/dev/null; }
said() {
  if [ -n "$MAC" ]; then cat "$HOME/Library/Logs/Brumesse.log"; else journalctl --user -u brumesse --no-pager -n 60 || true; fi
}
fail() { echo "FAILED: $*" >&2; ps -Aww -o pid,ppid,command | grep -i '[b]rumesse\|[m]anager.py' >&2 || true; said >&2; exit 1; }
wait_for() {  # wait_for "what" command...
  local what="$1"; shift
  for _ in $(seq 60); do if "$@"; then echo "ok: $what"; return; fi; sleep 1; done
  fail "$what"
}
new_server() { local p; p="$(server)"; [ -n "$p" ] && [ "$p" != "$1" ] && answers; }
new_app() { local p; p="$(app)"; [ -n "$p" ] && [ "$p" != "$1" ]; }
all_gone() { [ -z "$(server)" ] && { [ -z "$MAC" ] || [ -z "$(app)" ]; }; }
stays_gone() { for _ in $(seq 20); do all_gone || fail "$1: somebody came back"; sleep 1; done; echo "ok: $1"; }
crash_server() { local p; p="$(server)"; [ -n "$p" ] || fail "no server to crash"; kill -9 "$p"; echo "$p"; }

if [ -n "$MAC" ]; then
  ./build-app.sh
  start() { open "$HOME/Applications/Brumesse.app"; }
  quit() { kill -TERM "$(app)"; }
else
  ./install-linux.sh
  start() { systemctl --user reset-failed brumesse; systemctl --user start brumesse; }
  quit() { systemctl --user stop brumesse; }
fi
wait_for "she starts" new_server none

old="$(crash_server)"
wait_for "the server comes back after a crash" new_server "$old"
said | grep -q "back after she stopped unexpectedly" || fail "the new server doesn't know it came back"

if [ -n "$MAC" ]; then
  kept="$(server)"; old="$(app)"
  kill -9 "$old"
  wait_for "the app comes back after a crash" new_app "$old"
  sleep 5
  [ "$(server)" = "$kept" ] || fail "the server should have kept working while the app was gone"
  echo "ok: the server kept working"
fi

quit
wait_for "a quit ends everything" all_gone
stays_gone "a quit stays a quit"

start
wait_for "she starts again" new_server none
for i in 1 2 3; do
  old="$(crash_server)"
  wait_for "restart $i of 3" new_server "$old"
done
crash_server >/dev/null
sleep 20
[ -z "$(server)" ] || fail "she should have stopped trying"
echo "ok: she stops trying after 3 restarts"
if [ -n "$MAC" ]; then quit; fi
start
wait_for "you can start her again after that" new_server none
quit

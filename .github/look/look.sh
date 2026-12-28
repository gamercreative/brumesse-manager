#!/bin/bash
# Temporary: photos on GitHub's Mac. "app" is the real app, "pages" is every page in WebKit with made-up readings.
cd "$(dirname "$0")/../.."; P=/tmp/look; mkdir -p $P
send() { echo "=== $(basename "$1")"; base64 -i "$1" | fold -w 1000; echo; echo "=== end"; }
up() { for _ in $(seq 60); do curl -fsS -m 2 -o /dev/null "http://127.0.0.1:$1/" 2>/dev/null && return; sleep 1; done; echo "nobody answers at $1"; }

if [ "$1" = pages ]; then
  H=$RUNNER_TEMP/home; mkdir -p "$H"; export XDG_CONFIG_HOME=$H/c XDG_STATE_HOME=$H/s BRUMESSE_TEST_ECHO=1
  HOME=$H /usr/bin/python3 -B -c "from hm.config import update_settings; update_settings(chat_enabled=True, runner_enabled=True, runner_bind='127.0.0.1', runner_port=8902)"
  HOME=$H /usr/bin/python3 -B manager.py serve --port 8901 & server=$!
  up 8901; NODE_PATH=$RUNNER_TEMP/pw/node_modules BROWSER=webkit node .github/look/tour.mjs http://127.0.0.1:8901/ $P 1200 792 '' dark full
  kill $server
else
  night() { osascript -e "tell application \"System Events\" to tell appearance preferences to set dark mode to $1"; sleep 3; }
  photo() { /usr/sbin/screencapture -x "$P/$1.png"; sips -s format jpeg -s formatOptions 82 "$P/$1.png" --out "$P/$1.jpg" >/dev/null; }
  /usr/bin/python3 -B -c "from hm.config import update_settings; update_settings(chat_enabled=True)"
  night true; ./build-app.sh; up 8765; sleep 8; photo night; night false; photo day
  osascript -e 'quit app "Brumesse"'; defaults write -g AppleShowScrollBars -string WhenScrolling; sleep 3
  night true; open ~/Applications/Brumesse.app; up 8765; sleep 8; photo night-with-a-trackpad
fi
for f in $P/*.jpg; do send "$f"; done

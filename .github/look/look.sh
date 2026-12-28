#!/bin/bash
# Temporary: photos of the real app on GitHub's Mac, by night and by day, calm and when something needs you
cd "$(dirname "$0")/../.."; P=/tmp/look; mkdir -p $P
night() { osascript -e "tell application \"System Events\" to tell appearance preferences to set dark mode to $1" || echo "no change of day and night"; sleep 3; }
swiftc -O -o /tmp/windows .github/look/windows.swift
/usr/bin/python3 -B -c "from hm.config import update_settings; update_settings(chat_enabled=True)"
night true; ./build-app.sh
for _ in $(seq 60); do curl -fsS -m 2 -o /dev/null http://127.0.0.1:8765/ && break; sleep 1; done; sleep 8
sw_vers -productVersion; system_profiler SPDisplaysDataType | grep -i "resolution\|looks like"; /tmp/windows
shot() {
  /usr/sbin/screencapture -x "$P/$1-screen.png"
  local id x y w h layer
  while read -r id layer x y w h; do
    if [ "$layer" = 0 ]; then /usr/sbin/screencapture -x -o -l "$id" "$P/$1-window.png"; else /usr/sbin/screencapture -x -R "$((x - 60)),$y,$((w + 120)),$h" "$P/$1-sign.png"; fi
  done < <(/tmp/windows)
}
shot night; night false; shot day
/usr/bin/python3 -B -c "from hm import alerts; alerts.begin('picture', 'This is only an alert for a picture', 'Nothing is wrong.')"
sleep 12; /tmp/windows; shot day-needs; night true; shot night-needs
cd $P; ls -la
send() { echo "=== $1"; base64 -i "$1" | fold -w 1000; echo; echo "=== end"; }
for f in night-screen night-needs-screen day-screen; do sips -s format jpeg -s formatOptions 80 $f.png --out $f.jpg >/dev/null; send $f.jpg; done
for f in *-window.png *-sign.png; do send "$f"; done
true

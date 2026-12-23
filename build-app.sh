#!/bin/zsh
# Build "Brumesse.app" for this Mac, put it in ~/Applications and open it.
# Run once on each Mac, and again after moving this folder or changing app/main.swift or the icon.
# Needs the Xcode command line tools: xcode-select --install
set -e
DIR="${0:A:h}"
NAME="Brumesse"
APP="$DIR/build/$NAME.app"
VERSION="$(sed -n 's/^VERSION = "\(.*\)"$/\1/p' "$DIR/hm/__init__.py")"
[[ -n "$VERSION" ]] || { echo "build-app.sh: no VERSION in hm/__init__.py" >&2; exit 1; }

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -O -target "$(uname -m)-apple-macos13.0" -o "$APP/Contents/MacOS/$NAME" "$DIR/app/main.swift" \
  -framework Cocoa -framework WebKit -framework UserNotifications

# App icon from app/icon.png (1024 px, made by app/make_icon.py from app/icon-photo.jpg)
ICONSET="$DIR/build/AppIcon.iconset"; rm -rf "$ICONSET"; mkdir -p "$ICONSET"
for s in 16 32 128 256 512; do
  sips -z $s $s "$DIR/app/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
  sips -z $((s*2)) $((s*2)) "$DIR/app/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
done
iconutil -c icns "$ICONSET" -o "$APP/Contents/Resources/AppIcon.icns"
rm -rf "$ICONSET"
cp "$DIR/app/MenuIcon.png" "$DIR/app/MenuIcon@2x.png" "$APP/Contents/Resources/"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>$NAME</string>
  <key>CFBundleDisplayName</key><string>$NAME</string>
  <key>CFBundleIdentifier</key><string>local.brumesse</string>
  <key>CFBundleExecutable</key><string>$NAME</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>$VERSION</string>
  <key>LSApplicationCategoryType</key><string>public.app-category.developer-tools</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>BrumesseDir</key><string>$DIR</string>
</dict></plist>
PLIST

codesign --force --sign - "$APP" >/dev/null

# Quit running copies (also the old "Hermes Manager"), so the new one starts the new engine.
# The models and servers it manages keep running.
for pair in "HermesManager:Hermes Manager" "$NAME:$NAME"; do
  if pgrep -xq "${pair%%:*}"; then osascript -e "quit app \"${pair#*:}\"" >/dev/null 2>&1 || true; sleep 1; fi
done

mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/Hermes Manager.app" "$HOME/Applications/$NAME.app"
cp -R "$APP" "$HOME/Applications/"
touch "$HOME/Applications/$NAME.app"   # so Finder and the Dock pick up the new icon
echo "Built: $HOME/Applications/$NAME.app"
open "$HOME/Applications/$NAME.app"

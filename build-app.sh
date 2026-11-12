#!/bin/zsh
# Build "Hermes Manager.app" for this Mac and put it in ~/Applications.
# Run once on each Mac (needs the Xcode command line tools: xcode-select --install).
set -e
DIR="${0:A:h}"
APP="$DIR/build/Hermes Manager.app"

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"

swiftc -O -target "$(uname -m)-apple-macos13.0" -o "$APP/Contents/MacOS/HermesManager" "$DIR/app/main.swift" \
  -framework Cocoa -framework WebKit

# App icon: the carriage + HERMÈS crop of app/icon-source.webp (crop x y w h, margin, soft edge),
# or the drawn winged-H icon if the source image is missing. Delete build/AppIcon.icns to redo it.
if [[ ! -f "$DIR/build/AppIcon.icns" ]]; then
  if [[ -f "$DIR/app/icon-source.webp" ]]; then
    swift "$DIR/app/make-icon-from-image.swift" "$DIR/app/icon-source.webp" "$DIR/build/icon.png" \
      195 105 810 527 0.02 18 >/dev/null
  else
    swift "$DIR/app/make-icon.swift" "$DIR/build/icon.png" >/dev/null
  fi
  ICONSET="$DIR/build/AppIcon.iconset"; rm -rf "$ICONSET"; mkdir -p "$ICONSET"
  for s in 16 32 128 256 512; do
    sips -z $s $s "$DIR/build/icon.png" --out "$ICONSET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) "$DIR/build/icon.png" --out "$ICONSET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$ICONSET" -o "$DIR/build/AppIcon.icns"
  rm -rf "$ICONSET" "$DIR/build/icon.png"
fi
cp "$DIR/build/AppIcon.icns" "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleName</key><string>Hermes Manager</string>
  <key>CFBundleDisplayName</key><string>Hermes Manager</string>
  <key>CFBundleIdentifier</key><string>local.hermes.manager</string>
  <key>CFBundleExecutable</key><string>HermesManager</string>
  <key>CFBundleIconFile</key><string>AppIcon</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>1.0</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>NSAppTransportSecurity</key><dict><key>NSAllowsLocalNetworking</key><true/></dict>
  <key>HermesManagerDir</key><string>$DIR</string>
</dict></plist>
PLIST

codesign --force --sign - "$APP" >/dev/null
mkdir -p "$HOME/Applications"
rm -rf "$HOME/Applications/Hermes Manager.app"
cp -R "$APP" "$HOME/Applications/"
echo "Built: $HOME/Applications/Hermes Manager.app"

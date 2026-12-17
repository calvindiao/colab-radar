#!/bin/sh
# Local, ad-hoc signed source build. Requires the macOS SDK and Swift.
set -eu
cd "$(dirname "$0")/.."
test "$(uname -s)" = Darwin
test ! -L dist
mkdir -p dist
out='dist/Colab Radar.app'
bundle_id='dev.colab-radar.desktop'
if [ -L "$out" ] || { [ -e "$out" ] && [ "$(/usr/libexec/PlistBuddy -c 'Print :CFBundleIdentifier' "$out/Contents/Info.plist" 2>/dev/null || true)" != "$bundle_id" ]; }; then
    echo 'Refusing to overwrite an unrelated app.' >&2
    exit 1
fi
tmp=$(mktemp -d dist/.radar-build.XXXXXX)
cleanup() {
    if [ -e "$tmp/previous.app" ] && [ ! -e "$out" ]; then
        mv "$tmp/previous.app" "$out" || return 1
    fi
    rm -rf "$tmp"
}
trap cleanup EXIT
app="$tmp/Colab Radar.app"
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources" "$tmp/Radar.iconset"
xcrun swiftc -Osize -parse-as-library -target "$(uname -m)-apple-macosx13.0" \
    -module-name ColabRadar mac/*.swift -o "$app/Contents/MacOS/ColabRadar"
xcrun swift scripts/icon.swift "$tmp/Radar.iconset"
iconutil -c icns "$tmp/Radar.iconset" -o "$app/Contents/Resources/Radar.icns"
cat > "$app/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "https://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>$bundle_id</string>
  <key>CFBundleName</key><string>Colab Radar</string>
  <key>CFBundleExecutable</key><string>ColabRadar</string>
  <key>CFBundleIconFile</key><string>Radar</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.3.0</string>
  <key>CFBundleVersion</key><string>301</string>
  <key>LSMinimumSystemVersion</key><string>13.0</string>
  <key>NSHighResolutionCapable</key><true/>
  <key>RadarCheckout</key><string>$(stat -f '%d-%i' .)</string>
</dict>
</plist>
PLIST
codesign --force --sign - "$app"
codesign --verify --strict "$app"
if [ -e "$out" ]; then mv "$out" "$tmp/previous.app"; fi
mv "$app" "$out"
echo "Built $out"

#!/bin/sh
# Finder entry point. Opening the window never starts a Google request.
cd "$(dirname "$0")" || exit 1
app="dist/Colab Radar.app"
binary="$app/Contents/MacOS/ColabRadar"
if [ -t 0 ] && [ "$(uname -s)" = Darwin ] && [ "$(sw_vers -productVersion | cut -d. -f1)" -ge 13 ]; then
    rebuild=no
    for source in mac/*.swift scripts/build-mac.sh scripts/icon.swift docs/assets/radar.svg; do
        if [ ! -x "$binary" ] || [ "$source" -nt "$binary" ]; then rebuild=yes; fi
    done
    if [ "$rebuild" = no ]; then
        /usr/bin/open "$app" && exit 0
    elif xcode-select -p >/dev/null 2>&1; then
        echo "Building Colab Radar for this Mac…"
        ./scripts/build-mac.sh && /usr/bin/open "$app" && exit 0
    fi
    echo "Opening the terminal menu. The Mac window needs macOS 13+ and Swift."
fi
exec ./colab-radar menu

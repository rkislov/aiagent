#!/bin/bash
set -euo pipefail

project=$(cd "$(dirname "$0")" && pwd)
app="$project/.build/bundle/aiagent Privacy.app"

swift build --package-path "$project" -c release
binary=$(swift build --package-path "$project" -c release --show-bin-path)/AIAgentPrivacy
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
install -m 755 "$binary" "$app/Contents/MacOS/AIAgentPrivacy"
install -m 644 "$project/Info.plist" "$app/Contents/Info.plist"
install -m 644 "$project/AppIcon.icns" "$app/Contents/Resources/AppIcon.icns"
/usr/bin/codesign --force --sign - "$app"
/usr/bin/codesign --verify --strict "$app"
printf '%s\n' "$app"

#!/bin/bash
set -euo pipefail

if [[ "$(uname -s)" != Darwin ]]; then
  printf '%s\n' 'Помощник Chrome поддерживает macOS.' >&2
  exit 1
fi

source_dir=$(cd -- "$(dirname -- "$0")" && pwd)
app="$HOME/Applications/aiagent KAD Reader.app"
host_dir="$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts"
binary="$app/Contents/MacOS/KadReader"
build=$(mktemp -d "${TMPDIR:-/tmp}/aiagent-kad-build.XXXXXX")
trap 'rm -r -- "$build"' EXIT

mkdir -p "$build/Contents/MacOS"
xcrun swiftc -O -parse-as-library "$source_dir/KadReader.swift" -o "$build/Contents/MacOS/KadReader"
cp "$source_dir/Info.plist" "$build/Contents/Info.plist"
codesign --force --sign - "$build"
codesign --verify "$build"
mkdir -p "$HOME/Applications" "$host_dir"
ditto "$build" "$app"

python3 - "$binary" "$host_dir/com.aiagent.kad_reader.json" <<'PY'
import json
from pathlib import Path
import sys

exe, destination = sys.argv[1:]
manifest = {
    'name': 'com.aiagent.kad_reader',
    'description': 'Read the active KAD act in Google Chrome on macOS',
    'path': exe,
    'type': 'stdio',
    'allowed_origins': ['chrome-extension://hdbmglkhlgkkilmnebmpiclhbjdinbkp/'],
}
path = Path(destination)
pending = path.with_suffix('.tmp')
pending.write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
pending.replace(path)
print('Помощник установлен. Откройте настройки расширения aiagent в Chrome.')
PY

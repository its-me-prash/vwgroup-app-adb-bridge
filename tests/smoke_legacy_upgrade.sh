#!/usr/bin/env bash
# Run only in a clean, disposable CI container. No real ADB keys or phones.
set -euo pipefail

tmp=$(mktemp -d)
pid=
cleanup() {
  if [[ -n "$pid" ]]; then
    kill "$pid" 2>/dev/null || true
    wait "$pid" 2>/dev/null || true
  fi
  rm -rf "$tmp"
}
trap cleanup EXIT
mkdir -p /data/.android
test ! -e /data/options.json
test ! -e /data/.android/adbkey
printf '%s\n' '{"pair_code":"","connect_address":"","pair_address":"","api_token":""}' > /data/options.json
printf '%s\n' 'synthetic upgrade fixture, not a key' > /data/.android/adbkey

# A retained Android transport is visible to the local daemon after startup.
# Simulate only its output; never invoke real Android commands.
cat > "$tmp/adb" <<'STUB'
#!/bin/sh
case "$1" in
  start-server) exit 0 ;;
  version) printf '%s\n' 'ADB offline upgrade fixture' ;;
  devices) printf '%s\n' 'List of devices attached' 'adb-TEST._adb-tls-connect._tcp device' ;;
  *) touch /data/unexpected-adb-command; exit 1 ;;
esac
STUB
chmod +x "$tmp/adb"
PATH="$tmp:$PATH" /run.sh >"$tmp/bridge.log" 2>&1 &
pid=$!

python3 - <<'PY'
import json
import time
import urllib.error
import urllib.request
from pathlib import Path

for _ in range(60):
    try:
        with urllib.request.urlopen("http://127.0.0.1:8129/health", timeout=0.25) as response:
            state = json.load(response)
    except (OSError, urllib.error.URLError):
        time.sleep(0.1)
        continue
    if state.get("connected"):
        assert state["selection_phase"] == "compatible", state
        assert state["connection_phase"] == "connected", state
        assert state["serial"] == "adb-TEST._adb-tls-connect._tcp", state
        break
    time.sleep(0.1)
else:
    raise SystemExit("legacy configuration did not reach connected status")

assert not Path("/data/adb_selection.json").exists(), "unexpected selection migration"
assert not Path("/data/unexpected-adb-command").exists(), "unexpected ADB command"
assert Path("/data/.android/adbkey").read_text() == "synthetic upgrade fixture, not a key\n"
PY

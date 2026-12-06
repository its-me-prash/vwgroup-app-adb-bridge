#!/usr/bin/env bash
# Persist adb's keypair under the add-on's /data volume so the phone keeps
# trusting us across restarts (pair once, reconnect forever). Then start the
# adb server and hand off to the bridge (pairs, connects, serves the HTTP API).
set -e
export HOME=/data
export ADB_MDNS_AUTO_CONNECT=1   # let adb itself re-find the phone over mDNS too
mkdir -p /data/.android
# A wedged adb server must not keep the bridge from starting and reporting status.
status=0
timeout -k 2 10 adb start-server >/dev/null 2>&1 || status=$?
case "$status" in
    0) ;;
    124|137|143) printf '%s\n' '[companion-adb] ADB server start timed out or was interrupted; continuing.' >&2 ;;
    *) printf '[companion-adb] ADB server start failed (exit %s); continuing.\n' "$status" >&2 ;;
esac
exec python3 /bridge.py

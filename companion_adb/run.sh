#!/usr/bin/env bash
# Persist adb's keypair under the add-on's /data volume so the phone keeps
# trusting us across restarts (pair once, reconnect forever). Then start the
# adb server and hand off to the bridge (pairs, connects, serves the HTTP API).
set -e
export HOME=/data
export ADB_MDNS_AUTO_CONNECT=1   # let adb itself re-find the phone over mDNS too
# host_network shares the host's loopback: another service on adb's default
# port 5037 would answer (or stall) every adb call instead of our server (#2).
# The private server still binds only to 127.0.0.1; the keys under /data are
# unchanged, so paired devices stay trusted.
export ANDROID_ADB_SERVER_PORT=5039
mkdir -p /data/.android
# Name a port conflict in the log; no addresses or ADB output are printed.
port_in_use() { timeout 2 bash -c ": </dev/tcp/127.0.0.1/$1" 2>/dev/null; }
if port_in_use 5037; then
    printf '%s\n' '[companion-adb] adb_server_port: default port 5037 is in use by another service on this host; using private port 5039.' >&2
fi
if port_in_use "$ANDROID_ADB_SERVER_PORT"; then
    printf '%s\n' '[companion-adb] adb_server_port: private port 5039 is already in use by another service; ADB calls may not reach the add-on server.' >&2
fi
# A wedged adb server must not keep the bridge from starting and reporting status.
status=0
timeout -k 2 10 adb start-server >/dev/null 2>&1 || status=$?
case "$status" in
    0) ;;
    124|137|143) printf '%s\n' '[companion-adb] ADB server start timed out or was interrupted; continuing.' >&2 ;;
    *) printf '[companion-adb] ADB server start failed (exit %s); continuing.\n' "$status" >&2 ;;
esac
exec python3 /bridge.py

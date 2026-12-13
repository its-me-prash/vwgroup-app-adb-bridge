#!/usr/bin/env bash
# Persist adb's keypair under the add-on's /data volume so the phone keeps
# trusting us across restarts (pair once, reconnect forever). Then start the
# adb server and hand off to the bridge (pairs, connects, serves the HTTP API).
set -e
export HOME=/data
export ADB_MDNS_AUTO_CONNECT=1   # let adb itself re-find the phone over mDNS too
# host_network shares the host's loopback: another service on adb's default
# TCP port 5037 would answer (or stall) every adb call instead of our server
# (#2). A filesystem socket in the container's own /tmp cannot collide and
# opens no TCP listener. The keys under /data are unchanged, so paired devices
# stay trusted.
export ADB_SERVER_SOCKET=localfilesystem:/tmp/adb-server.sock
mkdir -p /data/.android
# Diagnostic only: name a listener on 5037 without addresses or ADB output.
# An accepted (0) or stalled (124/137/143) connection both mean a listener.
probe=0
timeout 2 bash -c ': </dev/tcp/127.0.0.1/5037' 2>/dev/null || probe=$?
if [ "$probe" -eq 0 ] || [ "$probe" -eq 124 ] || [ "$probe" -eq 137 ] || [ "$probe" -eq 143 ]; then
    printf '%s\n' '[companion-adb] adb_server_port: another service on this host uses the default ADB port 5037; this add-on uses its own local socket instead.' >&2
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

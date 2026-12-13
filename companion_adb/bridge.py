#!/usr/bin/env python3
# Copyright 2026 Prash Balan (@its-me-prash) — GNU AGPL v3.0-or-later
# SPDX-License-Identifier: AGPL-3.0-or-later
"""ADB bridge for the VW Group App ADB Bridge add-on.

Why this add-on exists: the integration's pure-python transport (adb-shell)
speaks only classic ADB and CANNOT talk to Android 11+ "wireless debugging"
(TLS + pairing). This add-on bundles the real ``adb`` binary — which does the
pairing + TLS — and exposes a tiny token-protected HTTP API the integration
calls to run shell commands (``uiautomator dump``, ``input tap``, …). All the
screen-parsing / preset logic stays in the integration; this is only transport.

Android 11+ advertises TWO wireless-debugging endpoints over mDNS, on separate
ephemeral ports:
  ``_adb-tls-pairing._tcp``  the pairing port, advertised ONLY while the phone's
                             "Pair device with pairing code" dialog is open.
  ``_adb-tls-connect._tcp``  the connect port, advertised while wireless
                             debugging is on.
``adb pair`` must go to the pairing port and ``adb connect`` to the connect port
— pairing against the connect port fails with "protocol fault". The add-on finds
both over mDNS. Pairing requires an owner-entered code and an unambiguous or
explicitly configured pairing endpoint. It serves:
  GET  /health  -> {connected, serial, paired, adb_version, last_error, discovery,
                    token_required, ...}
  POST /shell   -> body is a shell command; runs it on the phone, returns stdout
                   (requires the X-Token header when api_token is set; refuses
                   every request if the options cannot be read)
  POST /pair    -> JSON {"code": "<6 digits>", "address": "<pairing IPv4:port>"?}
                   starts a pairing without a restart (default mode only; needs
                   api_token set and the X-Token header). Progress: /health
                   pairing_phase and connection_phase.

The ``uiautomator dump`` output comes back in the HTTP response, not the log.
"""
from __future__ import annotations

import hmac
import json
import re
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

try:
    from zeroconf import ServiceBrowser, Zeroconf
except Exception:  # noqa: BLE001 - discovery is optional; fall back to config
    ServiceBrowser = None  # type: ignore[assignment]
    Zeroconf = None  # type: ignore[assignment]

_OPTIONS_PATH = "/data/options.json"
_LISTEN_PORT = 8129
_SELECTION_PATH = Path("/data/adb_selection.json")
_GUID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}")
_PAIR_WINDOW = 90
_BACKOFF = (5, 10, 20, 40, 60)
_PAIR_CODE = re.compile(r"[0-9]{6}")
_PAIR_ADDRESS = re.compile(r"(?:[0-9]{1,3}\.){3}[0-9]{1,3}:[0-9]{1,5}")
_PAIR_BODY_MAX = 1024
_ADB_CONNECT_TYPE = "_adb-tls-connect._tcp.local."
_ADB_PAIR_TYPE = "_adb-tls-pairing._tcp.local."

_state: dict[str, object] = {
    "connected": False,
    "serial": None,
    "paired": False,
    "adb_version": "",
    "last_error": "",
    "discovery": "off",
    "adb_server_phase": "starting",
    "pairing_phase": "not_requested",
    "connection_phase": "waiting",
    "selection_phase": "unselected",
    "reconnect_in_seconds": 0,
    "token_required": True,
}
_connect_addrs: dict[str, str] = {}  # mDNS name -> "ip:port" (wireless-debugging)
_pair_addrs: dict[str, str] = {}     # mDNS name -> "ip:port" (pairing dialog, transient)
_lock = threading.Lock()
_disc_lock = threading.Lock()  # guards the two discovery dicts (zeroconf threads mutate them)


def _log(msg: str) -> None:
    print(f"[companion-adb] {msg}", flush=True)


def _phase(key: str, value: str) -> None:
    """Publish a bounded phase label, never subprocess output or arguments."""
    with _lock:
        if _state.get(key) == value:
            return
        _state[key] = value
    _log(f"{key}: {value}")


def _options() -> dict:
    try:
        with open(_OPTIONS_PATH, encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return {}


# The token is read once at start: the Supervisor writes options.json only when
# the add-on starts, so a restart is needed for any option change anyway.
# None means the options could not be read; /shell then refuses every request.
# Kept as UTF-8 bytes: that is what the integration sends in the header.
_api_token: bytes | None = None


def _load_api_token() -> bytes | None:
    """Read api_token for the /shell check. Never logs or publishes its value."""
    try:
        with open(_OPTIONS_PATH, encoding="utf-8") as fh:
            opts = json.load(fh)
        token = opts.get("api_token", "")
        if not isinstance(token, str):
            raise TypeError("api_token is not a string")
        token = token.encode("utf-8")  # a lone surrogate fails here, not per request
    except Exception:  # noqa: BLE001
        _set(token_required=True)
        _log("api_token: options unreadable; /shell refuses every request")
        return None
    _set(token_required=bool(token))
    if not token:
        _log("api_token: not set; /shell accepts requests from any device on this network")
    return token


# POST /pair hands one request to the compatible maintain loop, which takes it
# at its next pass: usually within 15 s, longer while adb pair/connect calls
# to unresponsive endpoints are still running in the current pass.
# minimal: compatible mode only; strict mode keeps its owner-controlled
# pair_request counter in the options. Upgrade: map a request onto that counter.
# minimal: no early wake-up of the loop. Upgrade: an Event if 15 s proves slow.
_mode = "starting"
_pair_request: tuple[str, str] | None = None


def _submit_pair_request(code: str, address: str) -> None:
    global _pair_request
    with _lock:
        _pair_request = (code, address)
        # /health must not show the previous attempt's result for this one.
        _state.update(paired=False, last_error="")
    _phase("pairing_phase", "waiting")


def _take_pair_request() -> tuple[str, str] | None:
    global _pair_request
    with _lock:
        request, _pair_request = _pair_request, None
    return request


def _adb(*args: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["adb", *args], capture_output=True, text=True, timeout=timeout, check=False,
    )


def _valid_pair_address(address: str) -> bool:
    if not _PAIR_ADDRESS.fullmatch(address):
        return False
    host, port = address.rsplit(":", 1)
    return all(int(part) <= 255 for part in host.split(".")) and 0 < int(port) <= 65535


def _set(**kw: object) -> None:
    with _lock:
        _state.update(kw)


_ADB_SERVER_WAIT = "local ADB server is not responding"


def _waiting_for_adb_server() -> bool:
    """Keep daemon failures separate from remote pairing or connection."""
    with _lock:
        if _state.get("adb_server_phase") == "ready":
            if _state.get("last_error") == _ADB_SERVER_WAIT:
                _state["last_error"] = ""
            return False
        _state.update(connected=False, serial=None, last_error=_ADB_SERVER_WAIT)
    _phase("connection_phase", "waiting_for_adb_server")
    return True


# ── mDNS discovery of the current wireless-debugging endpoints ───────────────

class _AdbListener:
    """Records ip:port for one mDNS service type into the given store."""

    def __init__(self, store: dict[str, str], label: str) -> None:
        self._store = store
        self._label = label

    def _record(self, zc: object, type_: str, name: str) -> None:
        try:
            info = zc.get_service_info(type_, name, timeout=2000)  # type: ignore[attr-defined]
        except Exception:  # noqa: BLE001
            return
        addrs = info.parsed_addresses() if info else []
        if info and addrs:
            addr = f"{addrs[0]}:{info.port}"
            with _disc_lock:
                changed = self._store.get(name) != addr
                if changed:
                    self._store[name] = addr
            if changed:
                _log(f"discovered {self._label} endpoint at {addr} (mDNS)")

    def add_service(self, zc: object, type_: str, name: str) -> None:
        self._record(zc, type_, name)

    def update_service(self, zc: object, type_: str, name: str) -> None:
        self._record(zc, type_, name)

    def remove_service(self, zc: object, type_: str, name: str) -> None:
        with _disc_lock:
            self._store.pop(name, None)


def _start_discovery() -> None:
    if Zeroconf is None:
        _set(discovery="unavailable")
        _log("zeroconf not installed — using the configured addresses only")
        return
    try:
        zc = Zeroconf()
        # Keep both browsers alive for the process lifetime.
        ServiceBrowser(zc, _ADB_CONNECT_TYPE, _AdbListener(_connect_addrs, "connect"))
        ServiceBrowser(zc, _ADB_PAIR_TYPE, _AdbListener(_pair_addrs, "pairing"))
        _set(discovery="on")
        _log("mDNS discovery running (connect + pairing)")
    except Exception as err:  # noqa: BLE001
        _set(discovery="error")
        _log(f"mDNS discovery could not start: {err}")


def _addresses(store: dict[str, str], guid: str = "") -> list[str]:
    with _disc_lock:
        rows = list(store.items())
    suffix = _ADB_CONNECT_TYPE
    return list(dict.fromkeys(
        addr for name, addr in rows
        if not guid or name.casefold() == (guid + "." + suffix).casefold()
    ))


def _selection() -> tuple[str, int, bool]:
    try:
        data = json.loads(_SELECTION_PATH.read_text(encoding="utf-8"))
        guid = data.get("guid", "")
        counter = data.get("request", 0)
        if type(counter) is not int or counter < 0:
            raise ValueError
        return _valid_guid(guid), counter, data.get("legacy_attempted") is True
    except FileNotFoundError:
        return "", 0, False
    except (OSError, ValueError, AttributeError, TypeError):
        # Do not silently erase the replay guard on damaged or unreadable data.
        return "", -1, True


def _valid_guid(value: object) -> str:
    return value if isinstance(value, str) and _GUID.fullmatch(value) else ""


def _save_selection(guid: str, request: int, legacy_attempted: bool) -> bool:
    tmp = _SELECTION_PATH.with_suffix(".tmp")
    try:
        tmp.write_text(json.dumps({
            "guid": guid, "request": request, "legacy_attempted": legacy_attempted,
        }), encoding="utf-8")
        tmp.chmod(0o600)
        tmp.replace(_SELECTION_PATH)
    except OSError:
        return False
    return True


def _trusted_serials(guid: str, manual: str) -> set[str]:
    if not guid:
        return {manual} if manual else set()
    discovered = _addresses(_connect_addrs, guid)
    if len(discovered) > 1:
        return set()
    alias = guid + "." + _ADB_CONNECT_TYPE.removesuffix(".local.")
    return {*discovered, alias, alias + ".local", alias + ".local."}


# ── adb pair / connect ───────────────────────────────────────────────────────

def _pair_strict(addr: str, code: str) -> tuple[bool, str]:
    """Return whether pairing worked and the optional ADB-reported GUID."""
    if not addr or not code:
        return False, ""
    _phase("pairing_phase", "pairing")
    _log(f"pairing with {addr} ...")
    try:
        r = _adb("pair", addr, code, timeout=60)
    except subprocess.TimeoutExpired as err:
        # The exception text includes the command line, including the code.
        _phase("pairing_phase", "timeout")
        reason = f"timed out after {err.timeout:g} seconds"
        _log(f"pair failed: {reason}")
        _set(last_error=f"pair: {reason}")
        return False, ""
    except Exception as err:  # noqa: BLE001
        _phase("pairing_phase", "failed")
        reason = type(err).__name__
        _log(f"pair failed: {reason}")
        _set(last_error=f"pair: {reason}")
        return False, ""
    out = (r.stdout + " " + r.stderr).strip()
    if r.returncode == 0 and ("successfully paired" in out.lower() or "already paired" in out.lower()):
        _phase("pairing_phase", "paired")
        _log("paired OK")
        _set(last_error="", paired=True)
        match = re.search(r"\[guid=([^\]\s]+)\]", out, flags=re.IGNORECASE)
        return True, _valid_guid(match.group(1)) if match else ""
    _phase("pairing_phase", "failed")
    safe_output = re.sub(r"\[guid=[^\]]+\]", "[guid=redacted]", out, flags=re.IGNORECASE)
    safe_output = safe_output.replace(code, "[redacted]")
    _log(f"pair result: {safe_output}")
    _set(last_error=f"pair: {safe_output}")
    return False, ""


def _connect(addr: str) -> bool:
    try:
        r = _adb("connect", addr, timeout=30)
    except subprocess.TimeoutExpired:
        _phase("connection_phase", "timeout")
        _set(last_error="connect: timed out after 30 seconds")
        return False
    except Exception as err:  # noqa: BLE001
        _phase("connection_phase", "failed")
        _set(last_error=f"connect: {type(err).__name__}")
        return False
    out = (r.stdout + " " + r.stderr).lower()
    if "connected to" in out or "already connected" in out:
        _phase("connection_phase", "awaiting_device")
        return True
    _phase("connection_phase", "failed")
    _set(last_error="connect: ADB did not confirm a connection")
    return False


def _selected_online_serial(allowed: set[str], guid: str = "") -> str | None:
    """Read daemon status and find a device without conflating the two."""
    try:
        result = _adb("devices", timeout=10)
    except subprocess.TimeoutExpired:
        _phase("adb_server_phase", "timeout")
        return None
    except Exception:  # noqa: BLE001
        _phase("adb_server_phase", "failed")
        return None
    if result.returncode:
        _phase("adb_server_phase", "failed")
        return None
    _phase("adb_server_phase", "ready")
    devs = result.stdout
    online = set()
    for line in devs.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device" and (
            parts[0] in allowed
        ):
            online.add(parts[0])
    if len(online) == 1:
        return next(iter(online))
    if guid:
        native = {item for item in online if item.startswith(guid + "._adb-tls-connect.")}
        if len(native) == 1:
            return next(iter(native))
    return None


def _maintain_strict(opts: dict) -> None:
    try:
        ver = _adb("version", timeout=10).stdout.splitlines()[0]
    except Exception:  # noqa: BLE001
        ver = "?"
    _set(adb_version=ver)
    _log(f"using {ver}")

    pair_code = str(opts.get("pair_code", "")).strip()
    pair_fallback = str(opts.get("pair_address", "")).strip()
    connect_fallback = str(opts.get("connect_address", "")).strip()
    guid, last_request, legacy_attempted = _selection()
    supplied_request = opts.get("pair_request", 0)
    request = supplied_request if type(supplied_request) is int else -1
    valid_code = re.fullmatch(r"[0-9]{6}", pair_code) is not None
    explicit = request > 0 and request > last_request
    legacy = request == 0 and not guid and not legacy_attempted
    armed = valid_code and last_request >= 0 and (explicit or legacy)
    deadline = time.monotonic() + _PAIR_WINDOW
    next_request = request if explicit else last_request
    request_reserved = False
    if armed:
        _phase("pairing_phase", "waiting")
    elif pair_code and (not guid or request):
        _phase("pairing_phase", "needs_fresh_request")
    else:
        _phase("pairing_phase", "not_requested")
    pair_error = ""
    retry_at = 0.0
    failures = 0
    while True:
        allowed = _trusted_serials(guid, connect_fallback)
        serial = _selected_online_serial(allowed, guid)
        if serial is None:
            # Close the serving gate before any potentially blocking operation.
            _set(connected=False, serial=None)
        if armed and not request_reserved:
            # Reserve even when the daemon or endpoint is unavailable: a
            # restart must not replay the same strict pairing request.
            request_reserved = _save_selection(guid, next_request, True)
            if not request_reserved:
                armed = False
                _phase("pairing_phase", "state_unavailable")
        if _waiting_for_adb_server():
            if armed and time.monotonic() >= deadline:
                armed = False
                _phase("pairing_phase", "expired")
            time.sleep(5 if armed else 15)
            continue
        try:
            if armed and serial is not None and not explicit:
                armed = False
                _phase("pairing_phase", "not_requested")
            if armed:
                possible = [pair_fallback] if pair_fallback else _addresses(_pair_addrs)
                if time.monotonic() >= deadline:
                    armed = False
                    _phase("pairing_phase", "expired")
                elif len(possible) > 1:
                    _phase("pairing_phase", "ambiguous")
                elif len(possible) == 1:
                    armed = False
                    _set(connected=False, serial=None)
                    serial = None
                    ok, new_guid = _pair_strict(possible[0], pair_code)
                    if ok:
                        pair_error = ""
                        if not new_guid and guid:
                            _phase("pairing_phase", "paired_identity_unavailable")
                        elif _save_selection(new_guid, next_request, True):
                            guid = new_guid
                            retry_at = 0.0
                            failures = 0
                            if not guid and not connect_fallback:
                                _phase("pairing_phase", "paired_needs_manual_address")
                        else:
                            _phase("pairing_phase", "state_unavailable")
                    else:
                        with _lock:
                            pair_error = str(_state.get("last_error", ""))
                else:
                    _phase("pairing_phase", "waiting")

            if serial is None:
                candidates = _addresses(_connect_addrs, guid) if guid else (
                    [connect_fallback] if connect_fallback else []
                )
                if len(candidates) > 1:
                    _phase("selection_phase", "ambiguous")
                    _phase("connection_phase", "waiting")
                elif not candidates:
                    _phase("selection_phase", "bound" if guid else "unselected")
                    _phase("connection_phase", "waiting")
                else:
                    _phase("selection_phase", "bound" if guid else "manual")
                    endpoint = candidates[0]
                    if time.monotonic() >= retry_at:
                        _connect(endpoint)
                        serial = _selected_online_serial(_trusted_serials(guid, connect_fallback), guid)
                        if serial is None:
                            retry_at = time.monotonic() + _BACKOFF[min(failures, len(_BACKOFF) - 1)]
                            failures += 1
            if serial is not None:
                pair_error = ""
                retry_at = 0.0
                failures = 0
                _phase("selection_phase", "bound" if guid else "manual")
                _phase("connection_phase", "connected")
                _set(connected=True, serial=serial, last_error="")
            elif pair_error:
                _set(last_error=pair_error)
            elif not _state.get("last_error"):
                _set(last_error="waiting for the selected Android device")
        except Exception as err:  # noqa: BLE001
            _set(connected=False, serial=None, last_error=f"maintain: {type(err).__name__}")
            _log(f"maintain loop error: {type(err).__name__}")
        remaining = max(0.0, retry_at - time.monotonic())
        _set(reconnect_in_seconds=round(remaining))
        if armed:
            delay = 5
        elif remaining:
            delay = min(15, max(1, remaining))
        else:
            delay = 15
        time.sleep(delay)


def _candidates(store: dict[str, str], fallback: str) -> list[str]:
    """Discovered addresses first (deduped), then the configured fallback.

    Snapshots the store under the lock: zeroconf callback threads mutate it, and
    iterating it directly could raise 'dictionary changed size during iteration'.
    """
    with _disc_lock:
        vals = list(store.values())
    out = list(dict.fromkeys(vals))
    if fallback and fallback not in out:
        out.append(fallback)
    return out


def _pair(addr: str, code: str) -> bool:
    """Pair against a pairing endpoint. Returns True on success/already paired."""
    if not addr or not code:
        return False
    _phase("pairing_phase", "pairing")
    _log(f"pairing with {addr} ...")
    try:
        r = _adb("pair", addr, code, timeout=60)
    except subprocess.TimeoutExpired as err:
        # The exception text includes the command line, including the code.
        _phase("pairing_phase", "timeout")
        reason = f"timed out after {err.timeout:g} seconds"
        _log(f"pair failed: {reason}")
        _set(last_error=f"pair: {reason}")
        return False
    except Exception as err:  # noqa: BLE001
        _phase("pairing_phase", "failed")
        reason = type(err).__name__
        _log(f"pair failed: {reason}")
        _set(last_error=f"pair: {reason}")
        return False
    out = (r.stdout + " " + r.stderr).strip()
    if "successfully paired" in out.lower() or "already paired" in out.lower():
        _phase("pairing_phase", "paired")
        _log("paired OK")
        _set(last_error="", paired=True)
        return True
    _phase("pairing_phase", "failed")
    safe_output = out.replace(code, "[redacted]")
    _log(f"pair result: {safe_output}")
    _set(last_error=f"pair: {safe_output}")
    return False


def _online_serial() -> str | None:
    """Read daemon status and find a device without conflating the two."""
    try:
        result = _adb("devices", timeout=10)
    except subprocess.TimeoutExpired:
        _phase("adb_server_phase", "timeout")
        return None
    except Exception:  # noqa: BLE001
        _phase("adb_server_phase", "failed")
        return None
    if result.returncode:
        _phase("adb_server_phase", "failed")
        return None
    _phase("adb_server_phase", "ready")
    devs = result.stdout
    for line in devs.splitlines():
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            return parts[0]
    return None


def _maintain_compatible(opts: dict) -> None:
    try:
        ver = _adb("version", timeout=10).stdout.splitlines()[0]
    except Exception:  # noqa: BLE001
        ver = "?"
    _set(adb_version=ver)
    _log(f"using {ver}")

    pair_code = str(opts.get("pair_code", "")).strip()
    pair_fallback = str(opts.get("pair_address", "")).strip()
    connect_fallback = str(opts.get("connect_address", "")).strip()
    paired = False
    pair_error = ""
    if pair_code:
        _phase("pairing_phase", "waiting")
    else:
        _phase("pairing_phase", "not_requested")
    attempted_pairs: set[str] = set()  # each pairing endpoint is tried once per run
    was: bool | None = None
    blocked_by_daemon = False
    pair_deadline = time.monotonic() + _PAIR_WINDOW
    api_request = False  # the current code came from POST /pair
    api_address = ""
    while True:
        request = _take_pair_request()
        if request is not None:
            # A fresh attempt: new code, new 90 s window, every endpoint retried.
            pair_code, api_address = request
            api_request = True
            paired = False
            pair_error = ""
            attempted_pairs.clear()
            pair_deadline = time.monotonic() + _PAIR_WINDOW
            blocked_by_daemon = False
        if api_request and pair_code and not paired and time.monotonic() >= pair_deadline:
            # An API code is only good for its window, daemon or not.
            pair_code = ""
            api_request = False
            _phase("pairing_phase", "expired")
        connected = False
        serial = _online_serial()
        if _waiting_for_adb_server():
            blocked_by_daemon = True
            if pair_code and not paired and time.monotonic() >= pair_deadline:
                pair_code = ""
                _phase("pairing_phase", "expired")
            time.sleep(5 if pair_code and not paired else 15)
            continue
        if blocked_by_daemon and pair_code and not paired and time.monotonic() >= pair_deadline:
            # Do not start a deferred pairing with an aged startup PIN.
            pair_code = ""
            _phase("pairing_phase", "expired")
        try:
            if serial is None:
                # Pair first if a code is set and we have not paired yet. The
                # pairing endpoint is advertised only while the phone's pairing
                # dialog is open, so we wait for mDNS to see it. Each endpoint is
                # tried once: re-pairing the same address with the same (fixed,
                # startup-read) code just fails again and spams the log.
                if pair_code and not paired:
                    targets = _candidates(_pair_addrs, pair_fallback)
                    if api_request:
                        # A network request pairs only with the address it names,
                        # or with the one endpoint on the network: never guesses.
                        targets = [api_address] if api_address else targets
                        if len(targets) > 1:
                            _phase("pairing_phase", "ambiguous")
                            targets = []
                    for paddr in targets:
                        if paddr in attempted_pairs:
                            continue
                        attempted_pairs.add(paddr)
                        if _pair(paddr, pair_code):
                            paired = True
                            pair_error = ""
                            break
                        with _lock:
                            pair_error = str(_state.get("last_error", ""))
                if was:
                    _phase("connection_phase", "waiting")
                for addr in _candidates(_connect_addrs, connect_fallback):
                    if _connect(addr):
                        break
                serial = _online_serial()
            connected = serial is not None
            if connected:
                pair_error = ""
                _phase("connection_phase", "connected")
                _set(connected=True, serial=serial, last_error="")
            else:
                _set(connected=False, serial=None)
                if pair_error:
                    _set(last_error=pair_error)
                elif not _state.get("last_error"):
                    if pair_code and not paired:
                        _set(last_error="waiting for the phone's pairing dialog — open "
                                        "'Pair device with pairing code' on the phone")
                    else:
                        _set(last_error="no phone found (is wireless debugging on and "
                                        "the phone awake?)")
            if connected != was:
                _log(f"connected: {serial}" if connected else "no phone connected")
                was = connected
        except Exception as err:  # noqa: BLE001 - a transient error must not kill the thread
            _log(f"maintain loop error (continuing): {err}")
            _set(last_error=f"maintain: {err}")
        # Poll quickly while the pairing dialog is open (it times out), then
        # settle into a slower keepalive once we are paired or connected.
        time.sleep(5 if (pair_code and not paired and not connected) else 15)


def _maintain(opts: dict) -> None:
    """Only an explicit opt-in changes an existing installation's transport."""
    global _mode
    if opts.get("strict_device_selection") is True:
        _mode = "strict"
        _maintain_strict(opts)
    else:
        _mode = "compatible"
        _phase("selection_phase", "compatible")
        _maintain_compatible(opts)


# ── HTTP API ─────────────────────────────────────────────────────────────────

class _Handler(BaseHTTPRequestHandler):
    def _reply(self, code: int, obj: dict) -> None:
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _auth_ok(self) -> bool:
        token = _api_token
        if token is None:
            return False  # fail closed when the options could not be read
        if not token:
            return True  # blank token: open API, reported at start and in /health
        # http.server decodes header bytes as latin-1; encoding back as latin-1
        # restores the bytes the client sent.
        sent = (self.headers.get("X-Token", "") or "").encode("latin-1", "replace")
        return hmac.compare_digest(sent, token)

    def do_GET(self) -> None:  # noqa: N802
        if self.path == "/health":
            with _lock:
                self._reply(200, dict(_state))
            return
        self._reply(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        if self.path == "/pair":
            self._post_pair()
            return
        if self.path != "/shell":
            self._reply(404, {"error": "not found"})
            return
        if _api_token is None:
            _log("rejected /shell: add-on options unreadable")
            self._reply(500, {"error": "add-on options unreadable; restart the add-on"})
            return
        if not self._auth_ok():
            _log("rejected /shell: bad or missing token")
            self._reply(403, {"error": "bad or missing token"})
            return
        length = int(self.headers.get("Content-Length", "0") or "0")
        cmd = self.rfile.read(length).decode()
        with _lock:
            serial = _state.get("serial")
        if not serial:
            self._reply(503, {"error": "phone not connected"})
            return
        try:
            r = _adb("-s", str(serial), "shell", cmd, timeout=30)
            _log(f"shell rc={r.returncode}: {cmd[:80]}")
            self._reply(200, {"stdout": r.stdout, "stderr": r.stderr, "rc": r.returncode})
        except Exception as err:  # noqa: BLE001
            _log(f"shell error: {cmd[:80]} :: {err}")
            self._reply(500, {"error": str(err)})

    def _post_pair(self) -> None:
        """Start a pairing without a restart. The code is never logged or echoed."""
        if _api_token is None:
            _log("rejected /pair: add-on options unreadable")
            self._reply(500, {"error": "add-on options unreadable; restart the add-on"})
            return
        if not _api_token:
            # An open API must not let any device on the network pair a phone.
            self._reply(403, {"error": "set api_token in the add-on to pair from Home Assistant"})
            return
        if not self._auth_ok():
            _log("rejected /pair: bad or missing token")
            self._reply(403, {"error": "bad or missing token"})
            return
        try:
            length = int(self.headers.get("Content-Length", "0") or "0")
        except ValueError:
            length = -1
        if length < 0 or length > _PAIR_BODY_MAX:
            self._reply(413, {"error": "request body too large"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            body = None
        code = body.get("code") if isinstance(body, dict) else None
        address = body.get("address", "") if isinstance(body, dict) else None
        if (
            not isinstance(body, dict)
            or set(body) - {"code", "address"}
            or not isinstance(code, str)
            or not _PAIR_CODE.fullmatch(code)
        ):
            self._reply(400, {"error": "send {\"code\": \"<6 digits>\"}, optionally \"address\""})
            return
        if not isinstance(address, str) or (address and not _valid_pair_address(address)):
            self._reply(400, {"error": "address must be the pairing IPv4:port"})
            return
        if _mode != "compatible":
            self._reply(409, {"error": "strict device selection is on; pair through the add-on options"})
            return
        with _lock:
            connected = bool(_state.get("connected"))
        if connected:
            self._reply(409, {"error": "a phone is already connected"})
            return
        _submit_pair_request(code, address)
        _log("pairing requested over the API")
        self._reply(202, {"pairing_phase": "waiting"})

    def log_message(self, *_a: object) -> None:  # keep the default request log quiet
        return


def main() -> None:
    global _api_token
    opts = _options()
    _api_token = _load_api_token()
    _start_discovery()
    threading.Thread(target=_maintain, args=(opts,), daemon=True).start()
    httpd = ThreadingHTTPServer(("0.0.0.0", _LISTEN_PORT), _Handler)
    _log(f"bridge listening on :{_LISTEN_PORT}")
    httpd.serve_forever()


if __name__ == "__main__":
    main()

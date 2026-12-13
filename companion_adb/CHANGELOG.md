# Changelog

All notable changes to this add-on are documented here.
Format: [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
versioning: [Semantic Versioning](https://semver.org/).

## [Unreleased]

## [0.2.2] - 2026-12-13

### Added
- Readable names and help texts for every add-on option in the settings form, in English and German: pairing code, pairing attempt counter, strict device selection, pairing address, connect address and API token.
- `POST /pair` starts a pairing without restarting the add-on: send the 6-digit code from the phone's pairing dialog, and optionally the pairing address, with the `X-Token` header. Progress shows in `/health` (`pairing_phase`, `connection_phase`). It works in the default mode only and needs an `api_token`, so an open API cannot be used to pair a phone. Without an address it pairs only when exactly one pairing endpoint is on the network (otherwise `pairing_phase: ambiguous`), and the code is dropped after 90 seconds (`expired`). The code is never logged or echoed. The request is picked up at the add-on's next check, usually within 15 seconds.

### Changed
- The `api_token` option is now shown as a masked password field instead of clear text. Saved tokens keep working unchanged.

### Fixed
- Run the add-on's ADB server on a socket inside the add-on container instead of TCP port 5037. The add-on shares the host network, so another service already listening on 5037 received every ADB request and could stall it; this matches the `adb_server_phase: timeout` reports in #2. The ADB server no longer opens a TCP port, and existing ADB keys and paired devices are kept. An `adb_server_port` log line, without addresses or ADB output, names a listener found on 5037. Not yet confirmed on the reported tablet.

### Security
- Compare the `api_token` in constant time, so the response time no longer depends on how much of a guessed token is right.
- `/shell` now refuses every request if the add-on options cannot be read, instead of treating that as "no token set". It answers HTTP 500 "add-on options unreadable", so the cause is not mistaken for a wrong token.
- A token with non-ASCII characters is now accepted when it matches; before, the check compared differently decoded bytes.
- Log `api_token: not set` at start and report `token_required` in `/health` when `/shell` is open to every device on the network. The token value itself is never logged.

## [0.2.1] - 2026-12-08

### Fixed
- Wait for a responsive local ADB server before attempting pairing or device connection. Show the local startup problem separately; an owner pairing request delayed past its window expires. Existing pairing keys, device selection and healthy reconnect behavior are unchanged (#2).

## [0.2.0] - 2026-12-06

### Added
- Opt in with `strict_device_selection` to select only the owner-paired device using its ADB-reported service identifier, or an exact explicitly configured address for a legacy unbound setup. Refuse ambiguous discovery instead of picking an arbitrary device. The default keeps all existing transport behavior and ADB keys; only discovery-only setups opting in need to pair once.
- Consume each pairing request once; a retry uses a fresh Android PIN and an incremented `pair_request` in the add-on options. No PIN is written to the selection file.
- Pace failed reconnects with one capped backoff. An online listing for the selected target, not a connect acknowledgement, resets the backoff.

### Changed
- Report local ADB response, pairing and device connection as separate health and log phases. Keep a pairing failure visible even if the following connect attempt also fails. This is diagnostic only: no extra network attempts or timeout changes (#2).

## [0.1.1] - 2026-12-06

### Fixed
- Bound initial ADB server startup and report a timeout or exit status without exposing ADB output. A failed initial start remains nonfatal. This does not resolve the Android tablet pairing timeout reported in #2.

## [0.1.0] - 2026-12-06

### Changed
- First regular release of the bridge for supported 64-bit Home Assistant OS installations (amd64 and aarch64). It uses the same runtime code and Alpine 3.24 image as beta.11; only release metadata and documentation change here.

### Included fixes
- Keep the temporary Android pairing code out of diagnostic messages.
- Document that saving a fresh code must be followed by starting or restarting the add-on while the pairing dialog is still open.

### Known limitations
- The reported Android tablet pairing timeout remains open (#2). Android emulators are not tested or supported (#1). Native image builds and offline smoke tests passed on both architectures; they do not prove device pairing.

## [0.1.0-beta.11] - 2026-12-06

### Fixed
- Pairing diagnostics no longer include the temporary Android pairing code. The underlying device handshake is unchanged.
- Correct the setup instructions: the bridge reads `pair_code` at startup, so start or restart the add-on with a fresh pairing dialog open after saving the code. A pairing timeout is not yet resolved on the reported tablet (#2).

### Changed
- Update the add-on image to Home Assistant's Alpine 3.24 base. Native image builds and offline smoke tests run on both supported 64-bit Home Assistant OS architectures (amd64 and aarch64). Legacy 32-bit platforms are no longer build targets.
- Clarify that the add-on token is separate from the Android pairing code, and that Android emulators are not a tested or supported setup (#1).
- Check in CI that the add-on version matches the latest dated changelog entry and both changelog copies agree.

## [0.1.0-beta.10] - 2026-08-01

### Changed
- Documented how to point VW Group Connect at this add-on. The integration
  gained an option to run its companion channel through this bridge in v2.27.0,
  which is what makes an Android 11+ phone work; the setup steps are in the
  README.

## [0.1.0-beta.9] - 2026-07-28

### Added
- An add-on icon and logo, so it shows its own artwork in the Home Assistant
  store list and on the add-on page instead of the default placeholder.

## [0.1.0-beta.8] - 2026-07-28

### Fixed
- Pairing now uses the phone's pairing endpoint, not the connect endpoint.
  Android 11+ advertises two separate wireless-debugging services over mDNS:
  `_adb-tls-pairing._tcp` (the pairing dialog, a transient port) and
  `_adb-tls-connect._tcp` (the connect port). `adb pair` against the connect
  port fails with "protocol fault (couldn't read status message)". The add-on
  now discovers the pairing endpoint over mDNS as well.

### Changed
- You normally enter only the 6-digit `pair_code`. Open the phone's "Pair device
  with pairing code" dialog, put the code in, save, and the add-on finds the
  pairing address itself and pairs within a few seconds. `pair_address` and
  `connect_address` are optional fallbacks for networks where mDNS does not work.
- `/health` now also reports `paired` and `discovery`, and pairing is retried on
  a faster poll while the dialog is open.
- Hardened the maintain loop: the mDNS discovery tables are read and written
  under a lock and the loop survives transient errors, so an mDNS update landing
  mid-iteration can no longer stop the bridge. Each pairing endpoint is tried
  once per run to keep the log clean.

## [0.1.0-beta.7] - 2026-07-28

### Fixed
- The changelog now ships inside the add-on directory, so Home Assistant renders
  it in the add-on and update views. It previously lived only in the repository
  root, which the Supervisor does not read, so the update dialog showed
  "No changelog found for app".

## [0.1.0-beta.6] - 2026-07-28

### Fixed
- Removed the AppArmor profile added in beta.5: it was too strict for the
  s6-overlay init and put the container in a restart loop (`can't open '/init'`).
  The security rating goes back to 4; a properly tested profile (or the ingress
  web UI, which lifts the rating on its own) can revisit this later. Working beats
  a broken container for one rating point.

## [0.1.0-beta.5] - 2026-07-28

### Added
- An AppArmor profile that confines the container (allows adb, python, the s6
  init system, network and the data volume; denies the rest). This raises the
  Home Assistant add-on security rating. `host_network` stays (it is required
  for adb over the LAN and mDNS), so the rating cannot reach the very top without
  the ingress web UI planned for QR pairing.

## [0.1.0-beta.4] - 2026-07-28

### Added
- mDNS auto-discovery of the wireless-debugging endpoint. The connect port is
  ephemeral (it changes on every toggle or reboot), so the add-on now finds the
  current one over `_adb-tls-connect._tcp` instead of a fixed address.
  `connect_address` becomes an optional fallback (leave it blank). Best-effort:
  if `py3-zeroconf` is unavailable the add-on falls back to `connect_address`.

### Changed
- `ADB_MDNS_AUTO_CONNECT=1` so adb itself also re-finds the phone; the served
  device is now whichever phone adb has online, so a port change no longer needs
  a manual update.

## [0.1.0-beta.3] - 2026-07-28

### Changed
- The add-on log now shows the pairing, the connection state, and each shell
  command it runs, so the log is useful for troubleshooting. (The `uiautomator
  dump` output still comes back in the HTTP response, not the log.)

## [0.1.0-beta.2] - 2026-07-27

### Added
- `build.yaml` pinning the base image to `ghcr.io/home-assistant/{arch}-base:3.21`,
  so the bundled `adb` is a known, reproducible version rather than whatever the
  default base ships. Added `armhf` and `i386` to the supported arches.

### Changed
- `startup: services` and `boot: manual` (the add-on runs as a service and you
  start it yourself; it does not auto-start on a Home Assistant reboot).

## [0.1.0-beta.1] - 2026-07-27

First beta. A proof of concept, paired with the experimental companion channel in
[VW Group Connect](https://github.com/its-me-prash/vwgroup-connect-ha). Not yet
confirmed end-to-end against a real phone.

### Added
- ADB-over-TLS bridge: bundles the real `adb` binary, pairs with an Android 11+
  phone over wireless debugging (pairing code + TLS), and keeps the connection
  alive. The pairing key persists under `/data`, so the phone keeps trusting the
  add-on across restarts.
- Local HTTP API for the integration: `GET /health` and a token-protected
  `POST /shell`.
- Multi-arch (amd64 / aarch64 / armv7), host networking for the LAN, and a
  persistent adb key.

### Known limitations
- Pairing is entered manually; QR pairing is planned (see [ROADMAP.md](ROADMAP.md)).
- The connect port changes after a phone reboot; update `connect_address` when it
  does. Automatic discovery is planned.

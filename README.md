<p align="center">
  <img src="companion_adb/logo.png" alt="VW Group App ADB Bridge" width="520">
</p>

<p align="center">
  <strong>Home Assistant add-on that lets the <a href="https://github.com/its-me-prash/vwgroup-connect-ha">VW Group Connect</a> companion channel drive the brand app on a modern Android phone.</strong><br>
  <em>Bundles the real <code>adb</code> binary so it can pair with and connect over Android 11+ wireless debugging (TLS) — which the integration's pure-python transport cannot do — and exposes a small local API the integration talks to.</em>
</p>

<p align="center">
  <a href="https://github.com/sponsors/its-me-prash"><img src="https://img.shields.io/badge/%E2%9D%A4%20Sponsor-ec6cb9?logo=github-sponsors&logoColor=white" alt="Sponsor this project"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-AGPL%20v3-blue.svg" alt="License"></a>
  <a href="https://www.home-assistant.io"><img src="https://img.shields.io/badge/Home%20Assistant-Add--on-blue" alt="Home Assistant Add-on"></a>
</p>

---

## Why this exists

The VW Group Connect companion channel drives the official brand app on a spare Android phone over ADB and reads the values off the screen. Its transport is pure Python (`adb-shell`), which speaks only classic ADB — the RSA-key flow on a plain port like `5555`. It cannot talk to Android 11+ **wireless debugging**, which uses a TLS-encrypted port plus a pairing step (`adb pair` with a 6-digit code). On a modern phone the connection just fails with `InvalidCommandError`: the phone answers in TLS and the classic client cannot parse it.

The fix has to be the real `adb` binary, and a Home Assistant custom integration cannot ship one (it would need a per-architecture native binary). An add-on can. This add-on bundles `adb`, does the pairing and TLS itself, and exposes a tiny local HTTP API. The integration keeps everything else — the per-brand screen maps, the parsing, the commands — and just sends its shell commands here instead of straight to the phone.

## Requirements

- A supported 64-bit Home Assistant **OS** installation (amd64 or aarch64). Home Assistant Container does not include apps/add-ons. Core and Supervised are no longer supported [by Home Assistant](https://www.home-assistant.io/blog/2025/05/22/deprecating-core-and-supervised-installation-methods-and-32-bit-systems/).
- The [VW Group Connect](https://github.com/its-me-prash/vwgroup-connect-ha) integration.
- A spare Android phone on the same network, signed into the brand app, with wireless debugging available.

> For a phone you leave running as a permanent companion, an older phone (Android 10 or earlier) is the simpler choice — it exposes persistent classic ADB and works with the integration directly, no add-on needed. This add-on is for using a modern (Android 11+) phone.

## Install

1. **Settings → Add-ons → Add-on Store → ⋮ → Repositories** and add:
   `https://github.com/its-me-prash/vwgroup-app-adb-bridge`
2. Install **VW Group App ADB Bridge** from the store and open its **Configuration** tab.

## Configure

On the phone: **Developer options → Wireless debugging → On**.

- **Pair device with pairing code** shows a pairing `IP:PORT` and a 6-digit code (valid for about a minute).
- The main wireless-debugging screen shows the connect `IP:PORT` (a different, higher port).

> **These are two different ports and they are not interchangeable.** The pairing port only exists while that dialog is open on the phone, and it changes every time you open it. Putting the connect port into `pair_address` is the most common reason pairing fails, and the error it produces does not say so.

Fill in the options, then start the add-on (it pairs on start, within the pairing window):

| Option | Value |
|---|---|
| `pair_address` | optional fallback: the pairing `IP:PORT` if discovery does not work |
| `pair_code` | the 6-digit code |
| `connect_address` | optional fallback: the connect `IP:PORT` if discovery does not work |
| `api_token` | a separate, long random secret you choose; not the Android pairing code |

The bridge reads `pair_code` only when it starts. Open a fresh pairing dialog, save the code in the add-on, and start or restart the add-on promptly with that dialog still open. Saving alone is not a new pairing attempt. Leave both manual addresses blank when mDNS already discovers the device.

The pairing key is kept under the add-on's `/data`; after successful pairing you can clear the temporary code without deleting that key.

**If discovery works but pairing times out:** report the add-on, Home Assistant OS/Supervisor and Android versions, plus the redacted lines from one fresh attempt. Do not share any pairing codes or tokens. See [#2](https://github.com/its-me-prash/vwgroup-app-adb-bridge/issues/2).

**Emulators:** this project supports an unmodified physical Android device as the companion phone. Android emulators are not tested or supported here; the bridge does not change the brand app's own device requirements.

## Verify

The add-on **Log** shows the pairing and connection. From the HA host, or any machine on the network:

```bash
curl http://HOST_IP:8129/health
```

### Optional strict device selection

Updates keep the existing connection behavior. You do not need to re-pair or
edit options unless you choose the new mode. Set `strict_device_selection: true`
and restart to test it; set it to `false` and restart to return to the existing
behavior without deleting the ADB keys. The instructions below only apply
when strict selection is enabled.

On the first strict setup, save the current Android pairing code and restart while
the dialog is open. If more than one device advertises pairing, enter the
pairing address shown on **your** phone instead of guessing. For any further
attempt, open a fresh dialog, update `pair_code`, and increase `pair_request`
(for example, 0 to 1) before saving and restarting. A consumed request is not
replayed on restart.

After pairing, the add-on uses the ADB-reported device identifier to follow
that device's changing port. It will not silently pick another online phone.
Discovery-only installs opting in must pair once to record the selected device.
If your setup already uses a fixed `connect_address`, that exact address still
works before a device is bound. This is target selection on a trusted local
network, not certificate pinning. Reconnection is paced after a failure.

For support, share only the phase labels from the add-on log:
`adb_server_phase` tells you if the local device-list request answered
(the add-on runs its own ADB server on a socket inside the add-on; an
`adb_server_port` line means another service on the host uses port 5037),
`pairing_phase` records this run's pairing attempt, and `connection_phase`
confirms whether ADB actually lists an online device. A paired device is not
necessarily connected, and `not_requested` does not mean previous Android
trust is gone. These labels do not contain IP addresses or codes; do not
paste the complete log or health response publicly.

`"connected": true` with a `serial` means the phone is reachable. A real command on the phone:

```bash
curl -XPOST -H "X-Token: YOUR_SECRET" --data "echo ok" http://HOST_IP:8129/shell
```

## Point the integration at it

This is the step people miss: with the add-on running you give the integration the **add-on's** address, not the phone's.

In Home Assistant, **Settings → Devices & Services → VW Group Connect → Configure → Add a companion phone (ADB)**, then:

| Field | Value |
|---|---|
| **Connect through the ADB Bridge add-on** | tick it |
| **Phone IP address** | the address of the machine running Home Assistant, e.g. `192.168.1.10` |
| **ADB port** | `8129` |
| **Add-on token** | the `api_token` you set above, if you set one |
| **Vehicle brand** / **VIN** | the brand app on the phone, and the car it shows |

With the box ticked, the two address fields mean the add-on rather than the phone, which is why entering the phone's own IP there fails even though the add-on is working.

## How it works

- **Add-on** — keeps the `adb` connection to the phone alive and serves `GET /health` and `POST /shell` (a shell command in, its output back).
- **Integration** — sends its existing companion commands (`uiautomator dump`, `input tap`, …) to `/shell` instead of over its own transport. Nothing else about the companion channel changes.

## Status

The bridge has a regular 0.1.0 release. It is an optional add-on for the experimental companion channel in VW Group Connect and changes nothing for anyone not using that channel. See [#2](https://github.com/its-me-prash/vwgroup-app-adb-bridge/issues/2) for the open tablet pairing report.

## Security

The `/shell` endpoint runs shell commands on the paired phone, so it is protected by the `api_token` you set. Keep the add-on on a trusted network. Please report security issues privately — see [SECURITY.md](SECURITY.md).

## License

[GNU AGPL v3.0-or-later](LICENSE). Attribution and name/trademark terms follow the main project — see its [ATTRIBUTION.md](https://github.com/its-me-prash/vwgroup-connect-ha/blob/main/ATTRIBUTION.md).

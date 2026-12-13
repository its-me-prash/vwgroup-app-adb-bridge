<p align="center">
  <img src="logo.png" alt="VW Group App ADB Bridge" width="480">
</p>

# VW Group App ADB Bridge

Bundles the real `adb` binary and does the Android 11+ **pairing + TLS** that the
[VW Group Connect](https://github.com/its-me-prash/vwgroup-connect-ha)
integration's pure-python transport cannot. It exposes a small local HTTP API the
integration talks to, so its companion channel can drive the brand app on a
modern Android phone. The companion channel in the integration remains experimental.

## 1. Configure and start

In the add-on **Configuration** tab, set:

- `api_token` — a secret string (the integration sends it in the `X-Token` header)
- `pair_code` — leave blank for now; you fill it in the next step

**Save**, then **Start** the add-on. The bridge finds the phone over mDNS by
itself, so the addresses stay blank on a normal network.

## 2. Pair the phone (Android 11+, one time)

On the phone: Developer options → **Wireless debugging** → On → tap
**"Pair device with pairing code"**. It shows a **6-digit code** (and a pairing
`IP:PORT` you do not need).

While that dialog is open, put the **6-digit code** into `pair_code`, **Save**,
and promptly **restart** the add-on (or **start** it if stopped). It reads the
code at startup; saving alone does not retry pairing. Leave the manual addresses
blank when mDNS is working. Once paired, you can clear the temporary code.

If discovery works but pairing times out, share the add-on, HA OS/Supervisor and
Android versions and redacted lines from one attempt. Don't share codes or tokens.
An unmodified physical Android device is the supported path; emulators are untested.

Two different endpoints are involved and the add-on handles both: the **pairing**
port (only open while that dialog is up) and the **connect** port (the main
Wireless debugging screen). Pairing against the connect port is what fails with
"protocol fault", which is why the code alone is the reliable path.

## 3. Check it worked

The add-on **Log** shows the pairing and connection. Then, from the HA host or any
machine on the network:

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

Expect `"connected": true`, a `serial`, and an `adb_version`. A real command on the
phone:

```bash
curl -XPOST -H "X-Token: YOUR_SECRET" --data "echo ok" http://HOST_IP:8129/shell
```

## 4. Point the integration at the add-on

In [VW Group Connect](https://github.com/its-me-prash/vwgroup-connect-ha)
(v2.27.0 or newer), add the companion channel and:

- tick **"Connect through the ADB Bridge add-on"**
- enter this **add-on's** host and port (`8129`), not the phone's
- put your `api_token` in **Add-on token** if you set one

The integration then runs its screen reads through this add-on instead of
speaking ADB to the phone itself, which is what makes an Android 11+ phone work
at all. On an older phone you can still leave the box unticked and point the
integration straight at the phone.

## API

- `GET /health` — `{connected, serial, paired, adb_version, last_error, discovery}`
- `POST /shell` — request body is a shell command; runs it on the phone and returns
  `{stdout, stderr, rc}`. Requires the `X-Token` header when `api_token` is set.

## Notes

- The pairing key is kept under `/data`, so once paired the phone keeps trusting the
  add-on across restarts.
- The connect port is ephemeral (it changes on every toggle/reboot); the add-on
  re-finds it over mDNS, so you do not have to update anything.
- Host networking is required (to reach the phone on the LAN and see its mDNS
  advertisements), and it is set for you.

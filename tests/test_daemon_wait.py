"""Offline tests: a wedged local ADB server must not start remote pairing."""
import io
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from companion_adb import bridge

CODE = "000101"
PAIR = "192.0.2.1:32101"
CONNECT = "192.0.2.1:32102"
PRIVATE_OUTPUT = "private daemon output"


class EndLoop(Exception):
    pass


class DaemonWaitTests(unittest.TestCase):
    def drive(self, *, strict, timeout=True, recover_at=None):
        state, calls, snapshots = {}, [], []
        elapse = [0]
        probes = [0]

        def adb(*args, timeout):
            calls.append(args[0])
            if args[0] == "devices":
                probes[0] += 1
                if probes[0] == 1:
                    if timeout_kind:
                        raise subprocess.TimeoutExpired(["adb", "devices"], 10)
                    return subprocess.CompletedProcess([], 1, PRIVATE_OUTPUT, "")
            elif args[0] == "pair":
                return subprocess.CompletedProcess([], 0, "Successfully paired [guid=adb-example]", "")
            return subprocess.CompletedProcess([], 0, "fixture stdout", "")

        def sleep(_seconds):
            snapshots.append(dict(state))
            if recover_at is None or len(snapshots) == 2:
                raise EndLoop
            elapse[0] = recover_at

        timeout_kind = timeout
        output = io.StringIO()
        with (
            patch.object(bridge, "_state", state),
            patch.object(bridge, "_pair_addrs", {}),
            patch.object(bridge, "_connect_addrs", {}),
            patch.object(bridge, "_adb", side_effect=adb),
            patch.object(bridge.time, "monotonic", side_effect=lambda: elapse[0]),
            patch.object(bridge.time, "sleep", side_effect=sleep),
            patch.object(bridge, "_selection", return_value=("", 0, False)),
            patch.object(bridge, "_save_selection", return_value=True) as saved,
            redirect_stdout(output),
            self.assertRaises(EndLoop),
        ):
            bridge._maintain(
                {"strict_device_selection": strict, "pair_request": 1,
                 "pair_code": CODE, "pair_address": PAIR, "connect_address": CONNECT}
            )

        self.assertEqual(snapshots[0]["connection_phase"], "waiting_for_adb_server")
        self.assertEqual(snapshots[0]["pairing_phase"], "waiting")
        self.assertFalse(snapshots[0]["connected"])
        self.assertIsNone(snapshots[0]["serial"])
        self.assertEqual(snapshots[0]["adb_server_phase"], "timeout" if timeout else "failed")
        self.assertNotIn(CODE, output.getvalue())
        self.assertNotIn(PRIVATE_OUTPUT, output.getvalue())
        return calls, snapshots, saved

    def test_server_wait_and_recovery_in_both_modes(self):
        for strict in (False, True):
            for timeout in (False, True):
                for recover in (False, True):
                    with self.subTest(strict=strict, timeout=timeout, recover=recover):
                        calls, snapshots, saved = self.drive(
                            strict=strict, timeout=timeout, recover_at=5 if recover else None
                        )
                        if recover:
                            self.assertEqual(calls[:4], ["version", "devices", "devices", "pair"])
                            self.assertNotEqual(
                                snapshots[-1].get("last_error"), bridge._ADB_SERVER_WAIT
                            )
                        else:
                            self.assertEqual(calls, ["version", "devices"])
                            if strict:
                                saved.assert_called_once_with("", 1, True)
                            else:
                                saved.assert_not_called()

    def test_daemon_recovery_does_not_replay_an_expired_pairing_code(self):
        for strict in (False, True):
            with self.subTest(strict=strict):
                calls, snapshots, _saved = self.drive(
                    strict=strict, recover_at=bridge._PAIR_WINDOW + 1
                )
                self.assertNotIn("pair", calls)
                # Device reconnect is still allowed after the daemon recovers.
                self.assertIn("connect", calls)
                self.assertEqual(snapshots[-1]["pairing_phase"], "expired")

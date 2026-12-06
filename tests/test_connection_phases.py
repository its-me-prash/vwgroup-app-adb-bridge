"""Offline regression tests for three independent ADB diagnostics."""
import io
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from companion_adb import bridge

CODE = "000101"
PAIR = "192.0.2.1:32101"
CONNECT = "192.0.2.1:32102"
DAEMON_TEXT = "private daemon output"


class EndLoop(Exception):
    """Stop the maintainer after one complete loop."""


def response(output="", *, code=0):
    return subprocess.CompletedProcess([], code, output, "")


class ConnectionPhaseTests(unittest.TestCase):
    def test_device_list_timeout_is_not_reported_as_no_devices(self):
        exc = subprocess.TimeoutExpired(["adb", "devices"], 10)
        state = {}
        with patch.object(bridge, "_state", state), patch.object(bridge, "_adb", side_effect=exc):
            self.assertIsNone(bridge._online_serial(set()))
        self.assertEqual(state["adb_server_phase"], "timeout")

    def test_failed_device_list_is_not_reported_as_ready(self):
        state = {}
        output = io.StringIO()
        with (
            patch.object(bridge, "_state", state),
            patch.object(bridge, "_adb", return_value=response(DAEMON_TEXT, code=1)),
            redirect_stdout(output),
        ):
            self.assertIsNone(bridge._online_serial(set()))
        self.assertEqual(state["adb_server_phase"], "failed")
        self.assertNotIn(DAEMON_TEXT, output.getvalue())

    def run_loop(self, *, pairing_result, connection_result, online_after="", include_pair=True):
        calls = []
        output = io.StringIO()
        state = {"last_error": ""}
        devices_calls = 0

        def adb(*args, timeout):
            nonlocal devices_calls
            calls.append((args, timeout))
            if args[0] == "version":
                return response("Android Debug Bridge version")
            if args[0] == "devices":
                devices_calls += 1
                return response(online_after if devices_calls > 1 else "List of devices attached\n")
            result = pairing_result if args[0] == "pair" else connection_result
            if isinstance(result, Exception):
                raise result
            return result

        opts = {"connect_address": CONNECT}
        if include_pair:
            opts.update(pair_address=PAIR, pair_code=CODE)
        with (
            patch.object(bridge, "_state", state),
            patch.object(bridge, "_selection", return_value=("", 0, False)),
            patch.object(bridge, "_save_selection", return_value=True),
            patch.object(bridge, "_pair_addrs", {}),
            patch.object(bridge, "_connect_addrs", {}),
            patch.object(bridge, "_adb", side_effect=adb),
            patch.object(bridge.time, "sleep", side_effect=EndLoop),
            redirect_stdout(output),
            self.assertRaises(EndLoop),
        ):
            bridge._maintain(opts)
        return state, calls, output.getvalue()

    def test_pairing_failure_retained_when_connect_also_fails(self):
        state, calls, log = self.run_loop(
            pairing_result=subprocess.TimeoutExpired(["adb", "pair", PAIR, CODE], 60),
            connection_result=subprocess.TimeoutExpired(["adb", "connect", CONNECT], 30),
        )
        self.assertEqual(state["adb_server_phase"], "ready")
        self.assertEqual(state["pairing_phase"], "timeout")
        self.assertEqual(state["connection_phase"], "timeout")
        self.assertEqual(state["last_error"], "pair: timed out after 60 seconds")
        self.assertFalse(state["connected"])
        self.assertNotIn(CODE, log)
        self.assertEqual([args[0] for args, _ in calls], ["version", "devices", "pair", "connect", "devices"])

    def test_pair_success_and_connection_failure_are_distinct(self):
        state, _, _ = self.run_loop(
            pairing_result=response("Successfully paired"),
            connection_result=response("failed to connect", code=1),
        )
        self.assertEqual(state["pairing_phase"], "paired")
        self.assertEqual(state["connection_phase"], "failed")
        self.assertTrue(state["paired"])
        self.assertFalse(state["connected"])

    def test_connect_message_alone_does_not_confirm_device(self):
        state, _, _ = self.run_loop(
            pairing_result=response(""),
            connection_result=response(f"connected to {CONNECT}"),
            include_pair=False,
        )
        self.assertEqual(state["pairing_phase"], "not_requested")
        self.assertEqual(state["connection_phase"], "awaiting_device")
        self.assertFalse(state["connected"])

    def test_confirmed_device_marks_connection_ready(self):
        state, _, _ = self.run_loop(
            pairing_result=response("Successfully paired"),
            connection_result=response(f"connected to {CONNECT}"),
            online_after=f"{CONNECT} device\n",
        )
        self.assertEqual(state["pairing_phase"], "paired")
        self.assertEqual(state["connection_phase"], "connected")
        self.assertTrue(state["connected"])
        self.assertEqual(state["last_error"], "")

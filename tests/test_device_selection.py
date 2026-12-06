"""Offline behavior checks for deliberate pairing and target-bound reconnect."""
import io
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from companion_adb import bridge

GUID = "adb-EXAMPLE-TEST"
PIN = "000101"
PAIR = "192.0.2.1:32101"
OTHER = "192.0.2.2:32102"
OLD = "192.0.2.1:32103"
NEW = "192.0.2.3:32104"
NAME = GUID + "." + bridge._ADB_CONNECT_TYPE


def response(output="", code=0):
    return subprocess.CompletedProcess([], code, output, "")


class StopLoop(Exception):
    pass


class SelectionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.enterContext(patch.object(bridge, "_SELECTION_PATH", Path(tmp.name) / "selection.json"))

    def drive(self, opts, *, pairs=None, connects=None, online="", end=1, pair_reply=None):
        now = 0
        calls = []
        output = io.StringIO()
        state = {"last_error": ""}
        online = [online] if isinstance(online, str) else list(online)

        def adb(*args, timeout):
            calls.append((now, args))
            if args[0] == "version":
                return response("ADB synthetic")
            if args[0] == "devices":
                return response(online.pop(0) if len(online) > 1 else online[0])
            return (pair_reply or response(f"Successfully paired [guid={GUID}]")) if args[0] == "pair" else response("failed", 1)

        def sleep(seconds):
            nonlocal now
            now += seconds
            if now >= end:
                raise StopLoop

        with (
            patch.object(bridge, "_state", state),
            patch.object(bridge, "_adb", side_effect=adb),
            patch.object(bridge, "_pair_addrs", pairs or {}),
            patch.object(bridge, "_connect_addrs", connects or {}),
            patch.object(bridge.time, "monotonic", side_effect=lambda: now),
            patch.object(bridge.time, "sleep", side_effect=sleep),
            redirect_stdout(output),
            self.assertRaises(StopLoop),
        ):
            bridge._maintain({"strict_device_selection": True, **opts})
        self.assertNotIn(PIN, output.getvalue())
        return state, [(t, a) for t, a in calls if a[0] in {"pair", "connect"}]

    def test_upgrade_uses_existing_discovery_without_repairing(self):
        opts = {"strict_device_selection": False}
        with patch.object(bridge, "_selection", side_effect=AssertionError("unexpected migration")):
            state, calls = self.drive(opts, connects={NAME: OLD}, online=f"{OLD} device")
        self.assertTrue(state["connected"])
        self.assertEqual(state["selection_phase"], "compatible")
        self.assertEqual(state["serial"], OLD)
        self.assertEqual(calls, [])
        self.assertFalse(bridge._SELECTION_PATH.exists())

    def test_existing_discovery_reconnects_after_cold_start_without_pin(self):
        opts = {"strict_device_selection": False}
        with patch.object(bridge, "_selection", side_effect=AssertionError("unexpected migration")):
            state, calls = self.drive(opts, connects={NAME: OLD}, online=["", f"{OLD} device"])
        self.assertTrue(state["connected"])
        self.assertEqual(state["serial"], OLD)
        self.assertEqual(calls, [(0, ("connect", OLD))])
        self.assertFalse(bridge._SELECTION_PATH.exists())

    def test_existing_manual_address_reconnects_without_strict_options(self):
        opts = {"strict_device_selection": False, "connect_address": OLD}
        state, calls = self.drive(opts, online=["", f"{OLD} device"])
        self.assertTrue(state["connected"])
        self.assertEqual(calls, [(0, ("connect", OLD))])

    def test_opt_out_ignores_existing_strict_binding_without_deleting_it(self):
        self.assertTrue(bridge._save_selection(GUID, 4, True))
        state, calls = self.drive(
            {"strict_device_selection": False, "connect_address": OLD},
            online=f"{OLD} device",
        )
        self.assertTrue(state["connected"])
        self.assertEqual(calls, [])
        self.assertEqual(bridge._selection(), (GUID, 4, True))

    def test_addon_defaults_to_compatible_mode(self):
        manifest = (Path(bridge.__file__).parent / "config.yaml").read_text(encoding="utf-8")
        options = manifest.split("\noptions:\n", 1)[1].split("\nschema:", 1)[0]
        self.assertIn("  strict_device_selection: false", options.splitlines())

    def test_missing_and_false_flags_select_existing_path(self):
        for opts in ({}, {"strict_device_selection": False}, {"strict_device_selection": "true"}):
            with (
                self.subTest(opts=opts),
                patch.object(bridge, "_state", {}),
                patch.object(bridge, "_maintain_compatible") as compat,
                patch.object(bridge, "_maintain_strict") as strict,
                redirect_stdout(io.StringIO()),
            ):
                bridge._maintain(opts)
                compat.assert_called_once_with(opts)
                strict.assert_not_called()

    def test_explicit_pairing_port_takes_priority_and_request_cannot_replay(self):
        opts = {"pair_code": PIN, "pair_request": 1, "pair_address": PAIR}
        state, calls = self.drive(opts, pairs={"other": OTHER}, connects={NAME: OLD})
        self.assertEqual(calls, [(0, ("pair", PAIR, PIN)), (0, ("connect", OLD))])
        self.assertEqual(bridge._selection(), (GUID, 1, True))
        self.assertNotIn(PIN, bridge._SELECTION_PATH.read_text())
        state, calls = self.drive(opts, pairs={"other": OTHER}, connects={NAME: NEW})
        self.assertEqual(calls, [(0, ("connect", NEW))])
        self.assertEqual(state["pairing_phase"], "needs_fresh_request")

    def test_ambiguous_pairing_never_sends_pin_and_expires(self):
        state, calls = self.drive(
            {"pair_code": PIN}, pairs={"device one": PAIR, "device two": OTHER}, end=100,
        )
        self.assertEqual(state["pairing_phase"], "expired")
        self.assertEqual(calls, [])

    def test_unrelated_online_device_never_used_with_or_without_binding(self):
        state, calls = self.drive({}, connects={"unrelated": OTHER}, online=f"{OTHER} device")
        self.assertFalse(state["connected"])
        self.assertEqual(calls, [])
        self.assertTrue(bridge._save_selection(GUID, 0, True))
        state, calls = self.drive({"connect_address": OTHER}, connects={"other": OTHER}, online=f"{OTHER} device")
        self.assertFalse(state["connected"])
        self.assertEqual(calls, [])

    def test_address_rotates_and_nonmatching_instance_is_ignored(self):
        self.assertTrue(bridge._save_selection(GUID, 0, True))
        state, calls = self.drive(
            {"connect_address": OLD},
            connects={NAME: NEW, NAME.replace(GUID, GUID + "fake"): OTHER},
            online=f"{NEW} device",
        )
        self.assertTrue(state["connected"])
        self.assertEqual(state["serial"], NEW)
        self.assertEqual(calls, [])

    def test_native_mdns_transport_and_manual_migration(self):
        state, _ = self.drive({"connect_address": OLD}, online=f"{OLD} device")
        self.assertEqual(state["selection_phase"], "manual")
        self.assertTrue(bridge._save_selection(GUID, 0, True))
        serial = NAME.removesuffix(".local.")
        state, calls = self.drive({}, online=f"{serial} device")
        self.assertTrue(state["connected"])
        self.assertEqual(calls, [])

    def test_ambiguous_selected_endpoint_is_not_connected(self):
        self.assertTrue(bridge._save_selection(GUID, 0, True))
        state, calls = self.drive({}, connects={NAME: NEW, NAME.lower(): OLD}, online=f"{OLD} device")
        self.assertEqual(state["selection_phase"], "ambiguous")
        self.assertEqual(calls, [])

    def test_backoff_is_bounded_and_does_not_repeat_pairing(self):
        state, calls = self.drive(
            {"pair_code": PIN, "pair_address": PAIR}, connects={NAME: NEW}, end=200,
        )
        self.assertEqual([t for t, a in calls if a[0] == "pair"], [0])
        self.assertEqual([t for t, a in calls if a[0] == "connect"], [0, 5, 15, 35, 75, 135, 195])
        self.assertFalse(state["connected"])

    def test_cannot_pair_when_consumption_cannot_be_saved(self):
        with patch.object(bridge, "_save_selection", return_value=False):
            state, calls = self.drive({"pair_code": PIN, "pair_address": PAIR})
        self.assertEqual(state["pairing_phase"], "state_unavailable")
        self.assertEqual(calls, [])

    def test_legacy_pin_skipped_while_online_does_not_rearm_after_restart(self):
        opts = {"pair_code": PIN, "pair_address": PAIR, "connect_address": OLD}
        state, calls = self.drive(opts, online=f"{OLD} device")
        self.assertTrue(state["connected"])
        self.assertEqual(calls, [])
        state, calls = self.drive(opts)
        self.assertEqual(state["pairing_phase"], "needs_fresh_request")
        self.assertEqual(calls, [(0, ("connect", OLD))])

    def test_expired_request_is_consumed_before_any_attempt(self):
        opts = {"pair_code": PIN, "pair_request": 3}
        state, calls = self.drive(opts, end=100)
        self.assertEqual(state["pairing_phase"], "expired")
        self.assertEqual(bridge._selection(), ("", 3, True))
        state, calls = self.drive(opts, pairs={"device one": PAIR})
        self.assertEqual(calls, [])
        self.assertEqual(state["pairing_phase"], "needs_fresh_request")

    def test_repair_without_guid_preserves_old_binding(self):
        self.assertTrue(bridge._save_selection(GUID, 0, True))
        state, _ = self.drive(
            {"pair_code": PIN, "pair_request": 1, "pair_address": PAIR},
            pair_reply=response("Successfully paired"),
        )
        self.assertEqual(state["pairing_phase"], "paired_identity_unavailable")
        self.assertEqual(bridge._selection(), (GUID, 1, True))

    def test_native_alias_preferred_over_duplicate_numeric_transport(self):
        self.assertTrue(bridge._save_selection(GUID, 0, True))
        alias = NAME.removesuffix(".local.")
        state, calls = self.drive(
            {}, connects={NAME: NEW}, online=f"{NEW} device\n{alias} device",
        )
        self.assertEqual(state["serial"], alias)
        self.assertEqual(calls, [])

    def test_pair_result_ignores_invalid_guid_and_nonzero_success(self):
        for output, code, expected in (
            ("Successfully paired [guid=bad/path]", 0, (True, "")),
            ("Successfully paired [guid=fake]", 1, (False, "")),
        ):
            with (
                patch.object(bridge, "_adb", return_value=response(output, code)),
                patch.object(bridge, "_state", {}),
                redirect_stdout(io.StringIO()),
            ):
                self.assertEqual(bridge._pair_strict(PAIR, PIN), expected)

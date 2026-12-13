"""POST /pair starts a pairing without a restart, with the same token rules as /shell."""
import io
import json
import socket
import threading
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from companion_adb import bridge

CODE = "482913"


class PairEndpointTests(unittest.TestCase):
    def start(self, *, token=b"s3cret-token", mode="compatible", connected=False):
        server = bridge.ThreadingHTTPServer(("127.0.0.1", 0), bridge._Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.log = io.StringIO()
        state = dict(bridge._state, connected=connected)
        for item in (
            patch.object(bridge, "_api_token", token),
            patch.object(bridge, "_mode", mode),
            patch.object(bridge, "_state", state),
            patch.object(bridge, "_pair_request", None),
            redirect_stdout(self.log),
        ):
            item.__enter__()
            self.addCleanup(item.__exit__, None, None, None)
        return server.server_address[1]

    def post(self, port, body, token=b"s3cret-token"):
        raw = body if isinstance(body, bytes) else json.dumps(body).encode()
        head = b"POST /pair HTTP/1.1\r\nHost: x\r\nContent-Length: %d\r\n" % len(raw)
        if token is not None:
            head += b"X-Token: " + token + b"\r\n"
        with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
            conn.sendall(head + b"\r\n" + raw)
            reply = b""
            while chunk := conn.recv(4096):
                reply += chunk
        status = int(reply.split(b" ")[1])
        payload = json.loads(reply.split(b"\r\n\r\n", 1)[1] or b"{}")
        return status, payload

    def test_valid_request_is_queued_for_the_loop(self):
        port = self.start()
        status, payload = self.post(port, {"code": CODE, "address": "192.0.2.7:37123"})
        self.assertEqual((status, payload), (202, {"pairing_phase": "waiting"}))
        self.assertEqual(bridge._pair_request, (CODE, "192.0.2.7:37123"))
        self.assertNotIn(CODE, self.log.getvalue())

    def test_address_is_optional(self):
        port = self.start()
        self.assertEqual(self.post(port, {"code": CODE})[0], 202)
        self.assertEqual(bridge._pair_request, (CODE, ""))

    def test_wrong_or_missing_token_is_refused(self):
        port = self.start()
        self.assertEqual(self.post(port, {"code": CODE}, token=b"nope")[0], 403)
        self.assertEqual(self.post(port, {"code": CODE}, token=None)[0], 403)
        self.assertIsNone(bridge._pair_request)

    def test_blank_token_does_not_allow_pairing_from_the_network(self):
        port = self.start(token=b"")
        status, payload = self.post(port, {"code": CODE}, token=None)
        self.assertEqual(status, 403)
        self.assertIn("api_token", payload["error"])
        self.assertIsNone(bridge._pair_request)

    def test_unreadable_options_refuse(self):
        port = self.start(token=None)
        self.assertEqual(self.post(port, {"code": CODE})[0], 500)

    def test_malformed_input_is_rejected_without_echoing_it(self):
        port = self.start()
        for body in (
            b"{not json",
            [CODE],
            {"code": "12345"},
            {"code": "1234567"},
            {"code": 482913},
            {"code": CODE, "address": "phone.local:1"},
            {"code": CODE, "address": "192.0.2.7"},
            {"code": CODE, "address": "192.0.2.7:99999"},
            {"code": CODE, "address": "-o:1"},
            {"code": CODE, "extra": 1},
        ):
            with self.subTest(body=body):
                status, payload = self.post(port, body)
                self.assertEqual(status, 400)
                self.assertNotIn(CODE, json.dumps(payload))
        self.assertIsNone(bridge._pair_request)
        self.assertNotIn(CODE, self.log.getvalue())

    def test_oversized_body_is_rejected(self):
        port = self.start()
        self.assertEqual(self.post(port, b"x" * 2048)[0], 413)

    def test_negative_length_is_rejected(self):
        port = self.start()
        head = b"POST /pair HTTP/1.1\r\nHost: x\r\nContent-Length: -1\r\nX-Token: s3cret-token\r\n\r\n"
        with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
            conn.sendall(head)
            self.assertIn(b" 413 ", conn.recv(64))

    def test_strict_mode_keeps_its_owner_controlled_request_counter(self):
        port = self.start(mode="strict")
        self.assertEqual(self.post(port, {"code": CODE})[0], 409)
        self.assertIsNone(bridge._pair_request)

    def test_connected_phone_is_not_paired_again(self):
        port = self.start(connected=True)
        self.assertEqual(self.post(port, {"code": CODE})[0], 409)


class _Stop(BaseException):
    """Ends the maintain loop from inside a patched call."""


ASKED = "192.0.2.7:37123"
OTHER = "192.0.2.66:4444"


class CompatibleLoopTests(unittest.TestCase):
    def run_loop(self, *, opts=None, discovered=None, script=None, pair_ok=False, passes=6):
        """Run the real loop on a fake clock. script maps a pass number to a callable."""
        calls, phases, now = [], [], [0.0]
        state = dict(bridge._state)

        def fake_pair(addr, code):
            calls.append((now[0], addr, code))
            if not pair_ok:
                state["last_error"] = "pair: failed"
            return pair_ok

        def fake_sleep(seconds):
            phases.append(state.get("pairing_phase"))
            now[0] += seconds
            action = (script or {}).get(len(phases))
            if action:
                action()
            if len(phases) >= passes:
                raise _Stop

        base = {"pair_code": "", "pair_address": "", "connect_address": ""}
        with (
            patch.object(bridge, "_adb", side_effect=OSError),
            patch.object(bridge, "_online_serial", return_value=None),
            patch.object(bridge, "_waiting_for_adb_server", return_value=False),
            patch.object(bridge, "_connect", return_value=False),
            patch.object(bridge, "_pair", side_effect=fake_pair),
            patch.object(bridge, "_pair_addrs", dict(discovered or {})),
            patch.object(bridge, "_state", state),
            patch.object(bridge, "_pair_request", None),
            patch.object(bridge.time, "monotonic", side_effect=lambda: now[0]),
            patch.object(bridge.time, "sleep", side_effect=fake_sleep),
            redirect_stdout(io.StringIO()),
            self.assertRaises(_Stop),
        ):
            bridge._maintain_compatible({**base, **(opts or {})})
        return calls, phases

    @staticmethod
    def submit(address=ASKED, code=CODE):
        return lambda: bridge._submit_pair_request(code, address)

    def test_next_pass_pairs_with_the_requested_code(self):
        calls, _ = self.run_loop(script={1: self.submit()}, passes=2)
        self.assertEqual([c[1:] for c in calls], [(ASKED, CODE)])

    def test_named_address_is_the_only_target(self):
        calls, _ = self.run_loop(discovered={"other": OTHER}, script={1: self.submit()}, passes=2)
        self.assertEqual([c[1] for c in calls], [ASKED])

    def test_without_address_a_single_endpoint_is_used(self):
        calls, _ = self.run_loop(discovered={"one": OTHER}, script={1: self.submit("")}, passes=2)
        self.assertEqual([c[1:] for c in calls], [(OTHER, CODE)])

    def test_without_address_two_endpoints_are_ambiguous(self):
        calls, phases = self.run_loop(
            opts={"pair_address": ASKED}, discovered={"other": OTHER},
            script={1: self.submit("")}, passes=3,
        )
        self.assertEqual(calls, [])
        self.assertEqual(phases[-1], "ambiguous")

    def test_code_expires_after_the_window(self):
        late = {"late": OTHER}

        def endpoint_appears():
            bridge._pair_addrs.update(late)

        calls, phases = self.run_loop(
            script={1: self.submit(""), 20: endpoint_appears}, passes=23,
        )
        self.assertEqual(calls, [])
        self.assertEqual(phases[-1], "expired")

    def test_retry_with_a_new_code_reaches_an_address_already_tried(self):
        calls, _ = self.run_loop(
            opts={"pair_code": "999888", "pair_address": ASKED},
            script={1: self.submit(ASKED, "111222")}, passes=3,
        )
        self.assertEqual([c[1:] for c in calls], [(ASKED, "999888"), (ASKED, "111222")])

    def test_paired_but_not_connected_can_pair_again(self):
        calls, _ = self.run_loop(
            opts={"pair_code": "999888", "pair_address": ASKED}, pair_ok=True,
            script={1: self.submit(ASKED, "111222")}, passes=3,
        )
        self.assertEqual([c[2] for c in calls], ["999888", "111222"])

    def test_late_request_gets_its_own_window(self):
        # Submitted at t=100 s, after the startup window has passed.
        calls, _ = self.run_loop(script={18: self.submit()}, passes=19)
        self.assertEqual([c[1:] for c in calls], [(ASKED, CODE)])

    def test_success_stops_further_attempts(self):
        calls, _ = self.run_loop(script={1: self.submit()}, pair_ok=True, passes=4)
        self.assertEqual(len(calls), 1)


class HealthResetTests(unittest.TestCase):
    def test_previous_result_is_cleared_when_a_request_is_accepted(self):
        state = dict(bridge._state, paired=True, pairing_phase="paired", last_error="pair: old")
        with (
            patch.object(bridge, "_state", state),
            patch.object(bridge, "_pair_request", None),
            redirect_stdout(io.StringIO()),
        ):
            bridge._submit_pair_request(CODE, "")
            snapshot = dict(bridge._state)
        self.assertEqual(
            (snapshot["paired"], snapshot["pairing_phase"], snapshot["last_error"]),
            (False, "waiting", ""),
        )


if __name__ == "__main__":
    unittest.main()

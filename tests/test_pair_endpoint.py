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

    def test_strict_mode_keeps_its_owner_controlled_request_counter(self):
        port = self.start(mode="strict")
        self.assertEqual(self.post(port, {"code": CODE})[0], 409)
        self.assertIsNone(bridge._pair_request)

    def test_connected_phone_is_not_paired_again(self):
        port = self.start(connected=True)
        self.assertEqual(self.post(port, {"code": CODE})[0], 409)


class _Stop(BaseException):
    """Ends the maintain thread from inside a patched call."""


class CompatibleLoopTests(unittest.TestCase):
    def test_next_pass_pairs_with_the_requested_code(self):
        calls, sleeps = [], []

        def fake_pair(addr, code):
            calls.append((addr, code))
            raise _Stop

        def fake_sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 1:
                # The request arrives while the loop sleeps its keepalive.
                bridge._submit_pair_request(CODE, "192.0.2.7:37123")
            elif len(sleeps) > 3:
                raise _Stop

        with (
            patch.object(bridge, "_adb", side_effect=OSError),
            patch.object(bridge, "_online_serial", return_value=None),
            patch.object(bridge, "_waiting_for_adb_server", return_value=False),
            patch.object(bridge, "_candidates", side_effect=lambda store, fb: [fb] if fb else []),
            patch.object(bridge, "_connect", return_value=False),
            patch.object(bridge, "_pair", side_effect=fake_pair),
            patch.object(bridge, "_state", dict(bridge._state)),
            patch.object(bridge, "_pair_request", None),
            patch.object(bridge.time, "sleep", side_effect=fake_sleep),
            redirect_stdout(io.StringIO()),
            self.assertRaises(_Stop),
        ):
            bridge._maintain_compatible({"pair_code": "", "pair_address": "", "connect_address": ""})
        self.assertEqual(sleeps, [15])
        self.assertEqual(calls, [("192.0.2.7:37123", CODE)])


if __name__ == "__main__":
    unittest.main()

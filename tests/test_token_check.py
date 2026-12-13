"""The /shell token check is constant-time, fails closed and reports an open API."""
import io
import json
import socket
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from companion_adb import bridge


class _Headers(dict):
    def get(self, key, default=None):
        return super().get(key, default)


def auth_ok(token_state, sent=None):
    handler = bridge._Handler.__new__(bridge._Handler)
    handler.headers = _Headers({} if sent is None else {"X-Token": sent})
    if isinstance(token_state, str):
        token_state = token_state.encode("utf-8")
    with patch.object(bridge, "_api_token", token_state):
        return handler._auth_ok()


class TokenCheckTests(unittest.TestCase):
    def test_matching_token_is_accepted(self):
        self.assertTrue(auth_ok("s3cret-token", "s3cret-token"))

    def test_wrong_or_missing_token_is_rejected(self):
        self.assertFalse(auth_ok("s3cret-token", "s3cret-tokeN"))
        self.assertFalse(auth_ok("s3cret-token", ""))
        self.assertFalse(auth_ok("s3cret-token"))

    def test_wrong_non_ascii_header_is_rejected_without_an_exception(self):
        self.assertFalse(auth_ok("s3cret-token", "s3cret-tökén"))

    def test_comparison_is_constant_time(self):
        with patch.object(bridge.hmac, "compare_digest", return_value=True) as cmp:
            self.assertTrue(auth_ok("s3cret-token", "anything"))
        cmp.assert_called_once()

    def test_blank_token_keeps_the_api_open_as_before(self):
        self.assertTrue(auth_ok("", None))

    def test_unreadable_options_fail_closed(self):
        self.assertFalse(auth_ok(None, None))
        self.assertFalse(auth_ok(None, ""))


class TokenLoadTests(unittest.TestCase):
    def load(self, content):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "options.json"
            if content is not None:
                path.write_text(content, encoding="utf-8")
            output = io.StringIO()
            with (
                patch.object(bridge, "_OPTIONS_PATH", str(path)),
                patch.object(bridge, "_state", {}),
                redirect_stdout(output),
            ):
                token = bridge._load_api_token()
                status = dict(bridge._state)
        return token, output.getvalue(), status

    def test_configured_token_is_loaded_and_never_logged(self):
        token, output, status = self.load(json.dumps({"api_token": "s3cret-token"}))
        self.assertEqual(token, b"s3cret-token")
        self.assertNotIn("s3cret-token", output)
        self.assertNotIn("s3cret-token", json.dumps(status))
        self.assertIs(status["token_required"], True)

    def test_blank_token_is_reported(self):
        token, output, status = self.load(json.dumps({"api_token": ""}))
        self.assertEqual(token, b"")
        self.assertIn("api_token: not set", output)
        self.assertIs(status["token_required"], False)

    def test_missing_or_broken_options_close_the_api(self):
        for content in (None, "{not json", json.dumps(["list"]), '{"api_token": "\\ud800"}'):
            with self.subTest(content=content):
                token, output, status = self.load(content)
                self.assertIsNone(token)
                self.assertIn("api_token: options unreadable", output)
                self.assertIs(status["token_required"], True)


class LiveServerTests(unittest.TestCase):
    """Real HTTP parsing: what the integration sends, not a str passed in."""

    def start(self, options):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "options.json"
        if options is not None:
            path.write_text(json.dumps(options), encoding="utf-8")
        servers = []

        class _Server(bridge.ThreadingHTTPServer):
            def __init__(self, _addr, handler):
                super().__init__(("127.0.0.1", 0), handler)
                servers.append(self)

            def serve_forever(self, *_a, **_k):
                threading.Thread(target=super().serve_forever, daemon=True).start()

        patches = [
            patch.object(bridge, "_OPTIONS_PATH", str(path)),
            patch.object(bridge, "ThreadingHTTPServer", _Server),
            patch.object(bridge, "_start_discovery", lambda: None),
            patch.object(bridge, "_maintain", lambda _opts: None),
            patch.object(bridge, "_api_token", b"unset"),
            patch.object(bridge, "_state", dict(bridge._state)),
            redirect_stdout(io.StringIO()),
        ]
        for item in patches:
            item.__enter__()
            self.addCleanup(item.__exit__, None, None, None)
        bridge.main()  # real wiring of the loaded token
        server = servers[0]
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server.server_address[1]

    def post(self, port, token_bytes):
        with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
            head = b"POST /shell HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\n"
            if token_bytes is not None:
                head += b"X-Token: " + token_bytes + b"\r\n"
            conn.sendall(head + b"\r\necho")
            status = conn.recv(64).split(b" ")[1]
        return int(status)

    def test_main_loads_the_token_and_accepts_utf8_header_bytes(self):
        port = self.start({"api_token": "Passwört-1"})
        # 503 means auth passed and only the phone is missing.
        self.assertEqual(self.post(port, "Passwört-1".encode("utf-8")), 503)
        self.assertEqual(self.post(port, b"Passw\xf6rt-1"), 403)
        self.assertEqual(self.post(port, None), 403)

    def test_blank_token_stays_open_through_main(self):
        port = self.start({"api_token": ""})
        self.assertEqual(self.post(port, None), 503)

    def test_unreadable_options_get_their_own_answer(self):
        port = self.start(None)
        self.assertEqual(self.post(port, b"anything"), 500)


if __name__ == "__main__":
    unittest.main()

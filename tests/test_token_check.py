"""The /shell token check is constant-time, fails closed and reports an open API."""
import io
import json
import tempfile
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
    with patch.object(bridge, "_api_token", token_state):
        return handler._auth_ok()


class TokenCheckTests(unittest.TestCase):
    def test_matching_token_is_accepted(self):
        self.assertTrue(auth_ok("s3cret-token", "s3cret-token"))

    def test_wrong_or_missing_token_is_rejected(self):
        self.assertFalse(auth_ok("s3cret-token", "s3cret-tokeN"))
        self.assertFalse(auth_ok("s3cret-token", ""))
        self.assertFalse(auth_ok("s3cret-token"))

    def test_non_ascii_header_is_rejected_without_an_exception(self):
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
        self.assertEqual(token, "s3cret-token")
        self.assertNotIn("s3cret-token", output)
        self.assertNotIn("s3cret-token", json.dumps(status))
        self.assertIs(status["token_required"], True)

    def test_blank_token_is_reported(self):
        token, output, status = self.load(json.dumps({"api_token": ""}))
        self.assertEqual(token, "")
        self.assertIn("api_token: not set", output)
        self.assertIs(status["token_required"], False)

    def test_missing_or_broken_options_close_the_api(self):
        for content in (None, "{not json", json.dumps(["list"])):
            with self.subTest(content=content):
                token, output, status = self.load(content)
                self.assertIsNone(token)
                self.assertIn("api_token: options unreadable", output)
                self.assertIs(status["token_required"], True)


if __name__ == "__main__":
    unittest.main()

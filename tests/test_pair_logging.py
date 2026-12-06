"""Pairing failures must not disclose a code in the log or health response."""
import io
import subprocess
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch

from companion_adb import bridge


class PairLoggingTests(unittest.TestCase):
    def setUp(self):
        self.code = "000101"
        self.endpoint = "192.0.2.1:12345"

    def run_pair(self, *, result=None, error=None):
        output = io.StringIO()
        with (
            patch.object(bridge, "_adb", return_value=result, side_effect=error),
            patch.object(bridge, "_state", {}),
            redirect_stdout(output),
        ):
            paired, _ = bridge._pair(self.endpoint, self.code)
            status = dict(bridge._state)
        return paired, output.getvalue(), status

    def assert_private(self, output, status):
        self.assertNotIn(self.code, output)
        self.assertNotIn(self.code, status["last_error"])

    def test_timeout_keeps_a_useful_error_without_the_command(self):
        err = subprocess.TimeoutExpired(["adb", "pair", self.endpoint, self.code], 60)
        paired, output, status = self.run_pair(error=err)
        self.assertFalse(paired)
        self.assert_private(output, status)
        self.assertIn("timed out after 60 seconds", output)
        self.assertIn("timed out after 60 seconds", status["last_error"])

    def test_other_exceptions_do_not_print_their_payload(self):
        paired, output, status = self.run_pair(error=OSError(f"synthetic {self.code}"))
        self.assertFalse(paired)
        self.assert_private(output, status)
        self.assertIn("OSError", status["last_error"])

    def test_failed_adb_output_with_repeated_code_is_redacted(self):
        args = ["adb", "pair", self.endpoint, self.code]
        result = subprocess.CompletedProcess(args, 1, f"Rejected: {self.code}", f"Code: {self.code}")
        paired, output, status = self.run_pair(result=result)
        self.assertFalse(paired)
        self.assert_private(output, status)
        self.assertIn("Rejected: [redacted]", status["last_error"])

    def test_success_is_unchanged(self):
        args = ["adb", "pair", self.endpoint, self.code]
        result = subprocess.CompletedProcess(args, 0, "Successfully paired", "")
        paired, output, status = self.run_pair(result=result)
        self.assertTrue(paired)
        self.assertTrue(status["paired"])
        self.assertEqual(status["last_error"], "")
        self.assertIn("paired OK", output)
        self.assert_private(output, status)

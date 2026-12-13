"""Offline startup contract: bound ADB startup and keep initial failure nonfatal."""
import os
from pathlib import Path
import subprocess
import unittest

RUN_SH = Path(__file__).resolve().parents[1] / "companion_adb" / "run.sh"
STUBS = r"""
mkdir() { [[ "$*" == "-p /data/.android" ]]; }
adb() {
    [[ "$*" == "start-server" ]] || return 88
    printf '%s\n' 'adb diagnostic payload must stay quiet' >&2
    return "$ADB_EXIT"
}
timeout() {
    if [[ "$*" == "2 bash -c : </dev/tcp/127.0.0.1/5037" ]]; then
        printf '%s\n' probe-5037 >&3
        return "$PROBE_EXIT"
    fi
    [[ "$*" == "-k 2 10 adb start-server" ]] || return 89
    printf '%s\n' timeout-used >&3
    shift 3
    if [[ -n "$TIMEOUT_EXIT" ]]; then
        return "$TIMEOUT_EXIT"
    fi
    "$@"
}
python3() {
    [[ "$*" == "/bridge.py" && "$HOME" == "/data" && "$ADB_MDNS_AUTO_CONNECT" == "1" ]] || return 90
    [[ "$ADB_SERVER_SOCKET" == "localfilesystem:/tmp/adb-server.sock" ]] || return 92
    printf '%s\n' bridge-started
}
exec() { "$@"; }
"""


class StartupTests(unittest.TestCase):
    def assert_startup(self, *, code=0, timed="", diagnostic=None, probe="1"):
        env = dict(os.environ, ADB_EXIT=str(code), TIMEOUT_EXIT=timed, PROBE_EXIT=probe)
        env.pop("ADB_SERVER_SOCKET", None)
        proc = subprocess.run(
            ["bash", "-s"],
            input="exec 3>&1\n" + STUBS + RUN_SH.read_text(encoding="utf-8"),
            env=env,
            text=True,
            capture_output=True,
            timeout=3,
            check=True,
        )
        self.assertEqual(
            proc.stdout.splitlines(),
            ["probe-5037", "timeout-used", "bridge-started"],
        )
        self.assertNotIn("diagnostic payload", proc.stderr)
        if diagnostic is None:
            self.assertEqual(proc.stderr, "")
        else:
            self.assertIn(diagnostic, proc.stderr)

    def test_server_starts_with_a_bound(self):
        self.assert_startup()

    def test_server_failure_is_nonfatal_and_logs_only_status(self):
        self.assert_startup(code=42, diagnostic="failed (exit 42); continuing")

    def test_server_timeout_is_nonfatal_for_gnu_and_busybox_statuses(self):
        for status in ("124", "137", "143"):
            with self.subTest(status=status):
                self.assert_startup(timed=status, diagnostic="timed out or was interrupted")

    def test_listener_on_default_port_is_named(self):
        # #2: a listener on 5037 stalled every adb call in the shared host network.
        for status in ("0", "124", "137", "143"):  # accepted, or stalled until killed
            with self.subTest(status=status):
                self.assert_startup(probe=status, diagnostic="uses the default ADB port 5037")

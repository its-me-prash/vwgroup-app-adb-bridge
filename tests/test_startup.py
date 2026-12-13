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
    if [[ "$1 $2 $3" == "2 bash -c" ]]; then
        [[ "$4" =~ ^:\ \</dev/tcp/127\.0\.0\.1/([0-9]+)$ ]] || return 91
        printf 'probe-%s\n' "${BASH_REMATCH[1]}" >&3
        [[ " $PORTS_IN_USE " == *" ${BASH_REMATCH[1]} "* ]]
        return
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
    [[ "$ANDROID_ADB_SERVER_PORT" == "5039" ]] || return 92
    printf '%s\n' bridge-started
}
exec() { "$@"; }
"""


class StartupTests(unittest.TestCase):
    def assert_startup(self, *, code=0, timed="", diagnostic=None, busy=""):
        env = dict(os.environ, ADB_EXIT=str(code), TIMEOUT_EXIT=timed, PORTS_IN_USE=busy)
        env.pop("ANDROID_ADB_SERVER_PORT", None)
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
            ["probe-5037", "probe-5039", "timeout-used", "bridge-started"],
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

    def test_foreign_default_port_is_named_and_avoided(self):
        # #2: a listener on 5037 stalled every adb call in the shared host network.
        self.assert_startup(busy="5037", diagnostic="default port 5037 is in use by another service")

    def test_busy_private_port_is_reported(self):
        self.assert_startup(busy="5039", diagnostic="private port 5039 is already in use")

"""Keep the Home Assistant app version and both release histories aligned."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class ReleaseMetadataTests(unittest.TestCase):
    def test_changelog_copies_agree(self):
        self.assertEqual(
            (ROOT / "CHANGELOG.md").read_bytes(),
            (ROOT / "companion_adb/CHANGELOG.md").read_bytes(),
        )

    def test_version_matches_latest_dated_release(self):
        config = (ROOT / "companion_adb/config.yaml").read_text(encoding="utf-8")
        changelog = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
        version = re.findall(r'^version: "([^"]+)"\s*$', config, re.MULTILINE)
        releases = re.findall(
            r"^## \[([^\]]+)\] - \d{4}-\d{2}-\d{2}\s*$", changelog, re.MULTILINE,
        )
        self.assertEqual(len(version), 1)
        self.assertTrue(releases, "No dated changelog section found")
        self.assertEqual(len(set(releases)), len(releases), "Duplicate release heading")
        self.assertEqual(version[0], releases[0])

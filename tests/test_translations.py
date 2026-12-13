"""Every add-on option has an English and German label plus help text."""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CONFIG = ROOT / "companion_adb/config.yaml"
TRANSLATIONS = ROOT / "companion_adb/translations"
LANGUAGES = ("en", "de")


def config_option_keys():
    """Keys of the schema block: Supervisor builds the settings form from it."""
    keys, inside = [], False
    for line in CONFIG.read_text(encoding="utf-8").splitlines():
        if line.startswith("schema:"):
            inside = True
        elif inside and re.match(r"^\S", line):
            break
        elif inside:
            match = re.match(r"^  ([A-Za-z_][\w]*):", line)
            if match:
                keys.append(match.group(1))
    return keys


def parse_translation(path):
    """Parse the simple two-level layout used by the translation files."""
    result, option, inside = {}, None, False
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith("configuration:"):
            inside = True
            continue
        if not inside:
            continue
        match = re.match(r"^  ([A-Za-z_]\w*):\s*$", line)
        if match:
            option = match.group(1)
            result[option] = {}
            continue
        match = re.match(r'^    (name|description): "(.*)"\s*$', line)
        if match and option:
            result[option][match.group(1)] = match.group(2)
            continue
        raise AssertionError(f"Unexpected line in {path.name}: {line!r}")
    return result


class TranslationTests(unittest.TestCase):
    def test_option_keys_found(self):
        self.assertTrue(config_option_keys())

    def test_files_cover_every_option(self):
        expected = config_option_keys()
        for lang in LANGUAGES:
            path = TRANSLATIONS / f"{lang}.yaml"
            self.assertTrue(path.is_file(), f"{path} missing")
            parsed = parse_translation(path)
            self.assertEqual(sorted(parsed), sorted(expected), lang)
            for key, fields in parsed.items():
                self.assertEqual(sorted(fields), ["description", "name"], (lang, key))
                self.assertTrue(fields["name"].strip(), (lang, key))
                self.assertTrue(fields["description"].strip(), (lang, key))

    def test_german_has_no_eszett(self):
        text = (TRANSLATIONS / "de.yaml").read_text(encoding="utf-8")
        self.assertNotIn("ß", text)

    def test_translations_load_with_yaml_when_available(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("yaml not installed")
        for lang in LANGUAGES:
            data = yaml.safe_load((TRANSLATIONS / f"{lang}.yaml").read_text(encoding="utf-8"))
            self.assertEqual(sorted(data["configuration"]), sorted(config_option_keys()))

    def test_token_is_password_and_boot_stays_manual(self):
        config = CONFIG.read_text(encoding="utf-8")
        self.assertRegex(config, r'(?m)^  api_token: "password\?"\s*$')
        self.assertRegex(config, r"(?m)^boot: manual\s*$")


if __name__ == "__main__":
    unittest.main()

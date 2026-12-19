import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from app_profiles import ProfileStore, validate


class ProfileTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "app-profiles.json"
        self.store = ProfileStore(self.path)

    def test_round_trip(self):
        self.assertEqual(self.store.load(), {})
        apps = {"Éditeur": '"C:\\Program Files\\Editor.exe" --test'}
        self.store.save(apps)
        self.assertEqual(ProfileStore(self.path).load(), apps)

    def test_invalid_profiles_are_not_rewritten(self):
        self.path.write_text(json.dumps({"X": 1}), encoding="utf-8")
        with self.assertRaises(ValueError):
            self.store.load()
        self.assertEqual(self.path.read_text(), '{"X": 1}')

    def test_atomic_save_preserves_previous_data_on_failure(self):
        self.store.save({"App": "first.exe"})
        with patch("app_profiles.os.replace", side_effect=OSError("locked")):
            with self.assertRaises(OSError):
                self.store.save({"App": "second.exe"})
        self.assertEqual(self.store.load(), {"App": "first.exe"})
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_duplicate_names(self):
        with self.assertRaises(ValueError):
            self.store.save({"App": "a.exe", "APP": "b.exe"})

    def test_invalid_command(self):
        for command in ('""', '"missing', "two\nlines", " "):
            with self.subTest(command=command), self.assertRaises(ValueError):
                validate("App", command)

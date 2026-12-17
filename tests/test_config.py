import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config import load, resolve_config_path, save


class ConfigTests(unittest.TestCase):
    def write(self, text):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "config.json"
        path.write_text(text, encoding="utf-8")
        return path

    def test_upstream_is_opt_in(self):
        config = load(self.write("{}"))
        self.assertEqual(config["upstream_socks5"], "")
        self.assertEqual(config["warp_proxy_port"], 40000)

    def test_warp_proxy_port(self):
        self.assertEqual(load(self.write('{"warp_proxy_port": 40001}'))["warp_proxy_port"], 40001)
        for value in (0, 65536, "40000", None, True):
            with self.subTest(value=value):
                path = self.write(json.dumps({"warp_proxy_port": value}))
                with self.assertRaises(ValueError):
                    load(path)

    def test_valid_upstream(self):
        path = self.write(json.dumps({"upstream_socks5": "  socks5://127.0.0.1:40000  "}))
        self.assertEqual(load(path)["upstream_socks5"], "socks5://127.0.0.1:40000")

    def test_invalid_upstream(self):
        for value in ("127.0.0.1:40000", "http://127.0.0.1:40000", "socks5://127.0.0.1:bad", 40000):
            with self.subTest(value=value):
                path = self.write(json.dumps({"upstream_socks5": value}))
                with self.assertRaises(ValueError):
                    load(path)

    def test_auto_rotate_defaults(self):
        config = load(self.write("{}"))
        self.assertFalse(config["auto_rotate_enabled"])
        self.assertEqual(config["auto_rotate_interval"], 300)
        self.assertEqual(config["auto_rotate_connection_mode"], "wait")
        self.assertTrue(config["auto_rotate_verify_ip"])

    def test_auto_rotate_validation(self):
        valid = {"auto_rotate_enabled": True, "auto_rotate_interval": 60,
                 "auto_rotate_connection_mode": "close", "auto_rotate_verify_ip": False}
        self.assertEqual({key: load(self.write(json.dumps({key: value}))) [key] for key, value in valid.items()}, valid)
        invalid = [
            {"auto_rotate_enabled": 1},
            {"auto_rotate_enabled": None},
            {"auto_rotate_interval": 59},
            {"auto_rotate_interval": 86401},
            {"auto_rotate_interval": 300.0},
            {"auto_rotate_interval": True},
            {"auto_rotate_connection_mode": "unknown"},
            {"auto_rotate_verify_ip": "true"},
        ]
        for value in invalid:
            with self.subTest(value=value), self.assertRaises(ValueError):
                load(self.write(json.dumps(value)))

    def test_routing_mode(self):
        for mode in ("proxy", "full", "bridge"):
            with self.subTest(mode=mode):
                path = self.write(json.dumps({"routing_mode": mode}))
                self.assertEqual(load(path)["routing_mode"], mode)
        for mode in ("", "unknown", None, 1):
            with self.subTest(mode=mode):
                path = self.write(json.dumps({"routing_mode": mode}))
                with self.assertRaises(ValueError):
                    load(path)

    def test_top_level_must_be_object(self):
        for value in ("null", "42", '"text"', "[]", '[["port", 9090]]', "true"):
            with self.subTest(value=value):
                path = self.write(value)
                with self.assertRaises(ValueError):
                    load(path)


class ConfigSaveTests(unittest.TestCase):
    def write(self, text):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "config.json"
        path.write_text(text, encoding="utf-8")
        return path

    def temp_path(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        return Path(directory.name) / "nested" / "config.json"

    def test_save_round_trip(self):
        path = self.temp_path()
        config = load(path)
        config.update(port=9090, command="example.exe", upstream_socks5="socks5h://127.0.0.1:40000", routing_mode="bridge")
        saved = save(config, path)
        self.assertEqual(saved, path)
        self.assertTrue(path.is_file())
        self.assertEqual(load(path), config)

    def test_save_writes_only_known_keys(self):
        path = self.temp_path()
        config = load(path)
        config["unexpected"] = "ignored"
        save(config, path)
        self.assertNotIn("unexpected", json.loads(path.read_text(encoding="utf-8")))

    def test_save_does_not_leave_a_temp_file(self):
        path = self.temp_path()
        save(load(path), path)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["config.json"])

    def test_explicit_path_override(self):
        path = self.temp_path()
        with patch.dict(os.environ, {"ESPRESS0_WARP_PROXY_CONFIG": str(path)}):
            self.assertEqual(resolve_config_path(), path)

    def test_working_directory_config_wins(self):
        path = self.write("{}")
        with patch.dict(os.environ, {"ESPRESS0_WARP_PROXY_CONFIG": ""}), patch("config.Path.cwd", return_value=path.parent):
            self.assertEqual(resolve_config_path(), path)


if __name__ == "__main__":
    unittest.main()

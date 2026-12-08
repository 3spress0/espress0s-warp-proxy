import json
import tempfile
import unittest
from pathlib import Path

from config import load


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

    def test_top_level_must_be_object(self):
        for value in ("null", "42", '"text"', "[]", '[["port", 9090]]', "true"):
            with self.subTest(value=value):
                path = self.write(value)
                with self.assertRaises(ValueError):
                    load(path)


if __name__ == "__main__":
    unittest.main()

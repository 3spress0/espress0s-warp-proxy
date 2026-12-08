import unittest

import warp


class ModeTests(unittest.TestCase):
    def test_parse_with_origin_prefix(self):
        text = "Merged configuration:\n(derived) Always On: true\n(network policy) Mode: WarpWithDnsOverHttps # comment\n"
        self.assertEqual(warp.parse_mode(text), "WarpWithDnsOverHttps")

    def test_parse_without_prefix(self):
        self.assertEqual(warp.parse_mode("Mode: WarpProxy"), "WarpProxy")

    def test_parse_current_cli_modes(self):
        for mode in ("warp", "warp+doh", "warp+dot", "tunnel_only", "doh", "dot", "proxy"):
            self.assertEqual(warp.parse_mode("(network policy) Mode: " + mode + " # comment"), mode)

    def test_parse_missing(self):
        self.assertIsNone(warp.parse_mode("Always On: true\nSwitch Locked: false"))

    def test_routing(self):
        for mode in ("warp", "warp+doh", "warp+dot", "tunnel_only", "TunnelOnly", "WarpWithDnsOverHttps"):
            self.assertTrue(warp.mode_routes_traffic(mode), mode)
        for mode in ("doh", "dot", "DnsOverHttps", "proxy", "WarpProxy"):
            self.assertFalse(warp.mode_routes_traffic(mode), mode)
        self.assertIsNone(warp.mode_routes_traffic("SomethingNew"))

    def test_local_proxy_modes(self):
        self.assertTrue(warp.mode_is_local_proxy("proxy"))
        self.assertTrue(warp.mode_is_local_proxy("WarpProxy"))
        self.assertFalse(warp.mode_is_local_proxy("warp"))
        self.assertFalse(warp.mode_is_local_proxy(None))

    def test_describe(self):
        self.assertEqual(warp.describe_mode("WarpProxy"), "Local proxy")
        self.assertEqual(warp.describe_mode("proxy"), "Local proxy")
        self.assertEqual(warp.describe_mode("tunnel_only"), "Traffic only")
        self.assertEqual(warp.describe_mode("SomethingNew"), "SomethingNew")


if __name__ == "__main__":
    unittest.main()

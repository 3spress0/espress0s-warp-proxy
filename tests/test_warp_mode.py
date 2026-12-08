import unittest

import warp


class ModeTests(unittest.TestCase):
    def test_parse_with_origin_prefix(self):
        text = "Merged configuration:\n(derived) Always On: true\n(network policy) Mode: WarpWithDnsOverHttps # comment\n"
        self.assertEqual(warp.parse_mode(text), "WarpWithDnsOverHttps")

    def test_parse_without_prefix(self):
        self.assertEqual(warp.parse_mode("Mode: WarpProxy"), "WarpProxy")

    def test_parse_missing(self):
        self.assertIsNone(warp.parse_mode("Always On: true\nSwitch Locked: false"))

    def test_routing(self):
        self.assertTrue(warp.mode_routes_traffic("TunnelOnly"))
        self.assertTrue(warp.mode_routes_traffic("WarpWithDnsOverHttps"))
        self.assertFalse(warp.mode_routes_traffic("WarpProxy"))
        self.assertFalse(warp.mode_routes_traffic("DnsOverHttps"))
        self.assertIsNone(warp.mode_routes_traffic("SomethingNew"))

    def test_describe(self):
        self.assertEqual(warp.describe_mode("WarpProxy"), "Local proxy")
        self.assertEqual(warp.describe_mode("SomethingNew"), "SomethingNew")


if __name__ == "__main__":
    unittest.main()

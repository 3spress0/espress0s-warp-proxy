import unittest
from connection_health import Probe, describe_health


class HealthTests(unittest.TestCase):
    def health(self, probe=None, status="connected", configured=True, key=("path",), checking=False, now=10):
        return describe_health(status, configured, key, probe, checking, now)

    def test_not_verified_without_probe(self):
        self.assertIn("not checked", self.health()[0])
        self.assertEqual(self.health(status="disconnected")[1], "warning")
        self.assertEqual(self.health(configured=False)[1], "warning")
        self.assertIn("Checking", self.health(checking=True)[0])

    def test_probe_outcomes_and_staleness(self):
        good = Probe(("path",), 5, True, True)
        self.assertEqual(self.health(good)[1], "ok")
        self.assertIn("IPv4 only", self.health(Probe(("path",), 5, True, False))[0])
        self.assertIn("failed", self.health(Probe(("path",), 5, False, False))[0])
        self.assertIn("expired", self.health(good, now=306)[0])
        self.assertIn("not checked", self.health(good, key=("new",))[0])

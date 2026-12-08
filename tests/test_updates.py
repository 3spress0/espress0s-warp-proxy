import unittest

from updates import is_newer, version_tuple


class VersionTests(unittest.TestCase):
    def test_version_tuple(self):
        self.assertEqual(version_tuple("v2.6.0"), (2, 6, 0))
        self.assertEqual(version_tuple("2.6"), (2, 6))
        self.assertEqual(version_tuple("1.0.0-beta"), (1, 0, 0))
        self.assertEqual(version_tuple(""), ())

    def test_newer(self):
        self.assertTrue(is_newer("v2.6.0", "2.5.0"))
        self.assertTrue(is_newer("2.6.1", "2.6"))
        self.assertTrue(is_newer("v3.0.0", "2.99.99"))
        self.assertFalse(is_newer("2.5.0", "2.5.0"))
        self.assertFalse(is_newer("v2.4.9", "2.5.0"))
        self.assertFalse(is_newer("not-a-version", "2.5.0"))


if __name__ == "__main__":
    unittest.main()

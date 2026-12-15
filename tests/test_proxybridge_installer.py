import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import proxybridge_installer


class FakeResponse:
    def __init__(self, data, url=proxybridge_installer.INSTALLER_URL):
        self.data = data
        self.url = url

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def geturl(self):
        return self.url

    def read(self, size=-1):
        if not self.data:
            return b""
        if size < 0:
            result, self.data = self.data, b""
        else:
            result, self.data = self.data[:size], self.data[size:]
        return result


class ProxyBridgeInstallerTests(unittest.TestCase):
    def test_download_verifies_sha256_and_windows_executable(self):
        data = b"MZ" + b"x" * 2048
        digest = hashlib.sha256(data).hexdigest()
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / proxybridge_installer.INSTALLER_NAME
            with patch.object(proxybridge_installer, "INSTALLER_SHA256", digest), \
                    patch.object(proxybridge_installer.urllib.request, "urlopen", return_value=FakeResponse(data)):
                result = proxybridge_installer.download_installer(destination)
            self.assertEqual(result, destination)
            self.assertEqual(destination.read_bytes(), data)

    def test_download_rejects_hash_mismatch(self):
        data = b"MZ" + b"x" * 2048
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / proxybridge_installer.INSTALLER_NAME
            with patch.object(proxybridge_installer, "INSTALLER_SHA256", "0" * 64), \
                    patch.object(proxybridge_installer.urllib.request, "urlopen", return_value=FakeResponse(data)):
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    proxybridge_installer.download_installer(destination)
            self.assertFalse(destination.exists())
            self.assertFalse(destination.with_name(destination.name + ".download").exists())

    def test_download_rejects_untrusted_redirect(self):
        data = b"MZ" + b"x" * 2048
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / proxybridge_installer.INSTALLER_NAME
            with patch.object(proxybridge_installer.urllib.request, "urlopen",
                              return_value=FakeResponse(data, "http://example.com/installer.exe")):
                with self.assertRaisesRegex(RuntimeError, "untrusted host"):
                    proxybridge_installer.download_installer(destination)
            self.assertFalse(destination.exists())


if __name__ == "__main__":
    unittest.main()

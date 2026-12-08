import socket
import unittest
from unittest import mock

import ip_diagnostics


class FakeResponse:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def read(self, amount):
        return self.body[:amount]


class FakeConnection:
    instances = []
    body = b"8.8.8.8\n"
    status = 200

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.tunnel = None
        self.request_args = None
        self.closed = False
        self.response = FakeResponse(type(self).body, type(self).status)
        FakeConnection.instances.append(self)

    def set_tunnel(self, host, port, headers=None):
        self.tunnel = (host, port)

    def request(self, method, url, headers=None):
        self.request_args = (method, url, headers)

    def getresponse(self):
        return self.response

    def close(self):
        self.closed = True


class ProxyIpCheckTests(unittest.TestCase):
    def setUp(self):
        FakeConnection.instances = []
        FakeConnection.body, FakeConnection.status = b"8.8.8.8\n", 200
        patcher = mock.patch("ip_diagnostics.http.client.HTTPSConnection", FakeConnection)
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_ipv4_uses_proxy_and_ipv4_endpoint(self):
        self.assertEqual(ip_diagnostics.fetch_ip_via_proxy("127.0.0.1", 8080, socket.AF_INET), "8.8.8.8")
        connection = FakeConnection.instances[0]
        self.assertEqual((connection.host, connection.port), ("127.0.0.1", 8080))
        self.assertEqual(connection.tunnel, ("api.ipify.org", 443))
        self.assertTrue(connection.closed)

    def test_ipv6_uses_ipv6_endpoint(self):
        FakeConnection.body = b"2606:4700:4700::1111\n"
        self.assertEqual(ip_diagnostics.fetch_ip_via_proxy("127.0.0.1", 8080, socket.AF_INET6), "2606:4700:4700::1111")
        self.assertEqual(FakeConnection.instances[0].tunnel, ("api6.ipify.org", 443))

    def test_rejects_wrong_family_and_private_address(self):
        FakeConnection.body = b"2606:4700:4700::1111\n"
        with self.assertRaises(ValueError):
            ip_diagnostics.fetch_ip_via_proxy("127.0.0.1", 8080, socket.AF_INET)
        FakeConnection.instances = []
        FakeConnection.body = b"127.0.0.1\n"
        with self.assertRaises(ValueError):
            ip_diagnostics.fetch_ip_via_proxy("127.0.0.1", 8080, socket.AF_INET)

    def test_http_error_is_reported(self):
        FakeConnection.status = 502
        with self.assertRaises(RuntimeError) as caught:
            ip_diagnostics.fetch_ip_via_proxy("127.0.0.1", 8080, socket.AF_INET)
        self.assertIn("502", str(caught.exception))
        self.assertTrue(FakeConnection.instances[0].closed)


if __name__ == "__main__":
    unittest.main()

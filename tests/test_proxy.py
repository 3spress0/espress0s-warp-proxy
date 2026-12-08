import unittest

from proxy import ProxyError, authority, parse_request


class AuthorityTests(unittest.TestCase):
    def test_default_port(self):
        self.assertEqual(authority("example.com", 80), ("example.com", 80))
        self.assertEqual(authority("example.com", 443), ("example.com", 443))

    def test_explicit_port(self):
        self.assertEqual(authority("example.com:8080", 80), ("example.com", 8080))

    def test_zero_port_is_rejected(self):
        with self.assertRaises(ProxyError) as caught:
            authority("example.com:0", 80)
        self.assertEqual(caught.exception.code, 400)


class RequestParsingTests(unittest.TestCase):
    def parse(self, line):
        return parse_request((line + "\r\nHost: example.com\r\n\r\n").encode())

    def test_connect_default_port(self):
        method, host, port, request, length = self.parse("CONNECT example.com HTTP/1.1")
        self.assertEqual((method, host, port, request, length), ("CONNECT", "example.com", 443, b"", 0))

    def test_http_default_port(self):
        method, host, port, request, length = self.parse("GET http://example.com/ HTTP/1.1")
        self.assertEqual((method, host, port, length), ("GET", "example.com", 80, 0))
        self.assertIn(b"GET / HTTP/1.1\r\n", request)

    def test_explicit_zero_port_is_rejected(self):
        for line in ("CONNECT example.com:0 HTTP/1.1", "GET http://example.com:0/ HTTP/1.1"):
            with self.subTest(line=line), self.assertRaises(ProxyError) as caught:
                self.parse(line)
            self.assertEqual(caught.exception.code, 400)


if __name__ == "__main__":
    unittest.main()

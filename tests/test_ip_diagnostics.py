import ipaddress
import socket
import struct
import unittest
from unittest.mock import MagicMock, patch

import ip_diagnostics as diag


class DiagnosticsTests(unittest.TestCase):
    def test_prefix(self):
        self.assertEqual(diag.ipv6_prefix("2606:4700:1234:5678:abcd::1"), "2606:4700:1234:5678::/64")
        with self.assertRaises(ValueError):
            diag.ipv6_prefix("1.2.3.4")

    def test_compare(self):
        self.assertEqual(diag.compare_addresses("1.1.1.1", "1.1.1.1"), "Unchanged")
        self.assertIn("Changed", diag.compare_addresses("1.1.1.1", "8.8.8.8"))
        self.assertIn("Not comparable", diag.compare_addresses(None, "1.1.1.1"))
        self.assertIn("Not comparable", diag.compare_addresses("1.1.1.1", None))

    @patch('ip_diagnostics.powershell')
    def test_adapter_ipv6(self, ps):
        ps.return_value = '{"index":42,"name":"CloudflareWARP","ipv6":["fe80::1","2606:4700::abcd"]}'
        self.assertEqual(diag.warp_adapter()["ipv6"], ["2606:4700::abcd"])
        ps.return_value = '{"index":0,"ipv6":[]}'
        with self.assertRaises(RuntimeError): diag.warp_adapter()

    def mock_fetch(self, family, answer):
        raw = MagicMock()
        raw.__enter__.return_value = raw
        tls = MagicMock()
        tls.__enter__.return_value = tls
        context = MagicMock()
        context.wrap_socket.return_value = tls
        response = MagicMock(status=200)
        response.read.return_value = answer.encode()
        target = ('1.1.1.1', 443) if family == socket.AF_INET else ('2606:4700::1111', 443, 0, 0)
        with patch.object(diag.sys, 'platform', 'win32'), \
             patch.object(diag.socket, 'getaddrinfo', return_value=[(family, socket.SOCK_STREAM, 0, '', target)]) as dns, \
             patch.object(diag, 'route_is_warp', return_value=True) as route, \
             patch.object(diag.socket, 'socket', return_value=raw), \
             patch.object(diag.ssl, 'create_default_context', return_value=context), \
             patch.object(diag.http.client, 'HTTPResponse', return_value=response):
            self.assertEqual(diag.fetch_ip(family, 42), str(ipaddress.ip_address(answer)))
            host = 'api.ipify.org' if family == socket.AF_INET else 'api64.ipify.org'
            self.assertEqual(dns.call_args.args[0], host)
            self.assertEqual(context.wrap_socket.call_args.kwargs['server_hostname'], host)
            self.assertEqual(route.call_count, 2)
            level = socket.IPPROTO_IP if family == socket.AF_INET else socket.IPPROTO_IPV6
            index = struct.pack('!I' if family == socket.AF_INET else '=I', 42)
            raw.setsockopt.assert_called_once_with(level, 31, index)

    def test_ipv4_request(self): self.mock_fetch(socket.AF_INET, '8.8.8.8')
    def test_ipv6_request(self): self.mock_fetch(socket.AF_INET6, '2606:4700:4700::1111')

    def test_route_mismatch_never_opens_socket(self):
        target = ('1.1.1.1', 443)
        with patch.object(diag.sys, 'platform', 'win32'), \
             patch.object(diag.socket, 'getaddrinfo', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, '', target)]), \
             patch.object(diag, 'route_is_warp', return_value=False), \
             patch.object(diag.socket, 'socket') as sock:
            with self.assertRaisesRegex(RuntimeError, 'not the WARP adapter'):
                diag.fetch_ip(socket.AF_INET, 42)
            sock.assert_not_called()

    def test_network_failure(self):
        with patch.object(diag.sys, 'platform', 'win32'), patch.object(diag.socket, 'getaddrinfo', side_effect=OSError('DNS failed')):
            with self.assertRaisesRegex(OSError, 'DNS failed'): diag.fetch_ip(socket.AF_INET, 42)

    def test_interface_binding_failure_never_connects(self):
        raw = MagicMock()
        raw.__enter__.return_value = raw
        raw.setsockopt.side_effect = OSError("binding not supported")
        target = ('1.1.1.1', 443)
        with patch.object(diag.sys, 'platform', 'win32'), \
             patch.object(diag.socket, 'getaddrinfo', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, '', target)]), \
             patch.object(diag, 'route_is_warp', return_value=True), \
             patch.object(diag.socket, 'socket', return_value=raw):
            with self.assertRaisesRegex(RuntimeError, 'binding not supported'):
                diag.fetch_ip(socket.AF_INET, 42)
            raw.connect.assert_not_called()

    def test_http_error_is_not_a_success(self):
        raw = MagicMock(); raw.__enter__.return_value = raw
        tls = MagicMock(); tls.__enter__.return_value = tls
        ctx = MagicMock(); ctx.wrap_socket.return_value = tls
        response = MagicMock(status=503)
        with patch.object(diag.sys, 'platform', 'win32'), \
             patch.object(diag.socket, 'getaddrinfo', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('1.1.1.1',443))]), \
             patch.object(diag, 'route_is_warp', return_value=True), \
             patch.object(diag.socket, 'socket', return_value=raw), \
             patch.object(diag.ssl, 'create_default_context', return_value=ctx), \
             patch.object(diag.http.client, 'HTTPResponse', return_value=response):
            with self.assertRaisesRegex(RuntimeError, 'HTTP 503'):
                diag.fetch_ip(socket.AF_INET, 42)

    def test_route_changed_after_request(self):
        raw = MagicMock(); raw.__enter__.return_value = raw
        tls = MagicMock(); tls.__enter__.return_value = tls
        ctx = MagicMock(); ctx.wrap_socket.return_value = tls
        response = MagicMock(status=200); response.read.return_value = b'8.8.8.8'
        with patch.object(diag.sys, 'platform', 'win32'), \
             patch.object(diag.socket, 'getaddrinfo', return_value=[(socket.AF_INET, socket.SOCK_STREAM, 0, '', ('1.1.1.1',443))]), \
             patch.object(diag, 'route_is_warp', side_effect=[True, False]), \
             patch.object(diag.socket, 'socket', return_value=raw), \
             patch.object(diag.ssl, 'create_default_context', return_value=ctx), \
             patch.object(diag.http.client, 'HTTPResponse', return_value=response):
            with self.assertRaisesRegex(RuntimeError, 'route changed'): diag.fetch_ip(socket.AF_INET, 42)

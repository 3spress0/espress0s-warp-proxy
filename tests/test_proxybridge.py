import struct
import unittest
from unittest.mock import Mock

import proxybridge


class ProxyBridgeProtocolTests(unittest.TestCase):
    def test_pack_and_read_utf8_string(self):
        value = "OpenCode.exe"
        encoded = proxybridge._pack_string(value)
        self.assertEqual(struct.unpack_from("<I", encoded)[0], len(value.encode("utf-8")))
        self.assertEqual(proxybridge._read_string(encoded, 0), (value, len(encoded)))

    def test_null_string(self):
        encoded = proxybridge._pack_string(None)
        self.assertEqual(proxybridge._read_string(encoded, 0), (None, 4))

    def test_rejects_incomplete_string(self):
        with self.assertRaises(ValueError):
            proxybridge._read_string(b"\x04\x00", 0)

    def test_response_requires_uint32(self):
        with self.assertRaises(proxybridge.ProxyBridgeError):
            proxybridge._uint_response(b"\x01")

    def test_add_proxy_uses_local_http_proxy(self):
        client = proxybridge.ProxyBridgeClient()
        client._exchange = Mock(return_value=struct.pack("<I", 17))
        client._add_or_update_proxy(8080)
        request = client._exchange.call_args.args[0]
        offset = 0
        self.assertEqual(struct.unpack_from("<I", request, offset)[0], proxybridge.PBOP_ADD_PROXY)
        offset += 4
        self.assertEqual(struct.unpack_from("<I", request, offset)[0], 0)
        offset += 4
        host, offset = proxybridge._read_string(request, offset)
        self.assertEqual(host, "127.0.0.1")
        self.assertEqual(struct.unpack_from("<I", request, offset)[0], 8080)
        offset += 4
        username, offset = proxybridge._read_string(request, offset)
        password, offset = proxybridge._read_string(request, offset)
        send_domain = struct.unpack_from("<I", request, offset)[0]
        self.assertEqual((username, password, send_domain), ("", "", 1))
        self.assertEqual(client.config_id, 17)
        self.assertEqual(client.proxy_port, 8080)

    def test_edit_proxy_keeps_existing_config_id(self):
        client = proxybridge.ProxyBridgeClient()
        client.config_id = 17
        client.proxy_port = 8080
        client._exchange = Mock(return_value=struct.pack("<I", 1))
        client._add_or_update_proxy(9090)
        request = client._exchange.call_args.args[0]
        self.assertEqual(struct.unpack_from("<I", request)[0], proxybridge.PBOP_EDIT_PROXY)
        self.assertEqual(struct.unpack_from("<I", request, 4)[0], 17)
        self.assertEqual(client.config_id, 17)
        self.assertEqual(client.proxy_port, 9090)

    def test_ensure_route_adds_tcp_proxy_rule_and_starts_engine(self):
        client = proxybridge.ProxyBridgeClient()
        client.connect = Mock()
        client._add_or_update_proxy = Mock()
        client.config_id = 17
        client._exchange = Mock(side_effect=[struct.pack("<I", 29), struct.pack("<I", 1)])
        key = client.ensure_route("OpenCode.exe", 8080)
        self.assertEqual(key, "opencode.exe")
        self.assertTrue(client.started)
        self.assertEqual(client.rules, {"opencode.exe": 29})
        rule = client._exchange.call_args_list[0].args[0]
        offset = 0
        self.assertEqual(struct.unpack_from("<I", rule, offset)[0], proxybridge.PBOP_ADD_RULE)
        offset += 4
        process, offset = proxybridge._read_string(rule, offset)
        hosts, offset = proxybridge._read_string(rule, offset)
        ports, offset = proxybridge._read_string(rule, offset)
        domains, offset = proxybridge._read_string(rule, offset)
        protocol, action, config_id, localhost = struct.unpack_from("<IIII", rule, offset)
        self.assertEqual((process, hosts, ports, domains), ("OpenCode.exe", "*", "*", "*"))
        self.assertEqual((protocol, action, config_id, localhost), (0, 0, 17, 0))
        self.assertEqual(struct.unpack_from("<I", client._exchange.call_args_list[1].args[0])[0],
                         proxybridge.PBOP_START)

    def test_ensure_route_rejects_paths(self):
        client = proxybridge.ProxyBridgeClient()
        for value in (r"C:\Apps\example.exe", "cmd.exe", "app?.exe"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                client.ensure_route(value, 8080)


if __name__ == "__main__":
    unittest.main()

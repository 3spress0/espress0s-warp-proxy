import asyncio
import socket
import struct
import unittest

from proxy import LocalProxy
from socks5 import Socks5Error, address, parse_url


class ParseTests(unittest.TestCase):
    def test_blank_disables_upstream(self):
        self.assertIsNone(parse_url(""))
        self.assertIsNone(parse_url("   "))

    def test_valid_urls(self):
        self.assertEqual(parse_url("socks5://127.0.0.1:40000"), ("127.0.0.1", 40000))
        self.assertEqual(parse_url("socks5h://localhost"), ("localhost", 1080))
        self.assertEqual(parse_url("socks5://[::1]:1080"), ("::1", 1080))

    def test_invalid_urls(self):
        values = (
            "127.0.0.1:40000",
            "http://127.0.0.1:40000",
            "socks5://user:pass@127.0.0.1:40000",
            "socks5://127.0.0.1:0",
            "socks5://127.0.0.1:70000",
            "socks5://127.0.0.1:bad",
            "socks5:///tmp/socket",
            "socks5://127.0.0.1:40000/path",
        )
        for value in values:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse_url(value)

    def test_address_encoding(self):
        self.assertEqual(address("127.0.0.1"), b"\x01\x7f\x00\x00\x01")
        self.assertEqual(address("::1"), b"\x04" + b"\x00" * 15 + b"\x01")
        self.assertEqual(address("example.com"), b"\x03\x0bexample.com")
        with self.assertRaises(Socks5Error):
            address("x" * 256)


class Socks5Server:
    def __init__(self):
        self.requests = []
        self.error = None
        self.server = None

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        return self.server.sockets[0].getsockname()[1]

    async def stop(self):
        self.server.close()
        await self.server.wait_closed()

    async def handle(self, reader, writer):
        remote = None
        try:
            version, count = await reader.readexactly(2)
            if version != 5:
                raise AssertionError("bad SOCKS version")
            methods = await reader.readexactly(count)
            if 0 not in methods:
                raise AssertionError("client did not offer no-auth")
            writer.write(b"\x05\x00")
            await writer.drain()

            version, command, reserved, atyp = await reader.readexactly(4)
            if version != 5 or command != 1 or reserved != 0:
                raise AssertionError("bad SOCKS request")
            if atyp == 1:
                host = socket.inet_ntoa(await reader.readexactly(4))
            elif atyp == 4:
                host = socket.inet_ntop(socket.AF_INET6, await reader.readexactly(16))
            elif atyp == 3:
                length = (await reader.readexactly(1))[0]
                host = (await reader.readexactly(length)).decode("idna")
            else:
                raise AssertionError("bad address type")
            port = struct.unpack("!H", await reader.readexactly(2))[0]
            self.requests.append((host, port))

            remote_reader, remote = await asyncio.open_connection(host, port)
            writer.write(b"\x05\x00\x00\x01\x00\x00\x00\x00\x00\x00")
            await writer.drain()
            await asyncio.gather(self.pump(reader, remote), self.pump(remote_reader, writer))
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.error = error
        finally:
            if remote is not None:
                remote.close()
                try:
                    await remote.wait_closed()
                except OSError:
                    pass
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def pump(self, reader, writer):
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
        except (OSError, asyncio.CancelledError):
            pass
        finally:
            if writer.can_write_eof():
                writer.write_eof()


class UpstreamProxyTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connected = True
        self.target_requests = []
        self.logs = []
        self.socks = Socks5Server()
        self.socks_port = await self.socks.start()
        self.target = await asyncio.start_server(self.handle_http, "127.0.0.1", 0)
        self.target_port = self.target.sockets[0].getsockname()[1]

        async def gate():
            return self.connected

        self.proxy = LocalProxy(gate, self.logs.append, upstream=f"socks5://127.0.0.1:{self.socks_port}")
        self.proxy_port = (await self.proxy.start("127.0.0.1", 0))[1]

    async def asyncTearDown(self):
        await self.proxy.stop()
        self.target.close()
        await self.target.wait_closed()
        await self.socks.stop()

    async def handle_http(self, reader, writer):
        try:
            self.target_requests.append(await reader.readuntil(b"\r\n\r\n"))
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello")
            await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def echo(self, reader, writer):
        try:
            while True:
                chunk = await reader.read(65536)
                if not chunk:
                    break
                writer.write(chunk)
                await writer.drain()
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    async def test_http_request_uses_upstream(self):
        reader, writer = await asyncio.open_connection("127.0.0.1", self.proxy_port)
        writer.write(f"GET http://127.0.0.1:{self.target_port}/x HTTP/1.1\r\nHost: 127.0.0.1:{self.target_port}\r\n\r\n".encode())
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 2)
        self.assertIn(b"HTTP/1.1 200 OK", response)
        self.assertIn(b"hello", response)
        self.assertTrue(self.target_requests)
        self.assertEqual(self.socks.requests, [("127.0.0.1", self.target_port)])
        self.assertIsNone(self.socks.error)
        writer.close()
        await writer.wait_closed()

    async def test_connect_tunnel_uses_upstream(self):
        echo_server = await asyncio.start_server(self.echo, "127.0.0.1", 0)
        echo_port = echo_server.sockets[0].getsockname()[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", self.proxy_port)
            writer.write(f"CONNECT 127.0.0.1:{echo_port} HTTP/1.1\r\nHost: 127.0.0.1:{echo_port}\r\n\r\n".encode())
            await writer.drain()
            head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 2)
            self.assertIn(b"200", head)
            writer.write(b"ping")
            await writer.drain()
            self.assertEqual(await asyncio.wait_for(reader.readexactly(4), 2), b"ping")
            self.assertEqual(self.socks.requests, [("127.0.0.1", echo_port)])
            self.assertIsNone(self.socks.error)
            writer.close()
            await writer.wait_closed()
        finally:
            echo_server.close()
            await echo_server.wait_closed()

    async def test_direct_when_upstream_is_empty(self):
        async def gate():
            return True

        proxy = LocalProxy(gate, self.logs.append)
        port = (await proxy.start("127.0.0.1", 0))[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(f"GET http://127.0.0.1:{self.target_port}/x HTTP/1.1\r\nHost: 127.0.0.1:{self.target_port}\r\n\r\n".encode())
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), 2)
            self.assertIn(b"HTTP/1.1 200 OK", response)
            self.assertEqual(self.socks.requests, [])
            writer.close()
            await writer.wait_closed()
        finally:
            await proxy.stop()

    async def test_upstream_failure_does_not_fall_back(self):
        async def close(reader, writer):
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

        bad_upstream = await asyncio.start_server(close, "127.0.0.1", 0)
        bad_port = bad_upstream.sockets[0].getsockname()[1]

        async def gate():
            return True

        proxy = LocalProxy(gate, self.logs.append, upstream=f"socks5://127.0.0.1:{bad_port}")
        port = (await proxy.start("127.0.0.1", 0))[1]
        try:
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(f"GET http://127.0.0.1:{self.target_port}/x HTTP/1.1\r\nHost: 127.0.0.1:{self.target_port}\r\n\r\n".encode())
            await writer.drain()
            response = await asyncio.wait_for(reader.read(), 5)
            self.assertIn(b"502", response)
            self.assertFalse(self.target_requests)
            self.assertTrue(any("SOCKS5 upstream error" in message for message in self.logs))
            writer.close()
            await writer.wait_closed()
        finally:
            await proxy.stop()
            bad_upstream.close()
            await bad_upstream.wait_closed()


if __name__ == "__main__":
    unittest.main()

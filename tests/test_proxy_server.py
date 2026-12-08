import asyncio
import unittest

from proxy import LocalProxy


class ProxyIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.servers = []
        self.proxies = []
        self.logs = []

    async def asyncTearDown(self):
        for proxy in self.proxies:
            await proxy.stop()
        for server in self.servers:
            server.close()
            await server.wait_closed()

    async def start_server(self, handler):
        server = await asyncio.start_server(handler, "127.0.0.1", 0)
        self.servers.append(server)
        return server.sockets[0].getsockname()[1]

    async def start_proxy(self, gate=None):
        async def allow():
            return True
        proxy = LocalProxy(gate or allow, self.logs.append)
        port = (await proxy.start("127.0.0.1", 0))[1]
        self.proxies.append(proxy)
        return proxy, port

    async def test_forward_http_request(self):
        seen = {}

        async def origin(reader, writer):
            seen["request"] = await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nConnection: close\r\n\r\nhello")
            await writer.drain()
            writer.close()

        origin_port = await self.start_server(origin)
        _, proxy_port = await self.start_proxy()
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write((f"GET http://127.0.0.1:{origin_port}/path?q=1 HTTP/1.1\r\n"
                      f"Host: 127.0.0.1:{origin_port}\r\n\r\n").encode())
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        await writer.wait_closed()

        self.assertIn(b"200 OK", response)
        self.assertTrue(response.endswith(b"hello"))
        self.assertIn(b"GET /path?q=1 HTTP/1.1", seen["request"])
        self.assertIn(b"Connection: close", seen["request"])
        self.assertNotIn(b"Proxy-Connection", seen["request"])

    async def test_connect_tunnel_forwards_bytes(self):
        async def echo(reader, writer):
            data = await reader.read(1024)
            writer.write(data)
            await writer.drain()
            writer.close()

        target_port = await self.start_server(echo)
        _, proxy_port = await self.start_proxy()
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write((f"CONNECT 127.0.0.1:{target_port} HTTP/1.1\r\n"
                      f"Host: 127.0.0.1:{target_port}\r\n\r\n").encode())
        await writer.drain()
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 5)
        self.assertIn(b"200", head)

        writer.write(b"ping")
        await writer.drain()
        self.assertEqual(await asyncio.wait_for(reader.readexactly(4), 5), b"ping")
        writer.close()
        await writer.wait_closed()

    async def test_disconnected_gate_returns_503(self):
        allowed = True

        async def gate():
            return allowed

        _, proxy_port = await self.start_proxy(gate)
        allowed = False
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write(b"GET http://example.com/ HTTP/1.1\r\nHost: example.com\r\n\r\n")
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        await writer.wait_closed()
        self.assertIn(b"503", response)

    async def test_chunked_requests_are_rejected(self):
        _, proxy_port = await self.start_proxy()
        reader, writer = await asyncio.open_connection("127.0.0.1", proxy_port)
        writer.write((b"POST http://example.com/upload HTTP/1.1\r\nHost: example.com\r\n"
                      b"Transfer-Encoding: chunked\r\n\r\n0\r\n\r\n"))
        await writer.drain()
        response = await asyncio.wait_for(reader.read(), 5)
        writer.close()
        await writer.wait_closed()
        self.assertIn(b"501", response)


if __name__ == "__main__":
    unittest.main()

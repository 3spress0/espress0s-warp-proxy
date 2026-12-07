import asyncio
import unittest
from proxy import LocalProxy, parse_request, ProxyError

class ParseTests(unittest.TestCase):
    def test_absolute_request(self):
        method, host, port, out, n = parse_request(b'GET http://example.com:8081/a?q=1 HTTP/1.1\r\nHost: wrong\r\nProxy-Authorization: secret\r\n\r\n')
        self.assertEqual((method,host,port,n), ('GET','example.com',8081,0))
        self.assertIn(b'GET /a?q=1 HTTP/1.1', out)
        self.assertNotIn(b'secret', out)
    def test_connect_ipv6(self):
        self.assertEqual(parse_request(b'CONNECT [::1]:443 HTTP/1.1\r\n\r\n')[1:3], ('::1',443))
    def test_bad_requests(self):
        for raw in (b'GET / HTTP/1.1\r\n\r\n', b'POST http://a/ HTTP/1.1\r\nTransfer-Encoding: chunked\r\n\r\n', b'POST http://a/ HTTP/1.1\r\nContent-Length: 1\r\nContent-Length: 2\r\n\r\n'):
            with self.assertRaises(ProxyError): parse_request(raw)

class Integration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.allowed = True
        async def gate(): return self.allowed
        async def upstream(r,w):
            data = await r.read(8192)
            if data.startswith(b'GET '): w.write(b'HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nOK')
            else: w.write(data)
            await w.drain(); w.close(); await w.wait_closed()
        self.upstream = await asyncio.start_server(upstream, '127.0.0.1', 0)
        self.dest = self.upstream.sockets[0].getsockname()[1]
        self.proxy = LocalProxy(gate, lambda x: None)
        self.port = (await self.proxy.start('127.0.0.1', 0))[1]
    async def asyncTearDown(self):
        await self.proxy.stop(); self.upstream.close(); await self.upstream.wait_closed()
    async def test_http(self):
        r,w = await asyncio.open_connection('127.0.0.1', self.port)
        w.write(f'GET http://127.0.0.1:{self.dest}/ HTTP/1.1\r\n\r\n'.encode()); await w.drain()
        self.assertIn(b'\r\n\r\nOK', await r.read()); w.close(); await w.wait_closed()
    async def test_connect(self):
        r,w = await asyncio.open_connection('127.0.0.1', self.port)
        w.write(f'CONNECT 127.0.0.1:{self.dest} HTTP/1.1\r\n\r\n'.encode()); await w.drain()
        self.assertIn(b'200', await r.readuntil(b'\r\n\r\n'))
        w.write(b'hello'); await w.drain(); self.assertEqual(await r.read(5), b'hello')
        w.close(); await w.wait_closed()
    async def test_gate_denies(self):
        self.allowed = False
        r,w = await asyncio.open_connection('127.0.0.1', self.port)
        self.assertIn(b'503', await r.read()); w.close(); await w.wait_closed()
    async def test_nonlocal_bind_rejected(self):
        p = LocalProxy(lambda: None)
        with self.assertRaises(ValueError): await p.start('0.0.0.0', 12345)

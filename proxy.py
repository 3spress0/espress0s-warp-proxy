import asyncio
from urllib.parse import urlsplit

import socks5

HEADER_LIMIT = 65536
TIMEOUT = 30
IDLE_TIMEOUT = 120


class ProxyError(Exception):
    def __init__(self, code, message):
        self.code, self.message = code, message


def authority(value, default_port):
    if not value or any(c in value for c in "\r\n/@?#"):
        raise ProxyError(400, "Invalid authority")
    try:
        parsed = urlsplit("//"+value)
        host = parsed.hostname
        port = parsed.port if parsed.port is not None else default_port
        if not host or not 1 <= port <= 65535:
            raise ValueError()
        return host, port
    except ValueError:
        raise ProxyError(400, "Invalid host or port")


def parse_request(data):
    try:
        text = data.decode("iso-8859-1")
        lines = text.split("\r\n")
        parts = lines[0].split(" ")
        if len(parts) != 3 or parts[2] not in ("HTTP/1.0", "HTTP/1.1"):
            raise ValueError()
        method, target, version = parts
        if not method or not all(c.isascii() and (c.isalnum() or c in "!#$%&'*+-.^_`|~") for c in method):
            raise ValueError()
        headers = []
        for line in lines[1:]:
            if not line:
                continue
            if line[0] in " \t" or ":" not in line:
                raise ValueError()
            name, value = line.split(":", 1)
            if not name or not all(c.isascii() and (c.isalnum() or c in "!#$%&'*+-.^_`|~") for c in name):
                raise ValueError()
            if any(ord(c) < 32 and c != "\t" or ord(c) == 127 for c in value):
                raise ValueError()
            headers.append((name, value.strip()))
        lengths = [v for n,v in headers if n.lower() == "content-length"]
        if len(lengths) > 1 or (lengths and (not lengths[0].isascii() or not lengths[0].isdigit())):
            raise ValueError()
        length = int(lengths[0]) if lengths else 0
        if any(n.lower() == "transfer-encoding" for n,v in headers):
            raise ProxyError(501, "Transfer-Encoding is not supported")
        if method.upper() == "CONNECT":
            if length: raise ValueError()
            host, port = authority(target, 443)
            return method, host, port, b'', 0
        u = urlsplit(target)
        if u.scheme.lower() != "http" or not u.netloc or u.username is not None or u.password is not None or u.fragment:
            raise ValueError()
        host, port = authority(u.netloc, 80)
        path = u.path or "/"
        if u.query: path += "?" + u.query
        if any(ord(c) <= 32 or ord(c) == 127 for c in path): raise ValueError()
        connection_tokens = {x.strip().lower() for n,v in headers if n.lower() in ("connection", "proxy-connection") for x in v.split(",")}
        if "content-length" in connection_tokens or "transfer-encoding" in connection_tokens:
            raise ValueError()
        excluded = {"host", "connection", "proxy-connection", "proxy-authorization", "keep-alive", "te", "trailer", "upgrade"} | connection_tokens
        clean = [(n,v) for n,v in headers if n.lower() not in excluded]
        out = f'{method} {path} {version}\r\nHost: {u.netloc}\r\nConnection: close\r\n'
        out += "".join(f'{n}: {v}\r\n' for n,v in clean) + "\r\n"
        return method, host, port, out.encode("iso-8859-1"), length
    except ProxyError:
        raise
    except (ValueError, UnicodeError, OverflowError):
        raise ProxyError(400, "Malformed request")


class LocalProxy:
    def __init__(self, gate, log=print, upstream=""):
        self.gate, self.log = gate, log
        self.upstream = socks5.parse_url(upstream)
        self.server = None
        self.lifecycle_lock = asyncio.Lock()
        self.tasks = set()
        self.writers = set()

    async def open_remote(self, host, port):
        if not self.upstream:
            return await asyncio.open_connection(host, port)
        try:
            return await socks5.connect(self.upstream, host, port)
        except socks5.Socks5Error as error:
            self.log("SOCKS5 upstream error: " + str(error))
            raise ProxyError(502, "SOCKS5 upstream failed") from error

    async def start(self, host, port):
        async with self.lifecycle_lock:
            if self.server: raise RuntimeError("Proxy already running")
            if host != "127.0.0.1": raise ValueError("Only 127.0.0.1 is permitted")
            if not await self.gate(): raise RuntimeError("WARP status is not connected")
            self.server = await asyncio.start_server(self.handle, host, port, limit=HEADER_LIMIT)
            return self.server.sockets[0].getsockname()

    async def stop(self):
        async with self.lifecycle_lock:
            server = self.server
            self.server = None
            if server:
                server.close()
            current = asyncio.current_task()
            tasks = [t for t in self.tasks if t != current]
            for task in tasks: task.cancel()
            for writer in list(self.writers): writer.close()
            if tasks: await asyncio.gather(*tasks, return_exceptions=True)
            if server: await server.wait_closed()

    async def pump(self, reader, writer):
        try:
            while True:
                chunk = await asyncio.wait_for(reader.read(65536), IDLE_TIMEOUT)
                if not chunk:
                    if writer.can_write_eof(): writer.write_eof()
                    break
                writer.write(chunk)
                await asyncio.wait_for(writer.drain(), TIMEOUT)
        except (OSError, asyncio.TimeoutError, ConnectionError):
            pass

    async def handle(self, reader, client):
        task = asyncio.current_task()
        self.tasks.add(task); self.writers.add(client)
        remote = None
        responded = False
        try:
            #Read the request before rejecting it: closing with unread inbound
            #bytes makes Windows send a reset that can discard the 503 response.
            raw = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), TIMEOUT)
            if not await self.gate(): raise ProxyError(503, "WARP is not connected")
            method, host, port, request, length = parse_request(raw)
            if not await self.gate(): raise ProxyError(503, "WARP is not connected")
            remote_reader, remote = await asyncio.wait_for(self.open_remote(host, port), TIMEOUT)
            self.writers.add(remote)
            # Recheck after DNS and connect, before sending request data.
            if not await self.gate(): raise ProxyError(503, "WARP is not connected")
            if method.upper() == "CONNECT":
                client.write(b'HTTP/1.1 200 Connection Established\r\n\r\n'); await client.drain()
                responded = True
                await asyncio.gather(self.pump(reader, remote), self.pump(remote_reader, client))
            else:
                remote.write(request); await remote.drain()
                # Send a fixed-length body concurrently so early server responses do not deadlock.
                async def body():
                    remaining = length
                    while remaining:
                        chunk = await asyncio.wait_for(reader.read(min(65536, remaining)), TIMEOUT)
                        if not chunk: raise ConnectionError("Truncated request body")
                        remote.write(chunk); await asyncio.wait_for(remote.drain(), TIMEOUT)
                        remaining -= len(chunk)
                async def response():
                    nonlocal responded
                    while True:
                        chunk = await asyncio.wait_for(remote_reader.read(65536), IDLE_TIMEOUT)
                        if not chunk: break
                        responded = True
                        client.write(chunk); await asyncio.wait_for(client.drain(), TIMEOUT)
                b = asyncio.create_task(body()); r = asyncio.create_task(response())
                try:
                    done, pending = await asyncio.wait({b, r}, return_when=asyncio.FIRST_COMPLETED)
                    for t in done: t.result()
                    if r not in done: await r
                finally:
                    for t in (b,r):
                        if not t.done(): t.cancel()
                    await asyncio.gather(b,r,return_exceptions=True)
        except (ProxyError, asyncio.TimeoutError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, OSError, ValueError, ConnectionError) as e:
            self.log(f'Proxy connection error: {e}')
            if not responded:
                code = e.code if isinstance(e, ProxyError) else 502
                message = e.message if isinstance(e, ProxyError) else "Bad Gateway"
                try:
                    body = (message + "\n").encode("ascii", "replace")
                    client.write(f'HTTP/1.1 {code} {message}\r\nConnection: close\r\nContent-Length: {len(body)}\r\n\r\n'.encode() + body)
                    await client.drain()
                except OSError: pass
        finally:
            for w in (remote, client):
                if w:
                    self.writers.discard(w); w.close()
                    try: await w.wait_closed()
                    except (OSError, asyncio.CancelledError): pass
            self.tasks.discard(task)

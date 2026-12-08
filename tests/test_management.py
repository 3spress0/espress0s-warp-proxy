import asyncio
import os
import unittest
from unittest.mock import patch
from connection_monitor import check_and_stop
from launcher import launch
from proxy import LocalProxy
from warp import Warp, parse_status


class CliTests(unittest.TestCase):
    def test_transitions(self):
        for state in ('Connecting', 'Connected', 'Disconnecting', 'Disconnected', 'Error'):
            self.assertEqual(parse_status('Status update: ' + state), state.lower())

    def test_connect_disconnect(self):
        warp = Warp('cli.exe')
        warp.commands = {'connect','disconnect'}
        with patch.object(warp, 'run', return_value='ok') as run:
            self.assertEqual(warp.invoke('connect'), 'ok')
            self.assertEqual(warp.invoke('disconnect'), 'ok')
            self.assertEqual([call.args for call in run.call_args_list], [('connect',), ('disconnect',)])
        with patch.object(warp, 'run', side_effect=RuntimeError('service error')):
            with self.assertRaisesRegex(RuntimeError, 'service error'): warp.invoke('connect')

    def test_child_environment(self):
        inherited = {'NO_PROXY': '*', 'no_proxy': 'example.com', 'ALL_PROXY': 'socks5://upstream:1080', 'all_proxy': 'http://upstream:3128'}
        with patch.dict(os.environ, inherited, clear=True), patch('launcher.subprocess.Popen') as popen:
            before = {key: os.environ.get(key) for key in ('NO_PROXY', 'no_proxy')}
            launch('example --flag', 8087)
            env = popen.call_args.kwargs['env']
            for key in ('HTTP_PROXY', 'HTTPS_PROXY', 'ALL_PROXY', 'http_proxy', 'https_proxy', 'all_proxy'):
                self.assertEqual(env[key], 'http://127.0.0.1:8087')
            self.assertNotIn('NO_PROXY', env)
            self.assertNotIn('no_proxy', env)
            for key, value in before.items():
                self.assertEqual(os.environ.get(key), value)
            self.assertFalse(popen.call_args.kwargs['shell'])


class MonitorTests(unittest.IsolatedAsyncioTestCase):
    async def test_disconnect_closes_active_clients_and_listener(self):
        connected = True
        async def gate(): return connected
        proxy = LocalProxy(gate, lambda msg: None)
        port = (await proxy.start('127.0.0.1', 0))[1]
        reader, writer = await asyncio.open_connection('127.0.0.1', port)
        for _ in range(100):
            if proxy.tasks: break
            await asyncio.sleep(0.001)
        self.assertTrue(proxy.tasks)
        connected = False
        await check_and_stop(gate, proxy, proxy.stop, lambda msg: None)
        self.assertIsNone(proxy.server)
        self.assertEqual(await asyncio.wait_for(reader.read(), 2), b'')
        with self.assertRaises(OSError): await asyncio.open_connection('127.0.0.1', port)
        writer.close(); await writer.wait_closed()

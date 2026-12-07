import unittest
from warp import parse_status, Warp

class WarpTests(unittest.TestCase):
    def test_status(self):
        self.assertEqual(parse_status('Status: Connected\n'), 'connected')
        self.assertEqual(parse_status('Status: Disconnected\n'), 'disconnected')
        self.assertEqual(parse_status('Status: Connecting\n'), 'connecting')
        self.assertEqual(parse_status('Not connected'), 'unknown')
        self.assertEqual(parse_status('Status: Connected but broken'), 'unknown')
    def test_status_update_format(self):
        self.assertEqual(parse_status("Status update: Connected\n"), "connected")
        self.assertEqual(parse_status("Status update: Disconnected\n"), "disconnected")
        self.assertEqual(parse_status("Status update: Connecting\n"), "connecting")
        self.assertEqual(parse_status("Status update: Connected but broken\n"), "unknown")
        self.assertEqual(parse_status("Status update: \nConnected"), "unknown")

    def test_discovery_and_capabilities(self):
        w = Warp('fake')
        w.run = lambda *a: 'Commands:\n  status      Show status\n  connect     Connect\n  disconnect  Disconnect\n' if a == ('--help',) else 'Status: Connected'
        self.assertEqual(w.discover(), {'status','connect','disconnect'})
        self.assertEqual(w.status()[0], 'connected')
        with self.assertRaises(RuntimeError): w.invoke('unknown')

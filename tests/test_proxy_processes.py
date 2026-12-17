import os
import unittest
from unittest.mock import patch

from proxy_processes import close_proxy_clients, matching_client_pids


class ProxyProcessTests(unittest.TestCase):
    def test_matching_client_pids(self):
        rows = [
            (5, "127.0.0.1", 8080, 100),
            (5, "127.0.0.1", 8080, 100),
            (3, "127.0.0.1", 8080, 101),
            (5, "127.0.0.1", 8081, 102),
            (5, "127.0.0.2", 8080, 103),
            (11, "127.0.0.1", 8080, 104),
            (5, "127.0.0.1", 8080, os.getpid()),
            (5, "127.0.0.1", 8080, 0),
        ]
        self.assertEqual(matching_client_pids(rows, 8080), [100, 101])

    def test_invalid_port(self):
        for port in (0, 65536, "8080", True):
            with self.subTest(port=port), self.assertRaises(ValueError):
                matching_client_pids([], port)

    @patch("proxy_processes.get_proxy_client_pids", side_effect=[[100, 101], []])
    @patch("proxy_processes.subprocess.run")
    def test_close_proxy_clients(self, run, get_pids):
        closed = close_proxy_clients(8080, own_pid=999)
        self.assertEqual(closed, [100, 101])
        self.assertEqual(run.call_count, 2)
        self.assertEqual(run.call_args_list[0].args[0], ["taskkill", "/PID", "101", "/T", "/F"])
        self.assertEqual(run.call_args_list[1].args[0], ["taskkill", "/PID", "100", "/T", "/F"])

    @patch("proxy_processes.get_proxy_client_pids", side_effect=[[100], [100]])
    @patch("proxy_processes.subprocess.run")
    def test_close_proxy_clients_fails_when_process_stays_connected(self, run, get_pids):
        with self.assertRaisesRegex(RuntimeError, "still connected PID"):
            close_proxy_clients(8080, own_pid=999)


if __name__ == "__main__":
    unittest.main()

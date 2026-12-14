import unittest
from unittest.mock import patch

import launcher


class LauncherCommandTests(unittest.TestCase):
    def test_bare_opencode_uses_standalone(self):
        self.assertEqual(launcher._with_standalone("opencode"), "opencode --standalone")

    def test_opencode_project_path_uses_standalone(self):
        self.assertEqual(launcher._with_standalone("opencode C:/Projects/demo"), "opencode --standalone C:/Projects/demo")

    def test_opencode_cli_executable_uses_standalone(self):
        self.assertEqual(launcher._with_standalone("opencode-cli.exe"), "opencode-cli.exe --standalone")

    def test_run_flag_is_inserted_before_prompt(self):
        self.assertEqual(
            launcher._with_standalone('opencode run --model test "inspect this project"'),
            'opencode run --standalone --model test "inspect this project"'
        )

    def test_existing_standalone_is_not_duplicated(self):
        command = "opencode --standalone"
        self.assertEqual(launcher._with_standalone(command), command)

    def test_explicit_server_is_not_overridden(self):
        command = "opencode --server http://127.0.0.1:4096"
        self.assertEqual(launcher._with_standalone(command), command)

    def test_other_applications_are_unchanged(self):
        command = "python app.py --standalone"
        self.assertEqual(launcher._with_standalone(command), command)

    def test_opencode_service_commands_are_unchanged(self):
        for command in ("opencode service start", "opencode serve --port 4096"):
            with self.subTest(command=command):
                self.assertEqual(launcher._with_standalone(command), command)

    def test_executable_name_uses_windows_path(self):
        with patch("launcher.os.name", "nt"):
            self.assertEqual(launcher.executable_name('"C:\\Program Files\\OpenCode\\opencode.exe" --standalone'), "opencode.exe")

    @patch.dict("launcher.os.environ", {"HTTP_PROXY": "http://inherited:8080", "NO_PROXY": "localhost"}, clear=True)
    @patch("launcher.subprocess.Popen")
    def test_launch_can_clear_inherited_proxy_environment(self, popen):
        launcher.launch("example.exe", 8080, use_proxy_env=False, clear_proxy_env=True)
        args, kwargs = popen.call_args
        self.assertNotIn("HTTP_PROXY", kwargs["env"])
        self.assertNotIn("NO_PROXY", kwargs["env"])
        self.assertFalse(kwargs["shell"])

    @patch("launcher.subprocess.Popen")
    def test_launch_passes_proxy_environment(self, popen):
        launcher.launch("opencode", 8080)
        args, kwargs = popen.call_args
        self.assertIn("--standalone", args[0] if isinstance(args[0], str) else args[0])
        self.assertEqual(kwargs["env"]["HTTP_PROXY"], "http://127.0.0.1:8080")
        self.assertEqual(kwargs["env"]["HTTPS_PROXY"], "http://127.0.0.1:8080")
        self.assertNotIn("NO_PROXY", kwargs["env"])
        self.assertFalse(kwargs["shell"])


if __name__ == "__main__":
    unittest.main()

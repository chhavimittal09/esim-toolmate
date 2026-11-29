import subprocess
import unittest
from unittest import mock

import helpers  # noqa: F401
from utils.command_runner import run_command


class CommandRunnerTests(unittest.TestCase):
    def test_success_uses_no_shell_and_captures_output(self):
        completed = subprocess.CompletedProcess(["x"], 0, stdout="out", stderr="err")
        with mock.patch("utils.command_runner.subprocess.run", return_value=completed) as run:
            res = run_command(["x", "--v"], timeout=5)
        kwargs = run.call_args.kwargs
        self.assertIs(kwargs["shell"], False)
        self.assertEqual(kwargs["timeout"], 5)
        self.assertTrue(kwargs["capture_output"])
        self.assertTrue(res.ok)
        self.assertEqual(res.output, "out\nerr")

    def test_missing_executable_is_reported_not_raised(self):
        with mock.patch("utils.command_runner.subprocess.run", side_effect=FileNotFoundError):
            res = run_command(["nope"])
        self.assertFalse(res.ok)
        self.assertIn("not found", res.error)

    def test_timeout_is_reported(self):
        exc = subprocess.TimeoutExpired(cmd=["x"], timeout=1, output=b"partial")
        with mock.patch("utils.command_runner.subprocess.run", side_effect=exc):
            res = run_command(["x"], timeout=1)
        self.assertTrue(res.timed_out)
        self.assertFalse(res.ok)
        self.assertEqual(res.stdout, "partial")

    def test_permission_error(self):
        with mock.patch("utils.command_runner.subprocess.run", side_effect=PermissionError):
            self.assertEqual(run_command(["x"]).returncode, 126)

    def test_string_command_rejected(self):
        with self.assertRaises(TypeError):
            run_command("echo hi; rm -rf /")
        with self.assertRaises(TypeError):
            run_command(["ok", 5])


if __name__ == "__main__":
    unittest.main()

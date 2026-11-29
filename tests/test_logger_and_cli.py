import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path
from unittest import mock

import helpers
import cli
from core.tool_manager import ToolManager
from utils.logger import log_event, read_log_entries, setup_logging, shutdown_logging
from utils.table import format_table


class LoggingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(shutdown_logging)
        self.file = Path(self.tmp.name) / "sub" / "log.jsonl"

    def test_structured_entries_written_and_read(self):
        logger = setup_logging(self.file)
        log_event(logger, "install.start", tool="ngspice", dry_run=True)
        log_event(logger, "install.result", level=40, status="failed")
        shutdown_logging()
        lines = self.file.read_text(encoding="utf-8").splitlines()
        first = json.loads(lines[0])
        self.assertEqual((first["event"], first["tool"], first["dry_run"], first["level"]), ("install.start", "ngspice", True, "INFO"))
        self.assertIn("timestamp", first)
        entries = read_log_entries(self.file, limit=1)
        self.assertEqual(entries[0]["status"], "failed")

    def test_read_missing_file_and_malformed_lines(self):
        self.assertEqual(read_log_entries(Path(self.tmp.name) / "none.jsonl"), [])
        self.file.parent.mkdir(parents=True)
        self.file.write_text('{"event": "a"}\nnot json\n', encoding="utf-8")
        entries = read_log_entries(self.file)
        self.assertEqual(entries[1]["event"], "unparsed-line")


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(shutdown_logging)
        self.log = Path(self.tmp.name) / "log.jsonl"

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(["--log-file", str(self.log), *argv])
        return code, out.getvalue(), err.getvalue()

    def test_no_command_prints_help_and_returns_usage_code(self):
        code, out, _ = self.run_cli()
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("usage", out.lower())

    def test_unknown_tool_exit_code(self):
        code, _, err = self.run_cli("install", "doesnotexist", "--dry-run")
        self.assertEqual(code, cli.EXIT_USAGE)
        self.assertIn("Unknown tool", err)

    def test_bad_config_reported(self):
        bad = Path(self.tmp.name) / "bad.json"
        bad.write_text("{}", encoding="utf-8")
        code, _, err = self.run_cli("--config", str(bad), "list")
        self.assertEqual(code, cli.EXIT_ERROR)
        self.assertIn("Invalid configuration", err)

    def test_list_runs_and_logs_command_reads_log(self):
        code, out, _ = self.run_cli("list")
        self.assertEqual(code, 0)
        self.assertIn("ngspice", out)
        code, out, _ = self.run_cli("logs", "--lines", "5")
        self.assertEqual(code, 0)
        self.assertIn("session.start", out)

    def test_install_dry_run_via_cli_with_fake_system(self):
        runner = helpers.FakeRunner()
        adapter, _ = helpers.linux_adapter()
        manager = ToolManager(helpers.shipped_tools(), adapter, setup_logging(self.log))
        manager.version_checker._which = lambda n: None
        manager.version_checker._glob = lambda p: []
        with mock.patch("cli.ToolManager.create", return_value=manager):
            code, out, _ = self.run_cli("install", "ngspice", "--dry-run")
        self.assertEqual(code, 0)
        self.assertIn("apt-get install -y ngspice", out)

    def test_prompt_confirm_defaults_to_no(self):
        with mock.patch("builtins.input", return_value=""), redirect_stdout(io.StringIO()):
            self.assertFalse(cli.prompt_confirm("x"))
        with mock.patch("builtins.input", return_value="y"), redirect_stdout(io.StringIO()):
            self.assertTrue(cli.prompt_confirm("x"))
        with mock.patch("builtins.input", side_effect=EOFError), redirect_stdout(io.StringIO()):
            self.assertFalse(cli.prompt_confirm("x"))

    def test_table_formatting(self):
        text = format_table(["A", "Bee"], [["1", "x"], ["long", "y"]])
        self.assertEqual(text.splitlines()[0], "A     Bee")
        self.assertEqual(len(text.splitlines()), 4)


if __name__ == "__main__":
    unittest.main()

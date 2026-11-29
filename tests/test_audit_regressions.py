"""Regression tests for defects found in the pre-evaluation audit, plus
integration-style tests that wire the REAL ToolManager/Installer/VersionChecker
to a *stateful fake* system, so we can check what is really executed."""
import io
import logging
import unittest
from contextlib import redirect_stdout

import helpers
import cli
from core.dependency_checker import DependencyChecker, STATE_UNSUPPORTED_OS
from core.models import OperationStatus
from core.tool_manager import ToolManager
from core.version_checker import VersionChecker, natural_key
from platforms.base import PlatformAdapter, UpdateState
from platforms.windows import parse_winget_row


class FakeUbuntu:
    """Pretends to be an Ubuntu box: ngspice appears on PATH only after 'apt-get install' ran."""

    def __init__(self, install_rc=0, install_makes_tool_visible=True):
        self.installed = False
        self.install_rc, self.visible = install_rc, install_makes_tool_visible
        adapter, self.runner = helpers.linux_adapter(self.handle)
        self.runner.handler = self.handle
        which = lambda n: "/usr/bin/ngspice" if (n == "ngspice" and self.installed) else None
        checker = VersionChecker(runner=self.runner, which=which, glob_func=lambda p: [])
        self.manager = ToolManager(helpers.shipped_tools(), adapter, logging.getLogger("fake-ubuntu"), checker)

    def handle(self, argv):
        if argv[:2] == ["apt-cache", "policy"]:
            return helpers.result(argv, out="ngspice:\n  Candidate: 9.9-1\n")
        if argv[:3] == ["apt-get", "install", "-y"]:
            if self.install_rc == 0 and self.visible:
                self.installed = True
            return helpers.result(argv, rc=self.install_rc, err="" if self.install_rc == 0 else "E: failed")
        if argv[-1:] == ["--version"]:
            return helpers.result(argv, out="** ngspice-9.9 : Circuit level simulation program")
        return helpers.result(argv)

    def mutating_calls(self):
        return [c for c in self.runner.calls if c[:1] in (["apt-get"], ["sudo"]) and "install" in c or c == ["apt-get", "update"]]


class DryRunAndConfirmationIntegration(unittest.TestCase):
    def test_dry_run_runs_no_mutating_command_with_real_wiring(self):
        fake = FakeUbuntu()
        res = fake.manager.install("ngspice", dry_run=True)
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assertEqual(fake.mutating_calls(), [])
        self.assertFalse(fake.installed)

    def test_update_dry_run_only_runs_read_only_queries(self):
        fake = FakeUbuntu()
        fake.installed = True
        fake.manager.update("ngspice", dry_run=True)
        for call in fake.runner.calls:
            self.assertNotIn("install", call)
            self.assertNotEqual(call[:2], ["apt-get", "update"])

    def test_no_confirmation_no_install(self):
        fake = FakeUbuntu()
        for confirm in (None, lambda p: False):
            res = fake.manager.install("ngspice", confirm=confirm)
            self.assertEqual(res.status, OperationStatus.CANCELLED)
        self.assertEqual(fake.mutating_calls(), [])

    def test_success_requires_the_executable_to_be_found_afterwards(self):
        fake = FakeUbuntu()
        res = fake.manager.install("ngspice", confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.SUCCESS)
        self.assertIn("/usr/bin/ngspice", res.message)
        self.assertIn("9.9", res.message)
        # the executable was really asked for its version after the install
        self.assertEqual(fake.runner.calls[-1], ["/usr/bin/ngspice", "--version"])

    def test_package_manager_ok_but_executable_missing_is_not_success(self):
        fake = FakeUbuntu(install_makes_tool_visible=False)
        res = fake.manager.install("ngspice", confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.VERIFICATION_FAILED)

    def test_failed_install_is_not_success_and_not_verified(self):
        fake = FakeUbuntu(install_rc=100)
        res = fake.manager.install("ngspice", confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.FAILED)


class SearchPathOrdering(unittest.TestCase):
    def test_natural_key_orders_numbers_numerically(self):
        self.assertEqual(sorted(["KiCad/9.0", "KiCad/10.0", "KiCad/8.0"], key=natural_key, reverse=True),
                         ["KiCad/10.0", "KiCad/9.0", "KiCad/8.0"])

    def test_detection_prefers_kicad_10_over_9(self):
        tools = helpers.shipped_tools()
        runner = helpers.FakeRunner(lambda a: helpers.result(a, out="10.0.0"))
        checker = VersionChecker(runner=runner, which=lambda n: None,
                                 glob_func=lambda p: ["C:/KiCad/9.0/bin/kicad-cli.exe", "C:/KiCad/10.0/bin/kicad-cli.exe"],
                                 expandvars=lambda s: s)
        self.assertEqual(checker.detect(tools["kicad"], "windows").path, "C:/KiCad/10.0/bin/kicad-cli.exe")


class UnsupportedOsDetection(unittest.TestCase):
    def test_unknown_os_is_not_reported_as_missing(self):
        tools = helpers.shipped_tools()
        checker = DependencyChecker(VersionChecker(runner=helpers.FakeRunner(), which=lambda n: "/x/ngspice"), "darwin")
        status = checker.check_tool(tools["ngspice"])
        self.assertEqual(status.state, STATE_UNSUPPORTED_OS)

    def test_check_command_does_not_claim_all_is_well(self):
        adapter, _ = helpers.linux_adapter()
        adapter.os_key = "darwin"
        manager = ToolManager(helpers.shipped_tools(), adapter, logging.getLogger("x"))
        out = io.StringIO()
        with redirect_stdout(out):
            code = cli.cmd_check(manager)
        self.assertEqual(code, cli.EXIT_UNSUPPORTED)
        self.assertNotIn("All registered tools are present", out.getvalue())


class WingetUntrackedPackage(unittest.TestCase):
    UNTRACKED = "Name   Id           Version\n-----------------------\nKiCad  KiCad.KiCad  9.0.1\n"

    def test_row_without_source(self):
        self.assertEqual(parse_winget_row(self.UNTRACKED, "KiCad.KiCad"), ("9.0.1", None, None))

    def test_untracked_install_is_unknown_not_up_to_date(self):
        adapter, _ = helpers.windows_adapter(lambda a: helpers.result(a, out=self.UNTRACKED))
        status = adapter.check_updates(["KiCad.KiCad"])["KiCad.KiCad"]
        self.assertEqual(status.state, UpdateState.UNKNOWN)
        self.assertIn("winget source", status.detail)


class FailureClassification(unittest.TestCase):
    def kind(self, err, rc=100):
        return PlatformAdapter.classify_failure(helpers.result(rc=rc, err=err))

    def test_non_root_apt_is_permission(self):
        self.assertEqual(self.kind("E: Could not open lock file - open (13: Permission denied)\n"
                                   "E: Unable to acquire the dpkg frontend lock, are you root?"), "permission")

    def test_lock_held_by_other_process(self):
        self.assertEqual(self.kind("E: Could not get lock /var/lib/dpkg/lock-frontend. It is held by process 1234"), "locked")

    def test_generic_text_with_word_administrator_is_not_permission(self):
        self.assertEqual(self.kind("Package maintained by the administrator team failed to build"), "other")


class ConsoleEncodingAndArguments(unittest.TestCase):
    def test_stream_with_legacy_codepage_does_not_crash(self):
        stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        with self.assertRaises(UnicodeEncodeError):
            stream.write("\u2588"); stream.flush()
        stream = io.TextIOWrapper(io.BytesIO(), encoding="cp1252")
        cli.make_stream_safe(stream)
        stream.write("progress \u2588\u2592"); stream.flush()          # must not raise

    def test_non_positive_timeout_rejected(self):
        code = cli.main(["--log-file", str(helpers.ROOT / "logs" / "unused.jsonl"), "install", "ngspice", "--timeout", "0"])
        self.assertEqual(code, cli.EXIT_USAGE)

    def test_progress_glyph_lines_skipped_in_failure_message(self):
        from core.installer import failure_message
        adapter, _ = helpers.linux_adapter()
        msg = failure_message(adapter, helpers.result(rc=1, out="Downloading\n\u2588\u2588\u2592 50%\n-\n"), "Installation")
        self.assertIn("Downloading", msg)
        self.assertNotIn("\u2588", msg)


if __name__ == "__main__":
    unittest.main()

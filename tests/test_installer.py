import dataclasses
import logging
import unittest

import helpers
from core.installer import Installer
from core.models import OperationStatus
from platforms.base import UpdateState


class Sequence_:
    """check_tool stub: returns installed/not-installed statuses in order (last one repeats)."""

    def __init__(self, tool, *installed_flags):
        self.tool, self.flags, self.n = tool, installed_flags, 0

    def __call__(self, tool):
        flag = self.flags[min(self.n, len(self.flags) - 1)]
        self.n += 1
        return helpers.status_for(tool, flag, "9.9" if flag else None)


def install_calls(runner):
    return [c for c in runner.calls if "install" in c]


class InstallerLinuxTests(unittest.TestCase):
    def setUp(self):
        self.tools = helpers.shipped_tools()
        self.log = logging.getLogger("test-installer")

    def make(self, handler=None, flags=(False, True), **adapter_kw):
        adapter, runner = helpers.linux_adapter(handler or self.default_handler, **adapter_kw)
        tool = self.tools["ngspice"]
        return Installer(adapter, Sequence_(tool, *flags), self.log), runner, tool

    @staticmethod
    def default_handler(argv):
        if argv[:2] == ["apt-cache", "policy"]:
            return helpers.result(argv, out="ngspice:\n  Candidate: 9.9-1\n")
        return helpers.result(argv)

    def test_dry_run_executes_nothing_and_needs_no_confirmation(self):
        inst, runner, tool = self.make()
        res = inst.install(tool, dry_run=True, confirm=None)
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assertEqual(runner.calls, [])                       # nothing at all was executed
        self.assertEqual(res.command, ("apt-get", "install", "-y", "ngspice"))
        self.assertIn("apt-get install -y ngspice", res.message)

    def test_declined_confirmation_runs_no_install(self):
        inst, runner, tool = self.make()
        res = inst.install(tool, confirm=lambda prompt: False)
        self.assertEqual(res.status, OperationStatus.CANCELLED)
        self.assertEqual(install_calls(runner), [])

    def test_no_confirm_callback_means_no_install(self):
        inst, runner, tool = self.make()
        self.assertEqual(inst.install(tool).status, OperationStatus.CANCELLED)
        self.assertEqual(install_calls(runner), [])

    def test_confirmation_prompt_shows_command(self):
        inst, _, tool = self.make()
        seen = []
        inst.install(tool, confirm=lambda p: seen.append(p) or False)
        self.assertIn("apt-get install -y ngspice", seen[0])

    def test_successful_install_is_verified(self):
        inst, runner, tool = self.make()
        res = inst.install(tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.SUCCESS)
        self.assertEqual(len(install_calls(runner)), 1)

    def test_success_not_claimed_if_verification_fails(self):
        inst, _, tool = self.make(flags=(False, False))
        res = inst.install(tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.VERIFICATION_FAILED)
        self.assertIn("NOT claimed", res.message)

    def test_failed_installation_nonzero_exit(self):
        def handler(argv):
            if argv[:2] == ["apt-cache", "policy"]:
                return self.default_handler(argv)
            return helpers.result(argv, rc=100, err="E: Could not get lock. Are you root?")
        inst, _, tool = self.make(handler)
        res = inst.install(tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.FAILED)
        self.assertIn("permission", res.message)

    def test_failed_installation_network(self):
        def handler(argv):
            if argv[:2] == ["apt-cache", "policy"]:
                return self.default_handler(argv)
            return helpers.result(argv, rc=100, err="Temporary failure resolving 'archive.ubuntu.com'")
        inst, _, tool = self.make(handler)
        res = inst.install(tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.FAILED)
        self.assertIn("network", res.message)

    def test_timeout_is_failure(self):
        def handler(argv):
            if argv[:2] == ["apt-cache", "policy"]:
                return self.default_handler(argv)
            return helpers.result(argv, rc=-1, timed_out=True, error="timed out after 1s")
        inst, _, tool = self.make(handler)
        res = inst.install(tool, confirm=lambda p: True, timeout=1)
        self.assertEqual(res.status, OperationStatus.FAILED)
        self.assertIn("in time", res.message)

    def test_package_not_in_catalogue_aborts_before_install(self):
        inst, runner, tool = self.make(lambda argv: helpers.result(argv, out="", err="N: Unable to locate package"))
        res = inst.install(tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.FAILED)
        self.assertEqual(install_calls(runner), [])

    def test_already_installed_is_not_reinstalled(self):
        inst, runner, tool = self.make(flags=(True,))
        res = inst.install(tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.ALREADY_INSTALLED)
        self.assertEqual(runner.calls, [])

    def test_unsupported_distribution(self):
        inst, runner, tool = self.make(release=helpers.FEDORA_RELEASE)
        res = inst.install(tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.UNSUPPORTED)
        self.assertEqual(runner.calls, [])

    def test_missing_package_manager(self):
        inst, _, tool = self.make(apt=False)
        self.assertEqual(inst.install(tool, dry_run=True).status, OperationStatus.UNSUPPORTED)


class InstallerWindowsTests(unittest.TestCase):
    def setUp(self):
        self.tools = helpers.shipped_tools()
        self.log = logging.getLogger("test-installer-win")

    def test_ngspice_unverified_on_windows_is_unsupported(self):
        adapter, runner = helpers.windows_adapter()
        res = Installer(adapter, Sequence_(None, False), self.log).install(self.tools["ngspice"], confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.UNSUPPORTED)
        self.assertIn("configuration required", res.message)
        self.assertEqual(runner.calls, [])

    def test_kicad_dry_run_on_windows(self):
        adapter, runner = helpers.windows_adapter()
        res = Installer(adapter, Sequence_(None, False), self.log).install(self.tools["kicad"], dry_run=True)
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assertEqual(res.command[:4], ("winget", "install", "--id", "KiCad.KiCad"))
        self.assertEqual(runner.calls, [])

    def test_winget_failure_is_reported(self):
        def handler(argv):
            if argv[1] == "show":
                return helpers.result(argv, out="Found KiCad")
            return helpers.result(argv, rc=-1978335189, err="0x80072ee7 : internet connection")
        adapter, _ = helpers.windows_adapter(handler)
        res = Installer(adapter, Sequence_(None, False), self.log).install(self.tools["kicad"], confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.FAILED)
        self.assertIn("network", res.message)

    def test_winget_missing(self):
        adapter, _ = helpers.windows_adapter(winget=False)
        res = Installer(adapter, Sequence_(None, False), self.log).install(self.tools["kicad"], dry_run=True)
        self.assertEqual(res.status, OperationStatus.UNSUPPORTED)
        self.assertIn("App Installer", res.message)


if __name__ == "__main__":
    unittest.main()

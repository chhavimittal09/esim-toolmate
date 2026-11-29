"""Regression tests for defects found in the second audit round.

Every defect below was first reproduced by hand (see docs/AUDIT_REPORT.md) and
each test here fails on the pre-fix code.
"""
import io
import json
import logging
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import helpers
import cli
from core.config_manager import ConfigError, parse_config
from core.models import OperationResult, OperationStatus
from core.tool_manager import ToolManager
from core.version_checker import VersionChecker, natural_key
from utils.logger import read_log_entries

LOG = logging.getLogger("audit-round2")


def shipped_dict():
    return json.loads((helpers.ROOT / "config" / "tools.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- cli: menu
class _StubManager:
    """Just enough ToolManager for run_menu: records which tool each install targets."""

    def __init__(self):
        self.tools = {"kicad": object(), "ngspice": object()}
        self.installs = []

    def install(self, name, dry_run=False, confirm=None, timeout=0):
        self.installs.append(name)
        return OperationResult(OperationStatus.DRY_RUN, name, "stub")


class MenuToolPickerTests(unittest.TestCase):
    def run_menu(self, answers):
        manager = _StubManager()
        with mock.patch("builtins.input", side_effect=answers), redirect_stdout(io.StringIO()) as out:
            cli.run_menu(manager, Path("unused.jsonl"))
        return manager, out.getvalue()

    def test_zero_negative_and_too_large_numbers_select_nothing(self):
        # Before the fix, "0" silently chose the LAST tool and "-1" the second to last.
        manager, out = self.run_menu(["4", "0", "4", "-1", "4", "3", "4", "abc", "0"])
        self.assertEqual(manager.installs, [])
        self.assertEqual(out.count("Invalid choice."), 4)

    def test_valid_numbers_still_work(self):
        manager, _ = self.run_menu(["4", "1", "4", "2", "0"])
        self.assertEqual(manager.installs, ["kicad", "ngspice"])


class TimeoutArgumentTests(unittest.TestCase):
    def test_nan_inf_zero_and_text_rejected(self):
        import argparse
        for bad in ("nan", "inf", "-inf", "0", "-3", "abc", ""):
            with self.subTest(bad=bad), self.assertRaises(argparse.ArgumentTypeError):
                cli.positive_float(bad)

    def test_normal_value_accepted(self):
        self.assertEqual(cli.positive_float("12.5"), 12.5)


# ------------------------------------------------------------------ logging
class LogReaderTests(unittest.TestCase):
    def test_valid_json_that_is_not_an_object_is_kept_as_raw_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.jsonl"
            path.write_text('{"event": "ok", "level": "INFO"}\n[1, 2]\n42\n"text"\nnull\n', encoding="utf-8")
            entries = read_log_entries(path, limit=0)
            self.assertEqual(len(entries), 5)
            self.assertTrue(all(isinstance(e, dict) for e in entries))
            self.assertEqual([e["event"] for e in entries], ["ok"] + ["unparsed-line"] * 4)
            buf = io.StringIO()
            with redirect_stdout(buf):                  # used to raise AttributeError
                self.assertEqual(cli.cmd_logs(path, 0, False), cli.EXIT_OK)
            self.assertIn("unparsed-line", buf.getvalue())


# ------------------------------------------------------------------- config
class ConfigStrictnessTests(unittest.TestCase):
    def test_boolean_schema_version_rejected(self):
        data = shipped_dict()
        data["schema_version"] = True            # True == 1 in Python
        with self.assertRaises(ConfigError):
            parse_config(data)

    def test_nan_and_infinite_version_timeout_rejected(self):
        for raw in ("NaN", "Infinity", "-Infinity"):
            with self.subTest(raw=raw):
                text = json.dumps(shipped_dict()).replace('"timeout": 20', f'"timeout": {raw}', 1)
                with self.assertRaises(ConfigError):
                    parse_config(json.loads(text))        # json.loads accepts NaN/Infinity by default

    def test_shipped_config_still_valid(self):
        self.assertEqual(set(parse_config(shipped_dict())), {"kicad", "ngspice"})


class NaturalKeyTests(unittest.TestCase):
    def test_superscript_digit_does_not_crash(self):
        natural_key("KiCad/9\u00b29/bin")           # used to raise ValueError from int('\u00b2')

    def test_numeric_ordering_unchanged(self):
        self.assertEqual(sorted(["KiCad/9.0", "KiCad/10.0", "KiCad/8.0"], key=natural_key),
                         ["KiCad/8.0", "KiCad/9.0", "KiCad/10.0"])


# --------------------------------------------- installer: honest verification
class Box:
    """A stateful fake Ubuntu where the test chooses what appears on PATH after 'apt-get install'."""

    def __init__(self, tool_name, exe_path, exe_runs=True, version_out="", root=True, sudo=True):
        self.tool_name, self.exe_path, self.exe_runs, self.version_out = tool_name, exe_path, exe_runs, version_out
        self.installed = False
        adapter, self.runner = helpers.linux_adapter(self.handle, root=root, sudo=sudo)
        which = lambda n: self.exe_path if (self.installed and n == self.exe_name) else None
        self.exe_name = exe_path.rsplit("/", 1)[-1]
        checker = VersionChecker(runner=self.runner, which=which, glob_func=lambda p: [])
        self.manager = ToolManager(helpers.shipped_tools(), adapter, LOG, checker)

    def handle(self, argv):
        if argv[:2] == ["apt-cache", "policy"]:
            return helpers.result(argv, out=f"{self.tool_name}:\n  Candidate: 9.9-1\n")
        if "install" in argv and "apt-get" in argv:
            self.installed = True
            return helpers.result(argv)
        if argv[0] == self.exe_path:
            if not self.exe_runs:
                return helpers.result(argv, rc=126, error=f"permission denied running: {argv[0]}")
            return helpers.result(argv, out=self.version_out)
        return helpers.result(argv)


class InstallVerificationTests(unittest.TestCase):
    def test_executable_found_but_not_runnable_is_not_success(self):
        box = Box("ngspice", "/usr/bin/ngspice", exe_runs=False)
        res = box.manager.install("ngspice", confirm=lambda m: True)
        self.assertEqual(res.status, OperationStatus.VERIFICATION_FAILED)   # was SUCCESS before the fix
        self.assertIn("NOT claimed", res.message)
        self.assertIn("permission denied", res.message)

    def test_executable_with_unparsable_output_is_not_success(self):
        box = Box("ngspice", "/usr/bin/ngspice", version_out="hello world")
        res = box.manager.install("ngspice", confirm=lambda m: True)
        self.assertEqual(res.status, OperationStatus.VERIFICATION_FAILED)

    def test_runnable_executable_with_version_is_success(self):
        box = Box("ngspice", "/usr/bin/ngspice", version_out="** ngspice-9.9 : Circuit level simulation program")
        res = box.manager.install("ngspice", confirm=lambda m: True)
        self.assertEqual(res.status, OperationStatus.SUCCESS)
        self.assertIn("9.9", res.message)

    def test_presence_only_tool_is_success_without_executing_it(self):
        # Ubuntu's KiCad: only the GUI 'kicad' exists (no kicad-cli before v7). It is located, never run.
        box = Box("kicad", "/usr/bin/kicad")
        res = box.manager.install("kicad", confirm=lambda m: True)
        self.assertEqual(res.status, OperationStatus.SUCCESS)
        self.assertIn("not executed", res.message)
        self.assertNotIn(["/usr/bin/kicad"], [c[:1] for c in box.runner.calls])
        self.assertNotIn(["/usr/bin/kicad", "--version"], box.runner.calls)

    def test_detection_marks_presence_only(self):
        tools = helpers.shipped_tools()
        runner = helpers.FakeRunner()
        checker = VersionChecker(runner=runner, which=lambda n: "/usr/bin/kicad" if n == "kicad" else None,
                                 glob_func=lambda p: [])
        det = checker.detect(tools["kicad"], "linux")
        self.assertTrue(det.installed and det.presence_only and det.version is None)


# ------------------------------- never ask approval for an impossible command
class CannotElevateTests(unittest.TestCase):
    def test_install_without_root_or_sudo_does_not_prompt_or_run(self):
        box = Box("ngspice", "/usr/bin/ngspice", root=False, sudo=False)
        prompts = []
        res = box.manager.install("ngspice", confirm=lambda m: prompts.append(m) or True)
        self.assertEqual(res.status, OperationStatus.UNSUPPORTED)
        self.assertEqual(prompts, [])                                   # user was never asked
        self.assertFalse(box.installed)
        self.assertIn("Re-run this tool as root", res.message)

    def test_dry_run_still_previews_without_root_or_sudo(self):
        box = Box("ngspice", "/usr/bin/ngspice", root=False, sudo=False)
        res = box.manager.install("ngspice", dry_run=True)
        self.assertEqual(res.status, OperationStatus.DRY_RUN)

    def test_refresh_without_root_or_sudo_does_not_prompt_or_run(self):
        box = Box("ngspice", "/usr/bin/ngspice", root=False, sudo=False)
        prompts = []
        res = box.manager.updates.refresh_index(lambda m: prompts.append(m) or True)
        self.assertEqual(res.status, OperationStatus.UNSUPPORTED)
        self.assertEqual(prompts, [])
        self.assertNotIn(["apt-get", "update"], box.runner.calls)

    def test_upgrade_without_root_or_sudo_does_not_prompt_or_run(self):
        box = Box("ngspice", "/usr/bin/ngspice", version_out="** ngspice-9.1 : x", root=False, sudo=False)
        box.installed = True
        base = box.handle

        def handle(argv):
            if argv[:3] == ["apt", "list", "--upgradable"]:
                return helpers.result(argv, out=helpers.APT_UPGRADABLE)
            if argv[:2] == ["dpkg-query", "-W"]:
                return helpers.result(argv, out="install ok installed|9.1-1")
            return base(argv)

        box.runner.handler = handle
        prompts = []
        res = box.manager.update("ngspice", confirm=lambda m: prompts.append(m) or True)
        self.assertEqual(res.status, OperationStatus.UNSUPPORTED)
        self.assertEqual(prompts, [])
        self.assertFalse(any(c[:2] == ["apt-get", "install"] for c in box.runner.calls))

    def test_sudo_present_means_elevation_is_possible(self):
        adapter, _ = helpers.linux_adapter(root=False, sudo=True)
        self.assertTrue(adapter.can_elevate())
        adapter, _ = helpers.windows_adapter(admin=False)
        self.assertTrue(adapter.can_elevate())          # Windows can raise UAC itself


# ------------------------ dry-run: an ALLOWLIST of read-only commands (strong)
def is_read_only(argv):
    """True only for commands that cannot change the system. Anything unknown fails the test."""
    if argv[-1:] == ["--version"]:                                   # executable version probe
        return True
    return (argv[:2] == ["apt-cache", "policy"] or argv[:3] == ["apt", "list", "--upgradable"]
            or argv[:2] == ["dpkg-query", "-W"] or argv[:2] in (["winget", "list"], ["winget", "show"]))


class DryRunAllowlistTests(unittest.TestCase):
    def assert_only_read_only(self, runner):
        offenders = [c for c in runner.calls if not is_read_only(c)]
        self.assertEqual(offenders, [], "dry-run executed a command that is not provably read-only")

    def test_linux_install_dry_run(self):
        box = Box("ngspice", "/usr/bin/ngspice")
        res = box.manager.install("ngspice", dry_run=True, confirm=lambda m: self.fail("must not prompt"))
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assert_only_read_only(box.runner)

    def test_linux_update_dry_run(self):
        box = Box("ngspice", "/usr/bin/ngspice", version_out="** ngspice-9.1 : x")
        box.installed = True
        base = box.handle

        def handle(argv):
            if argv[:3] == ["apt", "list", "--upgradable"]:
                return helpers.result(argv, out=helpers.APT_UPGRADABLE)
            if argv[:2] == ["dpkg-query", "-W"]:
                return helpers.result(argv, out="install ok installed|9.1-1")
            return base(argv)

        box.runner.handler = handle
        res = box.manager.update("ngspice", dry_run=True, confirm=lambda m: self.fail("must not prompt"))
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assertTrue(box.runner.calls)
        self.assert_only_read_only(box.runner)

    def test_windows_install_and_update_dry_run(self):
        installed = {"kicad": False}

        def handle(argv):
            if argv[:2] == ["winget", "list"]:
                return helpers.result(argv, out=helpers.WINGET_LIST_UPDATE)
            if argv[-1:] == ["--version"]:
                return helpers.result(argv, out="9.0.1")
            return helpers.result(argv)

        adapter, runner = helpers.windows_adapter(handle)
        which = lambda n: "C:/KiCad/bin/kicad-cli.exe" if installed["kicad"] and n == "kicad-cli" else None
        checker = VersionChecker(runner=runner, which=which, glob_func=lambda p: [])
        manager = ToolManager(helpers.shipped_tools(), adapter, LOG, checker)

        res = manager.install("kicad", dry_run=True, confirm=lambda m: self.fail("must not prompt"))
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assertEqual(res.command[:2], ("winget", "install"))
        installed["kicad"] = True                                        # now pretend it is installed
        res = manager.update("kicad", dry_run=True, confirm=lambda m: self.fail("must not prompt"))
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assertEqual(res.command[:2], ("winget", "upgrade"))
        self.assert_only_read_only(runner)                               # 'winget upgrade/install' never ran

    def test_the_allowlist_itself_rejects_mutating_commands(self):
        for argv in (["apt-get", "install", "-y", "x"], ["sudo", "apt-get", "update"], ["winget", "upgrade", "--id", "x"],
                     ["winget", "install", "--id", "x"], ["apt-get", "remove", "x"], ["rm", "-rf", "/"]):
            self.assertFalse(is_read_only(argv), argv)


if __name__ == "__main__":
    unittest.main()

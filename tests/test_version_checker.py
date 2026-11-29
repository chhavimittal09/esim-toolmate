import unittest

import helpers
from core.version_checker import (VersionChecker, compare_versions, meets_minimum, parse_version, version_tuple)


class ParsingTests(unittest.TestCase):
    def setUp(self):
        self.tools = helpers.shipped_tools()

    def test_parse_ngspice_banner(self):
        pattern = self.tools["ngspice"].version.pattern
        text = "******\n** ngspice-9.9 : Circuit level simulation program\n** The U. C. Berkeley CAPS Program\n"
        self.assertEqual(parse_version(text, pattern), "9.9")

    def test_parse_ngspice_with_patch_level(self):
        self.assertEqual(parse_version("ngspice-9.9.1 : x", self.tools["ngspice"].version.pattern), "9.9.1")

    def test_parse_kicad_plain(self):
        self.assertEqual(parse_version("9.0.3\n", self.tools["kicad"].version.pattern), "9.0.3")

    def test_no_match_returns_none(self):
        self.assertIsNone(parse_version("command failed", self.tools["kicad"].version.pattern))


class ComparisonTests(unittest.TestCase):
    def test_compare(self):
        self.assertEqual(compare_versions("8.0.4", "8.0.10"), -1)
        self.assertEqual(compare_versions("9.0", "8.9.9"), 1)
        self.assertEqual(compare_versions("8", "8.0.0"), 0)
        self.assertEqual(compare_versions("42", "9"), 1)          # numeric, not string, comparison

    def test_suffixes_ignored(self):
        self.assertEqual(version_tuple("7.0.11-1~ubuntu22.04"), (7, 0, 11))

    def test_invalid(self):
        with self.assertRaises(ValueError):
            compare_versions("abc", "1.0")

    def test_meets_minimum(self):
        self.assertTrue(meets_minimum("8.0", None))
        self.assertTrue(meets_minimum("8.0", "8.0"))
        self.assertFalse(meets_minimum("7.9", "8.0"))


class ExecutableDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tools = helpers.shipped_tools()

    def test_found_on_path_and_version_read(self):
        runner = helpers.FakeRunner(lambda argv: helpers.result(argv, out="** ngspice-9.9 : Circuit level simulation program"))
        checker = VersionChecker(runner=runner, which=lambda n: "/usr/bin/ngspice" if n == "ngspice" else None)
        det = checker.detect(self.tools["ngspice"], "linux")
        self.assertTrue(det.installed)
        self.assertEqual((det.path, det.version), ("/usr/bin/ngspice", "9.9"))
        self.assertEqual(runner.calls[0], ["/usr/bin/ngspice", "--version"])

    def test_not_found(self):
        checker = VersionChecker(runner=helpers.FakeRunner(), which=lambda n: None, glob_func=lambda p: [])
        self.assertFalse(checker.detect(self.tools["ngspice"], "linux").installed)

    def test_windows_search_path_used_and_newest_first(self):
        runner = helpers.FakeRunner(lambda argv: helpers.result(argv, out="9.0.1"))
        checker = VersionChecker(
            runner=runner, which=lambda n: None,
            glob_func=lambda p: ["C:/Program Files/KiCad/8.0/bin/kicad-cli.exe", "C:/Program Files/KiCad/9.0/bin/kicad-cli.exe"],
            expandvars=lambda s: s.replace("%ProgramFiles%", "C:/Program Files"))
        det = checker.detect(self.tools["kicad"], "windows")
        self.assertEqual(det.path, "C:/Program Files/KiCad/9.0/bin/kicad-cli.exe")

    def test_found_but_unparseable_version(self):
        runner = helpers.FakeRunner(lambda argv: helpers.result(argv, out="garbage"))
        checker = VersionChecker(runner=runner, which=lambda n: "/usr/bin/ngspice")
        det = checker.detect(self.tools["ngspice"], "linux")
        self.assertTrue(det.installed)
        self.assertIsNone(det.version)
        self.assertIn("pattern", det.error)

    def test_presence_only_executable_is_not_executed(self):
        runner = helpers.FakeRunner()
        checker = VersionChecker(runner=runner, which=lambda n: "/usr/bin/kicad" if n == "kicad" else None)
        det = checker.detect(self.tools["kicad"], "linux")
        self.assertTrue(det.installed)
        self.assertIsNone(det.version)
        self.assertEqual(runner.calls, [])

    def test_executable_that_cannot_run(self):
        runner = helpers.FakeRunner(lambda argv: helpers.result(argv, rc=126, err="", error="permission denied"))
        checker = VersionChecker(runner=runner, which=lambda n: "/usr/bin/ngspice")
        det = checker.detect(self.tools["ngspice"], "linux")
        self.assertTrue(det.installed)
        self.assertIsNone(det.version)


if __name__ == "__main__":
    unittest.main()

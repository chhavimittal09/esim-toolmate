import dataclasses
import unittest

import helpers
from core.dependency_checker import (STATE_MISSING, STATE_OK, STATE_OUTDATED, STATE_VERSION_UNKNOWN,
                                     DependencyChecker, check_environment)
from core.version_checker import VersionChecker


class DependencyTests(unittest.TestCase):
    def setUp(self):
        self.tools = helpers.shipped_tools()

    def test_missing_dependency_detected(self):
        checker = DependencyChecker(VersionChecker(runner=helpers.FakeRunner(), which=lambda n: None, glob_func=lambda p: []), "linux")
        statuses = checker.check_all(self.tools.values())
        self.assertEqual([s.state for s in statuses], [STATE_MISSING, STATE_MISSING])
        self.assertEqual(len(DependencyChecker.missing(statuses)), 2)

    def test_only_one_missing(self):
        runner = helpers.FakeRunner(lambda argv: helpers.result(argv, out="ngspice-9.9 : x"))
        which = lambda n: "/usr/bin/ngspice" if n == "ngspice" else None
        checker = DependencyChecker(VersionChecker(runner=runner, which=which, glob_func=lambda p: []), "linux")
        by_name = {s.tool.name: s.state for s in checker.check_all(self.tools.values())}
        self.assertEqual(by_name, {"kicad": STATE_MISSING, "ngspice": STATE_OK})

    def test_minimum_version_policy(self):
        tool = dataclasses.replace(self.tools["ngspice"], minimum_version="40")
        self.assertEqual(helpers.status_for(tool, True, "36").state, STATE_OUTDATED)
        self.assertEqual(helpers.status_for(tool, True, "42").state, STATE_OK)
        self.assertEqual(helpers.status_for(tool, True, None).state, STATE_VERSION_UNKNOWN)

    def test_no_policy_means_any_version_ok(self):
        self.assertEqual(helpers.status_for(self.tools["ngspice"], True, "1.0").state, STATE_OK)

    def test_environment_report(self):
        adapter, _ = helpers.linux_adapter(root=False)
        env = check_environment(adapter)
        self.assertEqual(env.package_manager, "apt")
        self.assertTrue(env.manager_usable)
        self.assertFalse(env.privileged)


if __name__ == "__main__":
    unittest.main()

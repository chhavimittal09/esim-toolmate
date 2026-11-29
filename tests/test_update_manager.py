import dataclasses
import logging
import unittest

import helpers
from core.models import OperationStatus
from core.update_manager import UpdateManager


def make(handler, flags=(True,)):
    adapter, runner = helpers.linux_adapter(handler)
    state = {"n": 0}

    def check_tool(tool):
        flag = flags[min(state["n"], len(flags) - 1)]
        state["n"] += 1
        return helpers.status_for(tool, flag, "9.1" if flag else None)

    return UpdateManager(adapter, check_tool, logging.getLogger("test-update")), runner


def apt_handler(upgradable=True, installed=True, upgrade_rc=0, after_upgrade_upgradable=False):
    state = {"upgraded": False}

    def handler(argv):
        if argv[0] == "apt":
            show = upgradable and not (state["upgraded"] and not after_upgrade_upgradable)
            return helpers.result(argv, out=helpers.APT_UPGRADABLE if show else "Listing...\n")
        if argv[0] == "dpkg-query":
            return helpers.result(argv, rc=0 if installed else 1, out="install ok installed|9.1-1" if installed else "")
        if "--only-upgrade" in argv:
            state["upgraded"] = upgrade_rc == 0
            return helpers.result(argv, rc=upgrade_rc, err="E: failure" if upgrade_rc else "")
        return helpers.result(argv)
    return handler


class UpdateManagerTests(unittest.TestCase):
    def setUp(self):
        self.tool = helpers.shipped_tools()["ngspice"]

    def test_check_reports_update_and_unconfigured_tools(self):
        mgr, _ = make(apt_handler())
        infos = {i.tool.name: i for i in mgr.check(helpers.shipped_tools().values())}
        self.assertEqual(infos["ngspice"].status.state.value, "update-available")
        self.assertEqual(infos["ngspice"].status.available_version, "9.9-1")

    def test_check_unavailable_without_package_manager(self):
        adapter, _ = helpers.linux_adapter(apt=False)
        mgr = UpdateManager(adapter, lambda t: helpers.status_for(t, False), logging.getLogger("x"))
        infos = mgr.check(helpers.shipped_tools().values())
        self.assertTrue(all(i.status.state.value == "unknown" for i in infos))
        self.assertIn("unavailable", infos[0].status.detail)

    def test_dry_run_upgrade_does_not_run_upgrade(self):
        mgr, runner = make(apt_handler())
        res = mgr.upgrade(self.tool, dry_run=True)
        self.assertEqual(res.status, OperationStatus.DRY_RUN)
        self.assertFalse([c for c in runner.calls if "--only-upgrade" in c])

    def test_declined_upgrade(self):
        mgr, runner = make(apt_handler())
        res = mgr.upgrade(self.tool, confirm=lambda p: False)
        self.assertEqual(res.status, OperationStatus.CANCELLED)
        self.assertFalse([c for c in runner.calls if "--only-upgrade" in c])

    def test_successful_upgrade_verified(self):
        mgr, runner = make(apt_handler(), flags=(True,))
        res = mgr.upgrade(self.tool, confirm=lambda p: True)
        self.assertEqual(res.status, OperationStatus.SUCCESS)
        self.assertEqual(len([c for c in runner.calls if "--only-upgrade" in c]), 1)

    def test_upgrade_not_verified_if_still_upgradable(self):
        mgr, _ = make(apt_handler(after_upgrade_upgradable=True))
        self.assertEqual(mgr.upgrade(self.tool, confirm=lambda p: True).status, OperationStatus.VERIFICATION_FAILED)

    def test_failed_upgrade(self):
        mgr, _ = make(apt_handler(upgrade_rc=100))
        self.assertEqual(mgr.upgrade(self.tool, confirm=lambda p: True).status, OperationStatus.FAILED)

    def test_up_to_date_and_not_installed(self):
        mgr, _ = make(apt_handler(upgradable=False))
        self.assertEqual(mgr.upgrade(self.tool, confirm=lambda p: True).status, OperationStatus.UP_TO_DATE)
        mgr, _ = make(apt_handler(installed=False))
        self.assertEqual(mgr.upgrade(self.tool, confirm=lambda p: True).status, OperationStatus.NOT_INSTALLED)

    def test_policy_blocks_upgrade(self):
        pinned = dataclasses.replace(self.tool, allow_upgrade=False)
        mgr, runner = make(apt_handler())
        self.assertEqual(mgr.upgrade(pinned, confirm=lambda p: True).status, OperationStatus.BLOCKED_BY_POLICY)
        self.assertEqual(runner.calls, [])

    def test_unsupported_when_no_package_id(self):
        adapter, runner = helpers.windows_adapter()
        mgr = UpdateManager(adapter, lambda t: helpers.status_for(t, True, "1"), logging.getLogger("x"))
        self.assertEqual(mgr.upgrade(self.tool, confirm=lambda p: True).status, OperationStatus.UNSUPPORTED)

    def test_check_unavailable_blocks_upgrade(self):
        mgr, _ = make(lambda argv: helpers.result(argv, rc=100, err="boom"))
        self.assertEqual(mgr.upgrade(self.tool, confirm=lambda p: True).status, OperationStatus.UNAVAILABLE)

    def test_refresh_requires_confirmation(self):
        mgr, runner = make(apt_handler())
        self.assertEqual(mgr.refresh_index(lambda p: False).status, OperationStatus.CANCELLED)
        self.assertEqual(runner.calls, [])
        self.assertEqual(mgr.refresh_index(lambda p: True).status, OperationStatus.SUCCESS)
        self.assertEqual(runner.calls[-1], ["apt-get", "update"])


if __name__ == "__main__":
    unittest.main()

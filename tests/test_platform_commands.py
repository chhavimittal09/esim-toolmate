import unittest

import helpers
from platforms.base import UpdateState, validate_package_id
from platforms.linux import parse_dpkg_status, parse_upgradable
from platforms.windows import parse_winget_row


class LinuxCommandTests(unittest.TestCase):
    def test_install_as_root(self):
        adapter, _ = helpers.linux_adapter(root=True)
        self.assertEqual(adapter.build_install_command("ngspice"), ["apt-get", "install", "-y", "ngspice"])

    def test_install_non_root_uses_sudo(self):
        adapter, _ = helpers.linux_adapter(root=False)
        self.assertEqual(adapter.build_install_command("ngspice")[:2], ["sudo", "apt-get"])

    def test_upgrade_never_installs_new_packages(self):
        adapter, _ = helpers.linux_adapter()
        self.assertIn("--only-upgrade", adapter.build_upgrade_command("kicad"))

    def test_catalogue_and_refresh(self):
        adapter, _ = helpers.linux_adapter()
        self.assertEqual(adapter.build_catalogue_command("kicad"), ["apt-cache", "policy", "kicad"])
        self.assertEqual(adapter.build_refresh_command(), ["apt-get", "update"])

    def test_catalogue_parsing(self):
        adapter, _ = helpers.linux_adapter()
        ok = helpers.result(out="ngspice:\n  Installed: (none)\n  Candidate: 9.9-1\n")
        none = helpers.result(out="ngspice:\n  Installed: (none)\n  Candidate: (none)\n")
        unknown = helpers.result(out="", err="N: Unable to locate package zzz")
        self.assertTrue(adapter.parse_catalogue_result(ok)[0])
        self.assertFalse(adapter.parse_catalogue_result(none)[0])
        self.assertFalse(adapter.parse_catalogue_result(unknown)[0])

    def test_malicious_ids_rejected(self):
        adapter, _ = helpers.linux_adapter()
        for bad in ("--purge", "pkg; rm -rf /", "", "a b", "$(x)"):
            with self.assertRaises(ValueError):
                adapter.build_install_command(bad)
        self.assertEqual(validate_package_id("libfoo2.0+dfsg"), "libfoo2.0+dfsg")

    def test_every_command_is_a_list_of_strings(self):
        adapter, _ = helpers.linux_adapter(root=False)
        for cmd in (adapter.build_install_command("x"), adapter.build_upgrade_command("x"),
                    adapter.build_catalogue_command("x"), adapter.build_refresh_command()):
            self.assertIsInstance(cmd, list)
            self.assertTrue(all(isinstance(a, str) for a in cmd))


class WindowsCommandTests(unittest.TestCase):
    def test_install_command(self):
        adapter, _ = helpers.windows_adapter()
        cmd = adapter.build_install_command("KiCad.KiCad")
        self.assertEqual(cmd[:4], ["winget", "install", "--id", "KiCad.KiCad"])
        for flag in ("--exact", "--accept-package-agreements", "--accept-source-agreements"):
            self.assertIn(flag, cmd)
        self.assertEqual(cmd[cmd.index("--source") + 1], "winget")

    def test_upgrade_command(self):
        adapter, _ = helpers.windows_adapter()
        self.assertEqual(adapter.build_upgrade_command("KiCad.KiCad")[:2], ["winget", "upgrade"])

    def test_checking_never_uses_winget_upgrade(self):
        # 'winget upgrade --id X' performs the upgrade; checks must use the read-only 'list'.
        adapter, runner = helpers.windows_adapter(lambda argv: helpers.result(argv, out=helpers.WINGET_LIST_UPDATE))
        adapter.check_updates(["KiCad.KiCad"])
        self.assertTrue(runner.calls)
        self.assertTrue(all(c[1] == "list" for c in runner.calls))

    def test_catalogue_and_refresh(self):
        adapter, _ = helpers.windows_adapter()
        self.assertEqual(adapter.build_catalogue_command("KiCad.KiCad")[:2], ["winget", "show"])
        self.assertEqual(adapter.build_refresh_command(), ["winget", "source", "update"])
        self.assertTrue(adapter.parse_catalogue_result(helpers.result(rc=0))[0])
        self.assertFalse(adapter.parse_catalogue_result(helpers.result(rc=1))[0])

    def test_malicious_id_rejected(self):
        adapter, _ = helpers.windows_adapter()
        with self.assertRaises(ValueError):
            adapter.build_install_command("--source evil")


class UpdateStatusParsingTests(unittest.TestCase):
    def test_parse_upgradable(self):
        parsed = parse_upgradable(helpers.APT_UPGRADABLE)
        self.assertEqual(parsed["ngspice"], ("9.9-1", "9.1-1"))
        self.assertIn("someotherpkg", parsed)
        self.assertNotIn("Listing...", parsed)

    def test_parse_dpkg_status(self):
        self.assertEqual(parse_dpkg_status(helpers.result(out="install ok installed|9.1-1")), "9.1-1")
        self.assertIsNone(parse_dpkg_status(helpers.result(out="deinstall ok config-files|9.1-1")))
        self.assertIsNone(parse_dpkg_status(helpers.result(rc=1, err="no packages found")))

    def _linux_updates(self, dpkg_out, dpkg_rc=0, apt_rc=0, apt_out=helpers.APT_UPGRADABLE):
        def handler(argv):
            if argv[0] == "apt":
                return helpers.result(argv, rc=apt_rc, out=apt_out)
            return helpers.result(argv, rc=dpkg_rc, out=dpkg_out)
        adapter, runner = helpers.linux_adapter(handler)
        return adapter.check_updates(["ngspice"]), runner

    def test_apt_update_available(self):
        st, runner = self._linux_updates("install ok installed|9.1-1")
        self.assertEqual(st["ngspice"].state, UpdateState.UPDATE_AVAILABLE)
        self.assertEqual((st["ngspice"].installed_version, st["ngspice"].available_version), ("9.1-1", "9.9-1"))
        self.assertEqual(runner.calls[0], ["apt", "list", "--upgradable"])

    def test_apt_up_to_date(self):
        st, _ = self._linux_updates("install ok installed|9.1-1", apt_out="Listing...\n")
        self.assertEqual(st["ngspice"].state, UpdateState.UP_TO_DATE)

    def test_apt_not_installed(self):
        st, _ = self._linux_updates("", dpkg_rc=1)
        self.assertEqual(st["ngspice"].state, UpdateState.NOT_INSTALLED)

    def test_apt_check_unavailable(self):
        st, _ = self._linux_updates("", apt_rc=100)
        self.assertEqual(st["ngspice"].state, UpdateState.UNKNOWN)

    def test_parse_winget_rows(self):
        self.assertEqual(parse_winget_row(helpers.WINGET_LIST_UPDATE, "KiCad.KiCad"), ("9.0.1", "9.9.9", "winget"))
        self.assertEqual(parse_winget_row(helpers.WINGET_LIST_CURRENT, "kicad.kicad"), ("9.9.9", None, "winget"))
        self.assertIsNone(parse_winget_row(helpers.WINGET_NOT_INSTALLED, "KiCad.KiCad"))

    def _win_state(self, out, rc=0, **kw):
        adapter, _ = helpers.windows_adapter(lambda argv: helpers.result(argv, rc=rc, out=out, **kw))
        return adapter.check_updates(["KiCad.KiCad"])["KiCad.KiCad"]

    def test_winget_states(self):
        self.assertEqual(self._win_state(helpers.WINGET_LIST_UPDATE).state, UpdateState.UPDATE_AVAILABLE)
        self.assertEqual(self._win_state(helpers.WINGET_LIST_CURRENT).state, UpdateState.UP_TO_DATE)
        self.assertEqual(self._win_state(helpers.WINGET_NOT_INSTALLED, rc=1).state, UpdateState.NOT_INSTALLED)
        self.assertEqual(self._win_state("something unexpected", rc=1).state, UpdateState.UNKNOWN)


if __name__ == "__main__":
    unittest.main()

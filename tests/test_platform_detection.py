import unittest

import helpers
from platforms import get_adapter
from platforms.base import UnsupportedOperation, UnsupportedPlatformAdapter
from platforms.linux import LinuxAptAdapter
from platforms.windows import WindowsWingetAdapter


class OsDetectionTests(unittest.TestCase):
    def test_factory_selects_adapter_by_system_name(self):
        self.assertIsInstance(get_adapter("Windows"), WindowsWingetAdapter)
        self.assertIsInstance(get_adapter("Linux"), LinuxAptAdapter)
        self.assertIsInstance(get_adapter("Darwin"), UnsupportedPlatformAdapter)

    def test_unsupported_platform_degrades_gracefully(self):
        adapter = get_adapter("Darwin")
        ok, reason = adapter.is_supported()
        self.assertFalse(ok)
        self.assertIn("Darwin", reason)
        with self.assertRaises(UnsupportedOperation):
            adapter.build_install_command("ngspice")
        statuses = adapter.check_updates(["ngspice"])
        self.assertEqual(statuses["ngspice"].state.value, "unknown")

    def test_linux_ubuntu_supported(self):
        adapter, _ = helpers.linux_adapter()
        self.assertTrue(adapter.is_supported()[0])

    def test_linux_non_ubuntu_unsupported(self):
        adapter, _ = helpers.linux_adapter(release=helpers.FEDORA_RELEASE)
        ok, reason = adapter.is_supported()
        self.assertFalse(ok)
        self.assertIn("Ubuntu", reason)

    def test_linux_missing_apt_get(self):
        adapter, _ = helpers.linux_adapter(apt=False)
        ok, reason = adapter.is_supported()
        self.assertFalse(ok)
        self.assertIn("apt-get", reason)

    def test_windows_without_winget(self):
        adapter, _ = helpers.windows_adapter(winget=False)
        ok, reason = adapter.is_supported()
        self.assertFalse(ok)
        self.assertIn("winget", reason)

    def test_windows_with_winget(self):
        adapter, _ = helpers.windows_adapter()
        self.assertTrue(adapter.is_supported()[0])

    def test_privilege_notes(self):
        root, _ = helpers.linux_adapter(root=True)
        user, _ = helpers.linux_adapter(root=False)
        nosudo, _ = helpers.linux_adapter(root=False, sudo=False)
        self.assertEqual(root.elevation_note(), "")
        self.assertIn("sudo", user.elevation_note())
        self.assertIn("as root", nosudo.elevation_note())
        win_user, _ = helpers.windows_adapter(admin=False)
        win_admin, _ = helpers.windows_adapter(admin=True)
        self.assertIn("UAC", win_user.elevation_note())
        self.assertEqual(win_admin.elevation_note(), "")


if __name__ == "__main__":
    unittest.main()

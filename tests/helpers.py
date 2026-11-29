"""Shared test helpers. Importing this module puts the repository root on sys.path.

All sample outputs below are SYNTHETIC fixtures that mimic the *format* of
package-manager output. They are not captured from real machines and use
made-up version numbers (9.x) on purpose.
"""
import logging
import sys
import tempfile
from pathlib import Path

logging.getLogger().addHandler(logging.NullHandler())  # keep test output free of log noise
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from core.config_manager import load_config  # noqa: E402
from core.dependency_checker import DependencyChecker  # noqa: E402
from core.version_checker import DetectionResult  # noqa: E402
from platforms.linux import LinuxAptAdapter  # noqa: E402
from platforms.windows import WindowsWingetAdapter  # noqa: E402
from utils.command_runner import CommandResult  # noqa: E402

_TMP = tempfile.mkdtemp(prefix="toolmate-tests-")
UBUNTU_RELEASE = Path(_TMP) / "os-release-ubuntu"
UBUNTU_RELEASE.write_text('NAME="Ubuntu"\nID=ubuntu\nID_LIKE=debian\n', encoding="utf-8")
FEDORA_RELEASE = Path(_TMP) / "os-release-fedora"
FEDORA_RELEASE.write_text('NAME="Fedora Linux"\nID=fedora\n', encoding="utf-8")

APT_UPGRADABLE = (
    "Listing...\n"
    "ngspice/jammy-updates 9.9-1 amd64 [upgradable from: 9.1-1]\n"
    "someotherpkg/jammy 1.0 amd64 [upgradable from: 0.9]\n"
)
WINGET_LIST_UPDATE = (
    "Name   Id            Version Available Source\n"
    "-------------------------------------------\n"
    "KiCad  KiCad.KiCad   9.0.1   9.9.9     winget\n"
)
WINGET_LIST_CURRENT = (
    "Name   Id            Version Source\n"
    "------------------------------------\n"
    "KiCad  KiCad.KiCad   9.9.9   winget\n"
)
WINGET_NOT_INSTALLED = "No installed package found matching input criteria.\n"


def result(args=(), rc=0, out="", err="", **kw):
    return CommandResult(tuple(args), rc, out, err, **kw)


class FakeRunner:
    """Records every command and answers via ``handler(argv) -> CommandResult``."""

    def __init__(self, handler=None):
        self.handler = handler or (lambda argv: result(argv))
        self.calls = []

    def __call__(self, args, timeout=60, env=None, **_):
        argv = list(args)
        self.calls.append(argv)
        return self.handler(argv)


def linux_adapter(handler=None, root=True, sudo=True, release=UBUNTU_RELEASE, apt=True):
    runner = FakeRunner(handler)

    def which(name):
        if name == "apt-get":
            return "/usr/bin/apt-get" if apt else None
        if name == "sudo":
            return "/usr/bin/sudo" if sudo else None
        return None

    adapter = LinuxAptAdapter(runner=runner, which=which, geteuid=lambda: 0 if root else 1000,
                              os_release_path=release)
    return adapter, runner


def windows_adapter(handler=None, admin=False, winget=True):
    runner = FakeRunner(handler)
    adapter = WindowsWingetAdapter(runner=runner, which=lambda n: "C:/winget.exe" if (winget and n == "winget") else None,
                                   is_admin=lambda: admin)
    return adapter, runner


def shipped_tools():
    return load_config(ROOT / "config" / "tools.json")


def status_for(tool, installed, version=None, path="/x/tool"):
    return DependencyChecker.evaluate(tool, DetectionResult(installed, path if installed else None, version))

"""Windows 10/11 (winget) adapter."""
from __future__ import annotations

import re
import shutil
from typing import Callable, Optional, Sequence

from platforms.base import (PlatformAdapter, UpdateState, UpdateStatus, validate_package_id)
from utils.command_runner import CommandResult, Runner, run_command

_VERSION_TOKEN_RE = re.compile(r"^\d+(\.\d+)*")


def parse_winget_row(text: str, package_id: str) -> Optional[tuple[str, Optional[str], Optional[str]]]:
    """Find ``package_id`` in ``winget list`` table output.

    Returns ``(installed_version, available_version_or_None, source_or_None)``
    or ``None`` if no row has the id. The table is fixed-width and may contain
    wide characters, so tokens are used instead of column offsets. winget only
    fills "Available" when a newer version exists in a configured source, and
    only fills "Source" when the installed package is matched to a source; a
    missing source means winget cannot manage (or upgrade) this installation.
    """
    target = package_id.casefold()
    for line in text.splitlines():
        tokens = line.split()
        for i, token in enumerate(tokens):
            if token.casefold() == target:
                rest = [t for t in tokens[i + 1:] if t not in ("<", ">")]
                versions: list[str] = []
                while rest and len(versions) < 2 and _VERSION_TOKEN_RE.match(rest[0]):
                    versions.append(rest.pop(0))
                if not versions:
                    return None
                source = rest[0] if rest and rest[0][:1].isalpha() else None
                return versions[0], (versions[1] if len(versions) > 1 else None), source
    return None


class WindowsWingetAdapter(PlatformAdapter):
    os_key = "windows"
    manager_name = "winget"

    _AGREE = ["--accept-source-agreements"]

    def __init__(
        self,
        runner: Runner = run_command,
        which: Callable[[str], Optional[str]] = shutil.which,
        is_admin: Optional[Callable[[], bool]] = None,
    ) -> None:
        super().__init__(runner)
        self._which = which
        self._is_admin = is_admin

    # ---- environment -------------------------------------------------
    def is_supported(self) -> tuple[bool, str]:
        if not self._which("winget"):
            return False, ("winget was not found on PATH. Install or update 'App Installer' "
                           "from the Microsoft Store (Windows 10 1809+ / Windows 11).")
        return True, "Windows with winget"

    def is_privileged(self) -> bool:
        if self._is_admin is not None:
            return bool(self._is_admin())
        try:
            import ctypes
            return bool(ctypes.windll.shell32.IsUserAnAdmin())  # type: ignore[attr-defined]
        except (AttributeError, OSError):
            return False

    def elevation_note(self) -> str:
        if self.is_privileged():
            return ""
        return ("This terminal is not elevated. The installer may show a Windows UAC prompt; "
                "if the operation fails with a permission error, re-run from an Administrator terminal.")

    # ---- command construction ----------------------------------------
    def build_install_command(self, package_id: str) -> list[str]:
        return ["winget", "install", "--id", validate_package_id(package_id), "--exact",
                "--source", "winget", "--accept-package-agreements", *self._AGREE]

    def build_upgrade_command(self, package_id: str) -> list[str]:
        return ["winget", "upgrade", "--id", validate_package_id(package_id), "--exact",
                "--source", "winget", "--accept-package-agreements", *self._AGREE]

    def build_catalogue_command(self, package_id: str) -> list[str]:
        return ["winget", "show", "--id", validate_package_id(package_id), "--exact",
                "--source", "winget", *self._AGREE]

    def build_refresh_command(self) -> list[str]:
        return ["winget", "source", "update"]

    def build_list_command(self, package_id: str) -> list[str]:
        # Read-only. NOTE: 'winget upgrade --id X' would *perform* the upgrade, so it is never used for checking.
        return ["winget", "list", "--id", validate_package_id(package_id), "--exact", *self._AGREE]

    # ---- parsing / queries -------------------------------------------
    def parse_catalogue_result(self, result: CommandResult) -> tuple[bool, str]:
        if result.error:
            return False, result.error
        if result.returncode == 0:
            return True, "package id found in the winget source"
        return False, "package id not found in the winget source (or winget failed)"

    def check_updates(self, package_ids: Sequence[str], timeout: float = 120.0) -> dict[str, UpdateStatus]:
        statuses: dict[str, UpdateStatus] = {}
        for pid in package_ids:
            result = self.run(self.build_list_command(pid), timeout)
            row = parse_winget_row(result.stdout, pid)
            lowered = result.output.lower()
            if row is not None:
                installed, available, source = row
                if available:
                    statuses[pid] = UpdateStatus(UpdateState.UPDATE_AVAILABLE, installed, available,
                                                 "winget reports a newer version in its source")
                elif source:
                    statuses[pid] = UpdateStatus(UpdateState.UP_TO_DATE, installed, None,
                                                 f"winget lists no newer version (source: {source})")
                else:
                    # Installed, but winget has no source for it, so "no Available column" proves nothing.
                    statuses[pid] = UpdateStatus(UpdateState.UNKNOWN, installed, None,
                                                 "installed, but not matched to a winget source (installed another way?); "
                                                 "winget cannot report or apply updates for it")
            elif "no installed package found" in lowered:
                statuses[pid] = UpdateStatus(UpdateState.NOT_INSTALLED,
                                             detail="winget does not know of an installed package with this id")
            else:
                reason = result.error or f"could not interpret 'winget list' output (exit code {result.returncode})"
                statuses[pid] = UpdateStatus(UpdateState.UNKNOWN, detail=reason)
        return statuses

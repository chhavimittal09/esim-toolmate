"""Ubuntu (apt) adapter."""
from __future__ import annotations

import os
import re
import shutil
from pathlib import Path
from typing import Callable, Optional, Sequence

from platforms.base import (PlatformAdapter, UpdateState, UpdateStatus, validate_package_id)
from utils.command_runner import CommandResult, Runner, run_command

# Parsed with LC_ALL=C so the wording is not localised.
_UPGRADABLE_RE = re.compile(
    r"^(?P<name>[^/\s]+)/(?P<suite>\S+)\s+(?P<new>\S+)\s+(?P<arch>\S+)\s+\[upgradable from:\s*(?P<old>[^\]]+)\]"
)
_C_LOCALE = {"LC_ALL": "C"}


def parse_upgradable(text: str) -> dict[str, tuple[str, str]]:
    """Parse ``apt list --upgradable`` output into {package: (new_version, old_version)}."""
    found: dict[str, tuple[str, str]] = {}
    for line in text.splitlines():
        match = _UPGRADABLE_RE.match(line.strip())
        if match:
            found[match["name"]] = (match["new"], match["old"].strip())
    return found


def parse_dpkg_status(result: CommandResult) -> Optional[str]:
    """Parse ``dpkg-query -W -f='${Status}|${Version}'``. Return version if installed, else None."""
    if result.returncode != 0 or "|" not in result.stdout:
        return None
    status, version = result.stdout.strip().split("|", 1)
    return version.strip() if status.split() == ["install", "ok", "installed"] else None


class LinuxAptAdapter(PlatformAdapter):
    os_key = "linux"
    manager_name = "apt"

    def __init__(
        self,
        runner: Runner = run_command,
        which: Callable[[str], Optional[str]] = shutil.which,
        geteuid: Optional[Callable[[], int]] = getattr(os, "geteuid", None),
        os_release_path: str | Path = "/etc/os-release",
    ) -> None:
        super().__init__(runner)
        self._which = which
        self._geteuid = geteuid
        self._os_release_path = Path(os_release_path)

    # ---- environment -------------------------------------------------
    def _os_release_ids(self) -> set[str]:
        try:
            text = self._os_release_path.read_text(encoding="utf-8")
        except OSError:
            return set()
        ids: set[str] = set()
        for line in text.splitlines():
            key, _, value = line.partition("=")
            if key in ("ID", "ID_LIKE"):
                ids.update(value.strip().strip('"').lower().split())
        return ids

    def is_supported(self) -> tuple[bool, str]:
        if "ubuntu" not in self._os_release_ids():
            return False, "This Linux distribution is not Ubuntu (or Ubuntu-derived); only the apt workflow on Ubuntu is implemented."
        if not self._which("apt-get"):
            return False, "apt-get was not found on PATH."
        return True, "Ubuntu with apt"

    def is_privileged(self) -> bool:
        return bool(self._geteuid and self._geteuid() == 0)

    def can_elevate(self) -> bool:
        return self.is_privileged() or bool(self._which("sudo"))

    def _prefix(self) -> list[str]:
        if self.is_privileged():
            return []
        return ["sudo"] if self._which("sudo") else []

    def elevation_note(self) -> str:
        if self.is_privileged():
            return ""
        if self._which("sudo"):
            return "Root privileges are required. The command will be run through sudo and may ask for your password."
        return "Root privileges are required but sudo was not found. Re-run this tool as root."

    # ---- command construction ----------------------------------------
    def build_install_command(self, package_id: str) -> list[str]:
        return self._prefix() + ["apt-get", "install", "-y", validate_package_id(package_id)]

    def build_upgrade_command(self, package_id: str) -> list[str]:
        # --only-upgrade: never installs the package if it is absent.
        return self._prefix() + ["apt-get", "install", "--only-upgrade", "-y", validate_package_id(package_id)]

    def build_catalogue_command(self, package_id: str) -> list[str]:
        return ["apt-cache", "policy", validate_package_id(package_id)]

    def build_refresh_command(self) -> list[str]:
        return self._prefix() + ["apt-get", "update"]

    # ---- parsing / queries -------------------------------------------
    def parse_catalogue_result(self, result: CommandResult) -> tuple[bool, str]:
        if result.error:
            return False, result.error
        for line in result.stdout.splitlines():
            if line.strip().startswith("Candidate:"):
                candidate = line.split(":", 1)[1].strip()
                if candidate and candidate != "(none)":
                    return True, f"apt candidate version {candidate}"
                return False, "package is known to apt but has no installable candidate"
        return False, "package not found in apt package lists (try 'apt-get update')"

    def check_updates(self, package_ids: Sequence[str], timeout: float = 120.0) -> dict[str, UpdateStatus]:
        listing = self.run(["apt", "list", "--upgradable"], timeout, env=_C_LOCALE)
        if not listing.ok:
            reason = listing.error or f"'apt list --upgradable' exited with {listing.returncode}"
            return {p: UpdateStatus(UpdateState.UNKNOWN, detail=reason) for p in package_ids}
        upgradable = parse_upgradable(listing.stdout)
        statuses: dict[str, UpdateStatus] = {}
        for pid in package_ids:
            query = self.run(["dpkg-query", "-W", "-f=${Status}|${Version}", validate_package_id(pid)], timeout, env=_C_LOCALE)
            installed = parse_dpkg_status(query)
            if installed is None:
                statuses[pid] = UpdateStatus(UpdateState.NOT_INSTALLED, detail="not installed through apt")
            elif pid in upgradable:
                new, _old = upgradable[pid]
                statuses[pid] = UpdateStatus(UpdateState.UPDATE_AVAILABLE, installed, new,
                                             "per locally cached apt package lists")
            else:
                statuses[pid] = UpdateStatus(UpdateState.UP_TO_DATE, installed, None,
                                             "no upgrade listed in locally cached apt package lists")
        return statuses

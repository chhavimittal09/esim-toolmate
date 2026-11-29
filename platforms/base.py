"""Common interface for platform (package-manager) adapters."""
from __future__ import annotations

import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import Enum
from typing import Mapping, Optional, Sequence

from utils.command_runner import CommandResult, Runner, run_command

# Package ids end up as command arguments. Requiring a safe charset and a
# non-dash first character prevents option injection (e.g. "--purge").
PACKAGE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")


class UnsupportedOperation(RuntimeError):
    """Raised when an adapter cannot perform an operation on this system."""


def validate_package_id(package_id: str) -> str:
    """Return ``package_id`` if it is safe to pass as an argument, else raise ValueError."""
    if not isinstance(package_id, str) or not PACKAGE_ID_RE.match(package_id):
        raise ValueError(f"invalid package id: {package_id!r}")
    return package_id


class UpdateState(str, Enum):
    UP_TO_DATE = "up-to-date"
    UPDATE_AVAILABLE = "update-available"
    NOT_INSTALLED = "not-installed"   # not installed *through this package manager*
    UNKNOWN = "unknown"               # the check could not be completed


@dataclass(frozen=True)
class UpdateStatus:
    """What the package manager reports about one package."""

    state: UpdateState
    installed_version: Optional[str] = None   # package-manager version (not the executable's)
    available_version: Optional[str] = None
    detail: str = ""


_FAILURE_PATTERNS: Mapping[str, Sequence[str]] = {
    "network": ("could not resolve", "temporary failure resolving", "failed to fetch",
                "unable to connect", "network is unreachable", "0x80072ee7", "0x80072efd",
                "no internet", "connection timed out", "failed when opening source"),
    "permission": ("permission denied", "are you root", "access is denied", "0x80070005",
                   "requires elevation", "administrator privileges", "run as administrator", "must be root"),
    # checked after "permission": a non-root apt run also says "could not get lock ... are you root?"
    "locked": ("could not get lock", "held by process", "waiting for cache lock",
               "another installation is in progress", "0x80070652"),
    "not_found": ("unable to locate package", "no package found matching",
                  "has no installation candidate", "no packages found"),
}


class PlatformAdapter(ABC):
    """Interface every platform adapter implements.

    Adapters *build* argument lists and *parse* package-manager output. Running
    commands goes through the injected runner so tests can replace it.
    """

    os_key: str = "unknown"
    manager_name: str = "none"

    def __init__(self, runner: Runner = run_command) -> None:
        self.runner = runner

    # ---- environment -------------------------------------------------
    @abstractmethod
    def is_supported(self) -> tuple[bool, str]:
        """Return (usable, explanation)."""

    @abstractmethod
    def is_privileged(self) -> bool:
        """True if the process already has administrator/root rights."""

    @abstractmethod
    def elevation_note(self) -> str:
        """Text explaining privilege requirements for system changes ('' if none)."""

    def can_elevate(self) -> bool:
        """False if a state-changing command is certain to fail for lack of privileges.

        Default True: Windows can raise a UAC prompt on its own. Adapters override this when
        they know better, so the user is never asked to approve a command that cannot work.
        """
        return True

    # ---- command construction (pure functions of the package id) -----
    @abstractmethod
    def build_install_command(self, package_id: str) -> list[str]: ...

    @abstractmethod
    def build_upgrade_command(self, package_id: str) -> list[str]: ...

    @abstractmethod
    def build_catalogue_command(self, package_id: str) -> list[str]:
        """Read-only command that shows whether a package id exists."""

    @abstractmethod
    def build_refresh_command(self) -> list[str]:
        """Command that refreshes the package index (changes system state)."""

    # ---- parsing / queries -------------------------------------------
    @abstractmethod
    def parse_catalogue_result(self, result: CommandResult) -> tuple[bool, str]: ...

    @abstractmethod
    def check_updates(self, package_ids: Sequence[str], timeout: float = 120.0) -> dict[str, UpdateStatus]: ...

    # ---- shared helpers ----------------------------------------------
    def run(self, args: Sequence[str], timeout: float = 60.0, env: Optional[Mapping[str, str]] = None) -> CommandResult:
        return self.runner(list(args), timeout=timeout, env=env)

    def catalogue_has_package(self, package_id: str, timeout: float = 60.0) -> tuple[bool, str]:
        return self.parse_catalogue_result(self.run(self.build_catalogue_command(package_id), timeout))

    @staticmethod
    def classify_failure(result: CommandResult) -> str:
        """Return 'timeout', 'network', 'permission', 'locked', 'not_found', 'missing_executable' or 'other'."""
        if result.timed_out:
            return "timeout"
        if result.error and "not found" in result.error:
            return "missing_executable"
        text = result.output.lower() + " " + (result.error or "").lower()
        for kind, patterns in _FAILURE_PATTERNS.items():
            if any(p in text for p in patterns):
                return kind
        return "other"


class UnsupportedPlatformAdapter(PlatformAdapter):
    """Adapter used on operating systems without a supported package manager."""

    manager_name = "none"

    def __init__(self, system_name: str, runner: Runner = run_command) -> None:
        super().__init__(runner)
        self.system_name = system_name or "unknown"
        self.os_key = self.system_name.lower()

    def is_supported(self) -> tuple[bool, str]:
        return False, (f"Unsupported operating system: {self.system_name}. "
                       "Supported: Windows 10/11 (winget) and Ubuntu (apt). Detection still works.")

    def is_privileged(self) -> bool:
        return False

    def elevation_note(self) -> str:
        return ""

    def _unsupported(self, *_: object) -> list[str]:
        raise UnsupportedOperation(self.is_supported()[1])

    def build_install_command(self, package_id: str) -> list[str]:
        return self._unsupported()

    def build_upgrade_command(self, package_id: str) -> list[str]:
        return self._unsupported()

    def build_catalogue_command(self, package_id: str) -> list[str]:
        return self._unsupported()

    def build_refresh_command(self) -> list[str]:
        return self._unsupported()

    def parse_catalogue_result(self, result: CommandResult) -> tuple[bool, str]:
        return False, self.is_supported()[1]

    def check_updates(self, package_ids: Sequence[str], timeout: float = 120.0) -> dict[str, UpdateStatus]:
        detail = self.is_supported()[1]
        return {p: UpdateStatus(UpdateState.UNKNOWN, detail=detail) for p in package_ids}

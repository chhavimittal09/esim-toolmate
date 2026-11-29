"""Executable discovery, version detection and version comparison."""
from __future__ import annotations

import glob
import os
import re
import shutil
from dataclasses import dataclass
from typing import Callable, Optional

from core.config_manager import ToolConfig
from utils.command_runner import Runner, run_command

_LEADING_VERSION_RE = re.compile(r"^\s*v?(\d+(?:\.\d+)*)")


def natural_key(text: str) -> list:
    """Sort key that orders embedded numbers numerically ("9.0" < "10.0")."""
    # isdecimal() matches exactly what \d matches; isdigit() also accepts e.g. '\u00b2', which int() rejects.
    return [int(t) if t.isdecimal() else t.lower() for t in re.split(r"(\d+)", text)]


def parse_version(text: str, pattern: str) -> Optional[str]:
    """Return the first capture group of ``pattern`` found in ``text`` (or None)."""
    match = re.search(pattern, text)
    if not match:
        return None
    return match.group(1) if match.groups() else match.group(0)


def version_tuple(version: str) -> tuple[int, ...]:
    """Convert '8.0.4' -> (8, 0, 4). Trailing suffixes ('-1ubuntu2', 'rc1') are ignored.

    Raises ValueError if the string does not start with a dotted number.
    """
    match = _LEADING_VERSION_RE.match(version)
    if not match:
        raise ValueError(f"not a recognisable version: {version!r}")
    return tuple(int(part) for part in match.group(1).split("."))


def compare_versions(a: str, b: str) -> int:
    """Return -1, 0 or 1 as ``a`` is older than, equal to, or newer than ``b``.

    Missing components count as zero, so '8' == '8.0.0'.
    """
    ta, tb = version_tuple(a), version_tuple(b)
    length = max(len(ta), len(tb))
    ta += (0,) * (length - len(ta))
    tb += (0,) * (length - len(tb))
    return (ta > tb) - (ta < tb)


def meets_minimum(version: str, minimum: Optional[str]) -> bool:
    """True if there is no minimum, or ``version`` >= ``minimum``."""
    return True if minimum is None else compare_versions(version, minimum) >= 0


@dataclass(frozen=True)
class DetectionResult:
    """What was found on this machine for one tool."""

    installed: bool
    path: Optional[str] = None
    version: Optional[str] = None
    error: Optional[str] = None
    # True only when the tool was located but deliberately never executed (see 'presence_executables').
    presence_only: bool = False


class VersionChecker:
    """Finds a tool's executable and asks it for its own version."""

    def __init__(
        self,
        runner: Runner = run_command,
        which: Callable[[str], Optional[str]] = shutil.which,
        glob_func: Callable[[str], list[str]] = glob.glob,
        expandvars: Callable[[str], str] = os.path.expandvars,
    ) -> None:
        self._runner = runner
        self._which = which
        self._glob = glob_func
        self._expandvars = expandvars

    def find_executables(self, tool: ToolConfig, os_key: str) -> list[str]:
        """Candidate executable paths: PATH lookups first, then configured search globs."""
        found: list[str] = []
        for name in tool.executables_for(os_key):
            path = self._which(name)
            if path and path not in found:
                found.append(path)
        for pattern in tool.search_paths_for(os_key):
            for path in sorted(self._glob(self._expandvars(pattern)), key=natural_key, reverse=True):  # highest version folder first
                if path not in found:
                    found.append(path)
        return found

    def detect(self, tool: ToolConfig, os_key: str) -> DetectionResult:
        """Run the executable's version command (the executable's version, not the package's)."""
        candidates = self.find_executables(tool, os_key)
        last_error: Optional[str] = None
        for path in candidates:
            result = self._runner([path, *tool.version.args], timeout=tool.version.timeout)
            if result.error:
                last_error = result.error
                continue
            version = parse_version(result.output, tool.version.pattern)
            if version:
                return DetectionResult(True, path, version)
            last_error = "executable found but its version output did not match the configured pattern"
        for name in tool.presence_for(os_key):
            path = self._which(name)
            if path:
                return DetectionResult(True, path, None, "found by presence only; version not determined", presence_only=True)
        if candidates:
            return DetectionResult(True, candidates[0], None, last_error)
        return DetectionResult(False)

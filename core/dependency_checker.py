"""Dependency (tool) status and environment validation."""
from __future__ import annotations

import platform
import sys
from dataclasses import dataclass, field
from typing import Iterable

from core.config_manager import ToolConfig
from core.version_checker import DetectionResult, VersionChecker, compare_versions
from platforms.base import PlatformAdapter

STATE_OK = "ok"
STATE_MISSING = "missing"
STATE_OUTDATED = "outdated"
STATE_VERSION_UNKNOWN = "version-unknown"
STATE_UNSUPPORTED_OS = "unsupported-os"   # registry has no detection settings for this OS


@dataclass(frozen=True)
class ToolStatus:
    tool: ToolConfig
    detection: DetectionResult
    state: str
    issues: list[str] = field(default_factory=list)

    @property
    def needs_attention(self) -> bool:
        """Missing or older than the configured minimum."""
        return self.state in (STATE_MISSING, STATE_OUTDATED)


@dataclass(frozen=True)
class EnvironmentReport:
    os_name: str
    os_release: str
    python_version: str
    package_manager: str
    manager_usable: bool
    manager_detail: str
    privileged: bool
    elevation_note: str


class DependencyChecker:
    def __init__(self, version_checker: VersionChecker, os_key: str) -> None:
        self._versions = version_checker
        self._os_key = os_key

    def check_tool(self, tool: ToolConfig) -> ToolStatus:
        os_key = self._os_key
        if not (tool.executables_for(os_key) or tool.presence_for(os_key) or tool.search_paths_for(os_key)):
            # Reporting "missing" here would be a false statement: we simply do not know where to look.
            return ToolStatus(tool, DetectionResult(False), STATE_UNSUPPORTED_OS,
                              [f"no detection settings for operating system '{os_key}' in the registry"])
        return self.evaluate(tool, self._versions.detect(tool, self._os_key))

    def check_all(self, tools: Iterable[ToolConfig]) -> list[ToolStatus]:
        return [self.check_tool(t) for t in tools]

    @staticmethod
    def evaluate(tool: ToolConfig, detection: DetectionResult) -> ToolStatus:
        """Turn a detection result into a status, applying the tool's version policy."""
        if not detection.installed:
            return ToolStatus(tool, detection, STATE_MISSING, ["not found on PATH or in configured search paths"])
        issues: list[str] = []
        if detection.version is None:
            issues.append(detection.error or "version could not be determined")
            if tool.minimum_version:
                issues.append(f"cannot verify minimum version {tool.minimum_version}")
            return ToolStatus(tool, detection, STATE_VERSION_UNKNOWN, issues)
        if tool.minimum_version:
            try:
                if compare_versions(detection.version, tool.minimum_version) < 0:
                    issues.append(f"version {detection.version} is older than the configured minimum {tool.minimum_version}")
                    return ToolStatus(tool, detection, STATE_OUTDATED, issues)
            except ValueError:
                return ToolStatus(tool, detection, STATE_VERSION_UNKNOWN, [f"cannot compare version {detection.version!r}"])
        return ToolStatus(tool, detection, STATE_OK, issues)

    @staticmethod
    def missing(statuses: Iterable[ToolStatus]) -> list[ToolStatus]:
        return [s for s in statuses if s.state == STATE_MISSING]


def check_environment(adapter: PlatformAdapter) -> EnvironmentReport:
    """Describe the OS, Python, package manager and privilege level."""
    usable, detail = adapter.is_supported()
    return EnvironmentReport(
        os_name=platform.system() or "unknown",
        os_release=platform.release(),
        python_version=sys.version.split()[0],
        package_manager=adapter.manager_name,
        manager_usable=usable,
        manager_detail=detail,
        privileged=adapter.is_privileged(),
        elevation_note=adapter.elevation_note(),
    )

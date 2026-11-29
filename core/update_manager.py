"""Update discovery and upgrades, using the platform's native package manager.

"Update available" always means: *the package manager reports a newer package*.
It is not a statement about eSim compatibility, and package versions are never
compared with executable versions.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Iterable, Optional

from core.config_manager import ToolConfig
from core.installer import ConfirmFunc, CheckFunc, DEFAULT_INSTALL_TIMEOUT, failure_message
from core.models import OperationResult, OperationStatus
from platforms.base import PlatformAdapter, UnsupportedOperation, UpdateState, UpdateStatus
from utils.logger import log_event


@dataclass(frozen=True)
class UpdateInfo:
    tool: ToolConfig
    status: UpdateStatus
    executable_version: Optional[str]


class UpdateManager:
    def __init__(self, adapter: PlatformAdapter, check_tool: CheckFunc, logger: logging.Logger) -> None:
        self.adapter = adapter
        self._check_tool = check_tool
        self._log = logger

    # ---- index refresh (changes system state -> needs confirmation) ---
    def refresh_index(self, confirm: Optional[ConfirmFunc], timeout: float = 300.0) -> OperationResult:
        usable, reason = self.adapter.is_supported()
        if not usable:
            return OperationResult(OperationStatus.UNSUPPORTED, "-", reason)
        command = tuple(self.adapter.build_refresh_command())
        if not self.adapter.can_elevate():
            return OperationResult(OperationStatus.UNSUPPORTED, "-",
                                   f"{self.adapter.elevation_note()} Nothing was run.", command)
        prompt = f"About to refresh the package index using:\n  {' '.join(command)}"
        if self.adapter.elevation_note():
            prompt += f"\n{self.adapter.elevation_note()}"
        if confirm is None or not confirm(prompt):
            return OperationResult(OperationStatus.CANCELLED, "-", "Index refresh cancelled.", command)
        result = self.adapter.run(command, timeout)
        log_event(self._log, "updates.refresh", returncode=result.returncode)
        if not result.ok:
            return OperationResult(OperationStatus.FAILED, "-", failure_message(self.adapter, result, "Index refresh"), command)
        return OperationResult(OperationStatus.SUCCESS, "-", "Package index refreshed.", command)

    # ---- discovery (read-only) ---------------------------------------
    def check(self, tools: Iterable[ToolConfig]) -> list[UpdateInfo]:
        tools = list(tools)
        usable, reason = self.adapter.is_supported()
        ids: dict[str, str] = {}   # tool name -> package id
        infos: dict[str, UpdateStatus] = {}
        for tool in tools:
            spec = tool.package_for(self.adapter.os_key)
            if not usable:
                infos[tool.name] = UpdateStatus(UpdateState.UNKNOWN, detail=f"update check unavailable: {reason}")
            elif spec is None or not spec.supported:
                infos[tool.name] = UpdateStatus(UpdateState.UNKNOWN,
                                                detail="update check unavailable: no package id configured")
            else:
                ids[tool.name] = spec.package_id  # type: ignore[assignment]
        if ids:
            by_pid = self.adapter.check_updates(sorted(set(ids.values())))
            for name, pid in ids.items():
                infos[name] = by_pid.get(pid, UpdateStatus(UpdateState.UNKNOWN, detail="no result from package manager"))
        results = []
        for tool in tools:
            version = self._check_tool(tool).detection.version
            results.append(UpdateInfo(tool, infos[tool.name], version))
            log_event(self._log, "updates.checked", tool=tool.name, state=infos[tool.name].state.value,
                      available=infos[tool.name].available_version)
        return results

    # ---- upgrade -----------------------------------------------------
    def upgrade(self, tool: ToolConfig, dry_run: bool = False, confirm: Optional[ConfirmFunc] = None,
                timeout: float = DEFAULT_INSTALL_TIMEOUT) -> OperationResult:
        name = tool.name
        log_event(self._log, "update.requested", tool=name, dry_run=dry_run)
        usable, reason = self.adapter.is_supported()
        if not usable:
            return self._done(OperationStatus.UNSUPPORTED, name, reason)
        spec = tool.package_for(self.adapter.os_key)
        if spec is None or not spec.supported:
            return self._done(OperationStatus.UNSUPPORTED, name,
                              "No package id is configured for this OS, so updates cannot be managed (configuration required).")
        if not tool.allow_upgrade:
            return self._done(OperationStatus.BLOCKED_BY_POLICY, name,
                              f"Upgrades for {tool.display_name} are disabled by policy (allow_upgrade=false in the configuration).")

        pid = spec.package_id  # type: ignore[assignment]
        status = self.adapter.check_updates([pid]).get(pid)  # type: ignore[arg-type]
        if status is None or status.state is UpdateState.UNKNOWN:
            return self._done(OperationStatus.UNAVAILABLE, name,
                              f"Update status could not be determined: {status.detail if status else 'no result'}")
        if status.state is UpdateState.NOT_INSTALLED:
            return self._done(OperationStatus.NOT_INSTALLED, name,
                              f"{tool.display_name} is not installed through {self.adapter.manager_name}, so it cannot be "
                              "upgraded by this tool. Use 'install' first, or upgrade it the way it was installed.")
        if status.state is UpdateState.UP_TO_DATE:
            return self._done(OperationStatus.UP_TO_DATE, name,
                              f"{self.adapter.manager_name} reports no newer package for {tool.display_name} ({status.detail}).")

        try:
            command = tuple(self.adapter.build_upgrade_command(pid))  # type: ignore[arg-type]
        except (ValueError, UnsupportedOperation) as exc:
            return self._done(OperationStatus.UNSUPPORTED, name, str(exc))
        line = " ".join(command)
        newer = f"{self.adapter.manager_name} reports package version {status.available_version} (installed package: {status.installed_version})."
        if dry_run:
            return self._done(OperationStatus.DRY_RUN, name,
                              f"[dry-run] {newer}\n[dry-run] Would run: {line}\n[dry-run] No upgrade command was executed; the system was not modified.", command)

        if not self.adapter.can_elevate():
            return self._done(OperationStatus.UNSUPPORTED, name,
                              f"{self.adapter.elevation_note()} Nothing was run.", command)
        prompt = f"{newer}\nAbout to upgrade {tool.display_name} using:\n  {line}"
        if self.adapter.elevation_note():
            prompt += f"\n{self.adapter.elevation_note()}"
        if confirm is None or not confirm(prompt):
            return self._done(OperationStatus.CANCELLED, name, "Upgrade cancelled; nothing was changed.", command)

        before = self._check_tool(tool).detection.version
        result = self.adapter.run(command, timeout)
        log_event(self._log, "update.finished", tool=name, returncode=result.returncode, timed_out=result.timed_out)
        if not result.ok:
            return self._done(OperationStatus.FAILED, name, failure_message(self.adapter, result, "Upgrade"), command)

        recheck = self.adapter.check_updates([pid]).get(pid)  # type: ignore[arg-type]
        after = self._check_tool(tool).detection.version
        versions = f"Executable version before: {before or 'unknown'}, after: {after or 'unknown'}."
        if recheck is not None and recheck.state is UpdateState.UP_TO_DATE:
            return self._done(OperationStatus.SUCCESS, name, f"{tool.display_name} upgraded; {self.adapter.manager_name} now reports no newer package. {versions}", command)
        return self._done(OperationStatus.VERIFICATION_FAILED, name,
                          f"The upgrade command finished but {self.adapter.manager_name} still does not report the package as up to date. {versions}", command)

    def _done(self, status: OperationStatus, name: str, message: str,
              command: Optional[tuple[str, ...]] = None) -> OperationResult:
        ok = status in (OperationStatus.SUCCESS, OperationStatus.DRY_RUN, OperationStatus.UP_TO_DATE, OperationStatus.CANCELLED)
        log_event(self._log, "update.result", logging.INFO if ok else logging.WARNING,
                  tool=name, status=status.value, message=message)
        return OperationResult(status, name, message, command)

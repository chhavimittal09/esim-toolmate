"""Central orchestration: wires config, platform adapter and workflows together."""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Optional

from core.config_manager import DEFAULT_CONFIG_PATH, ToolConfig, load_config
from core.dependency_checker import DependencyChecker, EnvironmentReport, ToolStatus, check_environment
from core.installer import ConfirmFunc, DEFAULT_INSTALL_TIMEOUT, Installer
from core.models import OperationResult
from core.update_manager import UpdateInfo, UpdateManager
from core.version_checker import VersionChecker
from platforms import get_adapter
from platforms.base import PlatformAdapter
from utils.command_runner import Runner, run_command
from utils.logger import log_event, setup_logging

DEFAULT_LOG_FILE = Path(__file__).resolve().parents[1] / "logs" / "toolmate.jsonl"


class UnknownToolError(KeyError):
    """Requested tool is not in the registry."""

    def __str__(self) -> str:  # KeyError would otherwise add quotes
        return str(self.args[0])


class ToolManager:
    def __init__(self, tools: dict[str, ToolConfig], adapter: PlatformAdapter, logger: logging.Logger,
                 version_checker: Optional[VersionChecker] = None) -> None:
        self.tools = tools
        self.adapter = adapter
        self.logger = logger
        self.version_checker = version_checker or VersionChecker(runner=adapter.runner)
        self.dependencies = DependencyChecker(self.version_checker, adapter.os_key)
        self.installer = Installer(adapter, self.dependencies.check_tool, logger)
        self.updates = UpdateManager(adapter, self.dependencies.check_tool, logger)

    @classmethod
    def create(cls, config_path: Optional[Path] = None, log_file: Optional[Path] = None,
               verbose: bool = False, runner: Runner = run_command,
               system: Optional[str] = None) -> "ToolManager":
        """Build a manager for the current machine (raises ConfigError on bad config)."""
        tools = load_config(config_path or DEFAULT_CONFIG_PATH)
        logger = setup_logging(log_file or DEFAULT_LOG_FILE, verbose)
        adapter = get_adapter(system, runner)
        log_event(logger, "session.start", os=adapter.os_key, manager=adapter.manager_name, tools=list(tools))
        return cls(tools, adapter, logger)

    # ---- lookup ------------------------------------------------------
    def get_tool(self, name: str) -> ToolConfig:
        key = name.strip().lower()
        if key not in self.tools:
            raise UnknownToolError(f"Unknown tool '{name}'. Available tools: {', '.join(self.tools)}")
        return self.tools[key]

    # ---- read-only queries -------------------------------------------
    def environment(self) -> EnvironmentReport:
        return check_environment(self.adapter)

    def status(self) -> list[ToolStatus]:
        statuses = self.dependencies.check_all(self.tools.values())
        for s in statuses:
            log_event(self.logger, "status.checked", tool=s.tool.name, state=s.state,
                      version=s.detection.version, path=s.detection.path)
        return statuses

    def check_updates(self, refresh: bool = False, confirm: Optional[ConfirmFunc] = None
                      ) -> tuple[list[UpdateInfo], Optional[OperationResult]]:
        refresh_result = self.updates.refresh_index(confirm) if refresh else None
        return self.updates.check(self.tools.values()), refresh_result

    def verify_packages(self) -> list[tuple[ToolConfig, Optional[str], bool, str]]:
        """Ask the package manager whether each configured package id exists (read-only)."""
        usable, reason = self.adapter.is_supported()
        rows = []
        for tool in self.tools.values():
            spec = tool.package_for(self.adapter.os_key)
            if spec is None or not spec.supported:
                rows.append((tool, None, False, "no package id configured"))
            elif not usable:
                rows.append((tool, spec.package_id, False, reason))
            else:
                ok, detail = self.adapter.catalogue_has_package(spec.package_id)  # type: ignore[arg-type]
                rows.append((tool, spec.package_id, ok, detail))
                log_event(self.logger, "verify.package", tool=tool.name, package=spec.package_id, found=ok)
        return rows

    # ---- state-changing operations (confirmation enforced downstream) -
    def install(self, name: str, dry_run: bool = False, confirm: Optional[ConfirmFunc] = None,
                timeout: float = DEFAULT_INSTALL_TIMEOUT) -> OperationResult:
        return self.installer.install(self.get_tool(name), dry_run, confirm, timeout)

    def update(self, name: str, dry_run: bool = False, confirm: Optional[ConfirmFunc] = None,
               timeout: float = DEFAULT_INSTALL_TIMEOUT) -> OperationResult:
        return self.updates.upgrade(self.get_tool(name), dry_run, confirm, timeout)

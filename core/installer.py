"""Installation workflow: plan -> (dry-run | confirm) -> run -> verify."""
from __future__ import annotations

import logging
from typing import Callable, Optional

from core.config_manager import ToolConfig
from core.dependency_checker import ToolStatus
from core.models import OperationResult, OperationStatus
from platforms.base import PlatformAdapter, UnsupportedOperation
from utils.logger import log_event

DEFAULT_INSTALL_TIMEOUT = 900.0
ConfirmFunc = Callable[[str], bool]
CheckFunc = Callable[[ToolConfig], ToolStatus]

_FAILURE_HELP = {
    "timeout": "The package manager did not finish in time.",
    "network": "A network problem was detected. Check your internet connection or proxy and try again.",
    "permission": "A permission problem was detected. Re-run from an Administrator (Windows) or with root rights (Linux).",
    "locked": "Another package-manager process seems to be running (lock held). Wait for it to finish and retry.",
    "not_found": "The package manager could not find the package. The configured package id may be wrong.",
    "missing_executable": "The package manager executable could not be run.",
    "other": "The package manager reported an error.",
}


def failure_message(adapter: PlatformAdapter, result, action: str) -> str:
    kind = adapter.classify_failure(result)
    # skip spinner/progress-bar lines (no letters) when picking the line to show
    lines = [l.strip() for l in result.output.splitlines() if any(c.isalpha() for c in l)]
    tail = lines[-1][:200] if lines else ""
    parts = [f"{action} failed (exit code {result.returncode}). {_FAILURE_HELP[kind]}"]
    if result.error:
        parts.append(result.error)
    if tail:
        parts.append(f"Last output line: {tail}")
    return " ".join(parts)


class Installer:
    """Installs tools through the platform adapter. Never installs without confirmation."""

    def __init__(self, adapter: PlatformAdapter, check_tool: CheckFunc, logger: logging.Logger) -> None:
        self.adapter = adapter
        self._check_tool = check_tool
        self._log = logger

    def install(
        self,
        tool: ToolConfig,
        dry_run: bool = False,
        confirm: Optional[ConfirmFunc] = None,
        timeout: float = DEFAULT_INSTALL_TIMEOUT,
    ) -> OperationResult:
        name = tool.name
        log_event(self._log, "install.requested", tool=name, dry_run=dry_run)

        usable, reason = self.adapter.is_supported()
        if not usable:
            return self._done(OperationStatus.UNSUPPORTED, name, reason)
        spec = tool.package_for(self.adapter.os_key)
        if spec is None or not spec.supported:
            note = spec.notes if spec else "no package metadata for this operating system"
            return self._done(OperationStatus.UNSUPPORTED, name,
                              f"Automated installation of {tool.display_name} is not configured for "
                              f"{self.adapter.os_key} (configuration required). {note}")
        if spec.manager != self.adapter.manager_name:
            return self._done(OperationStatus.UNSUPPORTED, name,
                              f"Configured manager '{spec.manager}' does not match '{self.adapter.manager_name}'.")

        status = self._check_tool(tool)
        if status.detection.installed:
            where = status.detection.path or "unknown location"
            return self._done(OperationStatus.ALREADY_INSTALLED, name,
                              f"{tool.display_name} is already installed ({where}); nothing to do. "
                              "Use the 'update' command to upgrade it.")

        try:
            command = tuple(self.adapter.build_install_command(spec.package_id))  # type: ignore[arg-type]
        except (ValueError, UnsupportedOperation) as exc:
            return self._done(OperationStatus.UNSUPPORTED, name, str(exc))
        line = " ".join(command)

        if dry_run:
            note = self.adapter.elevation_note()
            msg = f"[dry-run] Would run: {line}"
            if note:
                msg += f"\n[dry-run] {note}"
            msg += ("\n[dry-run] No install command was executed; the system was not modified. "
                    "(Read-only probes such as '<tool> --version' may have run to see what is already installed.)")
            return self._done(OperationStatus.DRY_RUN, name, msg, command)

        if not self.adapter.can_elevate():
            # Do not ask the user to approve a command that is certain to fail.
            return self._done(OperationStatus.UNSUPPORTED, name,
                              f"{self.adapter.elevation_note()} Nothing was run.", command)

        found, detail = self.adapter.catalogue_has_package(spec.package_id)  # type: ignore[arg-type]
        if not found:
            return self._done(OperationStatus.FAILED, name,
                              f"Package id '{spec.package_id}' could not be confirmed in the "
                              f"{self.adapter.manager_name} catalogue: {detail}", command)

        prompt = f"About to install {tool.display_name} using:\n  {line}"
        note = self.adapter.elevation_note()
        if note:
            prompt += f"\n{note}"
        if confirm is None or not confirm(prompt):
            return self._done(OperationStatus.CANCELLED, name, "Installation cancelled; nothing was changed.", command)

        log_event(self._log, "install.run", tool=name, command=line)
        result = self.adapter.run(command, timeout)
        log_event(self._log, "install.finished", tool=name, returncode=result.returncode,
                  timed_out=result.timed_out, stderr_tail=result.stderr[-300:])
        if not result.ok:
            return self._done(OperationStatus.FAILED, name, failure_message(self.adapter, result, "Installation"), command)

        after = self._check_tool(tool).detection
        # Success needs evidence from the real executable: it ran and reported a version, or it is a
        # presence-only tool (located, deliberately never executed). "Found on PATH but cannot be run"
        # is NOT success.
        if after.installed and (after.version or after.presence_only):
            ver = after.version or "located only, not executed; version not determined"
            return self._done(OperationStatus.SUCCESS, name,
                              f"{tool.display_name} installed and verified at {after.path} ({ver}).", command)
        if after.installed:
            return self._done(OperationStatus.VERIFICATION_FAILED, name,
                              f"The package manager reported success and {tool.display_name} was found at {after.path}, "
                              f"but running it did not confirm that it works ({after.error or 'no version reported'}). "
                              "Success is NOT claimed. Run the tool by hand, then 'python main.py status'.", command)
        return self._done(OperationStatus.VERIFICATION_FAILED, name,
                          f"The package manager reported success, but {tool.display_name} was not found afterwards. "
                          "The current terminal may have an outdated PATH: open a new terminal and run "
                          "'python main.py status'. Success is NOT claimed until detection works.", command)

    def _done(self, status: OperationStatus, name: str, message: str,
              command: Optional[tuple[str, ...]] = None) -> OperationResult:
        level = logging.INFO if status in (OperationStatus.SUCCESS, OperationStatus.DRY_RUN,
                                           OperationStatus.ALREADY_INSTALLED, OperationStatus.CANCELLED) else logging.WARNING
        log_event(self._log, "install.result", level, tool=name, status=status.value, message=message)
        return OperationResult(status, name, message, command)

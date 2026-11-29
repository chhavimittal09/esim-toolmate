"""Platform adapters and the OS-detection factory."""
from __future__ import annotations

import platform
from typing import Optional

from platforms.base import PlatformAdapter, UnsupportedPlatformAdapter
from platforms.linux import LinuxAptAdapter
from platforms.windows import WindowsWingetAdapter
from utils.command_runner import Runner, run_command


def get_adapter(system: Optional[str] = None, runner: Runner = run_command) -> PlatformAdapter:
    """Choose the adapter for ``system`` (default: ``platform.system()``)."""
    system = system or platform.system()
    if system == "Windows":
        return WindowsWingetAdapter(runner=runner)
    if system == "Linux":
        return LinuxAptAdapter(runner=runner)
    return UnsupportedPlatformAdapter(system, runner=runner)


__all__ = ["get_adapter", "PlatformAdapter", "LinuxAptAdapter", "WindowsWingetAdapter", "UnsupportedPlatformAdapter"]

"""Load and validate the JSON tool registry (config/tools.json).

Validation is strict because values from this file become command arguments
and regular expressions. All problems are collected and reported together.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from platforms.base import PACKAGE_ID_RE

SCHEMA_VERSION = 1
# os key -> the package manager its adapter implements
SUPPORTED_OS = {"windows": "winget", "linux": "apt"}
TOOL_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,63}$")
VERSION_RE = re.compile(r"^\d+(\.\d+)*$")
EXE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]*$")
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "tools.json"


class ConfigError(Exception):
    """Raised when the configuration cannot be loaded or is invalid."""

    def __init__(self, errors: list[str]) -> None:
        self.errors = list(errors)
        super().__init__("Invalid configuration:\n" + "\n".join(f"  - {e}" for e in self.errors))


@dataclass(frozen=True)
class PackageSpec:
    manager: str
    package_id: Optional[str]
    notes: str = ""

    @property
    def supported(self) -> bool:
        """False when no (verified) package id is configured."""
        return self.package_id is not None


@dataclass(frozen=True)
class VersionSpec:
    args: tuple[str, ...]
    pattern: str
    timeout: float = 15.0


@dataclass(frozen=True)
class ToolConfig:
    name: str
    display_name: str
    description: str
    executables: dict[str, tuple[str, ...]]
    presence_executables: dict[str, tuple[str, ...]]
    search_paths: dict[str, tuple[str, ...]]
    version: VersionSpec
    minimum_version: Optional[str]
    allow_upgrade: bool
    packages: dict[str, PackageSpec] = field(default_factory=dict)

    def executables_for(self, os_key: str) -> tuple[str, ...]:
        return self.executables.get(os_key, ())

    def presence_for(self, os_key: str) -> tuple[str, ...]:
        return self.presence_executables.get(os_key, ())

    def search_paths_for(self, os_key: str) -> tuple[str, ...]:
        return self.search_paths.get(os_key, ())

    def package_for(self, os_key: str) -> Optional[PackageSpec]:
        return self.packages.get(os_key)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _os_map(raw: Any, where: str, errors: list[str], item_re: Optional[re.Pattern[str]]) -> dict[str, tuple[str, ...]]:
    """Validate {os_key: [str, ...]}."""
    result: dict[str, tuple[str, ...]] = {}
    if raw is None:
        return result
    if not isinstance(raw, dict):
        errors.append(f"{where}: must be an object mapping OS name to a list")
        return result
    for os_key, items in raw.items():
        if os_key not in SUPPORTED_OS:
            errors.append(f"{where}.{os_key}: unknown OS key (allowed: {', '.join(SUPPORTED_OS)})")
        elif not isinstance(items, list) or not all(isinstance(i, str) and i for i in items):
            errors.append(f"{where}.{os_key}: must be a list of non-empty strings")
        elif item_re and not all(item_re.match(i) for i in items):
            errors.append(f"{where}.{os_key}: contains an invalid name (letters, digits, . _ + - only)")
        else:
            result[os_key] = tuple(items)
    return result


def _parse_tool(name: str, raw: Any, errors: list[str]) -> Optional[ToolConfig]:
    where = f"tools.{name}"
    before = len(errors)
    if not TOOL_NAME_RE.match(name):
        errors.append(f"{where}: tool name must match {TOOL_NAME_RE.pattern}")
    if not isinstance(raw, dict):
        errors.append(f"{where}: must be an object")
        return None

    display = raw.get("display_name")
    if not isinstance(display, str) or not display.strip():
        errors.append(f"{where}.display_name: required non-empty string")
    description = raw.get("description", "")
    if not isinstance(description, str):
        errors.append(f"{where}.description: must be a string")

    executables = _os_map(raw.get("executables"), f"{where}.executables", errors, EXE_NAME_RE)
    if "executables" not in raw:
        errors.append(f"{where}.executables: required")
    presence = _os_map(raw.get("presence_executables"), f"{where}.presence_executables", errors, EXE_NAME_RE)
    search_paths = _os_map(raw.get("extra_search_paths"), f"{where}.extra_search_paths", errors, None)

    version_raw = raw.get("version")
    version: Optional[VersionSpec] = None
    if not isinstance(version_raw, dict):
        errors.append(f"{where}.version: required object")
    else:
        args = version_raw.get("args")
        pattern = version_raw.get("pattern")
        timeout = version_raw.get("timeout", 15)
        ok = True
        if not isinstance(args, list) or not all(isinstance(a, str) for a in args):
            errors.append(f"{where}.version.args: must be a list of strings")
            ok = False
        if not isinstance(pattern, str):
            errors.append(f"{where}.version.pattern: required string")
            ok = False
        else:
            try:
                if re.compile(pattern).groups < 1:
                    errors.append(f"{where}.version.pattern: needs one capture group around the version")
                    ok = False
            except re.error as exc:
                errors.append(f"{where}.version.pattern: invalid regular expression ({exc})")
                ok = False
        if not _is_number(timeout) or timeout <= 0:
            errors.append(f"{where}.version.timeout: must be a finite positive number")
            ok = False
        if ok:
            version = VersionSpec(tuple(args), pattern, float(timeout))

    policy = raw.get("policy", {})
    minimum: Optional[str] = None
    allow_upgrade = True
    if not isinstance(policy, dict):
        errors.append(f"{where}.policy: must be an object")
    else:
        minimum = policy.get("minimum_version")
        if minimum is not None and (not isinstance(minimum, str) or not VERSION_RE.match(minimum)):
            errors.append(f"{where}.policy.minimum_version: must be null or a dotted number like '8.0'")
            minimum = None
        allow_upgrade = policy.get("allow_upgrade", True)
        if not isinstance(allow_upgrade, bool):
            errors.append(f"{where}.policy.allow_upgrade: must be true or false")
            allow_upgrade = True

    packages: dict[str, PackageSpec] = {}
    packages_raw = raw.get("packages", {})
    if not isinstance(packages_raw, dict):
        errors.append(f"{where}.packages: must be an object")
    else:
        for os_key, spec in packages_raw.items():
            pw = f"{where}.packages.{os_key}"
            if os_key not in SUPPORTED_OS:
                errors.append(f"{pw}: unknown OS key (allowed: {', '.join(SUPPORTED_OS)})")
                continue
            if not isinstance(spec, dict):
                errors.append(f"{pw}: must be an object")
                continue
            manager, pid, notes = spec.get("manager"), spec.get("id"), spec.get("notes", "")
            if manager != SUPPORTED_OS[os_key]:
                errors.append(f"{pw}.manager: must be '{SUPPORTED_OS[os_key]}' for {os_key}")
                continue
            if pid is not None and (not isinstance(pid, str) or not PACKAGE_ID_RE.match(pid)):
                errors.append(f"{pw}.id: must be null or a plain identifier (letters, digits, . _ + -)")
                continue
            if not isinstance(notes, str):
                errors.append(f"{pw}.notes: must be a string")
                continue
            packages[os_key] = PackageSpec(manager, pid, notes)

    if len(errors) > before or version is None:
        return None
    return ToolConfig(name, display, description, executables, presence, search_paths,
                      version, minimum, allow_upgrade, packages)


def parse_config(data: Any) -> dict[str, ToolConfig]:
    """Validate parsed JSON and return {tool_name: ToolConfig}."""
    if not isinstance(data, dict):
        raise ConfigError(["top level must be a JSON object"])
    errors: list[str] = []
    version = data.get("schema_version")
    if isinstance(version, bool) or version != SCHEMA_VERSION:   # True == 1 in Python; reject it
        errors.append(f"schema_version: must be {SCHEMA_VERSION}")
    tools_raw = data.get("tools")
    if not isinstance(tools_raw, dict) or not tools_raw:
        errors.append("tools: must be a non-empty object")
        raise ConfigError(errors)
    tools: dict[str, ToolConfig] = {}
    for name, raw in tools_raw.items():
        tool = _parse_tool(name, raw, errors)
        if tool is not None:
            tools[name] = tool
    if errors:
        raise ConfigError(errors)
    return tools


def load_config(path: Optional[Path] = None) -> dict[str, ToolConfig]:
    """Read ``path`` (default: config/tools.json) and validate it."""
    path = Path(path) if path else DEFAULT_CONFIG_PATH
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        raise ConfigError([f"cannot read {path}: {exc}"]) from exc
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ConfigError([f"{path} is not valid JSON: {exc}"]) from exc
    return parse_config(data)

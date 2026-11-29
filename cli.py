"""Command-line interface (argparse) and interactive menu."""
from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path
from typing import Callable, Optional, Sequence

from core.config_manager import ConfigError
from core.dependency_checker import STATE_MISSING, STATE_OUTDATED, STATE_UNSUPPORTED_OS, STATE_VERSION_UNKNOWN
from core.installer import DEFAULT_INSTALL_TIMEOUT
from core.models import OperationResult, OperationStatus
from core.tool_manager import DEFAULT_LOG_FILE, ToolManager, UnknownToolError
from platforms.base import UpdateState
from utils.logger import read_log_entries, shutdown_logging
from utils.table import format_table

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_MISSING, EXIT_UNSUPPORTED, EXIT_CANCELLED = 0, 1, 2, 3, 4, 5

_EXIT_FOR_STATUS = {
    OperationStatus.SUCCESS: EXIT_OK, OperationStatus.DRY_RUN: EXIT_OK,
    OperationStatus.ALREADY_INSTALLED: EXIT_OK, OperationStatus.UP_TO_DATE: EXIT_OK,
    OperationStatus.CANCELLED: EXIT_CANCELLED,
    OperationStatus.UNSUPPORTED: EXIT_UNSUPPORTED, OperationStatus.UNAVAILABLE: EXIT_UNSUPPORTED,
    OperationStatus.BLOCKED_BY_POLICY: EXIT_ERROR, OperationStatus.NOT_INSTALLED: EXIT_ERROR,
    OperationStatus.FAILED: EXIT_ERROR, OperationStatus.VERIFICATION_FAILED: EXIT_ERROR,
}


def make_stream_safe(stream) -> None:
    """Never crash on characters the console encoding cannot show (e.g. winget progress glyphs on cp1252)."""
    if hasattr(stream, "reconfigure"):
        try:
            stream.reconfigure(errors="replace")
        except (ValueError, OSError):
            pass


def positive_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value <= 0:      # 'nan' and 'inf' would silently disable the timeout
        raise argparse.ArgumentTypeError("must be a finite number greater than 0")
    return value


def prompt_confirm(message: str) -> bool:
    """Ask the user for explicit approval. Anything except y/yes (or no input) means no."""
    print(message)
    try:
        answer = input("Proceed? [y/N]: ")
    except (EOFError, KeyboardInterrupt):
        print()
        return False
    return answer.strip().lower() in ("y", "yes")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="toolmate",
        description="eSim ToolMate - detect, install, check and update external EDA tools (KiCad, Ngspice).",
        epilog="State-changing commands always ask for confirmation. Use --dry-run to preview them.",
    )
    parser.add_argument("--config", type=Path, help="path to a tool registry JSON file (default: config/tools.json)")
    parser.add_argument("--log-file", type=Path, help=f"structured log file (default: {DEFAULT_LOG_FILE})")
    parser.add_argument("-v", "--verbose", action="store_true", help="also print log messages to stderr")
    sub = parser.add_subparsers(dest="command", metavar="<command>")

    sub.add_parser("status", help="show environment and installed tool versions")
    sub.add_parser("check", help="validate dependencies; exit code 3 if a tool is missing/outdated")
    sub.add_parser("list", help="list registered tools and their package metadata for this OS")
    sub.add_parser("verify-packages", help="ask the package manager whether configured package ids exist (read-only)")

    install = sub.add_parser("install", help="install a tool (asks for confirmation)")
    install.add_argument("tool", help="tool name, e.g. ngspice")
    install.add_argument("--dry-run", action="store_true", help="show the command without running anything")
    install.add_argument("--timeout", type=positive_float, default=DEFAULT_INSTALL_TIMEOUT, help="seconds before giving up (default: %(default)s)")

    updates = sub.add_parser("updates", help="check whether the package manager offers newer packages (read-only)")
    updates.add_argument("--refresh", action="store_true", help="refresh the package index first (asks for confirmation)")

    update = sub.add_parser("update", help="upgrade a tool through the package manager (asks for confirmation)")
    update.add_argument("tool")
    update.add_argument("--dry-run", action="store_true")
    update.add_argument("--timeout", type=positive_float, default=DEFAULT_INSTALL_TIMEOUT)

    logs = sub.add_parser("logs", help="show recent activity log entries")
    logs.add_argument("--lines", type=int, default=20, help="number of entries (default: %(default)s)")
    logs.add_argument("--json", action="store_true", help="print raw JSON lines")

    sub.add_parser("menu", help="interactive menu")
    return parser


# ---- command handlers ---------------------------------------------------
def cmd_status(manager: ToolManager) -> int:
    env = manager.environment()
    print(f"OS: {env.os_name} {env.os_release} | Python {env.python_version}")
    print(f"Package manager: {env.package_manager} - {'usable' if env.manager_usable else 'NOT usable'} ({env.manager_detail})")
    print(f"Elevated (admin/root): {'yes' if env.privileged else 'no'}")
    print()
    rows = [(s.tool.display_name, "yes" if s.detection.installed else "no", s.detection.version or "-",
             s.detection.path or "-", s.state) for s in manager.status()]
    print(format_table(["Tool", "Installed", "Version", "Path", "State"], rows))
    return EXIT_OK


def cmd_check(manager: ToolManager) -> int:
    statuses = manager.status()
    rows = [(s.tool.display_name, s.state, "; ".join(s.issues) or "-") for s in statuses]
    print(format_table(["Tool", "State", "Issues"], rows))
    problems = [s for s in statuses if s.state in (STATE_MISSING, STATE_OUTDATED)]
    unassessed = [s for s in statuses if s.state in (STATE_UNSUPPORTED_OS, STATE_VERSION_UNKNOWN)]
    if problems:
        print(f"\n{len(problems)} tool(s) need attention: {', '.join(s.tool.name for s in problems)}")
        return EXIT_MISSING
    if any(s.state == STATE_UNSUPPORTED_OS for s in statuses):
        print("\nThis operating system has no detection settings in the registry; results cannot be trusted.")
        return EXIT_UNSUPPORTED
    if unassessed:
        print(f"\nNo tool is missing, but {len(unassessed)} could not be fully assessed (see Issues): "
              f"{', '.join(s.tool.name for s in unassessed)}")
        return EXIT_OK
    print("\nAll registered tools are present and meet the configured policy.")
    return EXIT_OK


def cmd_list(manager: ToolManager) -> int:
    os_key = manager.adapter.os_key
    rows = []
    for tool in manager.tools.values():
        spec = tool.package_for(os_key)
        rows.append((tool.name, tool.display_name, spec.manager if spec else "-",
                     spec.package_id if spec and spec.supported else "(none - unsupported)",
                     tool.minimum_version or "-", "yes" if tool.allow_upgrade else "no"))
    print(f"Registered tools (package metadata for '{os_key}'):")
    print(format_table(["Name", "Display", "Manager", "Package id", "Min version", "Upgrades"], rows))
    for tool in manager.tools.values():
        spec = tool.package_for(os_key)
        if spec and spec.notes:
            print(f"\n[{tool.name}] {spec.notes}")
    return EXIT_OK


def cmd_verify(manager: ToolManager) -> int:
    rows = [(t.name, pid or "-", "found" if ok else "NOT confirmed", detail) for t, pid, ok, detail in manager.verify_packages()]
    print(format_table(["Tool", "Package id", "Result", "Detail"], rows))
    return EXIT_OK if all(r[2] == "found" for r in rows) else EXIT_ERROR


def print_result(result: OperationResult) -> int:
    print(f"[{result.status.value}] {result.tool}: {result.message}")
    return _EXIT_FOR_STATUS[result.status]


def cmd_updates(manager: ToolManager, refresh: bool) -> int:
    infos, refresh_result = manager.check_updates(refresh, prompt_confirm)
    if refresh_result:
        print_result(refresh_result)
        print()
    rows = []
    for info in infos:
        st = info.status
        label = {UpdateState.UPDATE_AVAILABLE: "update available", UpdateState.UP_TO_DATE: "up to date",
                 UpdateState.NOT_INSTALLED: "not installed via package manager",
                 UpdateState.UNKNOWN: "check unavailable"}[st.state]
        rows.append((info.tool.display_name, info.executable_version or "-", st.installed_version or "-",
                     st.available_version or "-", label, st.detail))
    print(format_table(["Tool", "Executable ver.", "Package ver.", "Package available", "Status", "Detail"], rows))
    print(f"\nSource of truth: {manager.adapter.manager_name}. 'Update available' means the package manager lists a newer "
          "package; it does not guarantee compatibility with any eSim release.")
    return EXIT_OK


def cmd_logs(log_file: Path, lines: int, raw: bool) -> int:
    entries = read_log_entries(log_file, lines)
    if not entries:
        print(f"No log entries found in {log_file}")
        return EXIT_OK
    for entry in entries:
        if raw:
            print(json.dumps(entry))
        else:
            extra = " ".join(f"{k}={v}" for k, v in entry.items() if k not in ("timestamp", "level", "event"))
            print(f"{entry.get('timestamp', '?')} {entry.get('level', ''):7} {entry.get('event', '')} {extra}".rstrip())
    return EXIT_OK


def run_menu(manager: ToolManager, log_file: Path) -> int:
    names = list(manager.tools)

    def pick_tool() -> Optional[str]:
        for i, n in enumerate(names, 1):
            print(f"  {i}. {n}")
        try:
            choice = int(input("Tool number: "))
            if not 1 <= choice <= len(names):   # names[-1] would silently pick the LAST tool for input 0
                raise IndexError(choice)
            return names[choice - 1]
        except (ValueError, IndexError, EOFError):
            print("Invalid choice.")
            return None

    actions: dict[str, Callable[[], int]] = {
        "1": lambda: cmd_status(manager), "2": lambda: cmd_check(manager), "3": lambda: cmd_list(manager),
        "4": lambda: _menu_op(pick_tool, lambda n: manager.install(n, True, prompt_confirm)),
        "5": lambda: _menu_op(pick_tool, lambda n: manager.install(n, False, prompt_confirm)),
        "6": lambda: cmd_updates(manager, False),
        "7": lambda: _menu_op(pick_tool, lambda n: manager.update(n, False, prompt_confirm)),
        "8": lambda: cmd_logs(log_file, 20, False),
    }
    while True:
        print("\neSim ToolMate\n 1 Status  2 Check  3 List  4 Install (dry-run)  5 Install\n 6 Check updates  7 Update a tool  8 Logs  0 Quit")
        try:
            choice = input("> ").strip()
        except EOFError:
            return EXIT_OK
        if choice == "0":
            return EXIT_OK
        action = actions.get(choice)
        if action is None:
            print("Unknown option.")
            continue
        print()
        action()


def _menu_op(pick: Callable[[], Optional[str]], op: Callable[[str], OperationResult]) -> int:
    name = pick()
    return print_result(op(name)) if name else EXIT_USAGE


# ---- entry point ---------------------------------------------------------
def main(argv: Optional[Sequence[str]] = None) -> int:
    make_stream_safe(sys.stdout)
    make_stream_safe(sys.stderr)
    parser = build_parser()
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:           # argparse exits itself on --help / bad usage
        return int(exc.code or 0)
    if not args.command:
        parser.print_help()
        return EXIT_USAGE
    log_file = args.log_file or DEFAULT_LOG_FILE
    if args.command == "logs":          # reading logs must not need a valid tool config
        return cmd_logs(log_file, args.lines, args.json)
    try:
        manager = ToolManager.create(args.config, log_file, args.verbose)
    except ConfigError as exc:
        print(exc, file=sys.stderr)
        return EXIT_ERROR
    try:
        if args.command == "status":
            return cmd_status(manager)
        if args.command == "check":
            return cmd_check(manager)
        if args.command == "list":
            return cmd_list(manager)
        if args.command == "verify-packages":
            return cmd_verify(manager)
        if args.command == "updates":
            return cmd_updates(manager, args.refresh)
        if args.command == "install":
            return print_result(manager.install(args.tool, args.dry_run, prompt_confirm, args.timeout))
        if args.command == "update":
            return print_result(manager.update(args.tool, args.dry_run, prompt_confirm, args.timeout))
        if args.command == "menu":
            return run_menu(manager, log_file)
    except UnknownToolError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_USAGE
    except KeyboardInterrupt:
        print("\nInterrupted.", file=sys.stderr)
        return EXIT_CANCELLED
    finally:
        shutdown_logging()
    return EXIT_USAGE

"""Safe subprocess execution.

Every external command in eSim ToolMate goes through :func:`run_command`.
Design rules (see docs/DESIGN_DOCUMENT.md, section 10):

* commands are *argument lists*, never shell strings, and ``shell=False``;
* every call has a timeout;
* stdout and stderr are captured;
* the function never raises for ordinary failures (missing executable,
  permission error, timeout). It returns a :class:`CommandResult` instead, so
  callers handle failures in one uniform way.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass
from typing import Callable, Mapping, Optional, Sequence

DEFAULT_TIMEOUT = 60.0


@dataclass(frozen=True)
class CommandResult:
    """Outcome of one external command."""

    args: tuple[str, ...]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    timed_out: bool = False
    error: Optional[str] = None  # set when the process could not be run at all

    @property
    def ok(self) -> bool:
        """True only if the process ran, finished in time and returned 0."""
        return self.returncode == 0 and not self.timed_out and self.error is None

    @property
    def output(self) -> str:
        """stdout and stderr joined (many tools print versions to stderr)."""
        return "\n".join(part for part in (self.stdout, self.stderr) if part)

    @property
    def command_line(self) -> str:
        """Human-readable form of the command. For display/logging only."""
        return subprocess.list2cmdline(list(self.args))


# Anything callable like run_command can be injected (tests use fakes).
Runner = Callable[..., CommandResult]


def _to_text(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return str(value)


def run_command(
    args: Sequence[str],
    timeout: float = DEFAULT_TIMEOUT,
    env: Optional[Mapping[str, str]] = None,
) -> CommandResult:
    """Run ``args`` without a shell and return a :class:`CommandResult`.

    Raises ``TypeError`` only for programmer errors (a string instead of a
    list, or non-string items) because those could enable shell-style misuse.
    """
    if isinstance(args, (str, bytes)) or not args:
        raise TypeError("args must be a non-empty list of strings, not a shell string")
    argv = list(args)
    if not all(isinstance(a, str) for a in argv):
        raise TypeError("every command argument must be a string")

    full_env = {**os.environ, **env} if env else None
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            shell=False,
            stdin=subprocess.DEVNULL,
            env=full_env,
            check=False,
        )
    except FileNotFoundError:
        return CommandResult(tuple(argv), 127, error=f"executable not found: {argv[0]}")
    except PermissionError:
        return CommandResult(tuple(argv), 126, error=f"permission denied running: {argv[0]}")
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            tuple(argv), -1, _to_text(exc.stdout), _to_text(exc.stderr),
            timed_out=True, error=f"timed out after {timeout:g}s",
        )
    except OSError as exc:
        return CommandResult(tuple(argv), -1, error=f"OS error: {exc}")
    return CommandResult(tuple(argv), completed.returncode,
                         completed.stdout or "", completed.stderr or "")

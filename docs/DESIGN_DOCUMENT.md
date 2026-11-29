# eSim ToolMate - Design Document

**Submitted by:** Chhavi Mittal

**Academic Details:** Second-year B.Tech, Indira Gandhi Delhi Technical University for Women (IGDTUW)

**Screening Task:** Task 5 - Automated Tool Manager

**Status:** Proof of concept developed for the FOSSEE eSim Semester Long Internship (Autumn 2026) screening task. Implementation status is specified for each feature.

## 1. Abstract

eSim ToolMate is a Python command-line tool that detects the external EDA tools eSim relies on (KiCad, Ngspice), reports their real versions, finds missing dependencies, and installs or upgrades them through the native package manager (winget on Windows 10/11, apt on Ubuntu) only after explicit user approval. It supports dry-run, structured logging, and a JSON tool registry, and degrades gracefully on unsupported systems.

## 2. Problem statement

Setting up eSim requires several third-party tools, each installed differently per operating system. Users do not know what is already installed, which version they have, or how to update safely. A tool manager should (a) tell the truth about the current state, (b) automate the safe parts, and (c) never take unexpected, privileged action.

## 3. Objectives and scope

**In scope:** Tool detection and versioning, dependency reporting, winget/apt installation and upgrades, update discovery, dry-run, logging, JSON-extensible registry and unit tests.
**Out of scope:** GUI, macOS/other Linux distributions, direct installer downloads, PATH modification, eSim installation and official version requirements.

## 4. Requirements mapping to the screening task

| Requirement | Where | Status |
|---|---|---|
| Detect KiCad and Ngspice with real versions | `core/version_checker.py`, `status` | Implemented, unit-tested (mocked); verify on real machine |
| Identify missing dependencies | `core/dependency_checker.py`, `check` | Implemented, unit-tested |
| Install via winget / apt | `platforms/*.py`, `core/installer.py` | Implemented; command construction unit-tested; real installs need manual verification |
| Update discovery, distinguishing "update available" | `core/update_manager.py`, `updates` | Implemented; parsers tested on synthetic samples |
| Explicit approval | `Installer`, `UpdateManager`, `cli.prompt_confirm` | Implemented, unit-tested (including against a stateful fake system) |
| Logs | `utils/logger.py`, `logs` | Implemented, unit-tested |
| Dry-run | `--dry-run` | Implemented; tests verify allowlisted commands runs |
| Unsupported platform / missing manager | `UnsupportedPlatformAdapter`, adapters `is_supported` | Implemented, unit-tested |
| JSON registry | `config/tools.json`, `core/config_manager.py` | Implemented, unit-tested |

## 5. System architecture

```mermaid
flowchart TD
    U[User] --> M[main.py] --> C[cli.py<br/>argparse + menu]
    C --> TM[core/tool_manager.py<br/>orchestration]
    TM --> CFG[core/config_manager.py]
    TM --> DEP[core/dependency_checker.py]
    TM --> INS[core/installer.py]
    TM --> UPD[core/update_manager.py]
    DEP --> VER[core/version_checker.py]
    CFG --> JSON[(config/tools.json)]
    INS --> AD{{platforms/base.PlatformAdapter}}
    UPD --> AD
    AD --> WIN[platforms/windows.py<br/>winget]
    AD --> LIN[platforms/linux.py<br/>apt]
    AD --> UNS[UnsupportedPlatformAdapter]
    VER --> RUN[utils/command_runner.py]
    WIN --> RUN
    LIN --> RUN
    TM --> LOG[utils/logger.py] --> LF[(logs/toolmate.jsonl)]
    RUN --> OS[(Operating system / package manager)]
```

## 6. Module descriptions

* `main.py` - a few lines; calls `cli.main()`.
* `cli.py` - argparse sub-commands, tables, exit codes, confirmation prompt, interactive menu. Contains no business logic.
* `core/tool_manager.py` - builds config, logger, adapter and workflow objects; exposes `status`, `install`, `update`, `check_updates`, `verify_packages`.
* `core/config_manager.py` - loads `tools.json`, validates everything (types, regexes with a capture group, package-id charset, manager-per-OS) and reports all errors together. Produces immutable `ToolConfig` objects.
* `core/version_checker.py` - finds candidate executables (PATH via `shutil.which`, then glob search paths such as KiCad's default Windows folder), runs the configured version command, parses the output with the configured regex, compares versions numerically.
* `core/dependency_checker.py` - converts a detection into a state (`ok`, `missing`, `outdated`, `version-unknown`) using the tool's policy; reports OS, Python, package manager and privilege level.
* `core/installer.py` - the install workflow (section 7).
* `core/update_manager.py` - update discovery and upgrade (section 8).
* `platforms/base.py` - `PlatformAdapter` interface; adapters only *build commands* and *parse output*; also `validate_package_id` and failure classification (network / permission / not found / timeout).
* `platforms/windows.py`, `platforms/linux.py` - the two concrete adapters.
* `utils/command_runner.py` - the only place that calls `subprocess`.
* `utils/logger.py` - JSON Lines logging.

## 7. Installation workflow

1. Resolve the tool from the registry (unknown tool -> usage error).
2. Is the platform/package manager usable? If not -> `unsupported` with the reason.
3. Is a package id configured for this OS? If `null` -> `unsupported (configuration required)` with the registry note. Nothing is invented.
4. Is the tool already detected? -> `already-installed`, stop.
5. Build the argument list. `--dry-run`: print it (plus privilege note) and **stop before running any install command**. Only read-only probes ran before this point (`<tool> --version` for detection). The package manager is *not* asked whether the id exists in dry-run (its characters are validated); `verify-packages` does that.
6. If the platform can never elevate (Linux, not root, no `sudo`) -> `unsupported`, with an explanation, *before* any prompt.
7. Ask the package manager whether the package id exists (read-only: `apt-cache policy` / `winget show`). Not found -> `failed`.
8. Show the exact command and privilege note; require an interactive `y`. Otherwise `cancelled`.
9. Run with a timeout; non-zero exit/timeout -> `failed` with a classified reason (network, permission, not found, timeout) and the last output line.
10. Re-detect the tool. `success` requires the executable to be found **and** to run and report a version (presence-only tools: found, never executed). Found but not runnable or not parseable, or not found -> `verification-failed` (a not-found result is typically a stale PATH in the current terminal); success is never assumed.

## 8. Version checking and update workflow

*Executable version* (what the tool itself reports) and *package version* (what apt/winget records) are different things and are shown in separate columns; they are never compared to one another.

Update discovery:

* Ubuntu: `apt list --upgradable` (run with `LC_ALL=C`) for upgradable packages and `dpkg-query` to learn whether each package is installed. This uses the **locally cached** package lists; `updates --refresh` runs `apt-get update` (after confirmation).
* Windows: `winget list --id <id> --exact`. winget fills the "Available" column only if a newer version exists in its source, and a "Source" value only if it matched the installation to a source. A row without a source is reported as `unknown` (not `up-to-date`), because winget then cannot report or apply updates for it. **These output assumptions still need real-system confirmation.** (`winget upgrade --id X` is deliberately *not* used for checking because it performs the upgrade.)
* States: `update-available`, `up-to-date`, `not-installed` (not installed through that manager), `unknown` (check unavailable or output not understood).

Upgrade: requires state `update-available`; honours `policy.allow_upgrade`; dry-run prints the command; requires confirmation; after running, the package manager is asked again and the executable version before/after is shown. If the manager still does not report "up to date", the result is `verification-failed`.

Version policy is configuration: `policy.minimum_version` (default `null`; no official eSim minimum is claimed) and `policy.allow_upgrade`.

## 9. Cross-platform strategy

A `PlatformAdapter` interface isolates everything OS-specific (command syntax, output parsing, privilege checks). `get_adapter()` picks the adapter from `platform.system()`. Unsupported systems get `UnsupportedPlatformAdapter`, whose operations explain the problem instead of crashing. Detection needs no package manager, but the registry only has detection settings for `windows` and `linux`; for any other OS the state is `unsupported-os` rather than a possibly false `missing`. Adapters accept injected `which`, `is_admin`, `geteuid` and runner callables, so Windows and Linux behaviour is tested on any host.

## 10. Security and error handling

* `shell=False` and list arguments only; `run_command` rejects strings and non-string items.
* Timeouts everywhere; stdout/stderr captured; return codes checked. Caveat (reasoned from CPython's source, **unverified on Windows**): after a timeout, `subprocess.run` on Windows kills only the direct child and then waits for the pipes to close, so a grandchild such as an installer started by winget could delay the return.
* Read-only winget probes pass `--accept-source-agreements` (otherwise they could block on a prompt); on first use this may record acceptance of winget's source terms. Unverified on a real machine.
* Config values that reach commands are validated (`PACKAGE_ID_RE`, tool names, executable names) to prevent option injection such as an id of `--purge`.
* No `--yes` option: approval is always interactive; EOF/Ctrl-C = no.
* The registry is trusted input: executable names, search-path globs and version arguments from it are executed. Only package ids/names are charset-validated.
* Console encoding: stdout/stderr are switched to `errors="replace"` so winget progress glyphs cannot crash the program on a cp1252 console.
* Privilege: Linux uses `sudo` only when not root (the user types the password into sudo, not into this tool); Windows relies on winget/installer UAC and tells the user if the terminal is not elevated.
* No PATH/environment modification, no downloads of scripts or installers by ToolMate itself.
* Failure classification (network / permission / locked / not found / timeout / missing executable / other) covers: package manager missing, executable missing, unsupported OS, network errors, permission errors, timeouts, unknown package, failed verification. Classification uses text patterns and may be wrong for localized output; the last output line is always shown and the full event is logged.

## 11. Testing strategy and results format

Strategy: `unittest` + `unittest.mock`; every external command goes through an injected runner (fake in tests) or a patched `subprocess.run`, so tests cannot install anything. Coverage areas: OS detection, executable discovery, version parsing/comparison, missing dependencies, config validation, command construction (Windows and Linux), failed installs, dry-run, update-status parsing, logging, CLI behaviour. Fixtures imitating apt/winget output are **synthetic**.

Run: `python -m unittest discover -s tests -v`

See `docs/AUDIT_REPORT.md` for the audit that led to the current test set.

Record results in this format when you run them (do not copy numbers from elsewhere):

```
Date:            YYYY-MM-DD
OS / Python:     Windows 11 / Python 3.x.y
Command:         python -m unittest discover -s tests -v
Result:          Ran N tests ... OK | FAILED (failures=F, errors=E)
```

Recorded result (audit run, executed for real):

```
Date:            2026-11-28
OS / Python:     Ubuntu 24.04.5 (container) / Python 3.12.3
Command:         python -m unittest discover -s tests -v
Result:          Ran 146 tests ... OK
```

Recorded result (Windows run):

Date:            2026-11-28
OS / Python:     Windows 11 / Python 3.14.7
Command:         python -m unittest discover -s tests -v
Result:          Ran 146 tests in 0.442s - OK

No test result has been recorded on Python 3.10/3.11 (a static check found no syntax or library use newer than Python 3.9, but that is not a run). The Windows 11 test run above verifies the automated test suite only; actual Windows installation and update operations have not yet been manually verified.

Manual verification (not automatable safely): real `winget install` of KiCad, real update detection on Windows, behaviour with no network. The Ubuntu apt workflow (install, upgrade, lock and permission failures) was exercised by hand in a container; see `docs/AUDIT_REPORT.md`. Windows steps: `docs/WINDOWS_TEST_CHECKLIST.md`.

## 12. Limitations

See README "Limitations". Key points: real package-manager behaviour is unverified by the automated tests; winget parsing is English-oriented; apt data may be stale without `--refresh`; no verified winget id for Ngspice (unsupported by design); Ubuntu only on Linux; no eSim compatibility matrix; `kicad-cli` exists only in KiCad 7+, so older Ubuntu KiCad packages are detected by presence without a version.

## 13. Future enhancements

* Verified Ngspice (and other eSim dependency) packages once reliable ids/sources are confirmed.
* Per-eSim-release compatibility table in the registry.
* Fedora (dnf), Arch (pacman), macOS (Homebrew) adapters.
* Machine-readable `--json` output for every command; non-interactive approval mode with an explicit, audited flag.
* Locale-independent winget parsing (e.g. via its JSON/export features if available).
* Integration tests in disposable VMs/containers.

## Appendix A - key implementation decisions (for explaining in an interview)

1. **Why adapters?** Adding a platform means adding one class; core logic never checks `if windows`.
2. **Why inject the runner?** It makes the system testable without touching the machine and keeps `subprocess` in one audited place.
3. **Why never trust "return code 0"?** Package managers can succeed without the tool being visible on PATH; hence re-detection and a separate `verification-failed` state.
4. **Why `null` package id instead of a guess?** A wrong id could install a different program. Unverified = unsupported.
5. **Why `winget list` for update checks?** `winget upgrade --id` performs the upgrade; a check must be read-only.
6. **Why no `--yes`?** The brief requires explicit approval for system changes.
7. **Why presence-only executables?** Older KiCad has no `kicad-cli`; running the GUI binary with unknown flags could open a window, so it is only located, never run.

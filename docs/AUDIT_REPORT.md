# Pre-evaluation audit report

Two audit rounds are recorded. Round 2 (2026-11-28) was an independent review of the whole repository.

## What was and was not executed

| Executed for real (Ubuntu 24.04.5 container, root, Python 3.12.3) | Never executed |
|---|---|
| `py_compile` on every Python file; `pyflakes`; the complete unittest suite; the real CLI (`status`, `check`, `list`, `verify-packages`, `install`, `install --dry-run`, `updates`, `update`, `update --dry-run`, `logs`, `menu`); real `apt-get install` of **ngspice** and **kicad** through ToolMate; a real upgrade of `binutils` through ToolMate; real apt lock-held and permission-denied failures | Anything on **Windows** (no `winget` command was ever run); Python 3.10 and 3.11; `sudo` (the container is root and has no sudo); a real install with no network; Ubuntu 22.04 (KiCad 6, no `kicad-cli`) |

Static note: `vermin` reports no syntax or standard-library use newer than Python 3.9, so the README's "3.10+" claim is consistent. That is a static check, not a run.

Test suite: **146 tests, all passing** (122 from round 1 plus 24 added in round 2). Run on the original code, the 24 new tests give 13 failures and 5 errors, so they do detect the defects below (the 5 errors are `AttributeError` because `can_elevate`/`presence_only` did not exist yet, a `ValueError` from `natural_key`, and `ValueError` from calling `positive_float` directly with text; through argparse the latter was already handled).

## Round 2: defects found and fixed

Each was reproduced before fixing. "Repro" says how.

| # | Severity | Where | Problem | Repro | Fix | Regression test |
|---|---|---|---|---|---|---|
| 1 | Medium | `core/installer.py`, `core/version_checker.py` | Post-install verification overclaimed. If the executable was found on PATH but could **not run** (or printed unparsable output), the result was `success ... installed and verified ... (version not determined)`. The requirement is that success is verified against the real executable. | Fake system with an unrunnable executable; then real `hello` package whose banner has no version. | `DetectionResult.presence_only` added. Success needs a runnable executable that reports a version, or a presence-only tool that was located (never run). Otherwise `verification-failed` with the reason. | `InstallVerificationTests` (5) |
| 2 | Medium | `cli.py` menu | Entering `0` at "Tool number" silently selected the **last** tool, `-1` the second to last (`names[choice-1]` with Python negative indexing), so install/update menu actions could target a tool the user did not choose. | Real CLI: `4`, `0` ran the ngspice dry-run; `4`, `-1` ran kicad. | Range check `1 <= n <= len(tools)`. | `MenuToolPickerTests` (2) |
| 3 | Medium | `installer.py`, `update_manager.py`, `platforms/linux.py`, `platforms/base.py` | With no root and no `sudo`, the tool printed "Re-run as root" and then still asked "Proceed?" for a command certain to fail. | Real apt, run as user `nobody` (no sudo in the container): the prompt appeared, then `apt-get` failed with "are you root?". | New `PlatformAdapter.can_elevate()` (default True; Linux: root or sudo present). Install, upgrade and index refresh stop with `unsupported` **before** any prompt; `--dry-run` still previews. | `CannotElevateTests` (5) |
| 4 | Low-Med | `core/config_manager.py`, `cli.py` | `NaN`/`Infinity` were accepted as a version timeout in JSON and as `--timeout nan\|inf`, which can disable the timeout ("timeouts everywhere" in the design doc). | Direct calls; `json.loads` accepts `NaN`; `float("nan")` passes `<= 0`. (`--timeout abc` was already handled cleanly by argparse.) | Finite-number checks in both places. | `ConfigStrictnessTests`, `TimeoutArgumentTests` |
| 5 | Low | `core/config_manager.py` | `"schema_version": true` was accepted (`True == 1`). | Direct call. | Reject booleans. | `ConfigStrictnessTests` |
| 6 | Low | `utils/logger.py`, `cli.py` | `logs` crashed with `AttributeError` when a log line was valid JSON but not an object (`[1,2]`, `42`). | Real CLI with such a file: traceback. | Non-object lines are returned as `unparsed-line`. | `LogReaderTests` |
| 7 | Low | `core/version_checker.py` | `natural_key` raised `ValueError` for a token such as `²` (`str.isdigit()` accepts it, `int()` does not). | Direct call. | `isdecimal()`, which matches exactly what `\d` matches. | `NaturalKeyTests` |
| 8 | Cleanup | `core/tool_manager.py` | Unused import `LOGGER_NAME` (pyflakes). | pyflakes | Removed. | n/a |
| 9 | Doc | README, design doc | "Tested to execute nothing" for dry-run (it runs read-only probes); "package id is not validated in dry-run" (characters **are** validated, only existence is not checked); a reference to a "hand-over message" that is not in the repo; `main.py` "three lines"; the `--accept-source-agreements` behaviour of read-only winget calls was undocumented; strict verification and the Windows timeout risk were undocumented. | Read against the code. | Wording corrected, caveats added. | n/a |
| 10 | Test quality | `tests/` | The "no mutating command in dry-run" helper was a denylist (`"install" in call`); a different mutating command would slip through. | Read. | Added an **allowlist** test: every command a dry-run runs must be provably read-only (`--version`, `apt-cache policy`, `apt list --upgradable`, `dpkg-query -W`, `winget list/show`). The allowlist itself is tested to reject mutating commands. | `DryRunAllowlistTests` (4) |

## Required properties: how each was checked

* **Dry-run never changes the system.** (a) Allowlist tests for Linux install/update and Windows install/update with fakes. (b) Real Ubuntu container: a hash of the whole dpkg database and of `/var/lib/apt/lists` was identical before and after `update --dry-run` + a declined upgrade + a closed-stdin upgrade; `dpkg -s ngspice` showed "not installed" after `install --dry-run`. Not verified on Windows.
* **Installation needs explicit confirmation.** Real Ubuntu container: answer `n`, empty stdin and the answer `yep` all ended in `cancelled` (exit code 5) with the package not installed; only `y` installed. There is no `--yes` flag. Not verified on Windows.
* **Success is verified against the real executable.** Real Ubuntu container: after a real install, ToolMate ran `/usr/bin/ngspice --version` and `/usr/bin/kicad-cli --version` and parsed `42` and `7.0.11`, matching the raw output. After fix 1, an installed-but-unverifiable tool is `verification-failed`. Not verified on Windows (see the checklist).
* **Update detection.** Real Ubuntu container: `apt list --upgradable` + `dpkg-query` correctly reported `binutils` 2.42-4ubuntu2.10 -> 2.42-4ubuntu2.11 as an update, a confirmed upgrade really changed the dpkg version, and the post-check reported up to date. Windows (`winget list` parsing) was only tested with synthetic text.
* **Failure classification against real text.** Real apt "lock held by another process" -> `locked`; real apt as non-root -> `permission`.
* **`dpkg-query -f=${Status}|${Version}`**: checked on the real dpkg; the `=` form works (confirms the round-1 note).
* **Package-manager commands.** Linux commands were run for real. The winget command lines match winget's documented options as far as the auditor knows, but **no winget command was executed**.

## Not fixed (documented risks)

| Risk | Why not changed |
|---|---|
| **Windows timeout can return late.** CPython's `subprocess.run` on Windows calls `process.communicate()` with no timeout after killing the child (read from the 3.12 source), so a grandchild still holding the output pipe (e.g. the installer winget started) can delay the return, and the installer may keep running. | Cannot be reproduced or validated without Windows. Suggested fix once confirmed: send stdout/stderr to temporary files instead of pipes and terminate the process tree (`taskkill /T /F /PID`). Test item in `docs/WINDOWS_TEST_CHECKLIST.md`, section 6. |
| Output is captured, so long installs show no progress. | Documented design limitation; streaming would need a different runner. |
| `apt-get install -y` is run without `DEBIAN_FRONTEND=noninteractive` while stdin is closed. A package with a debconf question could fail or wait. | Not observed with ngspice, kicad, hello or binutils. `sudo` resets the environment, so a fix needs `sudo env VAR=... apt-get`. Left unchanged rather than adding unverified behaviour. |
| `BrokenPipeError` traceback when output is piped into a program that closes early (e.g. `updates \| head -4`). | Cosmetic; seen by accident. The standard fix duplicates file descriptors and cannot be unit-tested safely. |
| winget wording is parsed in English (`No installed package found`); other display languages give `unknown`. | Safe failure (never a wrong state); a locale-independent parser needs real winget output. |
| Ubuntu phased updates can list a package that `apt-get` declines to upgrade. | Reported as `verification-failed`, which is truthful. |

## Round 1 (kept for the record)

| # | Severity | File | Problem | Fix |
|---|---|---|---|---|
| 1 | High | core/version_checker.py | Search-path matches sorted as text (`KiCad/9.0` above `KiCad/10.0`). | Natural sort. |
| 2 | High | cli.py | `UnicodeEncodeError` printing winget glyphs on a cp1252 console. | `errors="replace"` on stdout/stderr. |
| 3 | High | platforms/windows.py | A package installed outside winget was reported **up to date**. | No source -> `unknown`. |
| 4 | Medium | dependency_checker.py, cli.py | Unknown OS was reported `missing`. | State `unsupported-os`, exit code 4. |
| 5 | Medium | platforms/base.py | Failure patterns too broad; locks mistaken for permission errors. | Narrower patterns, `locked` class. |
| 6 | Low | core/installer.py | Failure message could show a spinner line. | Last line containing letters. |
| 7 | Low | cli.py | `--timeout 0` or negative accepted. | `positive_float`. |
| 8 | Doc | README, design doc | "Dry-run executes nothing" was inaccurate. | Wording corrected (and corrected again in round 2, item 9). |

Round-1 fixes were not re-verified individually beyond the passing tests and the real-system runs above.

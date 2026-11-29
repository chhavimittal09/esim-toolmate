# eSim ToolMate

A small, testable Python command-line tool that **detects, installs, version-checks and updates external EDA tools** (currently **KiCad** and **Ngspice**) using each operating system's native package manager.

Built as a proof of concept for the **FOSSEE eSim Semester Long Internship, Autumn 2026 - Screening Task 5 (Automated Tool Manager)**. It is a proof of concept, not a production release, and it is not an official FOSSEE/eSim project.

## Features

| Capability | How it works |
|---|---|
| Detect tools + real versions | Finds the executable (PATH, then configured search globs) and runs its own version command; the version is parsed with a configurable regex. |
| Missing dependency report | `check` returns exit code 3 when a tool is missing or below a configured minimum. |
| Install | Windows 10/11 via `winget`, Ubuntu via `apt-get`. Always asks for confirmation, then **re-detects** the tool. Success is reported only if the executable is found **and** runs and reports a version (for presence-only tools such as Ubuntu's `kicad` GUI binary: found, never executed). Anything less is `verification-failed`. |
| Update discovery | `apt list --upgradable` (Ubuntu) / `winget list` "Available" column (Windows). Reported as *the package manager lists a newer package*, not as an eSim-compatible version. |
| Upgrade | `apt-get install --only-upgrade` / `winget upgrade`, after confirmation, followed by a re-check. |
| Dry-run | `--dry-run` shows the exact command and runs **no install/upgrade/refresh command**. Read-only probes still run: `<tool> --version` to see what is installed, and for `update --dry-run` also `apt list --upgradable` / `dpkg-query` or `winget list`. It does not ask the package manager whether the id exists (use `verify-packages`); the id's characters are still validated. |
| Logging | JSON Lines activity log (`logs/toolmate.jsonl`), viewable with `python main.py logs`. |
| Graceful failure | Unsupported OS, missing winget/apt, missing executables, no network, permission errors, timeouts. |
| JSON registry | Add a tool by editing `config/tools.json`; no Python changes. |

## Architecture

```
main.py -> cli.py -> core/tool_manager.py
                        |-- core/config_manager.py     (JSON registry + validation)
                        |-- core/version_checker.py    (find executable, parse/compare versions)
                        |-- core/dependency_checker.py (status, policy, environment)
                        |-- core/installer.py          (plan -> dry-run/confirm -> run -> verify)
                        |-- core/update_manager.py     (discover + upgrade)
                        '-- platforms/{base,windows,linux}.py  (package-manager adapters)
                                 '-- utils/command_runner.py   (safe subprocess)
```

A Mermaid diagram and full module descriptions are in [docs/DESIGN_DOCUMENT.md](docs/DESIGN_DOCUMENT.md).

## Repository structure

```
esim-toolmate/
|-- main.py                 # thin entry point
|-- cli.py                  # argparse commands + interactive menu
|-- core/                   # orchestration and workflows
|-- platforms/              # PlatformAdapter, WindowsWingetAdapter, LinuxAptAdapter
|-- utils/                  # command_runner.py, logger.py, table.py
|-- config/tools.json       # tool registry (shipped)
|-- config/tools.example.json  # sample showing how to add a tool (unverified example)
|-- tests/                  # unittest suite (all subprocess calls mocked)
|-- docs/DESIGN_DOCUMENT.md
|-- logs/                   # runtime logs (git-ignored)
|-- requirements.txt  LICENSE  .gitignore  README.md
```

## Prerequisites

* Python **3.10+** (standard library only - nothing to `pip install`).
* Windows 10/11 with **winget** ("App Installer"), or Ubuntu with **apt**.
* Installing software needs administrator/root rights (see "Safety").

## Setup (Windows 11, VS Code)

```powershell
git clone <your-repo-url> esim-toolmate
cd esim-toolmate
python --version            # must be 3.10 or newer
python main.py --help
```

## Usage

```text
python main.py status                    # environment + detected tools and versions
python main.py check                     # dependency check (exit code 3 if something is missing)
python main.py list                      # registered tools and package ids for this OS
python main.py verify-packages           # ask winget/apt whether configured package ids exist (read-only)
python main.py install ngspice --dry-run # show what would run; changes nothing
python main.py install ngspice           # asks for confirmation, then installs and re-verifies
python main.py updates                   # read-only update discovery
python main.py updates --refresh         # refresh package index first (asks for confirmation)
python main.py update ngspice [--dry-run]
python main.py logs --lines 30 [--json]
python main.py menu                      # interactive menu
```

Global options: `--config PATH`, `--log-file PATH`, `-v/--verbose`.

### Exit codes

`0` success / dry-run / nothing to do - `1` operation failed or invalid config - `2` usage error (e.g. unknown tool) - `3` dependency missing/outdated (`check`) - `4` unsupported platform/package manager/OS for detection, or update check unavailable - `5` cancelled by the user.

### Output format

Output looks like this (layout illustration; values depend on your machine):

```text
OS: <system> <release> | Python <version>
Package manager: <winget|apt> - usable (<detail>)
Elevated (admin/root): <yes|no>

Tool     Installed  Version    Path        State
-------  ---------  ---------  ----------  -------
KiCad    <yes|no>   <version>  <path>      <ok|missing|outdated|version-unknown>
Ngspice  <yes|no>   <version>  <path>      <...>
```

## Supported platforms

| Platform | Status |
|---|---|
| Windows 10/11 + winget | Implemented. KiCad install/update uses id `KiCad.KiCad`. **Ngspice has no verified winget id**, so automated install is reported as *unsupported / configuration required*. |
| Ubuntu + apt | Implemented. Packages `kicad` and `ngspice`. |
| Other Linux, macOS, others | Reported as unsupported. The shipped registry only has detection settings for `windows` and `linux`, so on other systems `status`/`check` show state `unsupported-os` (exit code 4) instead of guessing; add settings to the registry to change that. |

## Safety model

* No shell: every command is an argument list, `shell=False`, with a timeout, captured output and return-code checks.
* **Nothing changes the system without an interactive `y`/`yes`** (there is deliberately no `--yes` flag). Closed stdin counts as "no".
* Package ids and tool names from the JSON file are validated so they cannot be turned into command-line options.
* ToolMate never asks you to approve a command that cannot work: on Linux without root and without `sudo` it stops with an explanation before the prompt (`--dry-run` still previews).
* Read-only `winget list` / `winget show` probes pass `--accept-source-agreements` so they cannot block on a prompt. On a machine that has never used winget this may record your acceptance of winget's source terms, and winget may refresh its own source cache. This behaviour has not been manually verified on a real Windows machine.
* PATH and environment variables are never modified. If a tool is installed but not yet visible in the current terminal, ToolMate says so instead of claiming success.
* No scripts are downloaded or executed.
* The JSON registry is **trusted input** (like code): its executable names, search paths and version arguments are run on your machine. Only use registries you have read. Package ids and names are validated, but a registry is not a sandbox boundary.

## Limitations (please read)

* **The automated tests only use mocked subprocess calls** and never install anything. The Linux/apt workflow was additionally exercised by hand against real `apt` in an Ubuntu 24.04 container during the audit (see `docs/AUDIT_REPORT.md`). * **The automated tests use mocked subprocess calls** and never install anything. The test suite was successfully run on Windows 11 with Python 3.14.7 (146 tests passed). The Linux/apt workflow was additionally exercised by hand against real `apt` in an Ubuntu 24.04 container during the audit (see `docs/AUDIT_REPORT.md`). Actual Windows installation and update operations have not yet been manually verified; follow `docs/WINDOWS_TEST_CHECKLIST.md`.
* Package ids are not guaranteed to be right on every machine: run `python main.py verify-packages` (it asks the package manager).
* `winget list` and `apt list` output parsing depends on the output format and (for winget) English wording; if it cannot be understood the status is reported as *unknown* rather than guessed.
* Update discovery on Ubuntu uses locally cached package lists unless you pass `--refresh`.
* Package-manager versions can differ from the executable's version; the tool shows both and never compares them with each other.
* "Update available" does **not** mean "compatible with a given eSim release". No eSim version requirements are encoded; `policy.minimum_version` is `null` by default and is yours to set.
* Version comparison is numeric on the leading dotted number; suffixes such as `-1ubuntu2` or `rc1` are ignored.
* If winget installed a package, `winget list` is expected to show a `Source` value and (when newer exists) an `Available` value. If `Source` is absent, ToolMate reports *unknown* rather than "up to date". These winget output assumptions are **not yet verified on a real machine**.
* On Linux, `sudo` prompts for a password through the terminal; package-manager output is captured, so long installs show no progress until they finish.
* * Developed using Python 3.12 in a Linux container. The automated test suite has also been run on Windows 11 with Python 3.14.7. Python 3.10/3.11 have not been tested.
* Verification is strict: if an installed tool's `--version` output does not match the configured regex, a successful install is reported as `verification-failed`, not success. Check the regexes against your real tools.
* On Windows, a timeout kills `winget` but not necessarily the installer it started, and CPython's `subprocess.run` waits for the output pipes to close after the kill, so a timed-out install may take longer to return than `--timeout`. Reasoned from the CPython source, **not verified on Windows**.
* Ubuntu is the only Linux distribution handled. Ubuntu "phased updates" can make `apt list --upgradable` list a package that `apt-get` then declines to upgrade; ToolMate reports that as `verification-failed`. No GUI.

## Testing

```text
python -m unittest discover -s tests -v
```

Tests mock every subprocess call (a fake runner or a patched `subprocess.run`) and are designed to run on Windows or Linux without Ubuntu, winget or administrator rights. Some tests wire the real `ToolManager` to a stateful fake system to check what would be executed. See also `docs/AUDIT_REPORT.md`. Test fixtures that mimic winget/apt output are synthetic (made-up versions), not recordings.

## Adding a tool

Copy an entry in `config/tools.json` (see `config/tools.example.json`), choose executables, a version command + regex with one capture group, and package ids (use `null` when you cannot verify one), then run `python main.py verify-packages`.

## Contributing

1. Fork and create a branch. 2. Keep changes small and covered by tests. 3. Run the test command above. 4. Never add `shell=True`, hard-coded success results or unverified package ids. 5. Open a pull request describing what was verified and how.

## License

MIT - see [LICENSE](LICENSE).

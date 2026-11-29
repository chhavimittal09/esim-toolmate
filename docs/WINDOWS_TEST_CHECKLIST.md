# Windows 11 test checklist

Nothing in this project has been run on Windows. Work through this list on a real
Windows 11 machine and write down what you actually see. Items marked **[RISK]**
cover behaviour that was reasoned about but never observed.

Use a throw-away VM or a machine where installing KiCad is acceptable. Use a
**normal (non-admin) terminal** first, then repeat the install in an elevated one.

## 0. Environment
- [ ] `python --version` is 3.10 or newer (record the exact version; 3.10/3.11 have never been run).
- [ ] `winget --version` works. Record it.
- [ ] `python -m unittest discover -s tests -v` -> record `Ran N tests`, `OK` or the failures.

## 1. Read-only commands (should change nothing)
- [ ] `python main.py status`: OS shows Windows 11, package manager `winget` usable, Elevated yes/no is correct.
- [ ] `python main.py check` before KiCad is installed: KiCad `missing`, exit code 3 (`echo %ERRORLEVEL%`).
- [ ] `python main.py list`: KiCad id is `KiCad.KiCad`; Ngspice shows `(none - unsupported)`.
- [ ] `python main.py verify-packages`: KiCad `found`; Ngspice `NOT confirmed` (no id). **[RISK]** confirm `winget show --id KiCad.KiCad --exact --source winget` itself succeeds by hand.
- [ ] `python main.py install ngspice` -> `unsupported ... configuration required`, exit code 4, **no prompt**.

## 2. Dry-run must not change the system
- [ ] Before: `winget list > before.txt`.
- [ ] `python main.py install kicad --dry-run` -> prints `winget install --id KiCad.KiCad --exact --source winget ...`, exit code 0.
- [ ] After: `winget list > after.txt`; `fc before.txt after.txt` shows no difference.
- [ ] **[RISK]** On a machine that has never used winget: did the first `winget list/show` ask about or record source agreements? (ToolMate passes `--accept-source-agreements`.) Note what happened.

## 3. Confirmation is required
- [ ] `python main.py install kicad`, answer `n` -> `cancelled`, exit code 5, KiCad not installed (`winget list --id KiCad.KiCad`).
- [ ] Same, but press Enter (empty answer) -> cancelled.
- [ ] Same, but `python main.py install kicad < NUL` (closed stdin) -> cancelled.
- [ ] Same, but answer `yep` -> cancelled (only `y`/`yes` approve).

## 4. Real install and verification
- [ ] Run `python main.py install kicad`, answer `y`. Expect a UAC prompt (non-admin terminal). Record whether the console shows nothing for minutes (output is captured by design).
- [ ] Result is `success` and the path is under `C:\Program Files\KiCad\<version>\bin\kicad-cli.exe`, **in the same terminal** (KiCad is found by its install folder, not by PATH).
- [ ] **[RISK]** `kicad-cli --version` output: confirm the first number-like text is the real version (the registry regex is `(\d+\.\d+(?:\.\d+)*)`). If the install works but ToolMate says `verification-failed ... did not match the configured pattern`, the regex needs adjusting.
- [ ] `python main.py status` and `check` now show KiCad `ok` with a version, exit code 0.
- [ ] `python main.py install kicad` again -> `already-installed`, no prompt.
- [ ] Decline the UAC prompt during an install -> result is `failed` (not success); record the exit code and the message shown.
- [ ] Run the install with no internet (disconnect) -> `failed` with a network-style message. Record the real winget text.
- [ ] Repeat the install from an **Administrator** terminal: `Elevated: yes`, no extra note in the prompt.

## 5. Update detection (winget output is the least-verified part)
- [ ] `python main.py updates` with KiCad installed by ToolMate. Run `winget list --id KiCad.KiCad --exact` by hand and compare the columns (Name, Id, Version, Available, Source) with the parsed row.
- [ ] **[RISK]** When winget shows an `Available` version, ToolMate says `update available` with the same numbers. If you cannot find an outdated KiCad, install an older one by hand with `winget install --id KiCad.KiCad --version <older>` and re-check.
- [ ] **[RISK]** KiCad installed **outside** winget (download the .exe from kicad.org on a clean VM): `updates` must say `check unavailable` (no Source column), never `up to date`.
- [ ] `python main.py update kicad --dry-run` (update available): shows `winget upgrade --id KiCad.KiCad ...`; run `winget list` before/after: unchanged.
- [ ] `python main.py update kicad` answer `y`: record result; it must be `success` only if `winget list` then shows no `Available`.
- [ ] `python main.py updates --refresh`: asks to confirm `winget source update`, then continues.

## 6. Timeouts and failure handling  **[RISK]**
- [ ] `python main.py install kicad --timeout 5`, answer `y`. The command must return within a few seconds with `timed out`. **If it hangs far longer than 5 s, the Windows pipe-wait problem described in the README is real**; the installer may also keep running in the background (check Task Manager), which should be recorded.
- [ ] Rename `winget.exe` out of PATH (or use a VM without App Installer): `status` says winget not usable; `install kicad` says `unsupported`.
- [ ] Console encoding: run `chcp 1252`, then `python main.py install kicad` (any outcome). It must never crash with `UnicodeEncodeError`.
- [ ] Non-English Windows display language (if available): `updates` should report `check unavailable` rather than a wrong state (winget messages are localised).

## 7. Ngspice on Windows (detection only; no verified winget id)
- [ ] Install Ngspice by hand (https://ngspice.sourceforge.io/download.html) to `C:\Spice64`. `python main.py status` should find `C:/Spice64/bin/ngspice_con.exe`.
- [ ] **[RISK]** `ngspice_con --version` output: confirm it contains `ngspice-NN` so the regex `ngspice-(\d+(?:\.\d+)*)` matches. If not, fix the regex in `config/tools.json`.
- [ ] `winget search ngspice`: if an official package exists, put its id in `config/tools.json`, run `verify-packages`, and re-test sections 4 and 5 for it.

## 8. Menu, logs and misc
- [ ] `python main.py menu`: option 4, then tool number `0`, `-1`, `99`: all say `Invalid choice.` and nothing runs.
- [ ] `python main.py logs --lines 30` shows the activity from this session; `logs\toolmate.jsonl` is created.
- [ ] Run from a read-only folder or with `--log-file` pointing somewhere unwritable: a warning is printed, the tool still works.
- [ ] Run from a path containing spaces (e.g. `C:\Users\Me\My Projects\esim-toolmate`).
- [ ] `python main.py --help` and `python main.py install --help` render without errors.

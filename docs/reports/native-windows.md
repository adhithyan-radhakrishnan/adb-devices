# Native Windows support

Branch `architect/native-windows`. Plan: `docs/Windows native support.plan.md`.

## Built

- `src/devicefarm/hostfs.py`: the only module that branches on the platform. It holds
  `open_nofollow`, `Directory`, `current_owner`, `is_private`, `writable_by_others`,
  `make_private`, `remove_tree`, `spawn_options` and `kill_process_tree`.
- Callers moved onto it: `adb/runner.py`, `build/process.py`, `build/files.py`,
  `build/paths.py`, `build/providers.py`, `build/store.py`, `artifacts/store.py`,
  `automation/display.py`, `app.py`, `farm.py`, `serve.py`, `jobs/runner.py`.
- `farm.adb_environment`: PATH plus `HOME` (POSIX) or `SYSTEMROOT`, `USERPROFILE`, `TEMP`,
  `TMP`, `LOCALAPPDATA` (Windows). A missing required variable raises `ConfigInvalid`
  instead of `KeyError`.
- `app.prepare_data_dir` logs `private_mode_checks_skipped` on Windows.
- `build/store.py` writes and reads `manifest.json` as UTF-8; the platform default
  (cp1252 on Windows) would have changed non-ASCII text.
- CI: a `windows-latest` job (ruff, mypy, pytest) and `mypy --platform win32` on Linux.
  `ruff` ignores `RET505` in `hostfs.py` only, because mypy prunes a platform branch only
  when it is written as `if sys.platform ...: ... else: ...`.

## Where this differs from the plan

- `kill_process_tree` finds `taskkill.exe` with `GetSystemWindowsDirectoryW` (ctypes), not
  from a `SystemRoot` the caller passes in. That avoids threading an environment value
  through `run_process` and its callers, and still never searches `PATH`.
- Links are detected with `st_reparse_tag` (symlink and mount point only), not the generic
  reparse-point attribute, so OneDrive placeholders stay readable.
- Final-path verification uses `os.path.realpath`, not `GetFinalPathNameByHandleW`. It is
  weaker: it resolves the path again instead of asking the open handle.
- `taskkill` is started from `hostfs.py`, not `adb/runner.py` as CLAUDE.md says for
  subprocesses. It is the one extra executable the farm starts and takes no caller input
  beyond a pid.
- `build/providers.py` still deletes its staging directory with `shutil.rmtree(..., True)`:
  nothing in it is read-only, and `remove_tree` does not ignore errors.
- `is_private` replaces three slightly different POSIX checks. The display journal
  directory used to need mode exactly `0700`; it now needs owner and no group or other
  bits. The artifact root now also needs to be owned by the farm user.

## Faked

- Windows tests use real NTFS in `tmp_path`, with `docker.cmd` launching the Python fake
  docker. Nothing about Windows file behaviour is mocked. `adb_environment` tests patch
  `farm.IS_WINDOWS` to run both branches on either OS.

## Open issues

- Not run on POSIX: this machine is Windows without WSL. `uv run mypy --platform linux src`
  passes, but the POSIX test suite after this refactor has not been run. The CI `check`
  job is the first run.
- `tests/unit/adb/test_runner.py` fake adb is a `/bin/sh` script, so on Windows every test
  using it is skipped. The kill behaviour it checks is covered by
  `test_kill_process_tree_kills_a_grandchild`.
- Skipped on Windows, each marked `posix_only` with a reason (48 skips in total): FIFO handshakes (`os.mkfifo`), mode-bit and uid checks, `os.killpg`
  patching. Windows has no mode bits to assert on.
- Directory privacy on Windows depends on the inherited ACL. Nothing inspects it.
- A link swapped into an intermediate directory between two opens is detected, not
  prevented.
- `docker.py` passes `src=C:\...` to `--mount` unchanged. Docker is not installed here, so
  whether Docker Desktop accepts it is unverified.

## Contract requests

None. `contracts/` is unchanged.

## Hardware status

All `needs hardware`; none marked passed.

- `adb.exe` discovery, install and UI flow on a real phone, and which environment
  variables `adb.exe` needs.
- `taskkill /T /F` killing adb and docker children on timeout and cancel (the Python
  grandchild case passes on this machine, without a real adb or docker).
- Docker Desktop bind mounts from `C:\` paths, read-only and read-write, and the Gradle
  cache.
- `open_nofollow` refusing a symlink and a junction. The symlink case ran here
  (Developer Mode); the junction case was not run.
- Single-link check (`st_nlink`) on NTFS: `test_copy_refuses_a_hardlinked_source` passes.

## Evidence

- `uv run pytest -m "not hardware"` on Windows 11, Python 3.12: 1646 passed, 48 skipped.
- `uv run mypy src`, `uv run mypy --platform linux src`, `uv run mypy --platform win32 src`:
  no issues.
- `uv run ruff check` and `uv run ruff format --check`: clean.

"""The one place where POSIX and Windows file-system and process behaviour differ.

The farm reads directories that an untrusted build can write into, so it must not follow a
link the build planted. On POSIX that comes from `O_NOFOLLOW` and directory descriptors.
Windows has neither, so there every open is verified after it happens: the handle must be
the file `lstat` saw, the path must not be a symlink or junction, and its fully resolved
path must be the one asked for. A link swapped into an intermediate directory between two
opens is detected, not prevented.

Windows has no owner or mode bits (`os.stat` reports uid 0), so the ownership and privacy
checks pass there. A directory is as private as its inherited ACL makes it; keep
`data_dir` under the farm user's profile.
"""

from __future__ import annotations

import asyncio
import contextlib
import errno
import os
import shutil
import signal
import stat
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Final, Self, TypedDict

import structlog

if TYPE_CHECKING:
    from types import TracebackType

IS_WINDOWS: Final = sys.platform == "win32"

# Each flag exists on one platform only; where it is absent the matching protection is the
# post-open check in `open_nofollow`.
NOFOLLOW: Final[int] = getattr(os, "O_NOFOLLOW", 0)
NONBLOCK: Final[int] = getattr(os, "O_NONBLOCK", 0)
CLOEXEC: Final[int] = getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOINHERIT", 0)
BINARY: Final[int] = getattr(os, "O_BINARY", 0)
_DIRECTORY: Final[int] = getattr(os, "O_DIRECTORY", 0)

# Only symlinks and junctions are refused. Other reparse points, such as OneDrive
# placeholders, are ordinary files to the program.
_LINK_REPARSE_TAGS: Final = frozenset({0xA000000C, 0xA0000003})  # SYMLINK, MOUNT_POINT
_TASKKILL_TIMEOUT_SECONDS: Final = 10.0
_WINDOWS_PATH_CHARS: Final = 260

_log = structlog.get_logger()


class SpawnOptions(TypedDict, total=False):
    """Keyword arguments that put a child where `kill_process_tree` can reach all of it."""

    start_new_session: bool
    creationflags: int


def spawn_options() -> SpawnOptions:
    """Subprocess options making the child lead its own process group (POSIX) or tree (Windows)."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
    else:
        return {"start_new_session": True}


def current_owner() -> int:
    """The uid the farm runs as; 0 on Windows, where every file reports uid 0."""
    if sys.platform == "win32":
        return 0
    else:
        return os.geteuid()


def is_private(info: os.stat_result, owner: int) -> bool:
    """Whether `info` belongs to `owner` and grants nothing to group or others.

    Always true on Windows, where neither is observable; see the module docstring.
    """
    if sys.platform == "win32":
        return True
    else:
        return info.st_uid == owner and not info.st_mode & 0o077


def writable_by_others(info: os.stat_result) -> bool:
    """Whether group or others may write. Always false on Windows."""
    if sys.platform == "win32":
        return False
    else:
        return bool(info.st_mode & (stat.S_IWGRP | stat.S_IWOTH))


def make_private(path: Path) -> None:
    """Restrict a directory to its owner (`0700`). Does nothing on Windows."""
    if sys.platform != "win32":
        path.chmod(0o700)


def _is_link(info: os.stat_result) -> bool:
    return stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) in _LINK_REPARSE_TAGS


def _refuse_link(path: Path) -> OSError:
    return OSError(errno.ELOOP, "is a link or was replaced while being opened", str(path))


def open_nofollow(path: Path, flags: int, mode: int = 0o600) -> int:
    """`os.open` that refuses a symlink or junction at `path`.

    A read-only POSIX open adds `O_NONBLOCK`, so a planted FIFO cannot block the caller;
    the caller's `fstat` then rejects it as not a regular file.

    Raises:
        OSError: `path` is a link (`ELOOP`), cannot be opened, or on Windows was swapped
            while being opened.
    """
    if sys.platform != "win32":
        if not flags & (os.O_WRONLY | os.O_RDWR):
            flags |= NONBLOCK
        return os.open(path, flags | NOFOLLOW | CLOEXEC, mode)
    else:
        return _open_verified(path, flags, mode)


def _open_verified(path: Path, flags: int, mode: int) -> int:
    with contextlib.suppress(FileNotFoundError):
        if _is_link(path.lstat()):
            raise _refuse_link(path)
    descriptor = os.open(path, flags | BINARY | CLOEXEC, mode)
    try:
        _require_same_file(descriptor, path)
    except BaseException:
        os.close(descriptor)
        raise
    return descriptor


def _require_same_file(descriptor: int, path: Path) -> None:
    on_disk = path.lstat()
    opened = os.fstat(descriptor)
    if (
        _is_link(on_disk)
        or (opened.st_dev, opened.st_ino) != (on_disk.st_dev, on_disk.st_ino)
        or Path(os.path.realpath(path)) != Path(os.path.realpath(path.parent)) / path.name
    ):
        raise _refuse_link(path)


class Directory:
    """An open directory whose entries are reached without following links.

    POSIX holds a real directory descriptor, so renaming the directory afterwards changes
    nothing. Windows holds its resolved path and re-verifies on every open.
    """

    def __init__(self, path: Path, descriptor: int | None) -> None:
        self._path = path
        self._descriptor = descriptor

    @classmethod
    def at(cls, path: Path) -> Self:
        """Open `path` itself without following a link at its last component.

        Raises:
            OSError: `path` is a link, not a directory, or cannot be opened.
        """
        if sys.platform != "win32":
            return cls(path, os.open(path, os.O_RDONLY | _DIRECTORY | NOFOLLOW | CLOEXEC))
        else:
            return cls(_verified_directory(path), None)

    def child(self, name: str) -> Self:
        """Open the subdirectory `name` without following a link.

        Raises:
            OSError: `name` is a link, missing, not a directory, or not a plain name.
        """
        entry = self._entry(name)
        if self._descriptor is None:
            return type(self).at(entry)
        descriptor = os.open(
            name, os.O_RDONLY | _DIRECTORY | NOFOLLOW | CLOEXEC, dir_fd=self._descriptor
        )
        return type(self)(entry, descriptor)

    def open(self, name: str, flags: int, mode: int = 0o600) -> int:
        """Open the entry `name` as `open_nofollow` does; the caller closes the descriptor.

        Raises:
            OSError: `name` is a link, missing, exists under `O_EXCL`, or not a plain name.
        """
        entry = self._entry(name)
        if self._descriptor is None:
            return open_nofollow(entry, flags, mode)
        if not flags & (os.O_WRONLY | os.O_RDWR):
            flags |= NONBLOCK
        return os.open(name, flags | NOFOLLOW | CLOEXEC, mode, dir_fd=self._descriptor)

    def stat(self, name: str) -> os.stat_result:
        """`lstat` of the entry `name`."""
        entry = self._entry(name)
        if self._descriptor is None:
            return entry.lstat()
        return os.stat(name, dir_fd=self._descriptor, follow_symlinks=False)

    def fstat(self) -> os.stat_result:
        """`stat` of the directory itself."""
        if self._descriptor is None:
            return self._path.stat()
        return os.fstat(self._descriptor)

    def unlink(self, name: str) -> None:
        """Remove the entry `name`; a link is removed, never followed."""
        entry = self._entry(name)
        if self._descriptor is None:
            entry.unlink()
        else:
            os.unlink(name, dir_fd=self._descriptor)

    def listdir(self) -> list[str]:
        """Names of the entries."""
        if self._descriptor is None:
            return os.listdir(self._path)  # noqa: PTH208  # names, not Path objects
        return os.listdir(self._descriptor)  # noqa: PTH208  # pathlib cannot list a descriptor

    def fsync(self) -> None:
        """Flush entry changes. Windows cannot fsync a directory; it relies on NTFS journaling."""
        if self._descriptor is not None:
            os.fsync(self._descriptor)

    def close(self) -> None:
        """Release the descriptor; nothing to release on Windows."""
        if self._descriptor is not None:
            os.close(self._descriptor)

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def _entry(self, name: str) -> Path:
        # A name must be one component. On Windows `name:stream` would also address an
        # alternate data stream and `C:x` a drive-relative path.
        if not name or name in {".", ".."} or name != Path(name).name or ":" in name:
            raise OSError(errno.EINVAL, "not a plain directory entry name", name)
        return self._path / name


def _verified_directory(path: Path) -> Path:
    info = path.lstat()
    if _is_link(info) or not stat.S_ISDIR(info.st_mode):
        raise OSError(errno.ENOTDIR, "is a link or not a directory", str(path))
    return Path(os.path.realpath(path))


def remove_tree(path: Path) -> None:
    """Delete `path`, including trees the build store made read-only.

    POSIX only needs the directory itself writable. Windows refuses to delete a read-only
    file, so on `PermissionError` the entry is made writable and the delete retried once.
    """
    if sys.platform != "win32":
        path.chmod(0o700)
        shutil.rmtree(path)
    else:
        shutil.rmtree(path, onexc=_retry_writable)


def _retry_writable(function: Callable[[str], object], entry: str, error: BaseException) -> None:
    if not isinstance(error, PermissionError):
        raise error
    os.chmod(entry, stat.S_IWRITE)  # noqa: PTH101  # shutil hands over a str path
    function(entry)


def _taskkill_path() -> Path:
    """`taskkill.exe` from the system directory, never from `PATH` or the working directory."""
    import ctypes  # noqa: PLC0415  # Windows-only call

    buffer = ctypes.create_unicode_buffer(_WINDOWS_PATH_CHARS)
    ctypes.windll.kernel32.GetSystemWindowsDirectoryW(buffer, _WINDOWS_PATH_CHARS)  # type: ignore[attr-defined,unused-ignore]  # absent off Windows
    return Path(buffer.value) / "System32" / "taskkill.exe"


async def kill_process_tree(process: asyncio.subprocess.Process) -> None:
    """Kill `process` and its descendants; the caller still awaits its exit.

    The process must have been started with `spawn_options()`. POSIX signals the process
    group. Windows cannot signal a group, so `taskkill /T` walks the child tree; if that
    fails or times out only `process` itself is killed, and the leftover is logged.
    """
    if sys.platform != "win32":
        with contextlib.suppress(ProcessLookupError):  # group already gone
            os.killpg(process.pid, signal.SIGKILL)
    else:
        await _taskkill_tree(process)


async def _taskkill_tree(process: asyncio.subprocess.Process) -> None:
    try:
        killer = await asyncio.create_subprocess_exec(
            _taskkill_path(),
            "/PID",
            str(process.pid),
            "/T",
            "/F",
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        async with asyncio.timeout(_TASKKILL_TIMEOUT_SECONDS):
            await killer.wait()
    except (OSError, TimeoutError):
        _log.warning("taskkill_failed", pid=process.pid)
        with contextlib.suppress(ProcessLookupError):
            process.kill()

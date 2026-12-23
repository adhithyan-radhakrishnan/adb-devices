import asyncio
import errno
import os
import stat
import sys
from pathlib import Path

import pytest

from devicefarm.hostfs import (
    IS_WINDOWS,
    Directory,
    current_owner,
    is_private,
    kill_process_tree,
    open_nofollow,
    remove_tree,
    spawn_options,
    writable_by_others,
)

pytestmark = pytest.mark.unit

_GRANDCHILD_PROGRAM = (
    "import subprocess, sys, time\n"
    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
    "print('ready', flush=True)\n"
    "time.sleep(60)\n"
)


def _symlink(link: Path, target: Path) -> None:
    try:
        link.symlink_to(target, target_is_directory=target.is_dir())
    except OSError as err:  # Windows without Developer Mode cannot create symlinks
        pytest.skip(f"cannot create a symlink here: {err}")


def test_open_nofollow_refuses_a_symlink(tmp_path: Path) -> None:
    secret = tmp_path / "secret"
    secret.write_text("s")
    _symlink(tmp_path / "link", secret)
    with pytest.raises(OSError, match=r"link|symbolic|loop") as raised:
        open_nofollow(tmp_path / "link", os.O_RDONLY)
    assert raised.value.errno == errno.ELOOP


def test_open_nofollow_reads_a_regular_file(tmp_path: Path) -> None:
    (tmp_path / "f").write_bytes(b"abc")
    descriptor = open_nofollow(tmp_path / "f", os.O_RDONLY)
    try:
        assert os.read(descriptor, 10) == b"abc"
    finally:
        os.close(descriptor)


def test_open_nofollow_exclusive_create_refuses_an_existing_file(tmp_path: Path) -> None:
    (tmp_path / "f").write_text("old")
    with pytest.raises(FileExistsError):
        open_nofollow(tmp_path / "f", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    assert (tmp_path / "f").read_text() == "old"


@pytest.mark.parametrize("name", ["", ".", "..", "a/b", "a\\b", "name:stream", "C:x"])
def test_directory_refuses_names_that_are_not_one_plain_component(
    tmp_path: Path, name: str
) -> None:
    with Directory.at(tmp_path) as directory:
        for operation in (
            lambda: directory.open(name, os.O_RDONLY),
            lambda: directory.stat(name),
            lambda: directory.unlink(name),
            lambda: directory.child(name),
        ):
            with pytest.raises(OSError, match="plain directory entry name"):
                operation()


def test_directory_creates_lists_stats_and_unlinks_entries(tmp_path: Path) -> None:
    with Directory.at(tmp_path) as directory:
        descriptor = directory.open("one", os.O_WRONLY | os.O_CREAT | os.O_EXCL)
        os.close(descriptor)
        assert directory.listdir() == ["one"]
        assert stat.S_ISREG(directory.stat("one").st_mode)
        assert stat.S_ISDIR(directory.fstat().st_mode)
        directory.fsync()
        directory.unlink("one")
        assert directory.listdir() == []
        with pytest.raises(FileNotFoundError):
            directory.stat("one")


def test_directory_child_refuses_a_symlinked_directory(tmp_path: Path) -> None:
    (tmp_path / "real").mkdir()
    _symlink(tmp_path / "alias", tmp_path / "real")
    with Directory.at(tmp_path) as directory, pytest.raises(OSError, match=r"link|director"):
        directory.child("alias")


def test_directory_at_refuses_a_file(tmp_path: Path) -> None:
    (tmp_path / "f").write_text("x")
    with pytest.raises(OSError, match="director"):
        Directory.at(tmp_path / "f")


def test_directory_child_opens_files_beneath_it(tmp_path: Path) -> None:
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "f").write_bytes(b"z")
    with Directory.at(tmp_path) as root, root.child("sub") as sub:
        descriptor = sub.open("f", os.O_RDONLY)
        try:
            assert os.read(descriptor, 5) == b"z"
        finally:
            os.close(descriptor)


def test_remove_tree_deletes_a_tree_of_read_only_files(tmp_path: Path) -> None:
    tree = tmp_path / "build"
    (tree / "inner").mkdir(parents=True)
    for file in (tree / "a", tree / "inner" / "b"):
        file.write_text("x")
        file.chmod(stat.S_IREAD)
    remove_tree(tree)
    assert not tree.exists()


def test_spawn_options_match_the_platform_kill_strategy() -> None:
    options = spawn_options()
    if sys.platform == "win32":
        assert options == {"creationflags": 0x200}  # CREATE_NEW_PROCESS_GROUP
    else:
        assert options == {"start_new_session": True}


def test_owner_checks_follow_the_platform(tmp_path: Path) -> None:
    info = tmp_path.stat()
    if IS_WINDOWS:
        assert current_owner() == 0
        assert is_private(info, 12345)
        assert not writable_by_others(info)
    else:
        assert current_owner() == os.geteuid()
        assert is_private(info, current_owner()) == (not info.st_mode & 0o077)
        assert not is_private(info, current_owner() + 1)


@pytest.mark.skipif(IS_WINDOWS, reason="POSIX mode bits are not observable on Windows")
def test_is_private_rejects_group_access(tmp_path: Path) -> None:
    tmp_path.chmod(0o750)
    assert not is_private(tmp_path.stat(), current_owner())
    tmp_path.chmod(0o700)
    assert is_private(tmp_path.stat(), current_owner())
    tmp_path.chmod(0o770)
    assert writable_by_others(tmp_path.stat())


async def test_kill_process_tree_kills_a_grandchild() -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-c",
        _GRANDCHILD_PROGRAM,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        **spawn_options(),
    )
    stdout = process.stdout
    assert stdout is not None
    async with asyncio.timeout(30):
        assert (await stdout.readline()).strip() == b"ready"
        await kill_process_tree(process)
        await process.wait()
        # The grandchild inherited stdout, so EOF arrives only once it is dead too.
        assert await stdout.read() == b""

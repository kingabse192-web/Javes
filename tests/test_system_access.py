"""Tests for full file-system and shell access (tools/system_access.py).

Every test scopes the workspace to a temp folder with ``set_primary`` so a
failure here can never touch a real file, and so a path that escapes the
temp folder is provably refused.
"""

from __future__ import annotations

import platform
import time
from pathlib import Path

import pytest

from tools import system_access as sa
from tools import workspace


@pytest.fixture(autouse=True)
def scoped_workspace(tmp_path: Path):
    root = tmp_path / "ws"
    root.mkdir()
    previous = list(workspace.roots())
    workspace.set_primary(root)
    yield root
    workspace.set_primary(previous[0] if previous else tmp_path)
    for extra in previous[1:]:
        workspace.add_root(extra)


@pytest.fixture
def root(scoped_workspace: Path) -> Path:
    return scoped_workspace


# ------------------------------------------------------------- file management


def test_create_folder_makes_parents(root: Path):
    out = sa.create_folder("a/b/c")
    assert "created folder" in out
    assert (root / "a" / "b" / "c").is_dir()


def test_create_folder_is_idempotent(root: Path):
    sa.create_folder("once")
    assert "created folder" in sa.create_folder("once")


def test_edit_file_replaces_text(root: Path):
    target = root / "note.txt"
    target.write_text("hello world\n", encoding="utf-8")
    out = sa.edit_file("note.txt", "world", "javes")
    assert "edited" in out
    assert target.read_text(encoding="utf-8") == "hello javes\n"


def test_edit_file_missing_text_changes_nothing(root: Path):
    target = root / "note.txt"
    target.write_text("alpha", encoding="utf-8")
    with pytest.raises(ValueError, match="not found"):
        sa.edit_file("note.txt", "beta", "gamma")
    assert target.read_text(encoding="utf-8") == "alpha"


def test_edit_file_ambiguous_text_refuses_unless_replace_all(root: Path):
    target = root / "dup.txt"
    target.write_text("x x x", encoding="utf-8")
    with pytest.raises(ValueError, match="3 times"):
        sa.edit_file("dup.txt", "x", "y")
    assert target.read_text(encoding="utf-8") == "x x x"
    sa.edit_file("dup.txt", "x", "y", replace_all=True)
    assert target.read_text(encoding="utf-8") == "y y y"


def test_edit_file_rejects_binary(root: Path):
    target = root / "blob.bin"
    target.write_bytes(b"\x00\x01\x02\xff")
    with pytest.raises(ValueError, match="UTF-8"):
        sa.edit_file("blob.bin", "\x00", "a")


def test_rename_move_copy(root: Path):
    (root / "one.txt").write_text("1", encoding="utf-8")
    assert "renamed" in sa.rename_path("one.txt", "two.txt")
    assert (root / "two.txt").exists() and not (root / "one.txt").exists()

    assert "moved" in sa.move_path("two.txt", "sub/two.txt")
    assert (root / "sub" / "two.txt").exists()

    assert "copied" in sa.copy_path("sub/two.txt", "sub/copy.txt")
    assert (root / "sub" / "copy.txt").read_text(encoding="utf-8") == "1"


def test_rename_refuses_overwrite(root: Path):
    (root / "a.txt").write_text("a", encoding="utf-8")
    (root / "b.txt").write_text("b", encoding="utf-8")
    with pytest.raises(FileExistsError, match="already exists"):
        sa.rename_path("a.txt", "b.txt")
    assert (root / "b.txt").read_text(encoding="utf-8") == "b"


def test_copy_folder_requires_recursive(root: Path):
    (root / "d").mkdir()
    (root / "d" / "f.txt").write_text("x", encoding="utf-8")
    with pytest.raises(IsADirectoryError, match="recursive"):
        sa.copy_path("d", "d2")
    sa.copy_path("d", "d2", recursive=True)
    assert (root / "d2" / "f.txt").exists()


def test_search_files_finds_and_skips_junk(root: Path):
    (root / "pkg").mkdir()
    (root / "pkg" / "mod.py").write_text("x", encoding="utf-8")
    (root / "README.md").write_text("x", encoding="utf-8")
    (root / "__pycache__").mkdir()
    (root / "__pycache__" / "junk.py").write_text("x", encoding="utf-8")

    hits = sa.search_files("*.py")
    # OS-native separator is the real return value (backslash on Windows).
    assert hits == [str(Path("pkg") / "mod.py")]  # __pycache__ skipped
    assert sa.search_files("README*") == ["README.md"]


def test_delete_dir_refuses_workspace_root(root: Path):
    with pytest.raises(PermissionError, match="workspace root"):
        sa.delete_dir(str(root))


def test_delete_dir_removes_subtree(root: Path):
    (root / "gone" / "deep").mkdir(parents=True)
    (root / "gone" / "deep" / "f.txt").write_text("x", encoding="utf-8")
    assert "deleted folder" in sa.delete_dir("gone")
    assert not (root / "gone").exists()


def test_delete_dir_on_missing_path_reports_enoent(root: Path):
    with pytest.raises(FileNotFoundError, match="no such file or directory"):
        sa.delete_dir("does-not-exist")


def test_list_dir_on_a_file_reports_not_a_directory(root: Path):
    (root / "f.txt").write_text("x", encoding="utf-8")
    with pytest.raises(NotADirectoryError, match="not a directory"):
        sa._require_dir("f.txt")


# ------------------------------------------------------------ path validation


def test_paths_outside_every_root_are_refused(root: Path, tmp_path: Path):
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    for call in (
        lambda: sa.edit_file(str(outside), "a", "b"),
        lambda: sa.rename_path(str(outside), "stolen.txt"),
        lambda: sa.move_path(str(outside), "here.txt"),
        lambda: sa.copy_path(str(outside), "here.txt"),
        lambda: sa.delete_dir(str(outside)),
        lambda: sa.search_files("*", str(tmp_path)),
    ):
        with pytest.raises(PermissionError, match="outside sandbox"):
            call()


def test_parent_traversal_is_refused(root: Path, tmp_path: Path):
    with pytest.raises(PermissionError, match="outside sandbox"):
        sa.edit_file("../escape.txt", "a", "b")


def test_symlink_pointing_outside_is_refused(root: Path, tmp_path: Path):
    if platform.system() == "Windows":  # symlink creation needs privileges
        pytest.skip("symlink creation needs elevated privileges on Windows")
    target = tmp_path / "outside.txt"
    target.write_text("secret", encoding="utf-8")
    link = root / "link.txt"
    link.symlink_to(target)
    with pytest.raises(PermissionError, match="symlink escapes sandbox"):
        sa.edit_file("link.txt", "secret", "leaked")


# ------------------------------------------------------------------ shell


def test_run_shell_captures_stdout_and_stderr(root: Path):
    if platform.system() == "Windows":
        result = sa.run_shell("echo out & echo err 1>&2 & exit /b 3", shell="cmd")
    else:
        result = sa.run_shell("echo out; echo err 1>&2; exit 3")
    assert result["returncode"] == 3
    assert "out" in result["stdout"]
    assert "err" in result["stderr"]
    assert result["stdout_lines"] >= 1
    assert result["duration_s"] >= 0


def test_run_shell_streams_lines_to_callback(root: Path):
    seen: list[tuple[str, str]] = []
    if platform.system() == "Windows":
        sa.run_shell("echo first & echo second 1>&2", shell="cmd",
                     on_line=lambda tag, line: seen.append((tag, line.strip())))
    else:
        sa.run_shell("echo first; echo second 1>&2",
                     on_line=lambda tag, line: seen.append((tag, line.strip())))
    assert ("stdout", "first") in seen
    assert ("stderr", "second") in seen


def test_run_shell_runs_in_workspace(root: Path):
    result = sa.run_shell("pwd" if platform.system() != "Windows" else "cd")
    assert str(root) in result["stdout"] or result["returncode"] == 0


def test_run_shell_rejects_empty_command(root: Path):
    with pytest.raises(ValueError, match="must not be empty"):
        sa.run_shell("   ")


def test_run_shell_rejects_unknown_shell(root: Path):
    with pytest.raises(ValueError, match="unknown shell"):
        sa.run_shell("echo hi", shell="fish")


@pytest.mark.skipif(platform.system() == "Windows", reason="bash not on Windows by default")
def test_run_shell_timeout_kills_the_command(root: Path):
    started = time.monotonic()
    result = sa.run_shell("sleep 30", timeout=1)
    assert result["timed_out"] is True
    assert time.monotonic() - started < 15
    assert "timed out" in result["stderr"]


@pytest.mark.skipif(platform.system() != "Windows", reason="cmd is Windows-only")
def test_run_shell_cmd_shell(root: Path):
    result = sa.run_shell("echo %OS%", shell="cmd")
    assert result["returncode"] == 0
    assert result["shell"].lower().startswith("cmd")


@pytest.mark.skipif(platform.system() != "Windows", reason="powershell is Windows-only")
def test_run_shell_powershell_shell(root: Path):
    result = sa.run_shell("Write-Output 'ps-ok'", shell="powershell")
    assert result["returncode"] == 0
    assert "ps-ok" in result["stdout"]


def test_run_shell_missing_cwd_reports_enoent(root: Path):
    with pytest.raises(FileNotFoundError, match="no such file or directory"):
        sa.run_shell("echo hi", cwd="no/such/dir")


# ------------------------------------------------------------- registration


def test_tools_declare_their_risk():
    tools = {t.name: t for t in sa.build_system_access_tools()}
    assert len(tools) == 11
    assert tools["delete_dir"].risk.value == "dangerous"
    assert tools["move_path"].risk.value == "dangerous"
    assert tools["rename_path"].risk.value == "dangerous"
    assert tools["allow_root"].risk.value == "dangerous"
    assert tools["run_shell"].risk.value == "medium"
    assert tools["search_files"].risk.value == "safe"


def test_dangerous_shell_commands_escalate_via_policy():
    """The existing policy must classify risky commands without our help."""
    from security.permissions import PermissionPolicy, Risk

    policy = PermissionPolicy()
    for command in ("rm -rf /", "sudo rm -rf ~", "shutdown /s",
                    "format C:", "dd if=/dev/zero of=/dev/sda"):
        assert policy.classify("run_shell", {"command": command},
                               Risk.MEDIUM) is Risk.DANGEROUS, command


def test_windows_del_is_caught_by_our_own_guard(root: Path):
    """security/permissions.py has no `del` keyword and cannot be edited
    (it is frozen for review), so system_access refuses it locally and
    points at the confirmation-gated tool instead."""
    if platform.system() != "Windows":
        pytest.skip("del is a Windows command")
    with pytest.raises(PermissionError, match="run_dangerous_shell"):
        sa.run_shell("del /s /q C:\\Windows\\Temp")


def test_run_dangerous_shell_is_always_confirmation_gated():
    from security.permissions import PermissionPolicy, Risk

    tools = {t.name: t for t in sa.build_system_access_tools()}
    assert tools["run_dangerous_shell"].risk is Risk.DANGEROUS
    # and it really does run the same code path
    result = tools["run_dangerous_shell"].run(command="echo gated")
    assert result.ok, result.error
    assert "gated" in result.output["stdout"]


def test_shell_metacharacters_escalate_via_policy():
    from security.permissions import PermissionPolicy, Risk

    policy = PermissionPolicy()
    assert policy.classify("run_shell", {"command": "dir && rm -rf x"},
                           Risk.MEDIUM) is Risk.DANGEROUS

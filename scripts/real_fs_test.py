"""Real end-to-end exercise of the file-system and shell tools.

Run with:  python scripts/real_fs_test.py

Nothing is mocked or simulated. It builds the **real** App - real permission
engine, real audit log, real approval prompts - and prints exactly what each
tool returned. The test folder is created inside the project so you can look
at it, and is deleted at the end (which is itself part of the test).
"""

from __future__ import annotations

import platform
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from main import build_app                      # noqa: E402
from core.config import load_config             # noqa: E402

TEST_DIR = ROOT / "REAL_TEST"

_results: list[tuple[str, bool, str]] = []


def step(label: str, ok: bool, detail: str = "") -> None:
    _results.append((label, ok, detail))
    mark = "PASS" if ok else "FAIL"
    print(f"  [{mark}] {label}")
    if detail:
        for line in str(detail).splitlines():
            print(f"         {line}")


def show(value) -> str:
    if isinstance(value, dict):
        return "\n".join(f"{k}: {v}" for k, v in value.items())
    return str(value)


def main() -> int:
    system = platform.system()
    print("=" * 70)
    print(f" REAL FILESYSTEM + TERMINAL TEST   ({system})")
    print(f" test folder: {TEST_DIR}")
    print("=" * 70)

    cfg = load_config(ROOT / "config.json")

    # Harness setup, not a product behaviour: a previous run that died before
    # cleanup would leave files behind, and move_path correctly refuses to
    # overwrite an existing destination. Start clean so results are repeatable.
    if TEST_DIR.exists():
        import shutil
        print(f"\n (removing leftover {TEST_DIR} from an earlier run)")
        shutil.rmtree(TEST_DIR, ignore_errors=True)

    approvals: list[str] = []

    def approver(request) -> bool:
        desc = request.describe()
        approvals.append(desc)
        print(f"     >> CONFIRMATION PROMPTED: {desc}")
        return True  # the test approves, but the prompt really fired

    app = build_app(cfg, approver=approver)
    router = app.router

    def call(tool: str, **args):
        return router.dispatch(tool, args)

    # Make the test folder an allowed root so everything below is in-scope.
    TEST_DIR.mkdir(exist_ok=True)
    from tools import basic, workspace
    basic.set_sandbox_root(ROOT)
    workspace.add_root(TEST_DIR)

    # ---------------------------------------------------------- 1. create
    print("\n--- 1. CREATE a folder ---")
    r = call("create_folder", path="REAL_TEST/work/sub")
    step("create_folder", r.ok, show(r.output if r.ok else r.error))
    step("folder really exists on disk",
         (TEST_DIR / "work" / "sub").is_dir(),
         f"is_dir() -> {(TEST_DIR / 'work' / 'sub').is_dir()}")

    # --------------------------------------------------- 2. write a file
    print("\n--- 2. WRITE a file ---")
    r = call("write_file", path="REAL_TEST/work/notes.txt",
             content="line one\nline two\nline three\n")
    step("write_file", r.ok, show(r.output if r.ok else r.error))
    on_disk = (TEST_DIR / "work" / "notes.txt").read_text(encoding="utf-8")
    step("content on disk matches", on_disk.startswith("line one"),
         f"read back -> {on_disk!r}")

    # ------------------------------------------------------- 3. read it
    print("\n--- 3. READ the file back ---")
    r = call("read_file", path="REAL_TEST/work/notes.txt")
    step("read_file", r.ok, show(r.output if r.ok else r.error))

    # -------------------------------------------------------- 4. edit
    print("\n--- 4. EDIT the file ---")
    r = call("edit_file", path="REAL_TEST/work/notes.txt",
             old_text="line two", new_text="line two EDITED")
    step("edit_file", r.ok, show(r.output if r.ok else r.error))
    after = (TEST_DIR / "work" / "notes.txt").read_text(encoding="utf-8")
    step("edit persisted to disk", "line two EDITED" in after,
         f"read back -> {after.splitlines()[1]!r}")

    # a failed edit must not damage the file
    r = call("edit_file", path="REAL_TEST/work/notes.txt",
             old_text="NOPE NOT HERE", new_text="x")
    step("bad edit refused, file untouched",
         (not r.ok) and "NOPE NOT HERE" not in after
         and "line two EDITED" in (TEST_DIR / "work" / "notes.txt").read_text(encoding="utf-8"),
         show(r.error))

    # ------------------------------------------------------- 5. search
    print("\n--- 5. SEARCH for files ---")
    r = call("search_files", pattern="*.txt", root="REAL_TEST")
    step("search_files", r.ok, show(r.output if r.ok else r.error))

    # ------------------------------------------- 6. rename / move / copy
    print("\n--- 6. RENAME, MOVE, COPY ---")
    r = call("rename_path", path="REAL_TEST/work/notes.txt", new_name="notes_v2.txt")
    step("rename_path", r.ok, show(r.output if r.ok else r.error))
    r = call("move_path", src_path="REAL_TEST/work/notes_v2.txt",
             dst_path="REAL_TEST/sub/notes_moved.txt")
    step("move_path (creates destination folder)", r.ok,
         show(r.output if r.ok else r.error))
    r = call("copy_path", src_path="REAL_TEST/sub/notes_moved.txt",
             dst_path="REAL_TEST/sub/notes_copy.txt")
    step("copy_path", r.ok, show(r.output if r.ok else r.error))
    step("all three really on disk",
         (TEST_DIR / "sub" / "notes_moved.txt").is_file()
         and (TEST_DIR / "sub" / "notes_copy.txt").is_file()
         and not (TEST_DIR / "work" / "notes_v2.txt").exists(),
         f"listing: {sorted(p.name for p in (TEST_DIR / 'sub').iterdir())}")

    # ------------------------------------------------- 7. terminal (real)
    print("\n--- 7. REAL TERMINAL COMMANDS ---")
    if system == "Windows":
        shells = [("auto", None), ("cmd", "echo cmd-ok & ver"), ("powershell", "Write-Output 'powershell-ok'")]
    else:
        shells = [("auto", None), ("bash", "echo bash-ok")]
    for shell_name, command in shells:
        cmd = command or ("echo platform-ok; pwd" if system != "Windows"
                          else "echo platform-ok & cd")
        r = call("run_shell", command=cmd, shell=shell_name, timeout=30)
        if r.ok:
            out = r.output
            step(f"run_shell [{shell_name}] rc={out['returncode']}",
                 out["returncode"] == 0,
                 f"$ {cmd}\n--- stdout ---\n{out['stdout'].rstrip()}"
                 f"\n--- stderr ---\n{(out['stderr'] or '(empty)').rstrip()}"
                 f"\n--- shell: {out['shell']}  cwd: {out['cwd']}  "
                 f"took {out['duration_s']}s")
        else:
            step(f"run_shell [{shell_name}]", False, show(r.error))

    # real stdout AND stderr separated, non-zero exit preserved
    if system != "Windows":
        r = call("run_shell", command="echo real-stdout; echo real-stderr 1>&2; exit 7",
                 shell="bash", timeout=30)
    else:
        r = call("run_shell",
                 command="(echo real-stdout) & (echo real-stderr 1>&2) & exit /b 7",
                 shell="cmd", timeout=30)
    if r.ok:
        out = r.output
        step("stdout/stderr captured separately with rc=7",
             out["returncode"] == 7 and "real-stdout" in out["stdout"]
             and "real-stderr" in out["stderr"],
             f"returncode={out['returncode']}\nstdout={out['stdout'].strip()!r}"
             f"\nstderr={out['stderr'].strip()!r}")
    else:
        step("stdout/stderr separated", False, show(r.error))

    # ------------------------------------------------ 8. error handling
    print("\n--- 8. ERROR HANDLING (must fail loudly, not fake success) ---")
    r = call("read_file", path="REAL_TEST/definitely_missing.txt")
    step("missing file -> ENOENT message",
         (not r.ok) and "no such file or directory" in r.error, show(r.error))

    r = call("delete_dir", path="REAL_TEST/not_here")
    step("deleting missing folder -> ENOENT",
         (not r.ok) and "no such file or directory" in r.error, show(r.error))

    r = call("edit_file", path="../ESCAPED.txt", old_text="a", new_text="b")
    step("path outside workspace -> refused",
         (not r.ok) and "outside sandbox" in r.error, show(r.error))
    step("nothing was written outside",
         not (ROOT.parent / "ESCAPED.txt").exists(),
         f"checked {(ROOT.parent / 'ESCAPED.txt')}")

    r = call("run_shell", command="")
    step("empty command -> refused",
         (not r.ok) and "must not be empty" in r.error, show(r.error))

    # ------------------------------------------- 9. destructive + approval
    print("\n--- 9. DESTRUCTIVE ACTION ASKS FOR CONFIRMATION ---")
    approvals.clear()
    r = call("delete_dir", path="REAL_TEST/work", recursive=True)
    step("delete_dir ran", r.ok, show(r.output if r.ok else r.error))
    step("a confirmation prompt really fired", bool(approvals),
         f"prompts seen: {approvals or '(none)'}")
    step("folder really gone", not (TEST_DIR / "work").exists(),
         f"exists() -> {(TEST_DIR / 'work').exists()}")

    # ------------------------------------------------- 10. cleanup
    print("\n--- 10. CLEANUP ---")
    # The app refuses to delete a folder that is an allowed root - prove that
    # guard really fires before the root is taken away.
    approvals.clear()
    r = call("delete_dir", path="REAL_TEST", recursive=True)
    step("refuses to delete a workspace root",
         (not r.ok) and "workspace root" in r.error, show(r.error))
    step("still there after the refusal", TEST_DIR.exists(),
         f"exists() -> {TEST_DIR.exists()}")

    workspace.set_roots([ROOT])          # drop REAL_TEST, keep the project root
    approvals.clear()
    r = call("delete_dir", path="REAL_TEST", recursive=True)
    step("test folder deleted", r.ok and not TEST_DIR.exists(),
         show(r.output if r.ok else r.error))
    step("confirmation fired for cleanup too", bool(approvals),
         f"prompts seen: {approvals or '(none)'}")

    # ------------------------------------------------------- verdict
    print("\n" + "=" * 70)
    passed = sum(1 for _, ok, _ in _results if ok)
    failed = [label for label, ok, _ in _results if not ok]
    print(f" RESULT: {passed}/{len(_results)} checks passed")
    if failed:
        print(" FAILED:")
        for label in failed:
            print(f"   - {label}")
    else:
        print(" every check genuinely passed")
    print("=" * 70)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())

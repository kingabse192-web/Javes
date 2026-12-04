"""Tamper-evident, redacted, append-only audit log for Javes.

Every tool invocation is recorded with a timestamp, tool name, redacted
arguments, risk level, decision and outcome. Hardening over the original
implementation:

* **Redaction** - secrets are removed before they reach disk (nested values
  included), never only when displayed.
* **Integrity chain** - each row stores ``prev_hash`` and ``record_hash``
  (SHA-256 over the canonical row). ``verify_chain()`` detects edits/deletions.
* **Cross-process locking** - ``flock``/``msvcrt`` in addition to a thread lock.
* **Rotation** - bounded file size with numbered backups; the hash chain is
  carried across rotation via an atomic sidecar anchor.
* **Fail-closed writes** - ``record()`` raises :class:`AuditWriteError` instead
  of silently succeeding when the log cannot be written (disk full, lock
  failure). Callers must not execute an operation whose audit failed.
* **Bounded reads** - ``recent()`` clamps its limit.
* **Append-only triggers** - UPDATE/DELETE on rows is rejected by SQLite.
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

from security.redaction import REDACTED, redact_text, redact_value, safe_json

GENESIS = "0" * 64
DEFAULT_MAX_BYTES = 5_000_000
DEFAULT_MAX_BACKUPS = 5
MAX_RECENT = 500

_SCHEMA = """
CREATE TABLE IF NOT EXISTS actions (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    ts         TEXT NOT NULL,
    session    TEXT,
    tool       TEXT NOT NULL,
    args       TEXT,
    risk       TEXT NOT NULL,
    decision   TEXT NOT NULL,
    approved   INTEGER,
    result     TEXT,
    ok         INTEGER,
    error      TEXT,
    prev_hash  TEXT NOT NULL,
    record_hash TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_actions_ts ON actions(ts);
CREATE INDEX IF NOT EXISTS idx_actions_tool ON actions(tool);
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TRIGGER IF NOT EXISTS actions_no_update BEFORE UPDATE ON actions
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
CREATE TRIGGER IF NOT EXISTS actions_no_delete BEFORE DELETE ON actions
BEGIN SELECT RAISE(ABORT, 'audit log is append-only'); END;
"""


class AuditWriteError(RuntimeError):
    """Raised when an audit record could not be durably written."""


class AuditLog:
    def __init__(
        self,
        db_path: Path | str,
        *,
        max_bytes: int = DEFAULT_MAX_BYTES,
        max_backups: int = DEFAULT_MAX_BACKUPS,
    ):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.max_bytes = max(64 * 1024, int(max_bytes))
        self.max_backups = max(0, int(max_backups))
        self._thread_lock = threading.RLock()
        self._lock_path = self.db_path.with_name(self.db_path.name + ".lock")
        self._anchor_path = self.db_path.with_name(self.db_path.name + ".chain")
        self._conn: sqlite3.Connection | None = None
        self._last_hash = GENESIS
        self._open()

    # ------------------------------------------------------------------ infra
    @contextmanager
    def _file_lock(self) -> Iterator[None]:
        """Advisory cross-process lock (works on Windows and POSIX)."""
        lock_file = open(self._lock_path, "a+b")
        try:
            if os.name == "nt":  # pragma: no cover - exercised on Windows only
                import msvcrt

                lock_file.seek(0)
                msvcrt.locking(lock_file.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(lock_file.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                if os.name == "nt":  # pragma: no cover
                    lock_file.seek(0)
                    msvcrt.locking(lock_file.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(lock_file.fileno(), fcntl.LOCK_UN)
        finally:
            lock_file.close()

    def _read_anchor(self) -> str:
        try:
            value = self._anchor_path.read_text(encoding="ascii").strip()
            return value if len(value) == 64 and all(c in "0123456789abcdef" for c in value) else GENESIS
        except OSError:
            return GENESIS

    def _write_anchor(self, value: str) -> None:
        tmp = self._anchor_path.with_suffix(".chain.tmp")
        tmp.write_text(value, encoding="ascii")
        os.replace(tmp, self._anchor_path)

    def _open(self, *, locked: bool = True) -> None:
        if locked:
            with self._file_lock():
                self._open_unlocked()
        else:
            self._open_unlocked()

    def _open_unlocked(self) -> None:
        """Open/reopen the DB. Called while the caller already holds the file lock."""
        anchor = self._read_anchor()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False, timeout=10)
        self._migrate_legacy()
        self._conn.executescript(_SCHEMA)
        self._conn.commit()
        row = self._conn.execute(
            "SELECT value FROM meta WHERE key='chain_anchor'"
        ).fetchone()
        if row is None:
            self._conn.execute(
                "INSERT INTO meta(key,value) VALUES('chain_anchor',?)", (anchor,)
            )
            self._conn.commit()
        else:
            anchor = row[0] or GENESIS
        self._anchor = anchor
        last = self._conn.execute(
            "SELECT record_hash FROM actions ORDER BY id DESC LIMIT 1"
        ).fetchone()
        self._last_hash = last[0] if last else anchor

    def _migrate_legacy(self) -> None:
        """Upgrade a pre-hardening audit DB: add hash columns, backfill, redact."""
        assert self._conn is not None
        cols = {row[1] for row in self._conn.execute("PRAGMA table_info(actions)")}
        if not cols or "record_hash" in cols:
            return
        # The append-only triggers block the backfill; drop them and let
        # _SCHEMA recreate them immediately afterwards.
        self._conn.execute("DROP TRIGGER IF EXISTS actions_no_update")
        self._conn.execute("DROP TRIGGER IF EXISTS actions_no_delete")
        self._conn.execute(f"ALTER TABLE actions ADD COLUMN prev_hash TEXT NOT NULL DEFAULT '{GENESIS}'")
        self._conn.execute("ALTER TABLE actions ADD COLUMN record_hash TEXT NOT NULL DEFAULT ''")
        self._conn.commit()
        rows = self._conn.execute(
            "SELECT id, ts, session, tool, args, risk, decision, approved, result, ok, error"
            " FROM actions ORDER BY id ASC"
        ).fetchall()
        prev = self._anchor if hasattr(self, "_anchor") else GENESIS
        for rid, ts, session, tool, args, risk, decision, approved, result, ok, error in rows:
            safe_args = redact_text(str(args or ""))
            safe_result = redact_text(str(result or ""))[:500]
            safe_error = redact_text(str(error or ""))[:2000]
            fields = (ts, session, tool, safe_args, risk, decision, approved,
                      safe_result, ok, safe_error)
            digest = self._digest(fields, prev)
            self._conn.execute(
                "UPDATE actions SET args=?, result=?, error=?, prev_hash=?, record_hash=?"
                " WHERE id=?",
                (safe_args, safe_result, safe_error, prev, digest, rid),
            )
            prev = digest
        self._conn.commit()

    @staticmethod
    def _digest(fields: tuple[Any, ...], prev_hash: str) -> str:
        payload = json.dumps(
            [*fields, prev_hash], sort_keys=True, default=str, separators=(",", ":"),
            ensure_ascii=False,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    # ---------------------------------------------------------------- recording
    def record(
        self,
        tool: str,
        args: dict[str, Any],
        risk: str,
        decision: str,
        approved: bool | None,
        *,
        result: Any = None,
        ok: bool | None = None,
        error: str | None = None,
        session: str | None = None,
    ) -> int:
        """Write one redacted, chained audit row. Raises on failure (fail-closed)."""
        ts = datetime.now(timezone.utc).isoformat()
        safe_args = safe_json(args or {}, limit=4000)
        safe_result = _short(result)
        safe_error = None if error is None else redact_text(str(error))[:2000]
        safe_session = None if session is None else str(session)[:200]
        fields = (
            ts, safe_session, str(tool)[:200], safe_args, str(risk)[:40],
            str(decision)[:80], None if approved is None else int(approved),
            safe_result, None if ok is None else int(ok), safe_error,
        )

        with self._thread_lock, self._file_lock():
            if self._conn is None:
                raise AuditWriteError("audit log is closed")
            # Read the durable head under the lock: another process/instance may
            # have appended since our cached view (cross-process correctness).
            head = self._conn.execute(
                "SELECT record_hash FROM actions ORDER BY id DESC LIMIT 1"
            ).fetchone()
            prev = head[0] if head else self._anchor
            self._last_hash = prev
            digest = self._digest(fields, prev)
            try:
                cur = self._conn.execute(
                    "INSERT INTO actions (ts, session, tool, args, risk, decision, approved,"
                    " result, ok, error, prev_hash, record_hash)"
                    " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (*fields, prev, digest),
                )
                self._conn.commit()
            except (sqlite3.Error, OSError) as exc:
                try:
                    self._conn.rollback()
                except sqlite3.Error:
                    pass
                raise AuditWriteError(f"audit write failed: {type(exc).__name__}: {exc}") from exc
            self._last_hash = digest
            row_id = int(cur.lastrowid)
            try:
                self._maybe_rotate()
            except (OSError, sqlite3.Error) as exc:
                # The row is already durable; rotation failure is reported but
                # must not turn a successful write into a false execution failure.
                self._best_effort_log(f"audit rotation failed: {exc}")
            return row_id

    def _maybe_rotate(self) -> None:
        if self._conn is None or self.db_path.stat().st_size <= self.max_bytes:
            return
        last = self._last_hash
        self._write_anchor(last)
        self._conn.close()
        self._conn = None
        for n in range(self.max_backups, 0, -1):
            src = self.db_path if n == 1 else self.db_path.with_name(f"{self.db_path.name}.{n - 1}")
            dst = self.db_path.with_name(f"{self.db_path.name}.{n}")
            if src.exists():
                os.replace(src, dst)
        self._anchor = last
        self._open(locked=False)  # caller already holds the file lock

    @staticmethod
    def _best_effort_log(message: str) -> None:
        import sys

        print(f"[audit] {redact_text(message)}", file=sys.stderr)

    # ------------------------------------------------------------------- reads
    def recent(self, limit: int = 50) -> list[dict[str, Any]]:
        limit = max(0, min(int(limit), MAX_RECENT))
        if limit == 0:
            return []
        with self._thread_lock, self._file_lock():
            if self._conn is None:
                return []
            cur = self._conn.execute(
                "SELECT ts, session, tool, risk, decision, approved, ok, error,"
                " id, prev_hash, record_hash FROM actions ORDER BY id DESC LIMIT ?",
                (limit,),
            )
            cols = [c[0] for c in cur.description]
            rows = [dict(zip(cols, row)) for row in cur.fetchall()]
        for row in rows:
            if row.get("error"):
                row["error"] = redact_text(str(row["error"]))[:2000]
        return rows

    def verify_chain(self) -> dict[str, Any]:
        """Check every row's hash and linkage. Returns a structured report."""
        with self._thread_lock, self._file_lock():
            if self._conn is None:
                return {"ok": False, "checked": 0, "errors": ["audit log is closed"]}
            expected = self._anchor
            checked = 0
            errors: list[str] = []
            cur = self._conn.execute(
                "SELECT id, ts, session, tool, args, risk, decision, approved, result, ok,"
                " error, prev_hash, record_hash FROM actions ORDER BY id ASC"
            )
            for row in cur.fetchall():
                rid, ts, session, tool, args, risk, decision, approved, result, ok, error, prev, digest = row
                fields = (ts, session, tool, args, risk, decision, approved, result, ok, error)
                if prev != expected:
                    errors.append(f"row {rid}: prev_hash mismatch")
                if self._digest(fields, prev) != digest:
                    errors.append(f"row {rid}: record_hash mismatch")
                expected = digest
                checked += 1
        return {"ok": not errors, "checked": checked, "errors": errors[:50]}

    @property
    def last_hash(self) -> str:
        return self._last_hash

    def close(self) -> None:
        with self._thread_lock:
            if self._conn is not None:
                self._conn.close()
                self._conn = None


def _short(value: Any, limit: int = 500) -> str:
    text = safe_json(value, limit=limit)
    return text if text else ""

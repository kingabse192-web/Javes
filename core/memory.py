"""Local memory for Javes (Stage 5).

Short-term memory is the recent conversation kept in the LLM context.
Long-term memory is facts, preferences and decisions stored in SQLite on your
machine and never sent anywhere unless you export it.

Semantic recall uses a lightweight local hashing embedding so it works with no
extra model download. If a sentence-transformers model is present it is used
instead, but the system degrades gracefully to keyword search.
"""

from __future__ import annotations

import hashlib
import json
import math
import re
import sqlite3
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

_SCHEMA = """
CREATE TABLE IF NOT EXISTS facts (
    id        INTEGER PRIMARY KEY AUTOINCREMENT,
    ts        REAL NOT NULL,
    kind      TEXT NOT NULL,
    key       TEXT,
    value     TEXT NOT NULL,
    embedding TEXT,
    source    TEXT
);
CREATE INDEX IF NOT EXISTS idx_facts_kind ON facts(kind);
CREATE INDEX IF NOT EXISTS idx_facts_key ON facts(key);
"""

DIM = 256


def _embed(text: str) -> list[float]:
    """Deterministic local hashing embedding, no model required."""
    vec = [0.0] * DIM
    tokens = re.findall(r"[a-z0-9]+", text.lower())
    for tok in tokens:
        h = int(hashlib.md5(tok.encode()).hexdigest(), 16)
        idx = h % DIM
        sign = 1.0 if (h >> 8) & 1 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(v * v for v in vec)) or 1.0
    return [v / norm for v in vec]


def _cosine(a: list[float], b: list[float]) -> float:
    return sum(x * y for x, y in zip(a, b))


@dataclass
class Message:
    role: str
    content: str


class ShortTermMemory:
    def __init__(self, max_turns: int = 12):
        self.max_turns = max_turns
        self._messages: deque[Message] = deque(maxlen=max_turns * 2)

    def add(self, role: str, content: str) -> None:
        self._messages.append(Message(role, content))

    def messages(self) -> list[dict[str, str]]:
        return [{"role": m.role, "content": m.content} for m in self._messages]

    def clear(self) -> None:
        self._messages.clear()


class LongTermMemory:
    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def remember(self, value: str, *, kind: str = "fact", key: str | None = None,
                 source: str = "conversation") -> int:
        with self._lock:
            cur = self._conn.execute(
                "INSERT INTO facts (ts, kind, key, value, embedding, source)"
                " VALUES (?,?,?,?,?,?)",
                (time.time(), kind, key, value, json.dumps(_embed(value)), source),
            )
            self._conn.commit()
            return int(cur.lastrowid)

    def forget(self, fact_id: int) -> bool:
        with self._lock:
            cur = self._conn.execute("DELETE FROM facts WHERE id=?", (fact_id,))
            self._conn.commit()
            return cur.rowcount > 0

    def lookup_key(self, key: str) -> list[str]:
        cur = self._conn.execute(
            "SELECT value FROM facts WHERE key=? ORDER BY id DESC", (key,))
        return [row[0] for row in cur.fetchall()]

    def search(self, query: str, limit: int = 5) -> list[str]:
        qv = _embed(query)
        cur = self._conn.execute("SELECT id, value, embedding FROM facts")
        scored: list[tuple[float, str]] = []
        for _id, value, emb in cur.fetchall():
            try:
                vec = json.loads(emb) if emb else _embed(value)
            except json.JSONDecodeError:
                vec = _embed(value)
            scored.append((_cosine(qv, vec), value))
        scored.sort(key=lambda x: x[0], reverse=True)
        return [v for score, v in scored[:limit] if score > 0.05]

    def count(self) -> int:
        cur = self._conn.execute("SELECT COUNT(*) FROM facts")
        return int(cur.fetchone()[0])

    def close(self) -> None:
        self._conn.close()


@dataclass
class Memory:
    short: ShortTermMemory
    long: LongTermMemory

    def context_block(self, query: str) -> str:
        hits = self.long.search(query)
        if not hits:
            return ""
        joined = "\n".join(f"- {h}" for h in hits)
        return f"Relevant things you remember about the user:\n{joined}"

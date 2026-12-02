"""SQLite persistence. Stdlib only; one short-lived connection per call (thread-safe)."""
from __future__ import annotations

import json
import re
import sqlite3
from contextlib import closing
from datetime import UTC, datetime
from pathlib import Path

JSON_COLS = {"raw", "invoice", "issues", "flags", "reviewed_raw"}
COLUMNS = {
    "id", "filename", "sha256", "file_path", "status", "created_at", "updated_at", "vendor_key",
    "invoice_number", "raw", "invoice", "issues", "flags", "reviewed_raw", "reviewer",
    "review_note", "forced", "error",
}  # fmt: skip
# Statuses that count when looking for a duplicate invoice.
LIVE_STATUSES = ("auto_approved", "approved", "needs_review")

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY, filename TEXT NOT NULL, sha256 TEXT NOT NULL UNIQUE,
  file_path TEXT NOT NULL, status TEXT NOT NULL,
  created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
  vendor_key TEXT, invoice_number TEXT,
  raw TEXT, invoice TEXT, issues TEXT, flags TEXT, reviewed_raw TEXT,
  reviewer TEXT, review_note TEXT, forced INTEGER NOT NULL DEFAULT 0, error TEXT
);
CREATE INDEX IF NOT EXISTS idx_status ON documents(status, created_at);
CREATE INDEX IF NOT EXISTS idx_dup ON documents(vendor_key, invoice_number);
"""


def now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def vendor_key(name: str | None) -> str | None:
    return re.sub(r"[^a-z0-9]", "", name.casefold()) if name else None


def number_key(number: str | None) -> str | None:
    return re.sub(r"\s", "", number).casefold() if number else None


class Store:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._conn()) as c:
            c.execute("PRAGMA journal_mode=WAL")
            c.executescript(SCHEMA)

    def _conn(self) -> sqlite3.Connection:
        c = sqlite3.connect(self.path, timeout=10)
        c.row_factory = sqlite3.Row
        return c

    @staticmethod
    def _encode(fields: dict) -> dict:
        bad = set(fields) - COLUMNS
        if bad:
            raise KeyError(f"unknown columns: {bad}")
        return {k: json.dumps(v, default=str) if k in JSON_COLS and v is not None else v
                for k, v in fields.items()}

    @staticmethod
    def _decode(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in JSON_COLS:
            if d.get(k) is not None:
                d[k] = json.loads(d[k])
        return d

    def insert(self, **fields) -> None:
        fields.setdefault("created_at", now())
        fields.setdefault("updated_at", fields["created_at"])
        f = self._encode(fields)
        cols = ", ".join(f)
        marks = ", ".join(f":{k}" for k in f)
        with closing(self._conn()) as c, c:
            c.execute(f"INSERT INTO documents ({cols}) VALUES ({marks})", f)

    def update(self, doc_id: str, **fields) -> None:
        fields["updated_at"] = now()
        f = self._encode(fields)
        sets = ", ".join(f"{k} = :{k}" for k in f)
        with closing(self._conn()) as c, c:
            c.execute(f"UPDATE documents SET {sets} WHERE id = :_id", {**f, "_id": doc_id})

    def delete(self, doc_id: str) -> None:
        with closing(self._conn()) as c, c:
            c.execute("DELETE FROM documents WHERE id = ?", (doc_id,))

    def get(self, doc_id: str) -> dict | None:
        with closing(self._conn()) as c:
            return self._decode(c.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone())

    def find_by_hash(self, sha256: str) -> dict | None:
        with closing(self._conn()) as c:
            return self._decode(
                c.execute("SELECT * FROM documents WHERE sha256 = ?", (sha256,)).fetchone()
            )

    def list(self, status: str | None = None, limit: int = 200) -> list[dict]:
        sql, args = "SELECT * FROM documents", []
        if status:
            statuses = status.split(",")
            sql += f" WHERE status IN ({','.join('?' * len(statuses))})"
            args += statuses
        sql += " ORDER BY created_at ASC LIMIT ?"  # oldest first: work the queue FIFO
        args.append(limit)
        with closing(self._conn()) as c:
            return [self._decode(r) for r in c.execute(sql, args).fetchall()]

    def find_duplicate(self, vkey: str | None, number: str | None, exclude_id: str) -> dict | None:
        if not vkey or not number:
            return None
        marks = ",".join("?" * len(LIVE_STATUSES))
        with closing(self._conn()) as c:
            row = c.execute(
                f"SELECT * FROM documents WHERE vendor_key = ? AND invoice_number = ? "
                f"AND id != ? AND status IN ({marks}) LIMIT 1",
                (vkey, number, exclude_id, *LIVE_STATUSES),
            ).fetchone()
        return self._decode(row)

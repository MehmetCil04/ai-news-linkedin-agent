"""SQLite katmanı: haberler, taslaklar, çalışmalar, model çağrıları."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Iterable

from agent.core.models import Item, Status

SCHEMA = """
CREATE TABLE IF NOT EXISTS items (
    id            TEXT PRIMARY KEY,
    source        TEXT NOT NULL,
    kind          TEXT NOT NULL,
    url           TEXT NOT NULL,
    title         TEXT NOT NULL,
    summary       TEXT NOT NULL DEFAULT '',
    published_at  TEXT NOT NULL,
    signal        REAL NOT NULL DEFAULT 0,
    reliability   INTEGER NOT NULL DEFAULT 5,
    extra         TEXT NOT NULL DEFAULT '{}',
    status        TEXT NOT NULL,
    run_id        INTEGER,
    score         REAL,
    score_detail  TEXT,
    content       TEXT,
    reject_reason TEXT,
    collected_at  TEXT NOT NULL,
    updated_at    TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS items_status ON items(status, run_id);

CREATE TABLE IF NOT EXISTS drafts (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id     TEXT NOT NULL REFERENCES items(id),
    run_id      INTEGER NOT NULL,
    version     INTEGER NOT NULL DEFAULT 1,
    post        TEXT NOT NULL,
    claims      TEXT NOT NULL DEFAULT '[]',
    model       TEXT NOT NULL,
    created_at  TEXT NOT NULL,
    final_text  TEXT,
    sheet_status TEXT
);

CREATE TABLE IF NOT EXISTS runs (
    id           INTEGER PRIMARY KEY AUTOINCREMENT,
    week         TEXT NOT NULL,
    dry          INTEGER NOT NULL DEFAULT 0,
    status       TEXT NOT NULL,          -- running | done | failed
    step         TEXT,
    window_start TEXT,
    window_end   TEXT,
    stats        TEXT NOT NULL DEFAULT '{}',
    error        TEXT,
    started_at   TEXT NOT NULL,
    finished_at  TEXT
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id                INTEGER PRIMARY KEY AUTOINCREMENT,
    ts                TEXT NOT NULL,
    run_id            INTEGER,
    role              TEXT NOT NULL,
    model             TEXT NOT NULL,
    ok                INTEGER NOT NULL,
    latency           REAL,
    prompt_tokens     INTEGER,
    completion_tokens INTEGER,
    error             TEXT
);

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- Editörün Telegram'dan verdiği revize notları (tekrar edenler marka rehberine taşınır)
CREATE TABLE IF NOT EXISTS notes (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    item_id    TEXT NOT NULL,
    note       TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def now() -> datetime:
    return datetime.now(UTC)


def iso(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat(timespec="seconds")


def parse_dt(s: str) -> datetime:
    return datetime.fromisoformat(s)


class Store:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # Model karşılaştırması aynı bağlantıyı iş parçacıklarından kullanır (sqlite serialized mod).
        self.db = sqlite3.connect(str(path), check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.db.executescript(SCHEMA)
        self._migrate()

    # Sonradan eklenen sütunlar: eski veritabanlarına da eklenir.
    MIGRATIONS = {
        "items": {"verification": "TEXT"},
        "drafts": {"red_sebebi": "TEXT", "yayin_tarihi": "TEXT", "yayin_linki": "TEXT",
                   "synced_at": "TEXT", "baslik": "TEXT"},
    }

    def _migrate(self) -> None:
        with self.db:
            for table, cols in self.MIGRATIONS.items():
                have = {r["name"] for r in self.db.execute(f"PRAGMA table_info({table})")}
                for col, typ in cols.items():
                    if col not in have:
                        self.db.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")

    def close(self) -> None:
        self.db.close()

    # ---- meta ----
    def get_meta(self, key: str) -> str | None:
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else None

    def set_meta(self, key: str, value: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO meta(key, value) VALUES(?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (key, value),
            )

    # ---- items ----
    def add_items(self, items: Iterable[Item]) -> int:
        """Yeni haberleri ekler; zaten olanları atlar. Eklenen sayısını döner."""
        ts = iso(now())
        added = 0
        with self.db:
            for it in items:
                cur = self.db.execute(
                    "INSERT OR IGNORE INTO items(id, source, kind, url, title, summary, published_at,"
                    " signal, reliability, extra, status, collected_at, updated_at)"
                    " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (it.id, it.source, it.kind, it.url, it.title, it.summary, iso(it.published_at),
                     it.signal, it.reliability, json.dumps(it.extra, ensure_ascii=False),
                     Status.COLLECTED, ts, ts),
                )
                added += cur.rowcount
        return added

    def items(self, status: Status, run_id: int | None = None) -> list[sqlite3.Row]:
        if run_id is None:
            return self.db.execute("SELECT * FROM items WHERE status=?", (status,)).fetchall()
        return self.db.execute(
            "SELECT * FROM items WHERE status=? AND run_id=?", (status, run_id)
        ).fetchall()

    def item(self, item_id: str) -> sqlite3.Row | None:
        return self.db.execute("SELECT * FROM items WHERE id=?", (item_id,)).fetchone()

    def update_item(self, item_id: str, **fields: Any) -> None:
        for k in ("score_detail", "extra"):
            if k in fields and not isinstance(fields[k], str):
                fields[k] = json.dumps(fields[k], ensure_ascii=False)
        fields["updated_at"] = iso(now())
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.db:
            self.db.execute(f"UPDATE items SET {cols} WHERE id=?", (*fields.values(), item_id))

    def reject(self, item_id: str, reason: str) -> None:
        self.update_item(item_id, status=Status.REJECTED, reject_reason=reason)

    def processed_titles(self, since: datetime) -> list[str]:
        """Daha önceki çalışmalarda aday olmuş haberlerin başlıkları."""
        rows = self.db.execute(
            "SELECT title FROM items WHERE run_id IS NOT NULL AND updated_at >= ?",
            (iso(since),),
        ).fetchall()
        return [r["title"] for r in rows]

    # ---- drafts ----
    def add_draft(self, item_id: str, run_id: int, post: str, claims: list, model: str,
                  title: str = "") -> int:
        version = self.db.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 FROM drafts WHERE item_id=?", (item_id,)
        ).fetchone()[0]
        with self.db:
            cur = self.db.execute(
                "INSERT INTO drafts(item_id, run_id, version, post, claims, model, created_at, baslik)"
                " VALUES(?,?,?,?,?,?,?,?)",
                (item_id, run_id, version, post, json.dumps(claims, ensure_ascii=False), model,
                 iso(now()), title or None),
            )
        return cur.lastrowid

    def update_draft(self, draft_id: int, **fields: Any) -> None:
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.db:
            self.db.execute(f"UPDATE drafts SET {cols} WHERE id=?", (*fields.values(), draft_id))

    def add_note(self, item_id: str, note: str) -> None:
        with self.db:
            self.db.execute("INSERT INTO notes(item_id, note, created_at) VALUES(?,?,?)",
                            (item_id, note, iso(now())))

    def notes(self, limit: int = 50) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT n.*, i.title FROM notes n LEFT JOIN items i ON i.id = n.item_id"
            " ORDER BY n.id DESC LIMIT ?", (limit,)).fetchall()

    def latest_draft(self, item_id: str) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM drafts WHERE item_id=? ORDER BY version DESC LIMIT 1", (item_id,)
        ).fetchone()

    # ---- runs ----
    def start_run(self, week: str, dry: bool) -> int:
        with self.db:
            cur = self.db.execute(
                "INSERT INTO runs(week, dry, status, started_at) VALUES(?,?,?,?)",
                (week, int(dry), "running", iso(now())),
            )
        return cur.lastrowid

    def update_run(self, run_id: int, **fields: Any) -> None:
        if "stats" in fields and not isinstance(fields["stats"], str):
            fields["stats"] = json.dumps(fields["stats"], ensure_ascii=False)
        cols = ", ".join(f"{k}=?" for k in fields)
        with self.db:
            self.db.execute(f"UPDATE runs SET {cols} WHERE id=?", (*fields.values(), run_id))

    def run(self, run_id: int) -> sqlite3.Row:
        return self.db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()

    def unfinished_run(self) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM runs WHERE status IN ('running', 'failed') ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def last_done_run(self) -> sqlite3.Row | None:
        return self.db.execute(
            "SELECT * FROM runs WHERE status='done' ORDER BY id DESC LIMIT 1"
        ).fetchone()

    def recent_runs(self, limit: int = 5) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (limit,)).fetchall()

    # ---- llm calls ----
    def log_llm_call(self, *, run_id: int | None, role: str, model: str, ok: bool,
                     latency: float | None = None, prompt_tokens: int | None = None,
                     completion_tokens: int | None = None, error: str | None = None) -> None:
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO llm_calls(ts, run_id, role, model, ok, latency, prompt_tokens,"
                " completion_tokens, error) VALUES(?,?,?,?,?,?,?,?,?)",
                (iso(now()), run_id, role, model, int(ok), latency, prompt_tokens,
                 completion_tokens, error),
            )

    def llm_calls_since(self, since: datetime, *, ok_only: bool = False,
                        free_only: bool = False) -> int:
        sql = "SELECT COUNT(*) FROM llm_calls WHERE ts >= ?"
        if ok_only:
            sql += " AND ok = 1"
        if free_only:
            sql += " AND model LIKE '%:free'"
        return self.db.execute(sql, (iso(since),)).fetchone()[0]

    def llm_usage(self, since: datetime) -> list[sqlite3.Row]:
        return self.db.execute(
            "SELECT role, model, COUNT(*) AS n, SUM(ok) AS ok FROM llm_calls WHERE ts >= ?"
            " GROUP BY role, model ORDER BY role, n DESC",
            (iso(since),),
        ).fetchall()


def utc_day_start(dt: datetime | None = None) -> datetime:
    dt = dt or now()
    return dt.astimezone(UTC).replace(hour=0, minute=0, second=0, microsecond=0)


def days_ago(n: float) -> datetime:
    return now() - timedelta(days=n)

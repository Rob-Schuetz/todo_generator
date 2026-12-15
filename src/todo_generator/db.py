"""Local state: cursors, the pending queue, junk log, known senders, runs."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS cursors (
    source TEXT PRIMARY KEY,
    value  TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY,
    fingerprint TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    why         TEXT,
    source      TEXT NOT NULL,          -- imessage | gmail | yahoo
    source_ref  TEXT NOT NULL,
    sender      TEXT,
    link        TEXT,
    msg_date    TEXT,
    due         TEXT,
    confidence  REAL,
    dry_run     INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected | expired
    created_at  TEXT NOT NULL,
    decided_at  TEXT
);
CREATE TABLE IF NOT EXISTS junk_log (
    id         INTEGER PRIMARY KEY,
    account    TEXT NOT NULL,
    message_id TEXT NOT NULL,
    sender     TEXT,
    subject    TEXT,
    reason     TEXT,
    dry_run    INTEGER NOT NULL DEFAULT 0,
    restored   INTEGER NOT NULL DEFAULT 0,
    moved_at   TEXT NOT NULL,
    UNIQUE(account, message_id)
);
CREATE TABLE IF NOT EXISTS known_senders (
    address TEXT PRIMARY KEY
);
CREATE TABLE IF NOT EXISTS allowlist (
    pattern TEXT PRIMARY KEY      -- an address or @domain
);
CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY,
    started_at  TEXT NOT NULL,
    finished_at TEXT,
    ok          INTEGER,
    summary     TEXT
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


# --- cursors ---------------------------------------------------------------

def get_cursor(conn, source: str) -> str | None:
    row = conn.execute("SELECT value FROM cursors WHERE source=?", (source,)).fetchone()
    return row["value"] if row else None


def set_cursor(conn, source: str, value) -> None:
    conn.execute(
        "INSERT INTO cursors(source, value) VALUES(?, ?) "
        "ON CONFLICT(source) DO UPDATE SET value=excluded.value",
        (source, str(value)),
    )
    conn.commit()


# --- items -----------------------------------------------------------------

def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", title.lower()).strip()


def fingerprint(source_ref: str, title: str) -> str:
    return hashlib.sha256(f"{source_ref}|{normalize_title(title)}".encode()).hexdigest()[:24]


def add_item(conn, *, title, why, source, source_ref, sender=None, link=None,
             msg_date=None, due=None, confidence=None, dry_run=False) -> bool:
    """Queue a proposed to-do. Returns False if it was already seen (any status)."""
    fp = fingerprint(source_ref, title)
    # also skip near-duplicates of anything still pending or approved recently
    norm = normalize_title(title)
    for row in conn.execute(
        "SELECT title FROM items WHERE status IN ('pending','approved') "
        "AND created_at >= datetime('now', '-30 days')"
    ):
        if normalize_title(row["title"]) == norm:
            return False
    cur = conn.execute(
        "INSERT OR IGNORE INTO items(fingerprint, title, why, source, source_ref, sender, link,"
        " msg_date, due, confidence, dry_run, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (fp, title.strip(), why, source, source_ref, sender, link, msg_date, due,
         confidence, int(dry_run), now_iso()),
    )
    conn.commit()
    return cur.rowcount == 1


def pending_items(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT *, CAST(julianday('now') - julianday(created_at) AS INTEGER) AS age_days "
        "FROM items WHERE status='pending' ORDER BY created_at"
    ).fetchall()
    return [dict(r) for r in rows]


def recent_titles(conn, limit: int = 60) -> list[str]:
    rows = conn.execute(
        "SELECT title FROM items WHERE status IN ('pending','approved') "
        "ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    return [r["title"] for r in rows]


def decide(conn, item_id: int, approve: bool) -> bool:
    cur = conn.execute(
        "UPDATE items SET status=?, decided_at=? WHERE id=? AND status='pending'",
        ("approved" if approve else "rejected", now_iso(), item_id),
    )
    conn.commit()
    return cur.rowcount == 1


def stats(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT source, status, COUNT(*) AS n FROM items GROUP BY source, status ORDER BY source"
    ).fetchall()
    return [dict(r) for r in rows]


# --- junk ------------------------------------------------------------------

def log_junk(conn, *, account, message_id, sender, subject, reason, dry_run) -> None:
    conn.execute(
        "INSERT OR IGNORE INTO junk_log(account, message_id, sender, subject, reason, dry_run, moved_at)"
        " VALUES(?,?,?,?,?,?,?)",
        (account, message_id, sender, subject, reason, int(dry_run), now_iso()),
    )
    conn.commit()


def junk_since(conn, hours: int = 24) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM junk_log WHERE restored=0 AND moved_at >= datetime('now', ?) ORDER BY moved_at",
        (f"-{int(hours)} hours",),
    ).fetchall()
    return [dict(r) for r in rows]


def junk_rows(conn, ids: list[int]) -> list[dict]:
    q = ",".join("?" * len(ids))
    return [dict(r) for r in conn.execute(f"SELECT * FROM junk_log WHERE id IN ({q})", ids)]


def mark_restored(conn, ids: list[int]) -> None:
    q = ",".join("?" * len(ids))
    conn.execute(f"UPDATE junk_log SET restored=1 WHERE id IN ({q})", ids)
    conn.commit()


# --- senders ---------------------------------------------------------------

def add_known_senders(conn, addresses) -> None:
    conn.executemany(
        "INSERT OR IGNORE INTO known_senders(address) VALUES(?)",
        [(a.lower(),) for a in addresses if a],
    )
    conn.commit()


def is_known_sender(conn, address: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM known_senders WHERE address=?", (address.lower(),)
    ).fetchone() is not None


def add_allow(conn, pattern: str) -> None:
    conn.execute("INSERT OR IGNORE INTO allowlist(pattern) VALUES(?)", (pattern.lower().strip(),))
    conn.commit()


def allow_patterns(conn) -> list[str]:
    return [r["pattern"] for r in conn.execute("SELECT pattern FROM allowlist")]


# --- runs ------------------------------------------------------------------

def start_run(conn) -> int:
    cur = conn.execute("INSERT INTO runs(started_at) VALUES(?)", (now_iso(),))
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id: int, ok: bool, summary: dict) -> None:
    conn.execute(
        "UPDATE runs SET finished_at=?, ok=?, summary=? WHERE id=?",
        (now_iso(), int(ok), json.dumps(summary), run_id),
    )
    conn.commit()


def last_runs(conn, n: int = 5) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (n,))]


def last_ok_run(conn) -> str | None:
    row = conn.execute("SELECT finished_at FROM runs WHERE ok=1 ORDER BY id DESC LIMIT 1").fetchone()
    return row["finished_at"] if row else None

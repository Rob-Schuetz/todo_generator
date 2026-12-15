"""Local state in data/todo.db.

Only the collector on the Mac writes this database. The daily brief reads it
read-only and records its decisions as action files (see actions.py), which the
collector applies on its next run.
"""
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
CREATE TABLE IF NOT EXISTS messages (
    id          INTEGER PRIMARY KEY,
    ref         TEXT UNIQUE NOT NULL,     -- imessage:<guid> or <account>:<Message-ID>
    source      TEXT NOT NULL,            -- imessage | gmail | yahoo
    thread_key  TEXT NOT NULL,
    sender      TEXT,
    sender_name TEXT,
    is_from_me  INTEGER NOT NULL DEFAULT 0,
    date        TEXT NOT NULL,
    subject     TEXT,
    text        TEXT,
    link        TEXT,
    message_id  TEXT,                     -- email Message-ID, for moving it later
    status      TEXT NOT NULL DEFAULT 'new',
        -- new: waiting for the brief to look for to-dos
        -- candidate: possible junk, waiting for the brief to sort
        -- processed: the brief has read it
        -- junk: filed to the junk folder
    created_at  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS messages_status ON messages(status);
CREATE INDEX IF NOT EXISTS messages_thread ON messages(thread_key, date);
CREATE TABLE IF NOT EXISTS items (
    id          INTEGER PRIMARY KEY,
    fingerprint TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    why         TEXT,
    source      TEXT NOT NULL,
    source_ref  TEXT NOT NULL,
    sender      TEXT,
    link        TEXT,
    msg_date    TEXT,
    due         TEXT,
    dry_run     INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'pending',  -- pending | approved | rejected | done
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
CREATE TABLE IF NOT EXISTS junk_senders (
    address TEXT PRIMARY KEY            -- senders the brief has called junk before
);
CREATE TABLE IF NOT EXISTS known_senders (
    address TEXT PRIMARY KEY            -- people the user has written to
);
CREATE TABLE IF NOT EXISTS allowlist (
    pattern TEXT PRIMARY KEY            -- an address or @domain, never junk
);
CREATE TABLE IF NOT EXISTS applied_actions (
    name       TEXT PRIMARY KEY,
    applied_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS decisions (
    key          TEXT PRIMARY KEY,       -- kind:slug, stable across days
    kind         TEXT NOT NULL,          -- todo | finance | card-deal
    title        TEXT NOT NULL,
    outcome      TEXT NOT NULL,          -- todoist | done | not_selected
    detail       TEXT,                   -- what was decided, in a line
    reopen_when  TEXT,                   -- what would justify showing it again
    message_id   INTEGER,                -- messages.id it came from, if any
    message_date TEXT,                   -- newer messages may reopen it
    brief_date   TEXT NOT NULL,
    label        TEXT,                   -- its number in that brief: 2, F1, D3
    decided_at   TEXT NOT NULL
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
    conn = sqlite3.connect(path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def connect_ro(path: Path) -> sqlite3.Connection:
    """Read-only, for the brief. Falls back to an empty in-memory db if missing."""
    if not path.exists():
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.executescript(SCHEMA)
        return conn
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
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


# --- messages --------------------------------------------------------------

def add_message(conn, m, status: str = "new") -> bool:
    cur = conn.execute(
        "INSERT OR IGNORE INTO messages(ref, source, thread_key, sender, sender_name, is_from_me,"
        " date, subject, text, link, message_id, status, created_at)"
        " VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (m.ref, m.source, m.thread_key, m.sender, m.sender_name, int(m.is_from_me),
         m.date.isoformat(timespec="minutes"), m.subject, m.text, m.link,
         m.headers.get("message-id", ""), status, now_iso()),
    )
    conn.commit()
    return cur.rowcount == 1


def set_message_status(conn, ids: list[int], status: str, only_from: tuple = ()) -> int:
    if not ids:
        return 0
    q = ",".join("?" * len(ids))
    extra = ""
    params = [status] + list(ids)
    if only_from:
        extra = f" AND status IN ({','.join('?' * len(only_from))})"
        params += list(only_from)
    cur = conn.execute(f"UPDATE messages SET status=? WHERE id IN ({q}){extra}", params)
    conn.commit()
    return cur.rowcount


def messages_by_ids(conn, ids: list[int]) -> list[dict]:
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    return [dict(r) for r in conn.execute(f"SELECT * FROM messages WHERE id IN ({q})", ids)]


def inbox(conn, limit_threads: int = 40, context: int = 6, max_chars: int = 1500) -> list[dict]:
    """New messages grouped by conversation, oldest thread first, with earlier context."""
    threads = conn.execute(
        "SELECT thread_key, MIN(date) AS first FROM messages WHERE status='new' "
        "GROUP BY thread_key ORDER BY first LIMIT ?", (limit_threads,)
    ).fetchall()
    out = []
    for t in threads:
        new = conn.execute(
            "SELECT * FROM messages WHERE thread_key=? AND status='new' ORDER BY date, id",
            (t["thread_key"],),
        ).fetchall()
        ctx = conn.execute(
            "SELECT * FROM messages WHERE thread_key=? AND status='processed' AND date < ? "
            "ORDER BY date DESC, id DESC LIMIT ?",
            (t["thread_key"], new[0]["date"], context),
        ).fetchall()

        def fmt(r):
            who = "me" if r["is_from_me"] else (r["sender_name"] or r["sender"])
            text = (r["text"] or "")[:max_chars]
            return {"id": r["id"], "date": r["date"], "from": who, "subject": r["subject"] or "",
                    "text": text, "link": r["link"] or ""}

        out.append({
            "thread": t["thread_key"],
            "source": new[0]["source"],
            "context": [fmt(r) for r in reversed(ctx)],
            "new": [fmt(r) for r in new],
        })
    return out


def inbox_counts(conn) -> dict:
    rows = conn.execute("SELECT status, COUNT(*) AS n FROM messages GROUP BY status").fetchall()
    return {r["status"]: r["n"] for r in rows}


def candidates(conn, limit: int = 200) -> list[dict]:
    rows = conn.execute(
        "SELECT id, source, sender, sender_name, subject, substr(text, 1, 300) AS snippet, date "
        "FROM messages WHERE status='candidate' ORDER BY date LIMIT ?", (limit,)
    ).fetchall()
    return [dict(r) for r in rows]


def purge_old(conn, days: int = 30) -> None:
    """Drop message text the brief no longer needs."""
    conn.execute(
        "DELETE FROM messages WHERE status IN ('processed','junk') AND date < datetime('now', ?)",
        (f"-{int(days)} days",),
    )
    conn.commit()


# --- items (proposed to-dos) ------------------------------------------------

def normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9 ]+", "", title.lower()).strip()


def fingerprint(source_ref: str, title: str) -> str:
    return hashlib.sha256(f"{source_ref}|{normalize_title(title)}".encode()).hexdigest()[:24]


def add_item(conn, *, title, why, source, source_ref, sender=None, link=None,
             msg_date=None, due=None, dry_run=False) -> bool:
    """Queue a proposed to-do. False if it (or the same title) was already proposed."""
    norm = normalize_title(title)
    for row in conn.execute(
        "SELECT title FROM items WHERE status IN ('pending','approved') "
        "AND created_at >= datetime('now', '-30 days')"
    ):
        if normalize_title(row["title"]) == norm:
            return False
    cur = conn.execute(
        "INSERT OR IGNORE INTO items(fingerprint, title, why, source, source_ref, sender, link,"
        " msg_date, due, dry_run, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
        (fingerprint(source_ref, title), title.strip(), why, source, source_ref, sender, link,
         msg_date, due, int(dry_run), now_iso()),
    )
    conn.commit()
    return cur.rowcount == 1


def pending_items(conn) -> list[dict]:
    rows = conn.execute(
        "SELECT *, CAST(julianday('now') - julianday(created_at) AS INTEGER) AS age_days "
        "FROM items WHERE status='pending' ORDER BY created_at"
    ).fetchall()
    return [dict(r) for r in rows]


def recent_titles(conn, limit: int = 80) -> list[str]:
    rows = conn.execute(
        "SELECT title FROM items WHERE status IN ('pending','approved','rejected','done') "
        "AND created_at >= datetime('now', '-30 days') ORDER BY created_at DESC LIMIT ?", (limit,)
    ).fetchall()
    return [r["title"] for r in rows]


def set_item_status(conn, item_id: int, status: str) -> bool:
    cur = conn.execute(
        "UPDATE items SET status=?, decided_at=? WHERE id=? AND status='pending'",
        (status, now_iso(), item_id),
    )
    conn.commit()
    return cur.rowcount == 1


def decide(conn, item_id: int, approve: bool) -> bool:
    return set_item_status(conn, item_id, "approved" if approve else "rejected")


def decide_title(conn, title: str, status: str) -> bool:
    norm = normalize_title(title)
    for row in conn.execute("SELECT id, title FROM items WHERE status='pending'").fetchall():
        if normalize_title(row["title"]) == norm:
            return set_item_status(conn, row["id"], status)
    return False


# --- decisions (what Rob answered, so it isn't brought up again) -------------

OUTCOMES = ("todoist", "done", "not_selected")
DECISION_FIELDS = ("key", "kind", "title", "outcome", "detail", "reopen_when", "message_id",
                   "message_date", "brief_date", "label", "decided_at")


def clean_decision(d: dict) -> dict:
    """Validate one decision and fill in its key and time."""
    out = {f: d.get(f) for f in DECISION_FIELDS}
    for f in ("kind", "title", "brief_date"):
        if not out[f]:
            raise ValueError(f"decision needs {f}: {d}")
    if out["outcome"] not in OUTCOMES:
        raise ValueError(f"outcome must be one of {OUTCOMES}: {d}")
    out["key"] = out["key"] or f"{out['kind']}:{normalize_title(out['title']).replace(' ', '-')}"
    out["decided_at"] = out["decided_at"] or now_iso()
    return out


def record_decision(conn, d: dict) -> None:
    """Insert or update; the latest answer for a key wins."""
    d = clean_decision(d)
    cols = ", ".join(DECISION_FIELDS)
    sets = ", ".join(f"{f}=excluded.{f}" for f in DECISION_FIELDS if f != "key")
    conn.execute(
        f"INSERT INTO decisions({cols}) VALUES({', '.join('?' * len(DECISION_FIELDS))}) "
        f"ON CONFLICT(key) DO UPDATE SET {sets} WHERE excluded.decided_at >= decisions.decided_at",
        [d[f] for f in DECISION_FIELDS],
    )
    conn.commit()


def all_decisions(conn) -> list[dict]:
    try:
        rows = conn.execute("SELECT * FROM decisions ORDER BY decided_at DESC").fetchall()
    except sqlite3.OperationalError:     # the collector hasn't created the table yet
        return []
    return [dict(r) for r in rows]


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
    if not ids:
        return []
    q = ",".join("?" * len(ids))
    return [dict(r) for r in conn.execute(f"SELECT * FROM junk_log WHERE id IN ({q})", ids)]


def mark_restored(conn, ids: list[int]) -> None:
    if not ids:
        return
    q = ",".join("?" * len(ids))
    conn.execute(f"UPDATE junk_log SET restored=1 WHERE id IN ({q})", ids)
    conn.commit()


def add_junk_sender(conn, address: str) -> None:
    if address:
        conn.execute("INSERT OR IGNORE INTO junk_senders(address) VALUES(?)", (address.lower(),))
        conn.commit()


def remove_junk_sender(conn, address: str) -> None:
    conn.execute("DELETE FROM junk_senders WHERE address=?", (address.lower(),))
    conn.commit()


def is_junk_sender(conn, address: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM junk_senders WHERE address=?", (address.lower(),)
    ).fetchone() is not None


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


# --- actions & runs --------------------------------------------------------

def action_applied(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM applied_actions WHERE name=?", (name,)).fetchone() is not None


def mark_action_applied(conn, name: str) -> None:
    conn.execute("INSERT OR IGNORE INTO applied_actions(name, applied_at) VALUES(?,?)", (name, now_iso()))
    conn.commit()


def start_run(conn) -> int:
    cur = conn.execute("INSERT INTO runs(started_at) VALUES(?)", (now_iso(),))
    conn.commit()
    return cur.lastrowid


def finish_run(conn, run_id: int, ok: bool, summary: dict) -> None:
    conn.execute(
        "UPDATE runs SET finished_at=?, ok=?, summary=? WHERE id=?",
        (now_iso(), int(ok), json.dumps(summary, default=str), run_id),
    )
    conn.commit()


def last_runs(conn, n: int = 5) -> list[dict]:
    return [dict(r) for r in conn.execute("SELECT * FROM runs ORDER BY id DESC LIMIT ?", (n,))]


def last_ok_run(conn) -> str | None:
    row = conn.execute("SELECT finished_at FROM runs WHERE ok=1 ORDER BY id DESC LIMIT 1").fetchone()
    return row["finished_at"] if row else None

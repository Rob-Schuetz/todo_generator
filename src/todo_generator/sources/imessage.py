"""Read new texts from ~/Library/Messages/chat.db (read-only).

Needs Full Disk Access for the Python interpreter that runs this.
"""
from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from ..models import Message

APPLE_EPOCH = datetime(2001, 1, 1, tzinfo=timezone.utc)
SHORT_CODE = re.compile(r"^\d{4,6}$")

QUERY = """
SELECT m.ROWID AS rowid, m.guid, m.date, m.is_from_me, m.text, m.attributedBody,
       h.id AS handle, c.ROWID AS chat_id, c.chat_identifier, c.display_name
FROM message m
LEFT JOIN handle h ON h.ROWID = m.handle_id
LEFT JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
LEFT JOIN chat c ON c.ROWID = cmj.chat_id
WHERE m.ROWID > ? {date_filter}
ORDER BY m.ROWID
LIMIT ?
"""

CONTEXT_QUERY = """
SELECT m.ROWID AS rowid, m.guid, m.date, m.is_from_me, m.text, m.attributedBody,
       h.id AS handle, c.ROWID AS chat_id, c.chat_identifier, c.display_name
FROM message m
LEFT JOIN handle h ON h.ROWID = m.handle_id
JOIN chat_message_join cmj ON cmj.message_id = m.ROWID
JOIN chat c ON c.ROWID = cmj.chat_id
WHERE c.ROWID = ? AND m.ROWID < ?
ORDER BY m.ROWID DESC
LIMIT ?
"""


def apple_time(value) -> datetime:
    if value is None:
        return APPLE_EPOCH
    v = int(value)
    # macOS 10.13+ stores nanoseconds; older versions stored seconds
    seconds = v / 1e9 if v > 10**11 else v
    return APPLE_EPOCH + timedelta(seconds=seconds)


def to_apple_time(dt: datetime) -> int:
    return int((dt - APPLE_EPOCH).total_seconds() * 1e9)


def decode_attributed_body(blob: bytes | None) -> str | None:
    """Pull the plain string out of an NSAttributedString typedstream blob."""
    if not blob:
        return None
    idx = blob.find(b"NSString")
    if idx < 0:
        return None
    content = blob[idx + len(b"NSString") + 5:]
    if not content:
        return None
    length, start = content[0], 1
    if length == 0x81:
        length, start = int.from_bytes(content[1:3], "little"), 3
    elif length == 0x82:
        length, start = int.from_bytes(content[1:4], "little"), 4
    text = content[start:start + length].decode("utf-8", errors="replace")
    return text or None


def _text(row) -> str:
    t = row["text"]
    if t and t.strip() and t.strip() != "￼":
        return t
    return decode_attributed_body(row["attributedBody"]) or ""


def _to_message(row) -> Message:
    chat_key = row["chat_identifier"] or row["handle"] or "unknown"
    return Message(
        source="imessage",
        ref=f"imessage:{row['guid']}",
        thread_key=f"imessage:{chat_key}",
        sender="me" if row["is_from_me"] else (row["handle"] or "unknown"),
        sender_name=row["display_name"] or "",
        is_from_me=bool(row["is_from_me"]),
        date=apple_time(row["date"]),
        text=_text(row).replace("￼", "[attachment]").strip(),
        headers={"chat_id": row["chat_id"], "rowid": row["rowid"]},
    )


class IMessageReader:
    def __init__(self, db_path: Path):
        self.db_path = db_path

    def _connect(self) -> sqlite3.Connection:
        uri = f"file:{self.db_path}?mode=ro"
        conn = sqlite3.connect(uri, uri=True)
        conn.row_factory = sqlite3.Row
        return conn

    def fetch_new(self, last_rowid: int | None, backfill_days: int, limit: int = 5000):
        """Return (messages, new_cursor). First run backfills `backfill_days`."""
        conn = self._connect()
        try:
            if last_rowid is None:
                since = datetime.now(timezone.utc) - timedelta(days=backfill_days)
                sql = QUERY.format(date_filter="AND m.date >= ?")
                rows = conn.execute(sql, (0, to_apple_time(since), limit)).fetchall()
            else:
                sql = QUERY.format(date_filter="")
                rows = conn.execute(sql, (last_rowid, limit)).fetchall()
            if last_rowid is None and not rows:
                top = conn.execute("SELECT MAX(ROWID) FROM message").fetchone()[0] or 0
                return [], top
            seen, msgs = set(), []
            for r in rows:
                if r["rowid"] in seen:      # a message can join several chats
                    continue
                seen.add(r["rowid"])
                if not r["is_from_me"] and r["handle"] and SHORT_CODE.match(r["handle"]):
                    continue
                m = _to_message(r)
                if m.text:
                    msgs.append(m)
            new_cursor = max((r["rowid"] for r in rows), default=last_rowid or 0)
            return msgs, new_cursor
        finally:
            conn.close()

    def context(self, chat_id, before_rowid: int, n: int = 10) -> list[Message]:
        if chat_id is None:
            return []
        conn = self._connect()
        try:
            rows = conn.execute(CONTEXT_QUERY, (chat_id, before_rowid, n)).fetchall()
            return [m for m in (_to_message(r) for r in reversed(rows)) if m.text]
        finally:
            conn.close()

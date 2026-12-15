import email.message
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from todo_generator import db
from todo_generator.config import MailAccount, Settings
from todo_generator.extract import Extractor, parse_json
from todo_generator.run import run_once
from todo_generator.sources.imessage import (
    IMessageReader, apple_time, decode_attributed_body, to_apple_time)
from todo_generator.sources.mail import clean_body, is_bulk


# --- helpers ---------------------------------------------------------------

def make_settings(tmp_path, **kw):
    s = Settings(
        data_dir=tmp_path, anthropic_api_key="x", model="claude-opus-5-5", dry_run=False,
        backfill_days=14, min_confidence=0.7, junk_folder="Auto-Junk", partner_name="Liv",
        owner_name="Rob", allow_senders=[], messages_db=tmp_path / "chat.db",
        gmail=MailAccount("gmail", "h", "u", "p", True), yahoo=MailAccount("yahoo", "h", "", ""),
    )
    s.mail_accounts = [s.gmail]
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def attributed(text: str) -> bytes:
    data = text.encode()
    if len(data) < 0x80:
        length = bytes([len(data)])
    else:
        length = b"\x81" + len(data).to_bytes(2, "little")
    return b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+" + length + data + b"\x86\x84"


def make_chat_db(path, rows):
    conn = sqlite3.connect(path)
    conn.executescript("""
        CREATE TABLE handle (ROWID INTEGER PRIMARY KEY, id TEXT);
        CREATE TABLE chat (ROWID INTEGER PRIMARY KEY, chat_identifier TEXT, display_name TEXT);
        CREATE TABLE message (ROWID INTEGER PRIMARY KEY, guid TEXT, date INTEGER, is_from_me INTEGER,
                              text TEXT, attributedBody BLOB, handle_id INTEGER);
        CREATE TABLE chat_message_join (chat_id INTEGER, message_id INTEGER);
        INSERT INTO handle VALUES (1, '+14155550100'), (2, '72975');
        INSERT INTO chat VALUES (1, '+14155550100', ''), (2, '72975', '');
    """)
    now = datetime.now(timezone.utc)
    for i, (text, body, handle, from_me, chat) in enumerate(rows, 1):
        conn.execute("INSERT INTO message VALUES (?,?,?,?,?,?,?)",
                     (i, f"G{i}", to_apple_time(now - timedelta(minutes=60 - i)), from_me, text, body, handle))
        conn.execute("INSERT INTO chat_message_join VALUES (?,?)", (chat, i))
    conn.commit()
    conn.close()


class FakeLLM:
    """Stands in for anthropic.Anthropic: answers by prompt type."""
    def __init__(self, todo_json='{"items": []}', junk_json='{"decisions": []}'):
        self.todo_json, self.junk_json, self.calls = todo_json, junk_json, []
        self.messages = self

    def create(self, **kw):
        self.calls.append(kw)
        text = self.junk_json if "sort bulk email" in kw["system"] else self.todo_json
        return SimpleNamespace(content=[SimpleNamespace(text=text)])


# --- unit tests ------------------------------------------------------------

def test_decode_attributed_body_short_and_long():
    assert decode_attributed_body(attributed("Can you call the daycare?")) == "Can you call the daycare?"
    long = "x" * 300
    assert decode_attributed_body(attributed(long)) == long
    assert decode_attributed_body(None) is None
    assert decode_attributed_body(b"no string here") is None


def test_apple_time_round_trip():
    dt = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    assert apple_time(to_apple_time(dt)) == dt
    assert apple_time(0).year == 2001


def test_parse_json_handles_fences():
    assert parse_json('```json\n{"items": [1]}\n```') == {"items": [1]}
    assert parse_json("nope") == {}


def test_clean_body_drops_quotes():
    body = "Sounds good, I'll send it.\n\nOn Mon, Dec 14, 2026 at 9:00 AM Bob wrote:\n> old"
    assert clean_body(body) == "Sounds good, I'll send it."


def test_is_bulk():
    assert is_bulk({"list-unsubscribe": "<mailto:x>"})
    assert is_bulk({"precedence": "bulk"})
    assert not is_bulk({"from": "a@b.com"})


def test_queue_dedupes_and_decides(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    kw = dict(why="w", source="gmail", source_ref="gmail:<1>")
    assert db.add_item(conn, title="Pay the PG&E bill", **kw)
    assert not db.add_item(conn, title="Pay the PG&E bill", **kw)
    assert not db.add_item(conn, title="pay the pg&e bill!", why="w", source="imessage", source_ref="x")
    item = db.pending_items(conn)[0]
    assert db.decide(conn, item["id"], approve=False)
    assert db.pending_items(conn) == []
    assert not db.add_item(conn, title="Pay the PG&E bill", **kw)   # rejected stays rejected


# --- end to end with fakes -------------------------------------------------

def test_imessage_run_queues_todo_and_skips_short_codes(tmp_path):
    make_chat_db(tmp_path / "chat.db", [
        ("Can you drop off the daycare enrollment form by Friday?", None, 1, 0, 1),
        (None, attributed("Yes, I'll do it"), None, 1, 1),
        ("Your code is 123456", None, 2, 0, 2),
    ])
    llm = FakeLLM(todo_json='{"items": [{"title": "Drop off daycare enrollment form", '
                            '"due": "Friday", "why": "asked to drop it off", "ref": "1", "confidence": 0.9},'
                            '{"title": "Maybe get dinner", "due": null, "why": "", "ref": "1", "confidence": 0.3}]}')
    s = make_settings(tmp_path)
    s.mail_accounts = []
    summary = run_once(s, extractor=Extractor(s, client=llm))
    assert summary["imessage"]["messages"] == 2         # short code skipped
    conn = db.connect(s.db_path)
    items = db.pending_items(conn)
    assert [i["title"] for i in items] == ["Drop off daycare enrollment form"]
    assert items[0]["due"] == "Friday"
    # the prompt carries the Liv rule and the decoded attributedBody text
    call = llm.calls[0]
    assert "Never list a task for Liv" in call["system"]
    assert "Yes, I'll do it" in call["messages"][0]["content"]
    # second run: nothing new
    summary = run_once(s, extractor=Extractor(s, client=llm))
    assert summary["imessage"]["messages"] == 0


def raw_email(subject, sender, body, bulk=False, mid="<m@x>"):
    m = email.message.EmailMessage()
    m["From"] = sender
    m["To"] = "robjschuetz@gmail.com"
    m["Subject"] = subject
    m["Message-ID"] = mid
    m["Date"] = "Mon, 14 Dec 2026 09:00:00 -0800"
    if bulk:
        m["List-Unsubscribe"] = "<mailto:unsub@x.com>"
    m.set_content(body)
    return m.as_bytes()


class FakeMail:
    """Minimal stand-in for MailClient over a fixed inbox."""
    def __init__(self, account, inbox):
        self.account, self.inbox, self.moved, self.closed = account, inbox, [], False

    def sent_addresses(self):
        return {"friend@example.com"}

    def ensure_folder(self, name):
        self.folder = name

    def new_uids(self, cursor, days):
        last = int(cursor.split(":")[1]) if cursor else 0
        return [u for u in self.inbox if u > last], 7

    def promo_uids(self, uids):
        return set()

    def select(self, *a, **k):
        return 7

    def fetch(self, uids):
        from todo_generator.sources.mail import MailClient
        parse = MailClient._parse
        return [parse(self, f"{u} (UID {u} FLAGS ())".encode(), self.inbox[u]) for u in uids]

    def move(self, uids, dest, mark_read=True):
        self.moved.append((tuple(uids), dest, mark_read))

    def close(self):
        self.closed = True


def test_mail_run_files_junk_and_queues_todos(tmp_path):
    inbox = {
        1: raw_email("50% off everything", "deals@shop.com", "Sale ends tonight", bulk=True, mid="<a@x>"),
        2: raw_email("Your statement is ready", "alerts@bank.com", "Payment due Jan 3", bulk=True, mid="<b@x>"),
        3: raw_email("Weekend", "friend@example.com", "Can you book the campsite?", mid="<c@x>"),
    }
    fake = FakeMail(MailAccount("gmail", "h", "u", "p", True), inbox)
    llm = FakeLLM(
        junk_json='{"decisions": [{"i": 0, "label": "junk"}, {"i": 1, "label": "keep"}]}',
        todo_json='{"items": [{"title": "Book the campsite", "due": null, "why": "friend asked",'
                  ' "ref": "1", "confidence": 0.85}]}',
    )
    s = make_settings(tmp_path)
    summary = run_once(s, extractor=Extractor(s, client=llm), mail_factory=lambda a: fake,
                       sources={"gmail"})
    assert summary["gmail"]["junk"] == 1
    assert fake.moved == [((1,), "Auto-Junk", True)]
    conn = db.connect(s.db_path)
    assert [r["sender"] for r in db.junk_since(conn)] == ["deals@shop.com"]
    assert db.get_cursor(conn, "gmail") == "7:3"
    assert fake.closed
    titles = [i["title"] for i in db.pending_items(conn)]
    assert "Book the campsite" in titles


def test_dry_run_logs_but_does_not_move(tmp_path):
    inbox = {1: raw_email("Sale", "deals@shop.com", "Buy now", bulk=True)}
    fake = FakeMail(MailAccount("gmail", "h", "u", "p", True), inbox)
    llm = FakeLLM(junk_json='{"decisions": [{"i": 0, "label": "junk"}]}')
    s = make_settings(tmp_path, dry_run=True)
    run_once(s, extractor=Extractor(s, client=llm), mail_factory=lambda a: fake, sources={"gmail"})
    assert fake.moved == []
    conn = db.connect(s.db_path)
    assert db.junk_since(conn)[0]["dry_run"] == 1


def test_allowlisted_sender_is_never_junk(tmp_path):
    inbox = {1: raw_email("Newsletter", "news@favorite.org", "Read me", bulk=True)}
    fake = FakeMail(MailAccount("gmail", "h", "u", "p", True), inbox)
    llm = FakeLLM(junk_json='{"decisions": [{"i": 0, "label": "junk"}]}')
    s = make_settings(tmp_path)
    conn = db.connect(s.db_path)
    db.add_allow(conn, "@favorite.org")
    run_once(s, extractor=Extractor(s, client=llm), mail_factory=lambda a: fake, sources={"gmail"})
    assert fake.moved == []


def test_cli_pending_and_decide(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TODO_DATA_DIR", str(tmp_path))
    from todo_generator import cli
    conn = db.connect(tmp_path / "todo.db")
    db.add_item(conn, title="Renew passport", why="w", source="gmail", source_ref="r")
    assert cli.main(["pending", "--json"]) == 0
    assert "Renew passport" in capsys.readouterr().out
    item_id = db.pending_items(conn)[0]["id"]
    cli.main(["decide", "--id", str(item_id), "--yes"])
    assert db.pending_items(conn) == []

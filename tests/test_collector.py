import email.message
import json
import sqlite3
from datetime import datetime, timedelta, timezone

from todo_generator import actions, db
from todo_generator.config import MailAccount, Settings
from todo_generator.junk import verdict
from todo_generator.models import Message
from todo_generator.run import run_once
from todo_generator.sources.imessage import apple_time, decode_attributed_body, to_apple_time
from todo_generator.sources.mail import MailClient, clean_body, is_bulk


# --- helpers ---------------------------------------------------------------

def make_settings(tmp_path, **kw):
    s = Settings(
        data_dir=tmp_path, dry_run=False, backfill_days=14, junk_folder="Auto-Junk",
        partner_name="Liv", owner_name="Rob", allow_senders=[], messages_db=tmp_path / "chat.db",
        gmail=MailAccount("gmail", "h", "u", "p", True), yahoo=MailAccount("yahoo", "h", "", ""),
    )
    s.mail_accounts = [s.gmail]
    for k, v in kw.items():
        setattr(s, k, v)
    return s


def attributed(text: str) -> bytes:
    data = text.encode()
    length = bytes([len(data)]) if len(data) < 0x80 else b"\x81" + len(data).to_bytes(2, "little")
    return (b"\x04\x0bstreamtyped\x81\xe8\x03\x84\x01@\x84\x84\x84\x12NSAttributedString\x00"
            b"\x84\x84\x08NSObject\x00\x85\x92\x84\x84\x84\x08NSString\x01\x94\x84\x01+"
            + length + data + b"\x86\x84")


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
    """Stand-in for MailClient over a fixed inbox."""
    def __init__(self, account, inbox, promos=()):
        self.account, self.inbox, self.promos = account, inbox, set(promos)
        self.moved, self.moved_ids, self.restored, self.closed = [], [], [], False

    def sent_addresses(self):
        return {"friend@example.com"}

    def ensure_folder(self, name):
        pass

    def new_uids(self, cursor, days):
        last = int(cursor.split(":")[1]) if cursor else 0
        return [u for u in self.inbox if u > last], 7

    def promo_uids(self, uids):
        return self.promos & set(uids)

    def select(self, *a, **k):
        return 7

    def fetch(self, uids):
        return [MailClient._parse(self, f"{u} (UID {u} FLAGS ())".encode(), self.inbox[u]) for u in uids]

    def move(self, uids, dest, mark_read=True):
        self.moved.append((tuple(uids), dest, mark_read))

    def move_message_ids(self, ids, dest):
        self.moved_ids.append((tuple(ids), dest))
        return len(ids)

    def restore(self, ids, folder):
        self.restored.append(tuple(ids))
        return len(ids)

    def close(self):
        self.closed = True


def msg(subject="Hi", sender="a@b.com", bulk=False):
    headers = {"list-unsubscribe": "<x>"} if bulk else {}
    return Message(source="gmail", ref="r", thread_key="t", sender=sender,
                   date=datetime.now(timezone.utc), text="", subject=subject, headers=headers)


# --- unit tests ------------------------------------------------------------

def test_decode_attributed_body():
    assert decode_attributed_body(attributed("Can you call the daycare?")) == "Can you call the daycare?"
    assert decode_attributed_body(attributed("x" * 300)) == "x" * 300
    assert decode_attributed_body(None) is None


def test_apple_time_round_trip():
    dt = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)
    assert apple_time(to_apple_time(dt)) == dt


def test_clean_body_and_bulk():
    assert clean_body("Sure.\n\nOn Mon, Dec 14, 2026 at 9:00 AM Bob wrote:\n> old") == "Sure."
    assert is_bulk({"list-unsubscribe": "<mailto:x>"})
    assert not is_bulk({"from": "a@b.com"})


def test_junk_rules():
    kw = dict(known=False, allowlisted=False, promo=False, junk_sender=False)
    assert verdict(msg(), **kw)[0] == "keep"                                    # personal
    assert verdict(msg("Holiday sale", bulk=True), **kw)[0] == "candidate"
    assert verdict(msg("Holiday sale", bulk=True), **{**kw, "promo": True})[0] == "junk"
    assert verdict(msg("Holiday sale", bulk=True), **{**kw, "junk_sender": True})[0] == "junk"
    assert verdict(msg("Your statement is ready", bulk=True), **{**kw, "promo": True})[0] == "keep"
    assert verdict(msg("Sale", "news@x.gov", bulk=True), **{**kw, "promo": True})[0] == "keep"
    assert verdict(msg("Sale", bulk=True), **{**kw, "known": True, "promo": True})[0] == "keep"


def test_queue_dedupes(tmp_path):
    conn = db.connect(tmp_path / "t.db")
    kw = dict(why="w", source="gmail", source_ref="gmail:<1>")
    assert db.add_item(conn, title="Pay the PG&E bill", **kw)
    assert not db.add_item(conn, title="pay the pg&e bill!", why="w", source="imessage", source_ref="x")
    item = db.pending_items(conn)[0]
    assert db.decide(conn, item["id"], approve=False)
    assert not db.add_item(conn, title="Pay the PG&E bill", **kw)


# --- end to end ------------------------------------------------------------

def test_imessage_collect_and_inbox(tmp_path):
    make_chat_db(tmp_path / "chat.db", [
        ("Can you drop off the daycare form by Friday?", None, 1, 0, 1),
        (None, attributed("Yes, I'll do it"), None, 1, 1),
        ("Your code is 123456", None, 2, 0, 2),
    ])
    s = make_settings(tmp_path)
    s.mail_accounts = []
    summary = run_once(s)
    assert summary["imessage"]["messages"] == 2          # short code skipped
    conn = db.connect(s.db_path)
    threads = db.inbox(conn)
    assert len(threads) == 1
    texts = [m["text"] for m in threads[0]["new"]]
    assert texts == ["Can you drop off the daycare form by Friday?", "Yes, I'll do it"]
    assert threads[0]["new"][1]["from"] == "me"
    assert run_once(s)["imessage"]["messages"] == 0       # nothing new second time


def test_mail_rules_then_brief_actions(tmp_path):
    inbox = {
        1: raw_email("50% off everything", "deals@shop.com", "Sale ends tonight", bulk=True, mid="<a@x>"),
        2: raw_email("Your statement is ready", "alerts@bank.com", "Payment due Jan 3", bulk=True, mid="<b@x>"),
        3: raw_email("Weekend", "friend@example.com", "Can you book the campsite?", mid="<c@x>"),
        4: raw_email("Weekly digest", "digest@news.com", "Top stories", bulk=True, mid="<d@x>"),
    }
    fake = FakeMail(MailAccount("gmail", "h", "u", "p", True), inbox, promos={1})
    s = make_settings(tmp_path)
    summary = run_once(s, mail_factory=lambda a: fake, sources={"gmail"})
    assert summary["gmail"] == {"messages": 2, "junk": 1, "candidates": 1}
    assert fake.moved == [((1,), "Auto-Junk", True)]       # promo from unknown sender filed by rule

    conn = db.connect(s.db_path)
    new_ids = {m["subject"]: m["id"] for t in db.inbox(conn) for m in t["new"]}
    assert set(new_ids) == {"Your statement is ready", "Weekend"}
    cand = db.candidates(conn)
    assert [c["subject"] for c in cand] == ["Weekly digest"]
    conn.close()

    # the brief: proposes a to-do, marks mail read, calls the digest junk
    adir = s.actions_dir
    actions.write_action(adir, "propose", {"items": [
        {"message_id": new_ids["Weekend"], "title": "Book the campsite", "why": "friend asked", "due": None}]})
    actions.write_action(adir, "processed", {"ids": list(new_ids.values())})
    actions.write_action(adir, "junk_label", {"ids": [cand[0]["id"]], "label": "junk"})

    fake2 = FakeMail(MailAccount("gmail", "h", "u", "p", True), {})
    run_once(s, mail_factory=lambda a: fake2, sources={"gmail"})
    conn = db.connect(s.db_path)
    items = db.pending_items(conn)
    assert [i["title"] for i in items] == ["Book the campsite"]
    assert items[0]["source"] == "gmail" and items[0]["sender"] == "friend@example.com"
    assert db.inbox(conn) == [] and db.candidates(conn) == []
    assert fake2.moved_ids == [(("<d@x>",), "Auto-Junk")]
    assert db.is_junk_sender(conn, "digest@news.com")      # learned for next time

    # an answer given in the same brief rides along with the proposal
    actions.write_action(adir, "propose", {"items": [
        {"message_id": new_ids["Weekend"], "title": "Buy firewood", "decision": "approved"}]})
    run_once(s, mail_factory=lambda a: fake2, sources={"gmail"})
    conn = db.connect(s.db_path)
    assert [i["title"] for i in db.pending_items(conn)] == ["Book the campsite"]
    assert ("gmail", "approved", 1) in [(r["source"], r["status"], r["n"]) for r in db.stats(conn)]

    # actions are applied once
    run_once(s, mail_factory=lambda a: fake2, sources={"gmail"})
    assert len(fake2.moved_ids) == 1

    # unjunk with allow
    jl = [r for r in db.junk_since(conn) if r["sender"] == "digest@news.com"][0]
    actions.write_action(adir, "unjunk", {"ids": [jl["id"]], "allow": True})
    run_once(s, mail_factory=lambda a: fake2, sources={"gmail"})
    conn = db.connect(s.db_path)
    assert fake2.restored == [("<d@x>",)]
    assert not db.is_junk_sender(conn, "digest@news.com")
    assert "digest@news.com" in db.allow_patterns(conn)


def test_dry_run_logs_but_does_not_move(tmp_path):
    inbox = {1: raw_email("Sale", "deals@shop.com", "Buy now", bulk=True)}
    fake = FakeMail(MailAccount("gmail", "h", "u", "p", True), inbox, promos={1})
    s = make_settings(tmp_path, dry_run=True)
    run_once(s, mail_factory=lambda a: fake, sources={"gmail"})
    assert fake.moved == []
    conn = db.connect(s.db_path)
    assert db.junk_since(conn)[0]["dry_run"] == 1


def test_cli_reads_and_writes_actions(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TODO_DATA_DIR", str(tmp_path))
    from todo_generator import cli
    conn = db.connect(tmp_path / "todo.db")
    db.add_item(conn, title="Renew passport", why="w", source="gmail", source_ref="r")
    conn.close()
    assert cli.main(["pending", "--json"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out[0]["title"] == "Renew passport"
    cli.main(["decide", "--id", str(out[0]["id"]), "--yes"])
    capsys.readouterr()
    files = list((tmp_path / "actions").glob("*-decide-*.json"))
    assert len(files) == 1 and json.loads(files[0].read_text())["approve"] is True
    assert cli.main(["inbox", "--json"]) == 0
    inbox = json.loads(capsys.readouterr().out)
    assert inbox["threads"] == [] and inbox["already_proposed"] == ["Renew passport"]


def test_render_brief(tmp_path):
    from todo_generator.render import write_brief
    out = write_brief({"day": "2026-12-15", "date": "Tuesday", "todos": [
        {"id": "1", "title": "</script><b>x</b>", "why": "tricky"}]}, tmp_path)
    html = out.read_text()
    assert out.name == "brief-2026-12-15.html" and (tmp_path / "latest.html").exists()
    assert "__BRIEF_DATA__" not in html
    assert html.count("</script>") == 2          # the data can't close the script tag
    assert json.loads((tmp_path / "brief-2026-12-15.json").read_text())["todos"][0]["why"] == "tricky"


def test_decisions_recorded_and_visible_before_the_next_run(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("TODO_DATA_DIR", str(tmp_path))
    from todo_generator import cli
    db.connect(tmp_path / "todo.db").close()
    f = tmp_path / "d.json"
    base = {"kind": "card-deal", "title": "Chase World of Hyatt", "brief_date": "2026-12-15"}
    f.write_text(json.dumps([{**base, "outcome": "not_selected"}]))
    assert cli.main(["record", "--file", str(f)]) == 0
    capsys.readouterr()
    cli.main(["decisions", "--json"])
    out = json.loads(capsys.readouterr().out)
    assert [(d["key"], d["outcome"]) for d in out] == [("card-deal:chase-world-of-hyatt", "not_selected")]

    s = make_settings(tmp_path)
    conn = db.connect(s.db_path)
    db.add_item(conn, title="Call Sam", why="", source="imessage", source_ref="r1")
    later = {**base, "outcome": "todoist", "decided_at": "2099-01-01T00:00:00+00:00"}
    actions.write_action(s.actions_dir, "record", {"decisions": [later]})
    actions.write_action(s.actions_dir, "propose", {"items": [
        {"title": "Call Sam", "source_ref": "r1", "decision": "done"}]})
    actions.apply_pending(conn, s, lambda a: None)
    assert [d["outcome"] for d in db.all_decisions(conn)] == ["todoist"]     # latest answer wins
    assert db.pending_items(conn) == [] and "Call Sam" in db.recent_titles(conn)

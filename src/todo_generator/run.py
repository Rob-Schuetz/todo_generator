"""One collector run: read new texts and mail, file junk away, queue proposed to-dos."""
from __future__ import annotations

import logging
from collections import defaultdict

from . import db
from .config import Settings
from .extract import Extractor
from .models import Message
from .sources.imessage import IMessageReader
from .sources.mail import NO_REPLY, MailClient, is_bulk

log = logging.getLogger("todo_generator")


def _allowed(sender: str, patterns: list[str]) -> bool:
    sender = sender.lower()
    domain = "@" + sender.split("@")[-1]
    return any(p == sender or p == domain for p in patterns)


def _queue(conn, settings: Settings, found: list[dict]) -> int:
    added = 0
    for f in found:
        if f["confidence"] < settings.min_confidence:
            log.info("below threshold (%.2f): %s", f["confidence"], f["title"])
            continue
        m: Message = f["message"]
        if db.add_item(
            conn,
            title=f["title"], why=f["why"], source=m.source, source_ref=m.ref,
            sender=m.sender_name or m.sender, link=m.link,
            msg_date=m.date.isoformat(timespec="minutes"), due=f["due"],
            confidence=f["confidence"], dry_run=settings.dry_run,
        ):
            added += 1
    return added


def collect_imessage(conn, settings: Settings, extractor: Extractor) -> dict:
    reader = IMessageReader(settings.messages_db)
    cursor = db.get_cursor(conn, "imessage")
    msgs, new_cursor = reader.fetch_new(int(cursor) if cursor else None, settings.backfill_days)
    threads: dict[str, list[Message]] = defaultdict(list)
    for m in msgs:
        threads[m.thread_key].append(m)
    queued = 0
    existing = db.recent_titles(conn)
    for key, new in threads.items():
        first = new[0]
        ctx = reader.context(first.headers.get("chat_id"), first.headers["rowid"], 10)
        queued += _queue(conn, settings, extractor.todos(ctx, new, existing))
    db.set_cursor(conn, "imessage", new_cursor)
    return {"messages": len(msgs), "threads": len(threads), "queued": queued}


def collect_mail(conn, settings: Settings, extractor: Extractor, client: MailClient) -> dict:
    acct = client.account.name
    # refresh "people you've written to" about once a day
    if db.get_cursor(conn, f"{acct}:sent_refreshed") != db.now_iso()[:10]:
        db.add_known_senders(conn, client.sent_addresses())
        db.set_cursor(conn, f"{acct}:sent_refreshed", db.now_iso()[:10])
    client.ensure_folder(settings.junk_folder)

    uids, validity = client.new_uids(db.get_cursor(conn, acct), settings.backfill_days)
    if not uids:
        return {"messages": 0, "junk": 0, "queued": 0}
    promos = client.promo_uids(uids)
    client.select("INBOX")
    msgs = client.fetch(uids)
    allow = settings.allow_senders + db.allow_patterns(conn)

    candidates, keep = [], []
    for m in msgs:
        uid = int(m.headers["_uid"])
        known = db.is_known_sender(conn, m.sender) or _allowed(m.sender, allow)
        bulky = is_bulk(m.headers) or uid in promos
        if bulky and not known:
            candidates.append(m)
        else:
            keep.append(m)

    labels = extractor.junk_labels(candidates)
    junk_uids = []
    for i, m in enumerate(candidates):
        if labels.get(i) == "junk":
            junk_uids.append(int(m.headers["_uid"]))
            db.log_junk(conn, account=acct, message_id=m.headers.get("message-id", ""),
                        sender=m.sender, subject=m.subject, reason="bulk, never written to",
                        dry_run=settings.dry_run)
        elif not NO_REPLY.search(m.sender):
            keep.append(m)          # bulk but useful (receipts, bills): still scan for to-dos
    if junk_uids and not settings.dry_run:
        client.move(junk_uids, settings.junk_folder, mark_read=True)

    threads: dict[str, list[Message]] = defaultdict(list)
    for m in keep:
        threads[m.thread_key].append(m)
    queued = 0
    existing = db.recent_titles(conn)
    for new in threads.values():
        queued += _queue(conn, settings, extractor.todos([], new, existing))

    db.set_cursor(conn, acct, f"{validity}:{max(uids)}")
    return {"messages": len(msgs), "junk": len(junk_uids), "queued": queued}


def run_once(settings: Settings, extractor: Extractor | None = None,
             mail_factory=MailClient, sources: set[str] | None = None) -> dict:
    conn = db.connect(settings.db_path)
    run_id = db.start_run(conn)
    extractor = extractor or Extractor(settings)
    summary, ok = {}, True
    want = sources or {"imessage", "gmail", "yahoo"}
    if "imessage" in want:
        try:
            summary["imessage"] = collect_imessage(conn, settings, extractor)
        except Exception as e:      # one broken source must not block the others
            ok = False
            summary["imessage"] = {"error": str(e)}
            log.exception("imessage failed")
    for acct in settings.mail_accounts:
        if acct.name not in want:
            continue
        client = None
        try:
            client = mail_factory(acct)
            summary[acct.name] = collect_mail(conn, settings, extractor, client)
        except Exception as e:
            ok = False
            summary[acct.name] = {"error": str(e)}
            log.exception("%s failed", acct.name)
        finally:
            if client:
                client.close()
    summary["dry_run"] = settings.dry_run
    db.finish_run(conn, run_id, ok, summary)
    conn.close()
    return summary

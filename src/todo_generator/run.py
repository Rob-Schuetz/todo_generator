"""One collector run on the Mac (launchd, every 30 minutes). No LLM calls.

1. Apply decisions the daily brief left in data/actions/.
2. Read new texts and mail into todo.db for the next brief.
3. File obvious junk by rules; leave borderline bulk mail for the brief to sort.
"""
from __future__ import annotations

import logging
import time

from . import actions, db
from .config import Settings
from .junk import allowed, verdict
from .sources.imessage import IMessageReader
from .sources.mail import MailClient

log = logging.getLogger("todo_generator")


def collect_imessage(conn, settings: Settings) -> dict:
    reader = IMessageReader(settings.messages_db)
    cursor = db.get_cursor(conn, "imessage")
    msgs, new_cursor = reader.fetch_new(int(cursor) if cursor else None, settings.backfill_days)
    added = sum(db.add_message(conn, m) for m in msgs)
    db.set_cursor(conn, "imessage", new_cursor)
    return {"messages": added}


def collect_mail(conn, settings: Settings, client: MailClient) -> dict:
    acct = client.account.name
    if db.get_cursor(conn, f"{acct}:sent_refreshed") != db.now_iso()[:10]:
        db.add_known_senders(conn, client.sent_addresses())
        db.set_cursor(conn, f"{acct}:sent_refreshed", db.now_iso()[:10])
    client.ensure_folder(settings.junk_folder)

    uids, validity = client.new_uids(db.get_cursor(conn, acct), settings.backfill_days)
    if not uids:
        return {"messages": 0, "junk": 0, "candidates": 0}
    promos = client.promo_uids(uids)
    client.select("INBOX")
    msgs = client.fetch(uids)
    allow = settings.allow_senders + db.allow_patterns(conn)

    counts = {"messages": 0, "junk": 0, "candidates": 0}
    junk_uids = []
    for m in msgs:
        uid = int(m.headers["_uid"])
        v, reason = verdict(
            m,
            known=db.is_known_sender(conn, m.sender),
            allowlisted=allowed(m.sender, allow),
            promo=uid in promos,
            junk_sender=db.is_junk_sender(conn, m.sender),
        )
        if v == "junk":
            junk_uids.append(uid)
            db.add_message(conn, m, status="junk")
            db.log_junk(conn, account=acct, message_id=m.headers.get("message-id", ""),
                        sender=m.sender, subject=m.subject, reason=reason, dry_run=settings.dry_run)
            counts["junk"] += 1
        elif v == "candidate":
            counts["candidates"] += db.add_message(conn, m, status="candidate")
        else:
            counts["messages"] += db.add_message(conn, m, status="new")
    if junk_uids and not settings.dry_run:
        client.move(junk_uids, settings.junk_folder, mark_read=True)
    db.set_cursor(conn, acct, f"{validity}:{max(uids)}")
    return counts


def prune_action_files(settings: Settings, conn, days: int = 14) -> None:
    cutoff = time.time() - days * 86400
    for p in settings.actions_dir.glob("*.json"):
        if p.stat().st_mtime < cutoff and db.action_applied(conn, p.name):
            p.unlink()


def run_once(settings: Settings, mail_factory=MailClient, sources: set[str] | None = None) -> dict:
    conn = db.connect(settings.db_path)
    run_id = db.start_run(conn)
    summary: dict = {"dry_run": settings.dry_run}
    ok = True
    want = sources or {"imessage", "gmail", "yahoo"}
    clients: dict[str, MailClient] = {}

    def client_for(name: str):
        if name in clients:
            return clients[name]
        acct = next((a for a in settings.mail_accounts if a.name == name), None)
        if acct is None:
            return None
        clients[name] = mail_factory(acct)
        return clients[name]

    try:
        summary["actions"] = actions.apply_pending(conn, settings, client_for)
        if any("error" in a for a in summary["actions"]):
            ok = False
        if "imessage" in want:
            try:
                summary["imessage"] = collect_imessage(conn, settings)
            except Exception as e:      # one broken source must not block the others
                ok = False
                summary["imessage"] = {"error": str(e)}
                log.exception("imessage failed")
        for acct in settings.mail_accounts:
            if acct.name not in want:
                continue
            try:
                summary[acct.name] = collect_mail(conn, settings, client_for(acct.name))
            except Exception as e:
                ok = False
                summary[acct.name] = {"error": str(e)}
                log.exception("%s failed", acct.name)
        db.purge_old(conn)
        prune_action_files(settings, conn)
    finally:
        for c in clients.values():
            c.close()
        db.finish_run(conn, run_id, ok, summary)
        conn.close()
    return summary

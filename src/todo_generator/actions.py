"""Decisions from the daily brief, handed to the collector as small JSON files.

The brief runs in a sandbox that can read todo.db but can't reach IMAP or the
Messages database, so it never writes the database or touches mail itself.
It drops a file in data/actions/; the collector applies it on its next run
(daily at 6:30 AM) and records it so it's applied once.
"""
from __future__ import annotations

import json
import logging
import os
import uuid
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import db

log = logging.getLogger("todo_generator")

TYPES = {"propose", "processed", "decide", "junk_label", "unjunk", "allow", "record"}


def write_action(actions_dir: Path, kind: str, payload: dict) -> Path:
    if kind not in TYPES:
        raise ValueError(f"unknown action {kind}")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    path = actions_dir / f"{stamp}-{kind}-{uuid.uuid4().hex[:6]}.json"
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"type": kind, **payload}, indent=2))
    os.replace(tmp, path)            # atomic, so the collector never reads half a file
    return path


def _propose(conn, a, settings) -> dict:
    added = 0
    for item in a.get("items", []):
        title = (item.get("title") or "").strip()
        if not title:
            continue
        msg = db.messages_by_ids(conn, [int(item["message_id"])])[0] if item.get("message_id") else {}
        if db.add_item(
            conn, title=title, why=item.get("why", ""),
            source=msg.get("source", item.get("source", "brief")),
            source_ref=msg.get("ref", item.get("source_ref", title)),
            sender=msg.get("sender_name") or msg.get("sender"),
            link=msg.get("link"), msg_date=msg.get("date"), due=item.get("due"),
        ):
            added += 1
        decision = item.get("decision")       # set when the brief already has the answer
        if decision in ("approved", "rejected", "done"):
            db.decide_title(conn, title, decision)
    return {"added": added}


def decisions_with_waiting(conn, actions_dir: Path) -> list[dict]:
    """Recorded decisions, plus any still waiting for the collector's next run."""
    out = {d["key"]: d for d in db.all_decisions(conn)}
    for path in sorted(actions_dir.glob("*-record-*.json")):
        if db.action_applied(conn, path.name):
            continue
        for d in json.loads(path.read_text()).get("decisions", []):
            if d["key"] not in out or d["decided_at"] >= out[d["key"]]["decided_at"]:
                out[d["key"]] = d
    return sorted(out.values(), key=lambda d: d["decided_at"], reverse=True)


def _junk_label(conn, a, settings, clients) -> dict:
    ids = [int(i) for i in a.get("ids", [])]
    msgs = db.messages_by_ids(conn, ids)
    if a.get("label") == "keep":
        db.set_message_status(conn, ids, "processed", only_from=("candidate",))
        return {"kept": len(msgs)}
    by_acct = defaultdict(list)
    for m in msgs:
        if m["status"] != "candidate":
            continue
        by_acct[m["source"]].append(m)
        db.add_junk_sender(conn, m["sender"])
    moved = 0
    for acct, items in by_acct.items():
        if not settings.dry_run:
            client = clients(acct)
            if client is None:
                continue
            moved += client.move_message_ids([m["message_id"] for m in items], settings.junk_folder)
        for m in items:
            db.log_junk(conn, account=acct, message_id=m["message_id"], sender=m["sender"],
                        subject=m["subject"], reason="sorted as junk in the brief",
                        dry_run=settings.dry_run)
        db.set_message_status(conn, [m["id"] for m in items], "junk")
    return {"junk": sum(len(v) for v in by_acct.values()), "moved": moved}


def _unjunk(conn, a, settings, clients) -> dict:
    rows = db.junk_rows(conn, [int(i) for i in a.get("ids", [])])
    by_acct = defaultdict(list)
    for r in rows:
        by_acct[r["account"]].append(r)
    restored = 0
    for acct, items in by_acct.items():
        live = [i["message_id"] for i in items if not i["dry_run"]]
        if live:
            client = clients(acct)
            if client is not None:
                restored += client.restore(live, settings.junk_folder)
        for i in items:
            db.remove_junk_sender(conn, i["sender"] or "")
            if a.get("allow"):
                db.add_allow(conn, i["sender"] or "")
    db.mark_restored(conn, [r["id"] for r in rows])
    return {"restored": restored}


def apply_pending(conn, settings, clients) -> list[dict]:
    """Apply every action file not applied yet. `clients(account)` returns a MailClient or None."""
    results = []
    for path in sorted(settings.actions_dir.glob("*.json")):
        name = path.name
        if db.action_applied(conn, name):
            continue
        try:
            a = json.loads(path.read_text())
            kind = a.get("type")
            if kind == "propose":
                r = _propose(conn, a, settings)
            elif kind == "processed":
                n = db.set_message_status(conn, [int(i) for i in a.get("ids", [])], "processed",
                                          only_from=("new", "candidate"))
                r = {"processed": n}
            elif kind == "decide":
                r = {"decided": sum(db.decide(conn, int(i), bool(a.get("approve"))) for i in a.get("ids", []))}
            elif kind == "junk_label":
                r = _junk_label(conn, a, settings, clients)
            elif kind == "unjunk":
                r = _unjunk(conn, a, settings, clients)
            elif kind == "record":
                for d in a.get("decisions", []):
                    db.record_decision(conn, d)
                r = {"recorded": len(a.get("decisions", []))}
            elif kind == "allow":
                db.add_allow(conn, a.get("sender", ""))
                r = {"allowed": a.get("sender")}
            else:
                r = {"error": f"unknown type {kind}"}
            db.mark_action_applied(conn, name)
            results.append({"file": name, **r})
        except Exception as e:      # leave it for the next run
            log.exception("action %s failed", name)
            results.append({"file": name, "error": str(e)})
    return results

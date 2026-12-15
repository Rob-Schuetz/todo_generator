"""Command line used by launchd and by the daily-brief skill.

    python -m todo_generator run                 collect, file junk, queue to-dos
    python -m todo_generator pending --json      proposed to-dos waiting for a yes/no
    python -m todo_generator decide --id 7 --yes
    python -m todo_generator junk --json         mail filed to the junk folder (last 24 h)
    python -m todo_generator unjunk --ids 3 4    move those back to the inbox
    python -m todo_generator allow --sender news@example.com   (or @example.com)
    python -m todo_generator status --json
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter, defaultdict

from . import db
from .config import load_settings


def _out(obj, as_json: bool) -> None:
    if as_json:
        print(json.dumps(obj, indent=2, default=str))
    else:
        if isinstance(obj, list):
            for row in obj:
                print(row)
        else:
            print(obj)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="todo_generator")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="collect new messages")
    r.add_argument("--only", nargs="*", choices=["imessage", "gmail", "yahoo"])
    r.add_argument("-v", "--verbose", action="store_true")

    for name in ("pending", "status"):
        sp = sub.add_parser(name)
        sp.add_argument("--json", action="store_true")

    j = sub.add_parser("junk")
    j.add_argument("--hours", type=int, default=24)
    j.add_argument("--json", action="store_true")

    d = sub.add_parser("decide")
    d.add_argument("--id", type=int, required=True, nargs="+")
    g = d.add_mutually_exclusive_group(required=True)
    g.add_argument("--yes", action="store_true")
    g.add_argument("--no", action="store_true")

    u = sub.add_parser("unjunk")
    u.add_argument("--ids", type=int, nargs="+", required=True)
    u.add_argument("--allow", action="store_true", help="also allowlist those senders")

    a = sub.add_parser("allow")
    a.add_argument("--sender", required=True)

    args = p.parse_args(argv)
    settings = load_settings()
    conn = db.connect(settings.db_path)

    if args.cmd == "run":
        logging.basicConfig(
            level=logging.INFO if args.verbose else logging.WARNING,
            format="%(asctime)s %(levelname)s %(message)s",
        )
        from .run import run_once
        summary = run_once(settings, sources=set(args.only) if args.only else None)
        print(json.dumps(summary, default=str))
        return 0 if all("error" not in v for v in summary.values() if isinstance(v, dict)) else 1

    if args.cmd == "pending":
        _out(db.pending_items(conn), args.json)
    elif args.cmd == "decide":
        results = {i: db.decide(conn, i, approve=args.yes) for i in args.id}
        _out(results, True)
    elif args.cmd == "junk":
        rows = db.junk_since(conn, args.hours)
        by_acct = defaultdict(list)
        for row in rows:
            by_acct[row["account"]].append(row)
        report = {
            acct: {
                "count": len(items),
                "top_senders": Counter(i["sender"] for i in items).most_common(5),
                "items": [{k: i[k] for k in ("id", "sender", "subject", "dry_run")} for i in items],
            }
            for acct, items in by_acct.items()
        }
        _out(report, args.json)
    elif args.cmd == "unjunk":
        from .sources.mail import MailClient
        rows = db.junk_rows(conn, args.ids)
        by_acct = defaultdict(list)
        for row in rows:
            by_acct[row["account"]].append(row)
        restored = {}
        for acct in settings.mail_accounts:
            items = by_acct.get(acct.name)
            if not items:
                continue
            live = [i for i in items if not i["dry_run"]]
            if live:
                client = MailClient(acct)
                try:
                    restored[acct.name] = client.restore([i["message_id"] for i in live], settings.junk_folder)
                finally:
                    client.close()
            if args.allow:
                for i in items:
                    db.add_allow(conn, i["sender"])
        db.mark_restored(conn, [r["id"] for r in rows])
        _out({"restored": restored}, True)
    elif args.cmd == "allow":
        db.add_allow(conn, args.sender)
        _out({"allowed": args.sender.lower()}, True)
    elif args.cmd == "status":
        _out({
            "last_ok_run": db.last_ok_run(conn),
            "recent_runs": db.last_runs(conn, 5),
            "dry_run": settings.dry_run,
            "accounts": [a.name for a in settings.mail_accounts],
            "decisions": db.stats(conn),
        }, args.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())

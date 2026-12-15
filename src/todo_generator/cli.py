"""Command line.

On the Mac (launchd):
    python -m todo_generator run [--verbose]

For the daily brief (read todo.db, never write it; decisions become action files):
    inbox --json [--threads 40]        new messages by conversation, with context
    candidates --json                  bulk mail the rules couldn't sort
    pending --json                     proposed to-dos waiting for a yes/no
    junk --json [--hours 24]           mail filed to the junk folder
    status --json
    propose < items.json               [{"message_id": 12, "title": ..., "why": ..., "due": ...}]
    processed --ids 12 13 14           messages read, nothing more to do
    label --ids 5 6 --junk | --keep    sort candidates
    decide --id 7 8 --yes | --no
    record < decisions.json            answers to brief items: todoist, done or not_selected
    decisions --json                   every recorded answer, so nothing is asked twice
    unjunk --ids 3 [--allow]
    allow --sender news@example.com    (or @example.com)
    render < brief.json                write the dark-mode HTML brief to data/briefs/

Run from the project folder:  python3 -m todo_generator ...  (with PYTHONPATH=src
when the package isn't installed, as in the brief's sandbox).
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from collections import Counter, defaultdict

from . import actions, db
from .config import load_settings


def _print(obj) -> None:
    print(json.dumps(obj, indent=2, default=str))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="todo_generator")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="collect new messages (on the Mac)")
    r.add_argument("--only", nargs="*", choices=["imessage", "gmail", "yahoo"])
    r.add_argument("-v", "--verbose", action="store_true")

    i = sub.add_parser("inbox")
    i.add_argument("--threads", type=int, default=40)
    i.add_argument("--json", action="store_true")
    for name in ("candidates", "pending", "status", "decisions"):
        sp = sub.add_parser(name)
        sp.add_argument("--json", action="store_true")
    j = sub.add_parser("junk")
    j.add_argument("--hours", type=int, default=24)
    j.add_argument("--json", action="store_true")

    pr = sub.add_parser("propose")
    pr.add_argument("--file", help="JSON file; default reads stdin")
    rc = sub.add_parser("record")
    rc.add_argument("--file", help="JSON file; default reads stdin")
    pc = sub.add_parser("processed")
    pc.add_argument("--ids", type=int, nargs="+", required=True)
    lb = sub.add_parser("label")
    lb.add_argument("--ids", type=int, nargs="+", required=True)
    g = lb.add_mutually_exclusive_group(required=True)
    g.add_argument("--junk", action="store_true")
    g.add_argument("--keep", action="store_true")
    d = sub.add_parser("decide")
    d.add_argument("--id", type=int, nargs="+", required=True)
    g2 = d.add_mutually_exclusive_group(required=True)
    g2.add_argument("--yes", action="store_true")
    g2.add_argument("--no", action="store_true")
    u = sub.add_parser("unjunk")
    u.add_argument("--ids", type=int, nargs="+", required=True)
    u.add_argument("--allow", action="store_true")
    a = sub.add_parser("allow")
    a.add_argument("--sender", required=True)
    rn = sub.add_parser("render")
    rn.add_argument("--file", help="JSON file; default reads stdin")

    args = p.parse_args(argv)
    settings = load_settings()

    if args.cmd == "run":
        logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                            format="%(asctime)s %(levelname)s %(message)s")
        from .run import run_once
        summary = run_once(settings, sources=set(args.only) if args.only else None)
        print(json.dumps(summary, default=str))
        failed = any(isinstance(v, dict) and "error" in v for v in summary.values())
        return 1 if failed else 0

    if args.cmd == "render":
        from .render import write_brief
        raw = open(args.file).read() if args.file else sys.stdin.read()
        out = write_brief(json.loads(raw), settings.data_dir / "briefs")
        _print({"html": str(out), "latest": str(out.with_name("latest.html"))})
        return 0

    # --- writes: action files only -----------------------------------------
    adir = settings.actions_dir
    if args.cmd == "propose":
        raw = open(args.file).read() if args.file else sys.stdin.read()
        items = json.loads(raw)
        if isinstance(items, dict):
            items = items.get("items", [])
        _print({"queued": str(actions.write_action(adir, "propose", {"items": items})), "count": len(items)})
        return 0
    if args.cmd == "record":
        raw = open(args.file).read() if args.file else sys.stdin.read()
        decisions = [db.clean_decision(d) for d in json.loads(raw)]
        _print({"queued": str(actions.write_action(adir, "record", {"decisions": decisions})),
                "count": len(decisions)})
        return 0
    if args.cmd == "processed":
        _print({"queued": str(actions.write_action(adir, "processed", {"ids": args.ids}))})
        return 0
    if args.cmd == "label":
        label = "junk" if args.junk else "keep"
        _print({"queued": str(actions.write_action(adir, "junk_label", {"ids": args.ids, "label": label}))})
        return 0
    if args.cmd == "decide":
        _print({"queued": str(actions.write_action(adir, "decide", {"ids": args.id, "approve": args.yes}))})
        return 0
    if args.cmd == "unjunk":
        _print({"queued": str(actions.write_action(adir, "unjunk", {"ids": args.ids, "allow": args.allow}))})
        return 0
    if args.cmd == "allow":
        _print({"queued": str(actions.write_action(adir, "allow", {"sender": args.sender.lower()}))})
        return 0

    # --- reads: read-only --------------------------------------------------
    conn = db.connect_ro(settings.db_path)
    if args.cmd == "inbox":
        _print({"counts": db.inbox_counts(conn), "already_proposed": db.recent_titles(conn),
                "threads": db.inbox(conn, limit_threads=args.threads)})
    elif args.cmd == "candidates":
        _print(db.candidates(conn))
    elif args.cmd == "pending":
        _print(db.pending_items(conn))
    elif args.cmd == "decisions":
        _print(actions.decisions_with_waiting(conn, adir))
    elif args.cmd == "junk":
        by_acct = defaultdict(list)
        for row in db.junk_since(conn, args.hours):
            by_acct[row["account"]].append(row)
        _print({
            acct: {
                "count": len(items),
                "top_senders": Counter(i["sender"] for i in items).most_common(5),
                "items": [{k: i[k] for k in ("id", "sender", "subject", "reason", "dry_run")} for i in items],
            } for acct, items in by_acct.items()
        })
    elif args.cmd == "status":
        pending_actions = [f.name for f in adir.glob("*.json") if not db.action_applied(conn, f.name)]
        _print({
            "last_ok_run": db.last_ok_run(conn),
            "recent_runs": db.last_runs(conn, 3),
            "dry_run": settings.dry_run,
            "accounts": [x.name for x in settings.mail_accounts],
            "messages": db.inbox_counts(conn),
            "actions_waiting": len(pending_actions),
            "decisions": db.stats(conn),
        })
    return 0


if __name__ == "__main__":
    sys.exit(main())

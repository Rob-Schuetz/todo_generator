# todo_generator

Reads new texts, Gmail and Yahoo mail on the Mac once a day (6:30 AM, just before the brief) into a local database, and files obvious junk (marked read, moved to an `Auto-Junk` folder) by rules. It makes no LLM calls, so it needs no API key. Every morning a Claude scheduled task runs the `daily-brief` skill on Rob's Claude plan. The brief reads what was collected, finds the to-dos, sorts the borderline junk, and posts:

- spending pace color from the spending dashboard (green at or under pace, yellow above, red more than 20% above)
- a finance update from the personal-finance-advisor skill (full review on Mondays)
- today in Todoist
- to-dos found in texts and email, approved or rejected by replying
- junk filed overnight
- new credit card sign-up deals

Nothing reaches Todoist until Rob says yes in the brief chat, and nothing is proposed for Liv.

## Layout

```
src/todo_generator/
  cli.py              commands used by launchd and the daily-brief skill
  run.py              one collector run: apply the brief's decisions, collect, file junk
  sources/imessage.py read-only reader for ~/Library/Messages/chat.db
  sources/mail.py     IMAP reader for Gmail and Yahoo, moving mail
  junk.py             rules: keep, junk, or leave for the brief to sort
  actions.py          the brief's decisions, as files in data/actions/
  db.py               data/todo.db: messages, proposals, junk log, decisions
skills/daily-brief/   the skill the scheduled task runs
launchd/              agent template (daily at 6:30 AM)
scripts/install.sh    one-time setup
config/               cards.example.json for the card-deal check
tests/                pytest, with fake Messages database, IMAP and LLM
```

## Setup

1. Clone into `~/projects/todo_generator`.
2. Create app passwords:
   - Gmail: Google Account > Security > 2-Step Verification > App passwords.
   - Yahoo: Account Security > Generate app password.
3. Run `scripts/install.sh` once. It creates `.venv` and `.env`. Fill in `.env`, then run it again to install the launchd agent.
4. Give the venv's Python Full Disk Access; the script prints its path.
5. Copy `config/cards.example.json` to `config/cards.json` and list the cards you and Liv hold.
6. Save `skills/daily-brief` as a Claude skill. The scheduled task "Daily brief" runs it at 6:45 AM Pacific.

It starts in dry run (`TODO_DRY_RUN=1`): junk is logged and shown in the brief, not moved. Set `TODO_DRY_RUN=0` once the junk list looks right.

## How the brief and the collector talk

The brief runs in a sandbox on the Mac that can read `data/todo.db` but can't reach IMAP or the Messages database. So it never writes the database: its decisions (proposed to-dos, messages read, junk labels, yes/no answers, items not selected, unjunk) become small JSON files in `data/actions/`, which the collector applies on its next run (the next morning).

Answers to every brief item (to-dos, finance items, card deals) go in the `decisions` table as `todoist`, `done` or `not_selected`. The brief checks it first and leaves out anything answered, unless there is newer communication about it or a material change.

## Commands

```
# on the Mac (launchd runs this daily at 6:30 AM)
.venv/bin/python -m todo_generator run --verbose

# what the brief uses (any Python 3.10+, no install needed)
PYTHONPATH=src python3 -m todo_generator status --json
PYTHONPATH=src python3 -m todo_generator inbox --json
PYTHONPATH=src python3 -m todo_generator candidates --json
PYTHONPATH=src python3 -m todo_generator pending --json
PYTHONPATH=src python3 -m todo_generator junk --json
echo '[{"message_id": 12, "title": "Book the campsite", "why": "Sam asked"}]' | PYTHONPATH=src python3 -m todo_generator propose
PYTHONPATH=src python3 -m todo_generator processed --ids 12 13
PYTHONPATH=src python3 -m todo_generator label --ids 5 --junk
PYTHONPATH=src python3 -m todo_generator decide --id 7 --yes
PYTHONPATH=src python3 -m todo_generator record < decisions.json
PYTHONPATH=src python3 -m todo_generator decisions --json
PYTHONPATH=src python3 -m todo_generator unjunk --ids 3 --allow
PYTHONPATH=src python3 -m todo_generator allow --sender @example.com
```

## Junk rules

Mail from someone Rob has written to, or an allowlisted sender, is always kept, and so is anything that isn't bulk mail (List-Unsubscribe, List-Id or bulk precedence, or Gmail's Promotions or Social tab). Bulk mail whose subject or sender looks important (receipts, bills, statements, security codes, travel, school, daycare, medical, tax, government, banks and brokerages) is kept too. Of the rest, Gmail Promotions and Social mail and senders the brief has called junk before are filed right away; everything else waits for the brief to sort. Junk is never deleted, only moved and marked read.

## Tests

```
.venv/bin/python -m pytest
```

## Privacy

The collector sends nothing anywhere. `data/todo.db` holds message text (cut to a few thousand characters) until the brief has read it, and drops it after 30 days. The brief reads it through Claude. `.env`, `data/` and `config/cards.json` are gitignored.

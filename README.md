# todo_generator

Reads new texts, Gmail and Yahoo mail on the Mac every 30 minutes. Junk mail is marked read and moved to an `Auto-Junk` folder. Things Rob needs to do are pulled out with Claude Opus 5.5 and queued locally. Every morning a Claude scheduled task runs the `daily-brief` skill and posts a brief in Claude:

- spending pace color from the spending dashboard (green at or under pace, yellow above, red more than 20% above)
- a finance update from the personal-finance-advisor skill (full review on Mondays)
- today in Todoist
- proposed to-dos, approved or rejected by replying
- junk filed overnight
- new credit card sign-up deals

Nothing reaches Todoist until Rob says yes in the brief chat, and nothing is proposed for Liv.

## Layout

```
src/todo_generator/
  cli.py              commands used by launchd and the daily-brief skill
  run.py              one collector run
  sources/imessage.py read-only reader for ~/Library/Messages/chat.db
  sources/mail.py     IMAP reader for Gmail and Yahoo, junk filing
  extract.py          Opus 5.5 prompts: to-dos, junk vs keep
  db.py               data/todo.db: cursors, queue, junk log, decisions
skills/daily-brief/   the skill the scheduled task runs
launchd/              agent template (every 30 minutes)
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

It starts in dry run (`TODO_DRY_RUN=1`): junk is logged, not moved, and proposals are marked "dry run". Set `TODO_DRY_RUN=0` once the brief looks right.

## Commands

```
.venv/bin/python -m todo_generator run --verbose
.venv/bin/python -m todo_generator pending --json
.venv/bin/python -m todo_generator decide --id 7 --yes
.venv/bin/python -m todo_generator junk --json
.venv/bin/python -m todo_generator unjunk --ids 3 --allow
.venv/bin/python -m todo_generator allow --sender @example.com
.venv/bin/python -m todo_generator status --json
```

## Junk rules

A message is a junk candidate only if it is bulk mail (List-Unsubscribe, List-Id or bulk precedence, or Gmail's Promotions or Social tab) and comes from someone Rob has never written to and who isn't allowlisted. Opus then sorts candidates; receipts, bills, bank and card mail, security codes, travel, school, daycare, medical and government mail are kept. Junk is never deleted, only moved and marked read.

## Tests

```
.venv/bin/python -m pytest
```

## Privacy

Message bodies leave the Mac only for the Anthropic API calls. `data/todo.db` keeps ids, hashes, proposed items, junk senders and subjects, and decisions, not full messages. `.env`, `data/` and `config/cards.json` are gitignored.

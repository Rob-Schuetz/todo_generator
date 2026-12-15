---
name: "daily-brief"
description: "Run the user's daily morning brief: spending pace color, finance update, Todoist day, to-dos found in new texts and email, junk-mail sorting and report, and credit card sign-up deals; then apply their yes/no replies."
---

# Daily brief

Post one brief as your reply in this chat. Rob reads it on his phone and answers here. Change nothing before he answers, except the transaction sync in step 1 and sorting borderline junk in step 5.

## Each run

- Today's date and weekday are in America/Los_Angeles.
- The Mac is reached with the device tools (device_bash). If it can't be reached, say so in one line and give only the Todoist section.
- Spending dashboard API: `http://localhost:9000/api` on the Mac. The device shell can't reach the Mac's localhost, so make API calls from the built-in browser: open `http://localhost:9000/kiosk.html` and run `fetch()` calls in the page with the browser's JavaScript tool. If the browser isn't available, read `~/projects/spending_dashboard/data/spending.db` read-only with Python's sqlite3 module for the numbers, skip the sync and item C, and say so in one line. Dashboard code: `~/projects/spending_dashboard`.
- Collector: `~/projects/todo_generator`. A script on the Mac (launchd, daily at 6:30 AM, just before this brief) reads new texts and mail into `data/todo.db` and files obvious junk by rules. It makes no LLM calls: you do the reading. In the device shell the folder is under `$HOME/mnt/` (`ls $HOME/mnt/` shows where); run its commands from there as `PYTHONPATH=src python3 -m todo_generator <command>`:
  - `status --json`: last successful run, message counts, dry run or not
  - `inbox --json [--threads 40]`: new messages grouped by conversation, each with its `id`, plus earlier `context` and `already_proposed` titles
  - `candidates --json`: bulk mail from unknown senders the rules couldn't sort
  - `pending --json`: to-dos proposed on earlier days and not yet answered
  - `junk --json`: mail filed to the Auto-Junk folder in the last 24 hours
  - `propose < items.json`: queue to-dos; each item `{"message_id", "title", "why", "due", "decision"?}`
  - `processed --ids ...`: messages you've read
  - `label --ids ... --junk|--keep`: sort candidates
  - `decide --id ... --yes|--no`: answer earlier proposals
  - `decisions --json`: every answer Rob has given to a brief item (`todoist`, `done` or `not_selected`), with `reopen_when`
  - `record < decisions.json`: save those answers; each item `{"kind": "todo|finance|card-deal", "title", "outcome", "detail", "reopen_when", "brief_date", "label", "key"?, "message_id"?, "message_date"?}`. Reuse the existing `key` when updating an item already recorded.
  - `unjunk --ids ... [--allow]`, `allow --sender ADDRESS_OR_@DOMAIN`
  These commands never touch the database or mail: the write commands leave a file in `data/actions/` that the collector applies on its next run, the next morning.
  If the folder doesn't exist yet, skip sections 4 and 5 without comment. If the last successful run is more than 26 hours old, say so in one line.
- Keep state between days in `~/projects/todo_generator/data/briefs/` (create it if missing): `finance-YYYY-MM-DD.md` and `card_offers.json`.
- Todoist is read and written only with the Todoist connector.
- **Don't ask twice.** Run `decisions --json` before writing sections 2, 4 and 6, and leave out anything that matches a recorded item by meaning, not just by title, whatever its outcome. Bring one back only when there is newer communication about it (a message dated after its `message_date`) or its `reopen_when` is met, and then say in a few words what changed. If the same item is already an open Todoist task, leave it out too.

## 1. Spending (every day)

1. `POST /api/plaid/sync`. Report any error (such as a bank needing to sign in again) in one line.
2. Fetch `/api/summary?months=13`, `/api/budgets`, `/api/daily`. Use the same math as `loadBudget()` in `frontend/kiosk.html`, so the numbers match the kiosk:
   - totalBudget = sum of budgets except `Ignore`. Fixed categories = {Rent}; fixedBudget = Rent's budget; variableBudget = totalBudget - fixedBudget.
   - The kiosk's ideal-pace line puts Rent on day 1 and spreads the variable budget evenly: idealToday = fixedBudget + variableBudget x day / daysInMonth.
   - pace = month_to_date / idealToday.
   - **Color: green if pace <= 100% (at or under pace), yellow if 100-120% (above pace), red if over 120%.**
   - Also show projected month-end as the kiosk does: fixedBudget + (month_to_date - Rent spent) / (day / daysInMonth).
   - Categories at 80% or more of their monthly budget, highest first.
   If kiosk.html's logic has changed, follow it. If no budgets exist, use the trailing 12-month average as the kiosk does, and say so.
3. `GET /api/transactions?needs_review=true&limit=500`: how many need a category and how many have a `suggested_category`. Offer item **C**: accept the suggestions, grouped as category: count. Keep the ids shown; a yes applies to exactly those.

## 2. Finance update (every day; full review on Mondays)

Run the personal-finance-advisor skill (records via finance-dashboard-records and equity-ledger-loader). Every figure must reconcile to the dashboard; hold back anything that doesn't and say why.

- **Every day:** look for actions worth taking now: cash above or below a six-month reserve (daycare from March 2027 included) and where excess cash could sit at current researched rates; accounts worth opening or funding (with current-year limits researched); positions worth trimming, adding to or harvesting for tax losses, with lot-level tax cost; BLLN concentration; option expirations, vesting, ESPP dates; tax deadlines and the withholding gap from `tax_estimate.py`.
- **Mondays:** the full monthly-review checklist and event triggers from the skill, saved as `finance-YYYY-MM-DD.md`.
- Show only items that are new or changed since the last saved note (save a short note every day). Label them **F1**, **F2**... with the dollar impact, the trade-off and a date if one matters.
- Present each as an option with its numbers for Rob to decide, not an instruction. Once per brief, in a short line: this is analysis, not advice from a licensed advisor; large moves are worth a fiduciary's or CPA's review.
- Any BLLN sale or exercise item states the current blackout or open window from the trading calendar in `~/projects/spending_dashboard/data/financial-profile.md` (also read its recorded decisions) and that he must hold no material non-public information.
- Never place a trade, move money or open an account. An approved F item becomes a Todoist task for Rob to do himself.

## 3. Today in Todoist

Overdue, due today and due in the next 3 days. Pick the top 3 for today by priority, then due time. Read only.

## 4. To-dos from texts and email

1. Run `inbox --json`. Read every conversation: `context` is earlier messages for background, `new` is what arrived since the last brief.
2. List only what **Rob** needs to do. Liv is his wife, and the point is to take things off her plate:
   - Never list a task for Liv or anyone else.
   - When a conversation shows something Liv would otherwise have to handle for the household (a form, a bill, a booking, a reply someone is waiting on), list it as Rob's task.
   - Only concrete actions with a clear next step. Leave out vague plans ("we should get dinner sometime"), pleasantries, pure information, anything a later message shows is done, and anything in `already_proposed`.
   - Automated mail (receipts, statements, notices) counts only with a real deadline or action: a bill due, an appointment to confirm, a form to return.
   - Title: verb first, under 80 characters. Why: one short line pointing at the message. Due: plain words or null.
3. Run `propose` with those items (each with the `message_id` it came from), then `processed --ids` with every new message id you read, whether or not it produced a to-do.
4. If `counts.new` showed more than you read, run `inbox` again and repeat, up to about 150 conversations. If more remain, say how many are left for tomorrow.

In the brief, number today's finds 1, 2, 3... with the title and a short line: why, source, sender, date. Then list earlier unanswered proposals from `pending --json` as **P1**, **P2**... (their `id` is what `decide` takes). Mark pending items 7+ days old as stale; the day after showing a stale item, `decide --no` it.

## 5. Junk mail

1. Run `candidates --json` and sort each one:
   - **junk:** marketing, promotions, sales, newsletters, digests, social-network notifications, cold outreach, surveys.
   - **keep:** receipts and order or shipping updates; bank, card, brokerage, payroll and tax mail; bills and payment notices; security alerts and sign-in codes; appointments, reservations and travel; school, daycare, medical and government mail; anything from a real person; anything with a deadline or money that matters to Rob. When unsure, keep.
   Run `label --ids ... --junk` and `label --ids ... --keep`. Look at kept ones for to-dos too (step 4's rules), and include their ids in `processed`. The collector moves the junk on its next run (tomorrow morning) and files that sender automatically from then on.
2. Run `junk --json` and report the count per account and the top 5 senders, with ids, plus how many you just sorted as junk. If `dry_run` is true, say junk is only being logged, not moved, this week. Rob can reply "unjunk 3" (optionally "and allow") to bring one back.

## 6. Credit card sign-up deals (every day)

Search the web for current sign-up bonuses: issuer pages first, then Doctor of Credit, The Points Guy, NerdWallet and similar. Read `~/projects/todo_generator/config/cards.json` for cards Rob and Liv hold, open dates and bonus dates; if it's missing, say so once and ask Rob to fill it in from `cards.example.json`.

- Check eligibility for Rob (Chase 5/24 and the Sapphire 48-month rule, Amex once-per-lifetime language, Citi and Barclays 24-48 month rules, issuer-specific limits). Mention when an offer would suit Liv better only as a note: the to-do is still Rob's.
- Estimate first-year value: bonus value at a conservative points rate, minus the first-year fee, and whether the minimum spend fits the household's normal monthly spending from the dashboard.
- Compare with `card_offers.json` and show only offers that are new, elevated or ending soon; update the file. Label them **D1**, **D2**... with the source link and the offer's end date.
- Never apply for a card. An approved D item becomes a Todoist task for Rob.

## Brief format

Short enough to read on a phone. Color first, one heading per section:

```
🟡 Spending: $4,210 so far, 108% of pace (ideal today $3,900)
Projected month-end $6,050 of $6,400 · Dining 112%, Shopping 86%
14 to categorize, 11 suggested → C

Finance:
F1. ~$18k above your 6-month reserve; T-bills/HYSA at ~X% ≈ $Y/yr more (source, date)
(Analysis, not licensed advice.)

Today: 1) ... 2) ... 3) ...   Overdue: ...

To-dos:
1. Send daycare enrollment form (text from ..., Dec 13)
P1. Renew parking permit (email from SFMTA, Dec 9)

Card deals:
D1. ... 80k points after $4k in 3 months, ~$X first-year value, ends Jan 8 (link)

Junk filed: Gmail 23 (top: ...), 6 more sorted just now

Reply like: yes 1 Home, P1 Errands, F1 Finance; no 2; 3 for Friday Errands; C yes; unjunk 5
Remember to name a Todoist project for each yes (Inbox if you leave it out).
```

## HTML version (every day)

After writing the brief, save the same content as a dark-mode page. Build this JSON (every key optional; keep the same numbering as the chat brief) and run `render < brief.json` from the collector folder:

```
{"day": "YYYY-MM-DD", "date": "Tuesday, December 15",
 "spending": {"color": "green|yellow|red", "mtd": 4210, "ideal_today": 3900, "pace_pct": 108,
              "projected": 6050, "budget": 6400, "categories": [{"name": "Dining", "pct": 112}],
              "to_categorize": 14, "suggested": 11, "note": "..."},
 "finance": {"items": [{"id": "F1", "title": "...", "detail": "...", "impact": "≈ +$690/yr", "date": "Jan 15", "source": "url"}],
             "disclaimer": "Analysis, not advice from a licensed advisor."},
 "todoist": {"top": [{"title": "...", "due": "today"}], "overdue": [...], "upcoming": [...]},
 "todos": [{"id": "1", "title": "...", "why": "...", "source": "text|gmail|yahoo", "sender": "...",
            "date": "Dec 13", "due": "Friday", "link": "url", "stale": false}],
 "todos_left": "38 conversations left for tomorrow.",
 "deals": [{"id": "D1", "card": "...", "offer": "...", "value": "~$900 first year", "ends": "Jan 8",
            "eligibility": "Rob eligible (3/24)", "link": "url"}],
 "junk": {"accounts": [{"name": "Gmail", "count": 11, "top_senders": ["sender (9)"]}], "sorted_now": 6, "dry_run": true},
 "notes": ["..."],
 "reply_hint": "yes 1 Home, F1 Finance; no 2; C yes"}
```

It writes `data/briefs/brief-YYYY-MM-DD.html` and `data/briefs/latest.html`. Then send the day's HTML file into this chat (SendUserFile, if this session has it; otherwise stage it from the Mac first). If sending isn't possible, give the file's path on the Mac in one line. The chat brief stays the main thing: never skip it for the HTML.

## Applying the reply

- Record every item in that day's brief with `record`, right after his first reply: `todoist` for a yes, `done` for one he says is done, `not_selected` for a no and for every numbered, P, F or D item he didn't mention. If he picks one later in the chat, record it again with the new outcome; the latest answer wins. If he never replies that day, record nothing and the items stay pending. Item C and junk are not recorded.
- Yes on any item: `add-tasks` in the project Rob named (look it up with `find-projects`; if he named none, use the Inbox and say so), with the title, any date he gave, labels `auto` plus the source (or `finance` / `card-deal`), and a description with the sender or source, date, one quoted line and a link back if there is one.
- Then record the answer: for today's numbered to-dos, run `propose` again with those items and `"decision": "approved"`, `"rejected"` (also for ones not selected) or `"done"`; for P items, `decide --id ... --yes|--no`; for F and D items, note it in that day's state file so a rejected one isn't proposed again unless it changes.
- C yes: `POST /api/transactions/bulk_categorize` once per category, with exactly the ids shown.
- unjunk N: `unjunk --ids N` (add `--allow` if he says so).
- Anything unclear, such as a project name that doesn't exist: ask once.
- Then confirm in one short message what was done.

## Rules

- No Todoist task without Rob's explicit yes in this chat.
- Nothing is proposed for or assigned to Liv.
- Never permanently delete email, send a message, place a trade, move money, open an account or apply for credit.

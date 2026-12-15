---
name: daily-brief
description: Run the user's daily morning brief: spending pace color, finance update, Todoist day, proposed to-dos, junk-mail report and credit card sign-up deals; then apply their yes/no replies.
---

# Daily brief

Post one brief as your reply in this chat. Rob reads it on his phone and answers here. Change nothing before he answers, except the transaction sync in step 1 (junk mail is filed by the collector on its own; you only report it).

## Each run

- Today's date and weekday are in America/Los_Angeles.
- The Mac is reached with the device tools (device_bash). If it can't be reached, say so in one line and give only the Todoist section.
- Spending dashboard API: `http://localhost:9000/api` on the Mac. The device shell can't reach the Mac's localhost, so make API calls from the built-in browser: open `http://localhost:9000/kiosk.html` and run `fetch()` calls in the page with the browser's JavaScript tool. If the browser isn't available, read `~/projects/spending_dashboard/data/spending.db` read-only with Python's sqlite3 module for the numbers, skip the sync and item C, and say so in one line. Dashboard code: `~/projects/spending_dashboard`.
- Collector: `~/projects/todo_generator`. Run its commands from that folder as `.venv/bin/python -m todo_generator <command>`:
  - `pending --json`: proposed to-dos (id, title, why, source, sender, msg_date, due, link, age_days, dry_run)
  - `decide --id ID [ID ...] --yes|--no`
  - `junk --json`: mail filed to the Auto-Junk folder in the last 24 hours, per account (ids, senders, subjects)
  - `unjunk --ids ID [ID ...] [--allow]`: move back to the inbox (and never junk that sender again)
  - `allow --sender ADDRESS_OR_@DOMAIN`
  - `status --json`: last successful run
  If the folder doesn't exist yet, skip sections 4 and 5 without comment. If the last successful run is more than 2 hours old, say so in one line.
- Keep state between days in `~/projects/todo_generator/data/briefs/` (create it if missing): `finance-YYYY-MM-DD.md` and `card_offers.json`.
- Todoist is read and written only with the Todoist connector.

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
- Any BLLN sale or exercise item states the blackout window (Dec 10 until 2 days after Q4 earnings) and that he must hold no material non-public information.
- Never place a trade, move money or open an account. An approved F item becomes a Todoist task for Rob to do himself.

## 3. Today in Todoist

Overdue, due today and due in the next 3 days. Pick the top 3 for today by priority, then due time. Read only.

## 4. Proposed to-dos

From `pending --json`, numbered 1, 2, 3...: the title, then a short line with why, the source, the sender and the date. Mark items 7+ days old as stale; the day after showing a stale item, run `decide --no` on it. Label dry-run items "(dry run)": they can't be approved yet. Never show a task for Liv.

## 5. Junk mail (report only)

From `junk --json`: the count per account and the top 5 senders, with ids. The collector already marked these read and moved them to Auto-Junk. Rob can reply "unjunk 3" (optionally "and allow") to bring one back.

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

Proposed:
1. Send daycare enrollment form (text from ..., Dec 13)

Card deals:
D1. ... 80k points after $4k in 3 months, ~$X first-year value, ends Jan 8 (link)

Junk filed overnight: Gmail 23, Yahoo 41 (top: ...)

Reply like: yes 1 Home, F1 Finance; no 2; 3 for Friday Errands; C yes; unjunk 5
Remember to name a Todoist project for each yes (Inbox if you leave it out).
```

## Applying the reply

- Numbered to-do, F or D item, yes: `add-tasks` in the project Rob named (look it up with `find-projects`; if he named none, use the Inbox and say so), with the title, any date he gave, labels `auto` plus the source (or `finance` / `card-deal`), and a description with the sender or source, date, one quoted line and a link back if there is one. For numbered to-dos, then run `decide --yes`.
- No: `decide --no` for numbered to-dos; for F and D items, note the rejection in that day's state file so it isn't proposed again unless it changes.
- C yes: `POST /api/transactions/bulk_categorize` once per category, with exactly the ids shown.
- unjunk N: `unjunk --ids N` (add `--allow` if he says so).
- Anything unclear, such as a project name that doesn't exist: ask once.
- Then confirm in one short message what was done.

## Rules

- No Todoist task without Rob's explicit yes in this chat.
- Nothing is proposed for or assigned to Liv.
- Never permanently delete email, send a message, place a trade, move money, open an account or apply for credit.

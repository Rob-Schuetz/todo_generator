"""Rule-based junk sorting, so the collector needs no LLM.

Every email gets one of three verdicts:
  keep      -> goes to the brief's inbox to look for to-dos
  junk      -> filed to the junk folder right away (marked read)
  candidate -> the brief decides; its "junk" answers teach junk_senders
"""
from __future__ import annotations

import re

from .models import Message
from .sources.mail import is_bulk

# Mail that is bulk but usually matters: never filed by rules.
PROTECT = re.compile(
    r"receipt|your order|order #|order (?:confirm|number|status)|has shipped|shipping (?:confirm|update)|"
    r"delivered|out for delivery|tracking|statement|your bill|billing|payment (?:due|received|confirm|"
    r"scheduled)|invoice|past due|autopay|refund|security alert|verification|verify your|"
    r"(?:security|one-time|login|sign-in) code|password|new sign-in|fraud|your account|appointment|"
    r"reservation|booking|confirmation|itinerary|flight|boarding pass|check-in|tax|1099|w-2|irs|"
    r"school|daycare|preschool|pediatric|medical|prescription|pharmacy|insurance|claim|lease|"
    r"renewal|expir|deadline|payroll|paystub|benefits|401\(?k\)?|espp|vest|brokerage",
    re.I,
)

PROTECT_DOMAINS = re.compile(
    r"\.(gov|edu)$|@(?:.*\.)?(chase|amex|americanexpress|citi|capitalone|bankofamerica|wellsfargo|"
    r"fidelity|schwab|vanguard|etrade|morganstanley|irs|ca\.gov|paypal|venmo|zelle|"
    r"apple|google|todoist|anthropic)\.",
    re.I,
)


def allowed(sender: str, patterns: list[str]) -> bool:
    sender = (sender or "").lower()
    domain = "@" + sender.split("@")[-1]
    return any(p == sender or p == domain for p in patterns)


def verdict(m: Message, *, known: bool, allowlisted: bool, promo: bool, junk_sender: bool) -> tuple[str, str]:
    """(verdict, reason)."""
    if known or allowlisted:
        return "keep", "known or allowlisted sender"
    bulk = is_bulk(m.headers) or promo
    if not bulk:
        return "keep", "personal mail"
    protected = bool(PROTECT.search(m.subject or "")) or bool(PROTECT_DOMAINS.search(m.sender or ""))
    if protected:
        return "keep", "bulk but looks important"
    if junk_sender:
        return "junk", "sender filed as junk before"
    if promo:
        return "junk", "Gmail Promotions/Social, never written to"
    return "candidate", "bulk mail from an unknown sender"

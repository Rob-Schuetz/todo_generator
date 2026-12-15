"""LLM steps: pull to-dos out of a conversation, and sort bulk mail into junk or keep."""
from __future__ import annotations

import json
import re
from datetime import datetime

from .config import Settings
from .models import Message

TODO_SYSTEM = """You read one conversation (texts or email) of {owner}'s and list the things {owner} needs to do.

{owner} is the user. {partner} is his wife. The whole point of this tool is to take things off {partner}'s plate:
- Never list a task for {partner}, or for anyone other than {owner}.
- When the conversation shows something {partner} would otherwise have to handle for the household (a form, a bill, a booking, a reply someone is waiting on), list it as {owner}'s task.

Only list concrete actions with a clear next step. Leave out:
- vague plans ("we should get dinner sometime"), pleasantries, things that are only information;
- anything a later message shows is already done or no longer needed;
- marketing, newsletters and automated notices unless they carry a real deadline for {owner} (a bill due, an appointment to confirm, a form to return).

Today is {today}. Reply with JSON only, no prose:
{{"items": [{{"title": "verb-first task, under 80 characters",
             "due": "plain-words due date like 'Friday' or '2026-12-20', or null",
             "why": "one short line quoting or paraphrasing the message that creates it",
             "ref": "the [id] of the message it comes from",
             "confidence": 0.0-1.0}}]}}
Return {{"items": []}} when there is nothing to do. Do not repeat any of these already-tracked tasks:
{existing}"""

JUNK_SYSTEM = """You sort bulk email for {owner}. For each message decide "junk" or "keep".

junk: marketing, promotions, sales, newsletters, digests, social-network notifications, cold outreach, surveys.
keep: receipts and order or shipping updates; bank, card, brokerage, payroll and tax mail; bills and payment notices;
security alerts and sign-in codes; appointments, reservations and travel; school, daycare, medical and government mail;
anything from a real person; anything with a deadline or money that matters to {owner}.
When unsure, keep.

Reply with JSON only: {{"decisions": [{{"i": <index>, "label": "junk" | "keep"}}]}}"""


def parse_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return {}
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}


class Extractor:
    def __init__(self, settings: Settings, client=None):
        self.s = settings
        if client is None:
            import anthropic
            client = anthropic.Anthropic(api_key=settings.anthropic_api_key or None)
        self.client = client

    def _call(self, system: str, user: str, max_tokens: int = 2000) -> dict:
        resp = self.client.messages.create(
            model=self.s.model,
            max_tokens=max_tokens,
            system=system,
            messages=[{"role": "user", "content": user}],
        )
        text = "".join(getattr(b, "text", "") for b in resp.content)
        return parse_json(text)

    def todos(self, context: list[Message], new: list[Message], existing: list[str]) -> list[dict]:
        ids = {}
        lines = []
        if context:
            lines.append("Earlier messages, for context only:")
            lines += [m.render() for m in context]
            lines.append("")
        lines.append("New messages:")
        for n, m in enumerate(new, 1):
            ids[str(n)] = m
            lines.append(f"[{n}] {m.render()}")
        system = TODO_SYSTEM.format(
            owner=self.s.owner_name,
            partner=self.s.partner_name,
            today=datetime.now().strftime("%A %Y-%m-%d"),
            existing="\n".join(f"- {t}" for t in existing) or "(none)",
        )
        data = self._call(system, "\n".join(lines))
        out = []
        for item in data.get("items", []) or []:
            title = (item.get("title") or "").strip()
            if not title:
                continue
            ref = str(item.get("ref", "")).strip("[] ")
            src = ids.get(ref) or new[-1]
            try:
                conf = float(item.get("confidence", 0))
            except (TypeError, ValueError):
                conf = 0.0
            out.append({
                "title": title,
                "due": item.get("due") or None,
                "why": (item.get("why") or "").strip(),
                "confidence": conf,
                "message": src,
            })
        return out

    def junk_labels(self, candidates: list[Message]) -> dict[int, str]:
        if not candidates:
            return {}
        lines = []
        for i, m in enumerate(candidates):
            snippet = re.sub(r"\s+", " ", m.text)[:300]
            lines.append(f"[{i}] From: {m.sender_name} <{m.sender}> | Subject: {m.subject} | {snippet}")
        data = self._call(JUNK_SYSTEM.format(owner=self.s.owner_name), "\n".join(lines), 3000)
        out = {}
        for d in data.get("decisions", []) or []:
            try:
                out[int(d["i"])] = d.get("label", "keep")
            except (KeyError, TypeError, ValueError):
                continue
        return out

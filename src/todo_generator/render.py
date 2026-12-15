"""Fill the dark-mode brief template with one day's content.

    python3 -m todo_generator render < brief.json

Writes data/briefs/brief-YYYY-MM-DD.html (and .json) plus data/briefs/latest.html.
The JSON shape is documented in skills/daily-brief/SKILL.md; every key is optional.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

TEMPLATE = Path(__file__).with_name("templates") / "brief.html"


def render_html(data: dict) -> str:
    payload = json.dumps(data, ensure_ascii=False)
    # keep the JSON from closing the <script> tag or opening a comment
    payload = payload.replace("</", "<\\/").replace("<!--", "<\\!--")
    return TEMPLATE.read_text(encoding="utf-8").replace("__BRIEF_DATA__", payload)


def write_brief(data: dict, briefs_dir: Path) -> Path:
    briefs_dir.mkdir(parents=True, exist_ok=True)
    day = str(data.get("day") or datetime.now().strftime("%Y-%m-%d"))
    data.setdefault("generated_at", datetime.now().strftime("%a %b %-d, %-I:%M %p"))
    html = render_html(data)
    out = briefs_dir / f"brief-{day}.html"
    out.write_text(html, encoding="utf-8")
    (briefs_dir / f"brief-{day}.json").write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    (briefs_dir / "latest.html").write_text(html, encoding="utf-8")
    return out

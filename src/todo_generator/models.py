from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Message:
    source: str            # imessage | gmail | yahoo
    ref: str               # stable id: "imessage:<guid>" or "<account>:<Message-ID>"
    thread_key: str        # messages in one conversation share this
    sender: str            # address / phone number; "me" when sent by the user
    date: datetime
    text: str
    is_from_me: bool = False
    subject: str = ""
    sender_name: str = ""
    link: str = ""
    headers: dict = field(default_factory=dict)

    def render(self) -> str:
        who = "Me" if self.is_from_me else (self.sender_name or self.sender)
        subj = f" | Subject: {self.subject}" if self.subject else ""
        return f"[{self.date:%Y-%m-%d %H:%M}] {who}{subj}: {self.text}"

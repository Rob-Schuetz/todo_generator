"""Read new mail from Gmail and Yahoo over IMAP, and file junk away.

Both accounts sign in with an app password. Messages are fetched with
BODY.PEEK so reading them never marks them as read.
"""
from __future__ import annotations

import email
import email.policy
import email.utils
import html
import imaplib
import re
from datetime import datetime, timedelta, timezone

from ..config import MailAccount
from ..models import Message

FETCH_CHUNK = 50
MAX_BODY = 4000
UID_RE = re.compile(rb"UID (\d+)")
THRID_RE = re.compile(rb"X-GM-THRID (\d+)")
MSGID_RE = re.compile(rb"X-GM-MSGID (\d+)")
FLAGS_RE = re.compile(rb"FLAGS \(([^)]*)\)")
LIST_RE = re.compile(rb'\((?P<flags>[^)]*)\) "(?P<delim>[^"]*)" (?P<name>.+)')


def _q(folder: str) -> str:
    return '"' + folder.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<br\s*/?>|</p>|</div>", "\n", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return html.unescape(s)


def clean_body(text: str) -> str:
    """Drop quoted replies and signatures-ish tails; collapse whitespace."""
    out = []
    for line in text.splitlines():
        if line.lstrip().startswith(">"):
            continue
        if re.match(r"^\s*On .{5,200}wrote:\s*$", line):
            break
        if line.strip() in {"--", "-- "}:
            break
        out.append(line.rstrip())
    body = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    body = re.sub(r"[ \t]{2,}", " ", body)
    return body[:MAX_BODY]


def body_text(msg: email.message.EmailMessage) -> str:
    part = msg.get_body(preferencelist=("plain", "html"))
    if part is None:
        return ""
    try:
        content = part.get_content()
    except Exception:
        payload = part.get_payload(decode=True) or b""
        content = payload.decode("utf-8", errors="replace")
    if part.get_content_subtype() == "html":
        content = _strip_html(content)
    return clean_body(content)


def is_bulk(headers: dict) -> bool:
    prec = headers.get("precedence", "").lower()
    return bool(headers.get("list-unsubscribe")) or prec in {"bulk", "list", "junk"} \
        or bool(headers.get("list-id"))


NO_REPLY = re.compile(r"(no-?reply|do-?not-?reply|notifications?@|mailer-daemon)", re.I)


class MailClient:
    def __init__(self, account: MailAccount, imap_factory=imaplib.IMAP4_SSL):
        self.account = account
        self.imap = imap_factory(account.host, 993)
        self.imap.login(account.user, account.password)
        typ, caps = self.imap.capability()
        self.caps = set((caps[0] or b"").decode().upper().split()) if typ == "OK" else set()

    def close(self):
        try:
            self.imap.logout()
        except Exception:
            pass

    # --- folders -----------------------------------------------------------

    def folders(self) -> list[tuple[str, str]]:
        """(name, flags) for each folder."""
        typ, data = self.imap.list()
        out = []
        for line in data or []:
            if not isinstance(line, bytes):
                continue
            m = LIST_RE.match(line)
            if not m:
                continue
            name = m.group("name").decode("utf-8", errors="replace").strip()
            if name.startswith('"') and name.endswith('"'):
                name = name[1:-1]
            out.append((name, m.group("flags").decode()))
        return out

    def ensure_folder(self, name: str) -> None:
        if name not in {n for n, _ in self.folders()}:
            self.imap.create(_q(name))

    def sent_folder(self) -> str | None:
        for name, flags in self.folders():
            if "\\Sent" in flags:
                return name
        for guess in ("[Gmail]/Sent Mail", "Sent", "Sent Items", "Sent Messages"):
            if guess in {n for n, _ in self.folders()}:
                return guess
        return None

    # --- reading -----------------------------------------------------------

    def select(self, folder: str = "INBOX", readonly: bool = False) -> int:
        typ, _ = self.imap.select(_q(folder), readonly=readonly)
        if typ != "OK":
            raise RuntimeError(f"cannot select {folder}")
        typ, data = self.imap.response("UIDVALIDITY")
        return int(data[0]) if data and data[0] else 0

    def uid_search(self, *criteria: str) -> list[int]:
        typ, data = self.imap.uid("SEARCH", None, *criteria)
        if typ != "OK" or not data or not data[0]:
            return []
        return [int(x) for x in data[0].split()]

    def new_uids(self, cursor: str | None, backfill_days: int) -> tuple[list[int], int]:
        """UIDs newer than the cursor in INBOX, and the folder's UIDVALIDITY."""
        validity = self.select("INBOX")
        last_uid = None
        if cursor:
            v, _, u = cursor.partition(":")
            if v == str(validity):
                last_uid = int(u)
        if last_uid is None:
            since = (datetime.now() - timedelta(days=backfill_days)).strftime("%d-%b-%Y")
            uids = self.uid_search("SINCE", since)
        else:
            uids = [u for u in self.uid_search("UID", f"{last_uid + 1}:*") if u > last_uid]
        return sorted(uids), validity

    def promo_uids(self, uids: list[int]) -> set[int]:
        if not self.account.is_gmail or not uids:
            return set()
        found = self.uid_search("UID", f"{min(uids)}:{max(uids)}",
                                "X-GM-RAW", '"category:promotions OR category:social"')
        return set(found) & set(uids)

    def fetch(self, uids: list[int]) -> list[Message]:
        items = "(UID FLAGS BODY.PEEK[])"
        if self.account.is_gmail:
            items = "(UID FLAGS X-GM-THRID X-GM-MSGID BODY.PEEK[])"
        out: list[Message] = []
        for i in range(0, len(uids), FETCH_CHUNK):
            chunk = ",".join(str(u) for u in uids[i:i + FETCH_CHUNK])
            typ, data = self.imap.uid("FETCH", chunk, items)
            if typ != "OK":
                continue
            for part in data or []:
                if not isinstance(part, tuple):
                    continue
                meta, raw = part
                m = self._parse(meta, raw)
                if m:
                    out.append(m)
        return out

    def _parse(self, meta: bytes, raw: bytes) -> Message | None:
        uid_m = UID_RE.search(meta)
        if not uid_m:
            return None
        uid = int(uid_m.group(1))
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        headers = {k.lower(): str(v) for k, v in msg.items()}
        name, addr = email.utils.parseaddr(headers.get("from", ""))
        message_id = headers.get("message-id", "").strip() or f"uid-{uid}"
        try:
            date = email.utils.parsedate_to_datetime(headers.get("date", ""))
            if date.tzinfo is None:
                date = date.replace(tzinfo=timezone.utc)
        except Exception:
            date = datetime.now(timezone.utc)
        link, thread = "", ""
        if self.account.is_gmail:
            msgid = MSGID_RE.search(meta)
            thrid = THRID_RE.search(meta)
            if msgid:
                link = f"https://mail.google.com/mail/u/0/#all/{int(msgid.group(1)):x}"
            if thrid:
                thread = f"gmail:thr:{thrid.group(1).decode()}"
        if not thread:
            subj = re.sub(r"^(\s*(re|fw|fwd)\s*:\s*)+", "", headers.get("subject", ""), flags=re.I)
            thread = f"{self.account.name}:subj:{subj.lower().strip()}"
        flags = FLAGS_RE.search(meta)
        headers["_uid"] = str(uid)
        headers["_seen"] = "1" if flags and b"\\Seen" in flags.group(1) else "0"
        return Message(
            source=self.account.name,
            ref=f"{self.account.name}:{message_id}",
            thread_key=thread,
            sender=addr.lower(),
            sender_name=name,
            date=date,
            subject=headers.get("subject", ""),
            text=body_text(msg),
            link=link,
            headers=headers,
        )

    def sent_addresses(self, limit: int = 1500) -> set[str]:
        folder = self.sent_folder()
        if not folder:
            return set()
        self.select(folder, readonly=True)
        uids = self.uid_search("ALL")[-limit:]
        addrs: set[str] = set()
        for i in range(0, len(uids), 200):
            chunk = ",".join(str(u) for u in uids[i:i + 200])
            typ, data = self.imap.uid("FETCH", chunk, "(BODY.PEEK[HEADER.FIELDS (TO CC)])")
            for part in data or []:
                if isinstance(part, tuple):
                    hdr = email.message_from_bytes(part[1], policy=email.policy.default)
                    for _, a in email.utils.getaddresses(hdr.get_all("to", []) + hdr.get_all("cc", [])):
                        if a:
                            addrs.add(a.lower())
        return addrs

    # --- moving ------------------------------------------------------------

    def move(self, uids: list[int], dest: str, mark_read: bool = True) -> None:
        """Move UIDs from the selected folder to `dest` (marking them read first)."""
        if not uids:
            return
        uid_set = ",".join(str(u) for u in uids)
        if mark_read:
            self.imap.uid("STORE", uid_set, "+FLAGS", "(\\Seen)")
        if "MOVE" in self.caps:
            typ, _ = self.imap.uid("MOVE", uid_set, _q(dest))
            if typ == "OK":
                return
        typ, _ = self.imap.uid("COPY", uid_set, _q(dest))
        if typ != "OK":
            raise RuntimeError(f"copy to {dest} failed")
        self.imap.uid("STORE", uid_set, "+FLAGS", "(\\Deleted)")
        if "UIDPLUS" in self.caps:
            self.imap.uid("EXPUNGE", uid_set)
        else:
            self.imap.expunge()

    def move_message_ids(self, message_ids: list[str], dest: str) -> int:
        """Find messages in INBOX by Message-ID, mark read and move them to `dest`."""
        self.ensure_folder(dest)
        self.select("INBOX")
        uids = []
        for mid in message_ids:
            if mid:
                uids += self.uid_search("HEADER", "Message-ID", f'"{mid}"')
        self.move(uids, dest, mark_read=True)
        return len(uids)

    def restore(self, message_ids: list[str], junk_folder: str) -> int:
        """Move messages (by Message-ID) from the junk folder back to INBOX."""
        self.select(junk_folder)
        uids = []
        for mid in message_ids:
            uids += self.uid_search("HEADER", "Message-ID", f'"{mid}"')
        self.move(uids, "INBOX", mark_read=False)
        return len(uids)

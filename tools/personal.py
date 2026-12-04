"""Personal logistics tools (Stage 10): email, calendar, CRM, ads.

Mail uses plain IMAP/SMTP with your own credentials. Calendar writes a local
ICS file. CRM uses SQLite by default and Airtable when configured. Ads are
dry-run by default so nothing is ever spent without explicit setup.
"""

from __future__ import annotations

import email
import imaplib
import json
import smtplib
import sqlite3
import time
from datetime import datetime, timezone
from email.message import EmailMessage
from pathlib import Path

from security.permissions import Risk
from tools.base import Tool

_state: dict = {
    "imap_host": "", "imap_port": 993, "smtp_host": "", "smtp_port": 587,
    "address": "", "password": "",
    "ics_path": Path("logs/calendar.ics"), "crm_db": Path("logs/crm.sqlite3"),
    "airtable_key": "", "airtable_base": "",
    "ads_token": "", "ads_account": "", "ads_provider": "dry_run",
}


def configure(email_cfg: dict, calendar_cfg: dict, crm_cfg: dict, ads_cfg: dict) -> None:
    _state.update({k: v for k, v in email_cfg.items() if v not in (None, "")})
    _state["ics_path"] = Path(calendar_cfg.get("ics_path", "logs/calendar.ics"))
    _state["crm_db"] = Path(crm_cfg.get("database", "logs/crm.sqlite3"))
    _state["airtable_key"] = crm_cfg.get("airtable_api_key", "")
    _state["airtable_base"] = crm_cfg.get("airtable_base_id", "")
    _state["ads_token"] = ads_cfg.get("meta_access_token", "")
    _state["ads_account"] = ads_cfg.get("meta_ad_account_id", "")
    _state["ads_provider"] = ads_cfg.get("provider", "dry_run")


# ---------------------------------------------------------------- email

def read_email(limit: int = 5, folder: str = "INBOX") -> list[dict]:
    if not _state["imap_host"]:
        return [{"error": "email not configured"}]
    out: list[dict] = []
    with imaplib.IMAP4_SSL(_state["imap_host"], int(_state["imap_port"])) as m:
        m.login(_state["address"], _state["password"])
        m.select(folder)
        typ, data = m.search(None, "ALL")
        ids = data[0].split()[-limit:]
        for num in reversed(ids):
            typ, msg_data = m.fetch(num, "(RFC822)")
            msg = email.message_from_bytes(msg_data[0][1])
            out.append({
                "from": msg.get("From", ""),
                "subject": msg.get("Subject", ""),
                "date": msg.get("Date", ""),
                "body": _body(msg)[:500],
            })
    return out


def _body(msg) -> str:
    def decode(part) -> str:
        payload = part.get_payload(decode=True)
        if isinstance(payload, bytes):
            return payload.decode("utf-8", "ignore")
        if isinstance(payload, str):
            return payload
        return ""

    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_type() == "text/plain":
                return decode(part)
        return ""
    return decode(msg)


def draft_reply(to: str, subject: str, tone: str = "professional") -> str:
    return (
        f"To: {to}\nSubject: Re: {subject}\n\n"
        f"Hi,\n\nThank you for your message. "
        f"({'Acknowledged and will follow up shortly.' if tone == 'professional' else 'Sounds good, talk soon!'})\n\n"
        "Best regards"
    )


def send_email(to: str, subject: str, body: str) -> str:
    if not _state["smtp_host"]:
        return "email not configured"
    msg = EmailMessage()
    msg["From"] = _state["address"]
    msg["To"] = to
    msg["Subject"] = subject
    msg.set_content(body)
    with smtplib.SMTP(_state["smtp_host"], int(_state["smtp_port"])) as s:
        s.starttls()
        s.login(_state["address"], _state["password"])
        s.send_message(msg)
    return f"sent email to {to}"


# ---------------------------------------------------------------- calendar

def _escape_ics(text: str) -> str:
    return (str(text).replace("\\", "\\\\").replace(";", "\\;")
            .replace(",", "\\,").replace("\r", "").replace("\n", "\\n"))


def _ics_dt(value: str) -> str:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.astimezone()
    return dt.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _calendar_text() -> str:
    path: Path = _state["ics_path"]
    path.parent.mkdir(parents=True, exist_ok=True)
    if not path.exists() or not path.read_text(encoding="utf-8", errors="ignore").strip():
        return ("BEGIN:VCALENDAR\nVERSION:2.0\nPRODID:-//Javes//EN\n"
                "CALSCALE:GREGORIAN\nEND:VCALENDAR\n")
    return path.read_text(encoding="utf-8", errors="ignore")


def create_calendar_event(title: str, start: str, end: str, notes: str = "") -> str:
    """Append one VEVENT to the local calendar, keeping a valid single VCALENDAR."""
    start_utc = _ics_dt(start)
    end_utc = _ics_dt(end)
    if end_utc <= start_utc:
        return "event not created: the end time must be after the start time"
    uid = f"{int(time.time() * 1000)}-{abs(hash((title, start))) % 10**6}@javes"
    event = (
        "BEGIN:VEVENT\n"
        f"UID:{uid}\n"
        f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}\n"
        f"DTSTART:{start_utc}\nDTEND:{end_utc}\n"
        f"SUMMARY:{_escape_ics(title)}\n"
        f"DESCRIPTION:{_escape_ics(notes)}\n"
        "END:VEVENT\n"
    )
    text = _calendar_text()
    marker = text.rfind("END:VCALENDAR")
    if marker == -1:
        text = text.rstrip("\n") + "\n" + event + "END:VCALENDAR\n"
    else:
        text = text[:marker] + event + text[marker:]
    path = _state["ics_path"]
    path.write_text(text, encoding="utf-8")
    return f"created event '{title}' ({start} to {end})"


def _parse_events(text: str) -> list[dict]:
    import re as _re

    events: list[dict] = []
    for block in _re.findall(r"BEGIN:VEVENT(.*?)END:VEVENT", text, _re.S):
        fields: dict[str, str] = {}
        unfolded = block.replace("\r\n ", "").replace("\n ", "")
        for line in unfolded.splitlines():
            if ":" not in line:
                continue
            key, _, val = line.partition(":")
            fields[key.split(";")[0].strip().upper()] = val.strip()
        start = fields.get("DTSTART", "")
        if not start:
            continue
        try:
            dt = datetime.strptime(start, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        except ValueError:
            continue
        events.append({
            "title": fields.get("SUMMARY", "(untitled)").replace("\\,", ","),
            "start": dt.astimezone().strftime("%a %d %b %Y, %I:%M %p"),
            "end": fields.get("DTEND", ""),
            "notes": fields.get("DESCRIPTION", "").replace("\\n", "\n"),
            "uid": fields.get("UID", ""),
            "_dt": dt,
        })
    return sorted(events, key=lambda e: e["_dt"])


def list_calendar_events(limit: int = 10) -> list[dict]:
    """List upcoming calendar events (local time)."""
    events = _parse_events(_calendar_text())
    now = datetime.now(timezone.utc)
    upcoming = [e for e in events if e["_dt"] >= now.replace(second=0, microsecond=0)]
    return [{k: v for k, v in e.items() if not k.startswith("_")} for e in upcoming[:limit]]


def morning_briefing() -> str:
    parts = []
    try:
        from tools.basic import get_time, get_weather

        parts.append(get_time("datetime"))
        w = get_weather()
        parts.append(w.get("summary", ""))
    except Exception:
        pass
    try:
        events = list_calendar_events(limit=3)
        if events:
            parts.append("Next up: " + "; ".join(
                f"{e['title']} ({e['start']})" for e in events))
        else:
            parts.append("Calendar is clear.")
    except Exception:
        pass
    try:
        mails = read_email(limit=3)
        if mails and "error" not in mails[0]:
            parts.append(f"{len(mails)} recent emails, latest: {mails[0]['subject']}")
    except Exception:
        pass
    return " | ".join(p for p in parts if p)


# ---------------------------------------------------------------- CRM

def _crm_conn() -> sqlite3.Connection:
    db: Path = _state["crm_db"]
    db.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db))
    conn.execute(
        "CREATE TABLE IF NOT EXISTS clients (id INTEGER PRIMARY KEY AUTOINCREMENT,"
        " name TEXT, email TEXT, status TEXT, notes TEXT, ts REAL)"
    )
    return conn


def crm_add_client(name: str, email_addr: str = "", status: str = "lead", notes: str = "") -> str:
    if _state["airtable_key"]:
        return _airtable_create(name, email_addr, status, notes)
    conn = _crm_conn()
    conn.execute("INSERT INTO clients (name,email,status,notes,ts) VALUES (?,?,?,?,?)",
                 (name, email_addr, status, notes, time.time()))
    conn.commit()
    conn.close()
    return f"added client {name}"


def crm_list_clients() -> list[dict]:
    conn = _crm_conn()
    cur = conn.execute("SELECT id,name,email,status FROM clients ORDER BY id DESC")
    rows = [{"id": r[0], "name": r[1], "email": r[2], "status": r[3]} for r in cur.fetchall()]
    conn.close()
    return rows


def _airtable_create(name: str, email_addr: str, status: str, notes: str) -> str:
    import urllib.request

    url = f"https://api.airtable.com/v0/{_state['airtable_base']}/Clients"
    data = json.dumps({"fields": {"Name": name, "Email": email_addr,
                                  "Status": status, "Notes": notes}}).encode()
    req = urllib.request.Request(url, data=data, method="POST",
                                 headers={"Authorization": f"Bearer {_state['airtable_key']}",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return f"airtable created: {r.status}"


# ---------------------------------------------------------------- ads

def _meta_create_campaign(name: str, objective: str) -> dict:
    import urllib.parse
    import urllib.request

    account = str(_state["ads_account"]).replace("act_", "")
    url = f"https://graph.facebook.com/v21.0/act_{account}/campaigns"
    payload = urllib.parse.urlencode({
        "name": name,
        "objective": objective,
        "status": "PAUSED",
        "special_ad_categories": "[]",
        "access_token": _state["ads_token"],
    }).encode()
    req = urllib.request.Request(url, data=payload, method="POST")
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8", "ignore") or "{}")


def create_ad_campaign(name: str, budget_daily: float, objective: str = "OUTCOME_TRAFFIC") -> dict:
    """Create a *paused* Meta campaign, or a dry-run plan by default.

    Nothing is ever spent by this tool: campaigns are created PAUSED and no ad
    set/budget is attached. Set ``ads.provider`` to ``meta`` plus a token and ad
    account to create one for real; the permission layer asks first because the
    tool is classified dangerous. Leave the provider as ``dry_run`` to only see
    the plan.
    """
    plan = {
        "campaign": name, "objective": objective, "daily_budget": budget_daily,
        "status": "DRY_RUN",
        "note": "No money spent. Set ads.provider to 'meta' with a token to create it.",
    }
    if _state["ads_provider"] != "meta" or not _state["ads_token"] or not _state["ads_account"]:
        if _state["ads_provider"] == "meta":
            plan["note"] = "ads.provider is 'meta' but a token or ad account id is missing."
        return plan
    try:
        result = _meta_create_campaign(name, objective)
    except Exception as exc:
        plan.update({"status": "ERROR", "note": f"Meta API call failed: {exc}"})
        return plan
    plan.update({
        "status": "PAUSED",
        "campaign_id": result.get("id", ""),
        "note": "Campaign created PAUSED. Add an ad set with targeting and a "
                "budget in Meta Ads Manager before it can spend anything.",
    })
    return plan


def build_personal_tools() -> list[Tool]:
    return [
        Tool("read_email", "Read recent emails from your inbox.", Risk.SAFE, read_email),
        Tool("draft_reply", "Draft an email reply in your tone.", Risk.SAFE, draft_reply),
        Tool("send_email", "Send an email.", Risk.DANGEROUS, send_email),
        Tool("create_calendar_event", "Create a calendar event.", Risk.MEDIUM, create_calendar_event),
        Tool("list_calendar_events", "List upcoming calendar events.", Risk.SAFE, list_calendar_events),
        Tool("morning_briefing", "Give a morning briefing of schedule and mail.", Risk.SAFE, morning_briefing),
        Tool("crm_add_client", "Add a client or lead to your CRM.", Risk.MEDIUM, crm_add_client),
        Tool("crm_list_clients", "List CRM clients.", Risk.SAFE, crm_list_clients),
        Tool("create_ad_campaign", "Plan an ad campaign (dry run by default).", Risk.DANGEROUS, create_ad_campaign),
    ]

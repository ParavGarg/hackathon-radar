"""Stage 7 (exports): CSV, JSON, iCalendar (.ics) and a short shareable digest."""

from __future__ import annotations

import csv
import io
import json
from datetime import datetime, timedelta, timezone

from .config import IST
from .models import NOT_STATED, INTEREST_TAGS, Event, ScanResult
from .normalize import parse_date

CSV_FIELDS = [
    "event_name", "organiser", "type", "start_date", "end_date", "registration_deadline", "days_remaining",
    "mode", "venue", "region", "eligibility_label", "eligibility_reason", "eligibility_text", "team_size", "fee",
    "prize_pool", "themes", "event_url", "registration_url", "sources", "status", "status_reason", "retrieved_at",
    "verified_at", "rank_score", "rank_rationale", "notes",
]


def to_csv(events: list[Event]) -> str:
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=CSV_FIELDS, extrasaction="ignore")
    writer.writeheader()
    for ev in events:
        row = ev.model_dump()
        row["themes"] = "; ".join(ev.themes)
        row["sources"] = " ".join(f"{s.source}:{s.url}" for s in ev.sources)
        row["notes"] = " ".join(ev.notes)
        writer.writerow(row)
    return buf.getvalue()


def to_json(result: ScanResult) -> str:
    return json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False)


# ------------------------------------------------------------------ iCalendar (RFC 5545)

def _esc(text: str) -> str:
    return text.replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _fold(line: str) -> str:
    out, raw = [], line.encode("utf-8")
    while len(raw) > 75:
        cut = 75
        while (raw[cut] & 0xC0) == 0x80:  # don't split a UTF-8 character
            cut -= 1
        out.append(raw[:cut].decode("utf-8"))
        raw = b" " + raw[cut:]
    out.append(raw.decode("utf-8"))
    return "\r\n".join(out)


def _dt_lines(prefix: str, value: str, now: datetime, *, end_of_range: bool = False) -> str | None:
    d = parse_date(value, now)
    if not d:
        return None
    if d.has_time:
        return f"{prefix}:{d.dt.astimezone(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    day = d.dt.date() + (timedelta(days=1) if end_of_range else timedelta())
    return f"{prefix};VALUE=DATE:{day.strftime('%Y%m%d')}"


def to_ics(events: list[Event], now: datetime | None = None) -> str:
    now = now or datetime.now(IST)
    stamp = now.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    lines = ["BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Hackathon Radar//EN", "CALSCALE:GREGORIAN",
             "METHOD:PUBLISH", "X-WR-CALNAME:Hackathon Radar"]
    for ev in events:
        link = ev.registration_url or ev.event_url or ""
        desc = (f"Status: {ev.status} ({ev.status_reason})\nEligibility: {ev.eligibility_label} - {ev.eligibility_reason}\n"
                f"Mode: {ev.mode}  Prize: {ev.prize_pool}\nRegister: {link}\nRetrieved: {ev.retrieved_at}. "
                f"Confirm on the official page before acting.")
        if ev.start_date:
            start = _dt_lines("DTSTART", ev.start_date, now)
            end = _dt_lines("DTEND", ev.end_date or ev.start_date, now, end_of_range=True)
            if start:
                lines += ["BEGIN:VEVENT", f"UID:{ev.id}-event@hackathon-radar", f"DTSTAMP:{stamp}", start]
                if end and end.split(":")[0].endswith("DATE") == start.split(":")[0].endswith("DATE"):
                    lines.append(end)
                lines += [_fold(f"SUMMARY:{_esc(ev.event_name)}"), _fold(f"DESCRIPTION:{_esc(desc)}")]
                if link:
                    lines.append(_fold(f"URL:{link}"))
                if ev.venue != NOT_STATED:
                    lines.append(_fold(f"LOCATION:{_esc(ev.venue)}"))
                lines.append("END:VEVENT")
        if ev.registration_deadline != NOT_STATED:
            dl = _dt_lines("DTSTART", ev.registration_deadline, now)
            if dl:
                lines += ["BEGIN:VEVENT", f"UID:{ev.id}-deadline@hackathon-radar", f"DTSTAMP:{stamp}", dl,
                          _fold(f"SUMMARY:{_esc('Registration closes: ' + ev.event_name)}"),
                          _fold(f"DESCRIPTION:{_esc(desc)}")]
                if link:
                    lines.append(_fold(f"URL:{link}"))
                lines += ["BEGIN:VALARM", "ACTION:DISPLAY", "TRIGGER:-P1D",
                          _fold(f"DESCRIPTION:{_esc('Registration closes tomorrow: ' + ev.event_name)}"),
                          "END:VALARM", "END:VEVENT"]
    lines.append("END:VCALENDAR")
    return "\r\n".join(lines) + "\r\n"


# ------------------------------------------------------------------ digest

def digest(result: ScanResult, limit: int = 10) -> str:
    req = result.request
    picks = [e for e in result.events if e.status == "open" and e.eligibility_label != "not_eligible"][:limit]
    head = (f"📡 Hackathon Radar: top picks for {', '.join(INTEREST_TAGS[t] for t in req.interests)} "
            f"(next {req.window_days} days, scanned {result.started_at[:16].replace('T', ' ')} IST)")
    lines = [head, ""]
    if not picks:
        lines.append("No open events that you are eligible for were found in this window.")
    for i, ev in enumerate(picks, 1):
        when = ev.start_date[:10] if ev.start_date else "dates not stated"
        dl = (f"registration closes in {ev.days_remaining} day(s)" if ev.days_remaining is not None
              else "deadline not stated")
        lines.append(f"{i}. {ev.event_name} ({ev.mode}, {when}): {dl}")
        lines.append(f"   {ev.eligibility_label.replace('_', ' ')} · prize: {ev.prize_pool}")
        lines.append(f"   {ev.registration_url or ev.event_url}")
    lines += ["", "Details are time-stamped; confirm on the official page before registering."]
    return "\n".join(lines)

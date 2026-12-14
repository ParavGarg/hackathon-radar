"""Read event fields out of page text returned by TinyFetch (markdown).

These are deliberately conservative pattern readers: they only pick up a value when the page
labels it ("Registration closes: ...", "Team size: ...", an "Eligibility" heading, ...).
Anything they cannot find stays empty and is shown as "not stated".
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

_LINES_SPLIT = re.compile(r"\r?\n")
_MD_LINK = re.compile(r"\[([^\]]*)\]\(([^)\s]+)[^)]*\)")
_MD_NOISE = re.compile(r"[*_`>#]+")


def _plain(line: str) -> str:
    line = _MD_LINK.sub(r"\1", line)
    line = _MD_NOISE.sub(" ", line)
    return re.sub(r"\s+", " ", line).strip(" -•|")


def _lines(text: str) -> list[str]:
    return [p for p in (_plain(l) for l in _LINES_SPLIT.split(text or "")) if p]


def _first_match(lines: list[str], pattern: re.Pattern[str], group: int = 1, max_len: int = 120) -> str | None:
    for line in lines:
        m = pattern.search(line)
        if m:
            value = m.group(group).strip(" :–-|")
            if value:
                return value[:max_len]
    return None


_DEADLINE_RES = [
    re.compile(r"(?:registrations?|applications?|apply|submissions?)\s*(?:will\s+)?(?:closes|closing|close|deadline|end date|ends|end|due|last date)\s*(?:on|by|at)?\s*[:\-–]?\s*(.{4,70})", re.I),
    re.compile(r"(?:last date(?: to (?:register|apply))?|registration deadline|application deadline|deadline)\s*(?:is|on|:|-|–)?\s*(.{4,70})", re.I),
    re.compile(r"register (?:by|before)\s+(.{4,60})", re.I),
]
_DATES_RES = [
    re.compile(r"(?:event dates?|hackathon dates?|dates?|when|schedule|happening on|runs? from|starts? on|event date)\s*[:\-–]\s*(.{4,80})", re.I),
    re.compile(r"(?:from)\s+(.{3,30}\s(?:to|-|–)\s.{3,30})", re.I),
]
_MODE_RE = re.compile(r"(?:mode|format|type of event|event type|location type)\s*[:\-–]\s*(.{3,60})", re.I)
_MODE_PHRASE_RE = re.compile(r"\b((?:online|virtual|in[- ]person|offline|hybrid|on[- ]?site)\s+(?:event|hackathon|mode|format|meetup|competition)|(?:hosted|held|conducted|happening)\s+(?:online|virtually|offline|in[- ]person)|(?:on|via)\s+(?:zoom|google meet|discord|teams))\b", re.I)
_VENUE_RE = re.compile(r"(?:venue|location|where|address|city)\s*[:\-–]\s*(.{3,120})", re.I)
_ORG_RE = re.compile(r"(?:organi[sz]ed by|hosted by|presented by|organi[sz]er)\s*[:\-–]?\s*(.{3,80})", re.I)
_TEAM_RE = re.compile(r"(team size\s*[:\-–]?\s*.{1,60}|teams? of\s+.{1,40}|(?:up to|upto|maximum of|max\.?|min(?:imum)?(?: of)?)\s+\w+\s+(?:members|participants)[^.]{0,30}|(?:\d|one|two|three|four|five|six)\s*(?:-|–|to)\s*(?:\d|two|three|four|five|six)\s+(?:members|participants)[^.]{0,30})", re.I)
_FEE_RE = re.compile(r"((?:registration|entry|participation)\s+fee[^.\n]{0,60}|(?:free|no)\s+(?:registration|entry|participation)(?:\s+fee)?[^.\n]{0,30}|(?:it'?s|is|completely|totally)\s+free(?: of cost)?(?: to (?:participate|register|attend))?)", re.I)
_PRIZE_RE = re.compile(r"((?:prize pool|prizes? worth|total prizes?|cash prize|prize money|rewards? worth|win)[^.\n]{0,80}(?:₹|rs\.?|inr|\$|usd|€|£)\s*\d[\d,]*(?:\.\d+)?\s*(?:k|lakhs?|l|cr|m)?\b[^.\n]{0,20}|(?:₹|rs\.?|inr|\$|usd)\s*\d[\d,]*(?:\.\d+)?\s*(?:k|lakhs?|l|cr|m)?\b\s*(?:\+\s*)?(?:in\s+)?(?:prizes?|prize pool|cash prizes?|worth of prizes))", re.I)
_ELIG_HEAD_RE = re.compile(r"^(?:eligibility(?: criteria)?|who can (?:participate|apply|join|register)|participation criteria|who should (?:apply|participate))\b\s*[:\-–]?\s*(.*)$", re.I)
_ELIG_SENT_RE = re.compile(r"([^.\n]{0,120}\b(?:open to|eligible|eligibility|only for|exclusively for|restricted to|students (?:of|from)|must be (?:a|an|currently)|currently enrolled|who can participate)\b[^.\n]{0,160})", re.I)
_THEME_HEAD_RE = re.compile(r"^(?:themes?|tracks?|domains?|problem statements?|categories)\s*[:\-–]?\s*(.*)$", re.I)
_REG_LINK_RE = re.compile(r"(register|registration|apply|signup|sign-up|forms\.gle|docs\.google\.com/forms|rsvp|tickets?)", re.I)

CLOSED_MARKERS = re.compile(
    r"\b(registrations? (?:is |are |has |have )?(?:now )?closed|registration has ended|applications? (?:are |is )?(?:now )?closed|"
    r"no longer accepting|event has ended|this event has (?:ended|passed)|event (?:is )?over|hackathon has ended|"
    r"submissions? closed|ended on|past event|sold out|waitlist only)\b",
    re.I,
)
CANCELLED_MARKERS = re.compile(r"\b(event (?:has been |is )?cancell?ed|cancell?ed event|this event (?:has been |was )?cancell?ed|postponed)\b", re.I)
OPEN_MARKERS = re.compile(
    r"\b(register now|apply now|registrations? (?:are |is )?(?:now )?open|apply (?:with|on) devfolio|register here|"
    r"applications? (?:are |is )?open|rsvp|get tickets|join waitlist|request to join|register for (?:the )?event|registration open)\b",
    re.I,
)


def extract_fields(text: str, *, title: str | None = None, links: list[str] | None = None, page_url: str = "") -> dict:
    """Return the fields that the page explicitly states. Missing fields are absent / None."""
    lines = _lines(text)
    out: dict = {}

    if title:
        name = re.split(r"\s[|·–—-]\s", title)[0].strip()
        if 3 <= len(name) <= 120:
            out["name"] = name

    for rx in _DEADLINE_RES:
        v = _first_match(lines, rx)
        if v and re.search(r"\d", v):
            out["deadline_text"] = v
            break
    for rx in _DATES_RES:
        v = _first_match(lines, rx)
        if v and re.search(r"\d", v):
            out["dates_text"] = v
            break

    out["mode_text"] = _first_match(lines, _MODE_RE) or _first_match(lines, _MODE_PHRASE_RE)
    out["location_text"] = _first_match(lines, _VENUE_RE)
    out["organiser"] = _first_match(lines, _ORG_RE, max_len=80)
    out["team_size_text"] = _first_match(lines, _TEAM_RE, max_len=80)
    out["fee_text"] = _first_match(lines, _FEE_RE, max_len=100)
    out["prize_text"] = _first_match(lines, _PRIZE_RE, max_len=140)

    # Eligibility: text under an "Eligibility" heading, else the first sentence that states a rule.
    elig = None
    for i, line in enumerate(lines):
        m = _ELIG_HEAD_RE.match(line)
        if m:
            parts = [m.group(1)] if m.group(1) else []
            for nxt in lines[i + 1 : i + 6]:
                if len(nxt) < 4 or _THEME_HEAD_RE.match(nxt) or re.match(r"^(prizes?|rules|timeline|faq|schedule|about)\b", nxt, re.I):
                    break
                parts.append(nxt)
            elig = " ".join(parts).strip()[:400] or None
            if elig:
                break
    if not elig:
        sents = [m.group(1).strip() for line in lines for m in _ELIG_SENT_RE.finditer(line)]
        if sents:
            elig = " ".join(dict.fromkeys(sents))[:400]
    out["eligibility_text"] = elig

    themes: list[str] = []
    for i, line in enumerate(lines):
        m = _THEME_HEAD_RE.match(line)
        if m:
            if m.group(1):
                themes.extend(t.strip() for t in re.split(r",|/|;", m.group(1)) if 2 < len(t.strip()) < 60)
            for nxt in lines[i + 1 : i + 10]:
                if len(nxt) > 70 or re.match(r"^(prizes?|eligibility|rules|timeline|faq|schedule)\b", nxt, re.I):
                    break
                themes.append(nxt)
            break
    out["themes"] = list(dict.fromkeys(themes))[:8]

    out["registration_url"] = pick_registration_link(links or [], page_url)
    closed = CLOSED_MARKERS.search(text or "")
    cancelled = CANCELLED_MARKERS.search(text or "")
    opened = OPEN_MARKERS.search(text or "")
    out["status_text"] = (cancelled or closed or opened).group(0) if (cancelled or closed or opened) else None
    return {k: v for k, v in out.items() if v not in (None, "", [])}


def pick_registration_link(links: list[str], page_url: str) -> str | None:
    page_host = urlparse(page_url).netloc
    best = None
    for link in links:
        if not link.startswith("http"):
            continue
        if _REG_LINK_RE.search(link):
            host = urlparse(link).netloc
            # Prefer a link on the event's own site; accept well-known form / ticket hosts.
            if host == page_host:
                return link
            best = best or link
    return best


def looks_like_event_page(text: str, title: str | None) -> bool:
    blob = f"{title or ''}\n{(text or '')[:4000]}".lower()
    return bool(re.search(r"hackathon|ideathon|codeathon|buildathon|datathon|devfest|tech fest|techfest|coding contest|ctf", blob))

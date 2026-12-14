"""Stage 4 (cont.): turn raw listings into canonical events and merge cross-listed duplicates."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlparse, urlunparse

from rapidfuzz import fuzz

from .models import NOT_STATED, Event, RawEvent, SourceLink
from .normalize import (
    ParsedDate,
    canonical_name,
    classify_type,
    interest_tags,
    normalise_fee,
    normalise_mode,
    normalise_region,
    parse_date,
    parse_date_range,
    parse_prize_inr,
    parse_team_size,
)

NAME_MATCH = 88          # token-set similarity needed to call two names the same event
ORGANISER_MATCH = 80
MAX_DATE_GAP_DAYS = 3    # cross-listings sometimes differ by a day or two (time zones, typos)


def norm_url(url: str | None) -> str | None:
    if not url:
        return None
    p = urlparse(url.strip())
    if not p.netloc:
        return None
    host = p.netloc.lower().removeprefix("www.")
    path = p.path.rstrip("/").lower()
    return urlunparse(("https", host, path, "", "", ""))


@dataclass
class _Parsed:
    raw: RawEvent
    canon: str
    start: ParsedDate | None
    end: ParsedDate | None
    deadline: ParsedDate | None
    urls: set[str]


def _parse(raw: RawEvent, now: datetime) -> _Parsed:
    start, end = parse_date_range(raw.start_text, now)
    if raw.end_text:
        end = parse_date(raw.end_text, now) or end
    deadline = parse_date(raw.deadline_text, now)
    urls = {u for u in (norm_url(raw.event_url), norm_url(raw.registration_url)) if u}
    return _Parsed(raw, canonical_name(raw.name), start, end, deadline, urls)


def same_event(a: _Parsed, b: _Parsed) -> bool:
    if a.urls & b.urls:
        return True
    if not a.canon or not b.canon:
        return False
    if fuzz.token_set_ratio(a.canon, b.canon) < NAME_MATCH:
        return False
    # Short generic names ("devfest", "hackathon") need extra evidence.
    if min(len(a.canon), len(b.canon)) < 6 and fuzz.ratio(a.canon, b.canon) < 95:
        return False
    if a.start and b.start:
        return abs((a.start.dt.date() - b.start.dt.date()).days) <= MAX_DATE_GAP_DAYS
    org_a, org_b = (a.raw.organiser or "").lower(), (b.raw.organiser or "").lower()
    if org_a and org_b:
        return fuzz.token_set_ratio(org_a, org_b) >= ORGANISER_MATCH
    # No dates and no organiser on one side: only merge near-identical names.
    return fuzz.ratio(a.canon, b.canon) >= 95


def _completeness(p: _Parsed) -> int:
    r = p.raw
    fields = [r.start_text, r.deadline_text, r.eligibility_text, r.registration_url, r.prize_text, r.team_size_text, r.organiser, r.mode_text]
    return sum(1 for f in fields if f) + (3 if r.detail_read_by else 0)


def _first(values):
    for v in values:
        if v:
            return v
    return None


def merge_group(group: list[_Parsed]) -> Event:
    group = sorted(group, key=_completeness, reverse=True)
    raws = [p.raw for p in group]
    best = group[0]
    start = _first(p.start for p in group)
    end = _first(p.end for p in group if p.start == start) or _first(p.end for p in group)
    deadline = _first(p.deadline for p in group)
    notes: list[str] = []

    starts = {p.raw.source: p.start.dt.date().isoformat() for p in group if p.start}
    if len(set(starts.values())) > 1:
        notes.append("Sources disagree on the start date: " + ", ".join(f"{s} says {d}" for s, d in starts.items()))
    tz_note = _first(p.start.source_tz for p in group if p.start and p.start.source_tz)
    if tz_note:
        notes.append(f"Times converted to IST from {tz_note}.")

    name = best.raw.name
    organiser = _first(r.organiser for r in raws)
    mode = normalise_mode(_first(r.mode_text for r in raws), _first(r.location_text for r in raws))
    location = _first(r.location_text for r in raws)
    themes = list(dict.fromkeys(t for r in raws for t in r.themes))[:10]
    description = _first(r.description for r in raws) or ""
    eligibility = _first(r.eligibility_text for r in raws)
    team_text = _first(r.team_size_text for r in raws)
    t_min, t_max = parse_team_size(team_text)
    prize_text = _first(r.prize_text for r in raws)
    reg_url = _first(r.registration_url for r in raws)
    event_url = best.raw.event_url or _first(r.event_url for r in raws)

    links: list[SourceLink] = []
    seen = set()
    for r in raws:
        url = r.event_url or r.found_on
        key = (r.source, norm_url(url))
        if key not in seen:
            seen.add(key)
            links.append(SourceLink(source=r.source, url=url))

    end_value = end.iso() if end else None
    if start and end and end.dt < start.dt:
        end_value = None
        notes.append("Source end date is before the start date; end date ignored.")

    ident = hashlib.sha1(f"{canonical_name(name)}|{start.iso() if start else ''}|{norm_url(event_url) or ''}".encode()).hexdigest()[:12]
    retrieved = min(r.retrieved_at for r in raws)
    return Event(
        id=ident,
        event_name=name,
        organiser=organiser or NOT_STATED,
        type=classify_type(name, " ".join(themes), description[:500]),  # type: ignore[arg-type]
        start_date=start.iso() if start else None,
        end_date=end_value,
        registration_deadline=deadline.iso() if deadline else NOT_STATED,
        mode=mode,  # type: ignore[arg-type]
        venue=(location or NOT_STATED)[:160],
        region=normalise_region(mode, location),
        eligibility_text=eligibility or NOT_STATED,
        team_size=team_text or NOT_STATED,
        fee=normalise_fee(_first(r.fee_text for r in raws)),
        prize_pool=prize_text or NOT_STATED,
        themes=themes,
        interest_tags=interest_tags(name, " ".join(themes), description[:1500]),
        event_url=event_url,
        registration_url=reg_url,
        sources=links,
        retrieved_at=retrieved.isoformat(timespec="seconds"),
        notes=notes,
        prize_inr_estimate=parse_prize_inr(prize_text),
        team_min=t_min,
        team_max=t_max,
        status_hint=" | ".join(dict.fromkeys(r.status_text for r in raws if r.status_text)) or None,
    )


def dedupe(raws: list[RawEvent], now: datetime) -> tuple[list[Event], int]:
    """Cluster cross-listed events (union-find) and merge each cluster. Returns (events, duplicates_merged)."""
    parsed = [_parse(r, now) for r in raws]
    parent = list(range(len(parsed)))

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i in range(len(parsed)):
        for j in range(i + 1, len(parsed)):
            if find(i) != find(j) and same_event(parsed[i], parsed[j]):
                parent[find(j)] = find(i)
    groups: dict[int, list[_Parsed]] = {}
    for i, p in enumerate(parsed):
        groups.setdefault(find(i), []).append(p)
    events = [merge_group(g) for g in groups.values()]
    return events, len(parsed) - len(events)

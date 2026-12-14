"""Stage 5b: score every event 0-100 for this student and explain the score.

  interest match   up to 40   themes / name / description vs. the chosen interests
  deadline urgency up to 25   fewer days left = act sooner
  prize pool       up to 15   larger stated prizes score higher ("not stated" is neutral-low)
  effort / fit     up to 10   mode and location vs. preference, duration, fee
  eligibility      up to 10   eligible > likely eligible > unclear > not eligible
"""

from __future__ import annotations

from datetime import datetime

from .models import INTEREST_TAGS, NOT_STATED, Event, SearchRequest
from .normalize import parse_date

_ELIG_POINTS = {"eligible": 10, "likely_eligible": 7, "unclear": 4, "not_eligible": 0}
_STATUS_ORDER = {"open": 0, "unverified": 1, "closed": 2, "cancelled": 3}


def _interest(ev: Event, req: SearchRequest) -> tuple[float, str]:
    matched = [t for t in req.interests if t in ev.interest_tags]
    if matched:
        pts = min(40, 28 + 6 * (len(matched) - 1))
        return pts, "matches " + ", ".join(INTEREST_TAGS[t] for t in matched)
    if "open" in ev.interest_tags:
        return 15, "open theme, so any idea fits"
    if not ev.interest_tags:
        return 8, "themes not stated"
    return 0, "themes outside your interests (" + ", ".join(INTEREST_TAGS[t] for t in ev.interest_tags[:2]) + ")"


def _urgency(ev: Event, now: datetime) -> tuple[float, str]:
    days = ev.days_remaining
    label = "registration closes"
    if days is None and ev.start_date:
        start = parse_date(ev.start_date, now)
        if start:
            days = (start.dt.date() - now.date()).days
            label = "starts"
    if days is None:
        return 5, "no deadline stated"
    for limit, pts in ((3, 25), (7, 22), (14, 18), (30, 12), (60, 8)):
        if days <= limit:
            break
    else:
        pts = 4
    when = "today" if days == 0 else f"in {days} day{'s' if days != 1 else ''}"
    return pts, f"{label} {when}"


def _prize(ev: Event) -> tuple[float, str]:
    inr = ev.prize_inr_estimate
    if inr is None:
        return 3, "prize not stated"
    for floor, pts in ((1_000_000, 15), (200_000, 12), (50_000, 9), (10_000, 6)):
        if inr >= floor:
            break
    else:
        pts = 4
    return pts, f"prizes {ev.prize_pool[:40]}"


def _effort(ev: Event, req: SearchRequest, now: datetime) -> tuple[float, str]:
    pref = req.mode
    table = {
        "any": {"online": 10, "hybrid": 8, "on-site": 6, "not stated": 5},
        "online": {"online": 10, "hybrid": 7, "on-site": 2, "not stated": 4},
        "hybrid": {"hybrid": 10, "online": 7, "on-site": 6, "not stated": 4},
        "on-site": {"on-site": 8, "hybrid": 7, "online": 4, "not stated": 4},
    }
    pts = table[pref][ev.mode]
    reasons = [ev.mode if ev.mode != "not stated" else "mode not stated"]
    if ev.mode == "on-site" and ev.region == "International / other":
        pts -= 3
        reasons.append("travel abroad")
    if req.region and ev.mode in ("on-site", "hybrid") and req.region.lower() in ev.venue.lower():
        pts += 2
        reasons.append(f"in {req.region}")
    if ev.start_date and ev.end_date:
        s, e = parse_date(ev.start_date, now), parse_date(ev.end_date, now)
        if s and e and (e.dt - s.dt).days > 3:
            pts -= 2
            reasons.append(f"{(e.dt - s.dt).days + 1}-day event")
    if ev.fee not in (NOT_STATED, "Free"):
        pts -= 2
        reasons.append("paid entry")
    return max(0, min(10, pts)), ", ".join(reasons)


def score(ev: Event, req: SearchRequest, now: datetime) -> None:
    parts = [_interest(ev, req), _urgency(ev, now), _prize(ev), _effort(ev, req, now)]
    elig = _ELIG_POINTS[ev.eligibility_label]
    total = sum(p for p, _ in parts) + elig
    ev.rank_score = round(total, 1)
    pieces = [f"{why} (+{p:g})" for p, why in parts]
    pieces.append(f"{ev.eligibility_label.replace('_', ' ')} (+{elig})")
    ev.rank_rationale = " · ".join(pieces)


def rank(events: list[Event], req: SearchRequest, now: datetime) -> list[Event]:
    for ev in events:
        score(ev, req, now)
    return sorted(
        events,
        key=lambda e: (
            _STATUS_ORDER[e.status],
            e.eligibility_label == "not_eligible",
            -e.rank_score,
            e.days_remaining if e.days_remaining is not None else 9999,
            e.event_name.lower(),
        ),
    )

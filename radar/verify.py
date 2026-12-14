"""Stage 6: confirm, at run time, that each registration link is live and registration is still open.

An event is only labelled "open" when its registration page was read successfully during this scan,
the page does not say registration is closed, and either the page invites registration or the stated
deadline is still in the future. Past and closed events are never shown as open.
"""

from __future__ import annotations

import re
from datetime import datetime

from .config import IST
from .models import NOT_STATED, Event
from .normalize import parse_date
from .page_parser import CANCELLED_MARKERS, CLOSED_MARKERS, OPEN_MARKERS
from .tinyfish_client import WebClient

_CARD_CLOSED = re.compile(r"\b(ended|closed|completed|past|expired|over|results? (?:announced|out))\b", re.I)
_CARD_CANCELLED = re.compile(r"\b(cancell?ed|postponed)\b", re.I)


def date_checks(ev: Event, now: datetime) -> tuple[str | None, str]:
    """Return ('closed', reason) if the dates alone prove registration is over, else (None, '')."""
    last_day = ev.end_date or ev.start_date
    if last_day:
        end = parse_date(last_day, now)
        if end and end.end_of_day() < now:
            return "closed", f"The event ended on {end.dt.date().isoformat()}."
    if ev.registration_deadline != NOT_STATED:
        dl = parse_date(ev.registration_deadline, now)
        if dl and dl.end_of_day() < now:
            return "closed", f"Registration closed on {dl.dt.date().isoformat()}."
    return None, ""


def days_remaining(ev: Event, now: datetime) -> int | None:
    if ev.registration_deadline == NOT_STATED:
        return None
    dl = parse_date(ev.registration_deadline, now)
    if not dl:
        return None
    return (dl.end_of_day().date() - now.astimezone(IST).date()).days


async def verify(client: WebClient, events: list[Event], now: datetime, scan_started: datetime, progress=None) -> dict[str, str]:
    """Set status / status_reason / verified_at / days_remaining on every event. Returns {url: error}."""
    targets: dict[str, str] = {}
    for ev in events:
        ev.days_remaining = days_remaining(ev, now)
        status, reason = date_checks(ev, now)
        if status:
            ev.status, ev.status_reason = status, reason  # type: ignore[assignment]
            continue
        hint = ev.status_hint or ""
        if _CARD_CANCELLED.search(hint):
            ev.status, ev.status_reason = "cancelled", f"The source shows “{hint[:80]}”."  # type: ignore[assignment]
            continue
        target = ev.registration_url or ev.event_url
        if target:
            targets[ev.id] = target

    urls = list(dict.fromkeys(targets.values()))
    errors: dict[str, str] = {}
    pages = {}
    if urls:
        got, errors = await client.fetch(urls, purpose="Check that the registration page is live and whether registration is open")
        # A page read earlier in this scan counts as verified now; anything older is read again, fresh.
        stale = [p.url for p in got if datetime.fromtimestamp(p.fetched_at, IST) < scan_started]
        pages = {p.url: p for p in got if p.url not in stale}
        if stale:
            fresh, fresh_err = await client.fetch(stale, purpose="Re-check registration page", fresh=True)
            pages.update({p.url: p for p in fresh})
            errors.update(fresh_err)
        for p in list(pages.values()):
            pages.setdefault(p.final_url, p)
    if progress:
        await progress(f"Verified {len(pages)} registration links ({len(errors)} could not be opened)")

    for ev in events:
        if ev.status != "unverified" or ev.id not in targets:
            if ev.id not in targets and ev.status == "unverified":
                ev.status_reason = ev.status_reason or "No event or registration link was found to verify."
            continue
        url = targets[ev.id]
        page = pages.get(url)
        if page is None:
            err = errors.get(url, "not returned")
            ev.status_reason = f"Registration link could not be opened at run time ({err[:120]})."
            continue
        ev.verified_at = datetime.fromtimestamp(page.fetched_at, IST).isoformat(timespec="seconds")
        text = page.text or ""
        if m := CANCELLED_MARKERS.search(text):
            ev.status, ev.status_reason = "cancelled", f"The page says “{m.group(0)}”."  # type: ignore[assignment]
            continue
        if m := CLOSED_MARKERS.search(text):
            ev.status, ev.status_reason = "closed", f"The page says “{m.group(0)}”."  # type: ignore[assignment]
            continue
        if _CARD_CLOSED.search(ev.status_hint or "") and not OPEN_MARKERS.search(text):
            ev.status, ev.status_reason = "closed", f"The listing shows “{(ev.status_hint or '')[:60]}”."  # type: ignore[assignment]
            continue
        opened = OPEN_MARKERS.search(text)
        if opened or (ev.days_remaining is not None and ev.days_remaining >= 0):
            ev.status = "open"  # type: ignore[assignment]
            why = f"page shows “{opened.group(0)}”" if opened else f"deadline {ev.registration_deadline} is still ahead"
            ev.status_reason = f"Link opened at {ev.verified_at[11:16]} IST; {why}."
            if not ev.registration_url:
                ev.registration_url = url
        else:
            ev.status_reason = "The link is live, but the page does not say whether registration is open."
    return errors

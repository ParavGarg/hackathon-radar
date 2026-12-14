"""Stages 2 and 3: discover event listings on each source and read each event's own page.

Cheapest tool first:
  * TinyAgent only where the page needs clicks, filters, scrolling or pagination (platform listings).
  * TinySearch to discover pages on the open web (college / community sites) and as a fallback.
  * TinyFetch to read event detail pages.
  * TinyAgent again only for a small, capped number of detail pages TinyFetch could not read.
"""

from __future__ import annotations

import asyncio
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urljoin, urlparse

from .config import IST, Settings
from .models import INTEREST_TAGS, RawEvent, SearchRequest
from .normalize import interest_tags
from .page_parser import extract_fields, looks_like_event_page
from .sources import Source
from .tinyfish_client import FetchedPage, TinyFishError, WebClient

_EMPTY = {"", "null", "none", "n/a", "na", "not available", "not shown", "not stated", "unknown", "-", "tba", "tbd"}

_STR = {"type": "string"}
EVENT_ITEM_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "name": {"type": "string", "description": "Event name exactly as shown"},
        "event_url": {"type": "string", "description": "Full URL of the event's own page (href of the card link)"},
        "organiser": _STR,
        "dates_text": {"type": "string", "description": "Event dates exactly as shown, including year and time zone if shown"},
        "registration_deadline_text": {"type": "string", "description": "Registration deadline exactly as shown, or empty"},
        "mode_or_location_text": {"type": "string", "description": "Online / offline / city or venue as shown"},
        "prize_text": _STR,
        "themes": {"type": "array", "items": {"type": "string"}},
        "status_text": {"type": "string", "description": "Any status label on the card, e.g. 'Open', 'Applications close in 3 days', 'Ended'"},
        "eligibility_text": _STR,
        "team_size_text": _STR,
        "fee_text": _STR,
    },
    "required": ["name", "event_url"],
}
LISTING_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "events": {"type": "array", "items": EVENT_ITEM_SCHEMA},
        "blocked_reason": {"type": "string", "description": "Empty unless a login wall, CAPTCHA or bot check stopped you"},
    },
    "required": ["events"],
}
DETAIL_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        **EVENT_ITEM_SCHEMA["properties"],
        "registration_url": {"type": "string", "description": "URL of the register / apply button, without clicking submit"},
        "venue_text": _STR,
        "blocked_reason": _STR,
    },
    "required": ["name"],
}

_RULES = (
    "Rules: copy every value exactly as it appears on the page and use an empty string when a value is not shown. "
    "Never guess or invent dates, prizes, links or eligibility. Do not log in, sign up, register, RSVP, or submit "
    "any form. If a login wall, CAPTCHA or bot check appears, stop and describe it in blocked_reason."
)


def _clean(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value if v)
    text = re.sub(r"\s+", " ", str(value)).strip()
    return None if text.lower() in _EMPTY else text


def _abs_url(url: str | None, base: str) -> str | None:
    url = _clean(url)
    if not url:
        return None
    if url.startswith("//"):
        url = "https:" + url
    if not url.startswith("http"):
        url = urljoin(base, url)
    return url if urlparse(url).netloc else None


def _items(result: dict[str, Any], key: str) -> list[dict[str, Any]]:
    """Agents sometimes wrap output; find the list of dicts under `key` wherever it is."""
    if isinstance(result.get(key), list):
        return [i for i in result[key] if isinstance(i, dict)]
    for v in result.values():
        if isinstance(v, dict):
            found = _items(v, key)
            if found:
                return found
    return []


def _raw_from_item(item: dict[str, Any], source: Source, found_on: str, now: datetime) -> RawEvent | None:
    name = _clean(item.get("name"))
    if not name:
        return None
    dates = _clean(item.get("dates_text"))
    start, end = (dates, None)
    return RawEvent(
        source=source.id,
        source_kind=source.kind,
        found_on=found_on,
        name=name[:160],
        event_url=_abs_url(item.get("event_url"), found_on),
        registration_url=_abs_url(item.get("registration_url"), found_on),
        organiser=_clean(item.get("organiser")),
        start_text=start,
        end_text=end,
        deadline_text=_clean(item.get("registration_deadline_text")),
        mode_text=_clean(item.get("mode_or_location_text")),
        location_text=_clean(item.get("venue_text")) or _clean(item.get("mode_or_location_text")),
        eligibility_text=_clean(item.get("eligibility_text")),
        team_size_text=_clean(item.get("team_size_text")),
        fee_text=_clean(item.get("fee_text")),
        prize_text=_clean(item.get("prize_text")),
        themes=[t for t in (_clean(x) for x in (item.get("themes") or []) if isinstance(item.get("themes"), list)) if t][:10],
        status_text=_clean(item.get("status_text")),
        retrieved_at=now,
    )


def _interest_words(req: SearchRequest) -> list[str]:
    return [INTEREST_TAGS[t].split("/")[0].split("&")[0].strip() for t in req.interests]


def listing_goal(source: Source, req: SearchRequest, now: datetime, limit: int) -> str:
    until = (now + timedelta(days=req.window_days)).date()
    return (
        f"This page lists hackathons and tech events. {source.listing_hint} "
        f"We want events that are upcoming or currently open for registration, starting on or before {until.isoformat()} "
        f"(today is {now.date().isoformat()}). Skip events that have already ended. "
        f"Collect up to {limit} event cards; for each card return the fields in the output schema, reading them from the "
        f"card itself (do not open every event). Topics the student cares about: {', '.join(_interest_words(req))}, but "
        f"include other technical events too. {_RULES}"
    )


def _fill_month_year(template: str, req: SearchRequest, now: datetime) -> list[str]:
    month_year = now.strftime("%B %Y")
    nxt = (now.replace(day=1) + timedelta(days=32)).strftime("%B %Y")
    queries = []
    interests = _interest_words(req)[:2] if "{interest}" in template else [""]
    for interest in interests:
        for my in dict.fromkeys([month_year, nxt]):
            q = template.format(interest=interest, month_year=my, year=now.year if now.month < 11 else now.year + 1)
            queries.append(re.sub(r"\s+", " ", q).strip())
    return queries


async def _pages_to_raw(client: WebClient, urls: list[str], source: Source, purpose: str, now: datetime) -> tuple[list[RawEvent], dict[str, str]]:
    pages, errors = await client.fetch(urls, purpose=purpose)
    out = []
    for page in pages:
        if not looks_like_event_page(page.text, page.title):
            continue
        fields = extract_fields(page.text, title=page.title, links=page.links, page_url=page.final_url)
        if "name" not in fields:
            continue
        out.append(
            RawEvent(
                source=source.id,
                source_kind=source.kind,
                found_on=page.final_url,
                name=fields["name"],
                event_url=page.final_url,
                registration_url=fields.get("registration_url"),
                organiser=fields.get("organiser"),
                start_text=fields.get("dates_text"),
                deadline_text=fields.get("deadline_text"),
                mode_text=fields.get("mode_text"),
                location_text=fields.get("location_text"),
                eligibility_text=fields.get("eligibility_text"),
                team_size_text=fields.get("team_size_text"),
                fee_text=fields.get("fee_text"),
                prize_text=fields.get("prize_text"),
                themes=fields.get("themes", []),
                status_text=fields.get("status_text"),
                description=(page.text or "")[:1500],
                retrieved_at=datetime.fromtimestamp(page.fetched_at, IST),
                detail_read_by="tinyfetch",
            )
        )
    return out, errors


async def search_discovery(client: WebClient, source: Source, req: SearchRequest, now: datetime, *, queries: list[str], include_domains: tuple[str, ...] = ()) -> list[RawEvent]:
    after = (now - timedelta(days=75)).date().isoformat()
    kwargs: dict[str, Any] = {"location": "IN", "language": "en", "after_date": after,
                              "purpose": "Find pages of upcoming hackathons and tech events that Indian college students can join"}
    if include_domains:
        kwargs["include_domains"] = ",".join(include_domains)
    if source.exclude_domains:
        kwargs["exclude_domains"] = ",".join(source.exclude_domains)
    results = await asyncio.gather(*(client.search(q, **kwargs) for q in queries), return_exceptions=True)
    urls: list[str] = []
    for res in results:
        if isinstance(res, Exception):
            continue
        for hit in res:
            host = urlparse(hit.url).netloc.lower()
            if any(host == d or host.endswith("." + d) for d in source.exclude_domains):
                continue
            urls.append(hit.url)
    if all(isinstance(r, Exception) for r in results):
        raise TinyFishError(f"TinySearch failed for every query ({results[0]})")
    urls = list(dict.fromkeys(urls))[: source.max_pages]
    if not urls:
        return []
    events, _ = await _pages_to_raw(client, urls, source, "Read the event page of an upcoming hackathon or tech event", now)
    return events


async def discover_source(client: WebClient, source: Source, req: SearchRequest, settings: Settings, now: datetime) -> tuple[list[RawEvent], str, str]:
    """Return (events, method used, note). Raises TinyFishError if nothing could be read."""
    if source.strategy == "search_discovery":
        queries = [q for t in source.queries for q in _fill_month_year(t, req, now)][:8]
        events = await search_discovery(client, source, req, now, queries=queries)
        return events, "TinySearch → TinyFetch", f"{len(queries)} searches"

    limit = settings.max_events_per_source
    agent_error: TinyFishError | None = None
    events: list[RawEvent] = []
    note = ""
    try:
        result = await client.agent(url=source.url, goal=listing_goal(source, req, now, limit), output_schema=LISTING_SCHEMA, stealth=source.stealth)
        blocked = _clean(result.get("blocked_reason"))
        events = [e for e in (_raw_from_item(i, source, source.url, now) for i in _items(result, "events")[:limit]) if e]
        if blocked and not events:
            agent_error = TinyFishError(f"Blocked: {blocked}", blocked=True)
        elif blocked:
            note = f"partly blocked: {blocked}"
    except TinyFishError as exc:
        agent_error = exc
    if events:
        return events, "TinyAgent (filters + scroll)", note

    # Fallback: find this platform's event pages through TinySearch and read them with TinyFetch.
    if source.search_domains:
        queries = [f"hackathon {now.strftime('%B %Y')}", f"hackathon {(now + timedelta(days=31)).strftime('%B %Y')} India"]
        try:
            fb = await search_discovery(client, source, req, now, queries=queries, include_domains=source.search_domains)
        except TinyFishError as exc:
            fb = []
            note = f"fallback failed: {exc}"
        if fb:
            why = f"TinyAgent: {agent_error}" if agent_error else "TinyAgent returned no events"
            return fb, "TinySearch → TinyFetch (fallback)", why
    if agent_error:
        raise agent_error
    return [], "TinyAgent (filters + scroll)", note or "no upcoming events listed"


# ------------------------------------------------------------------ detail pages

def _merge_detail(ev: RawEvent, fields: dict, read_by: str) -> RawEvent:
    data = ev.model_dump()
    # Card values from the listing stay unless missing; the event's own page fills the gaps and
    # supplies the longer verbatim texts (eligibility, team size, fee, prizes).
    fill = {
        "organiser": fields.get("organiser"),
        "start_text": fields.get("dates_text"),
        "deadline_text": fields.get("deadline_text"),
        "mode_text": fields.get("mode_text"),
        "location_text": fields.get("location_text"),
        "registration_url": fields.get("registration_url"),
    }
    for key, value in fill.items():
        if value and not data.get(key):
            data[key] = value
    for key in ("eligibility_text", "team_size_text", "fee_text", "prize_text"):
        if fields.get(key):
            data[key] = fields[key]
    if fields.get("themes") and not data.get("themes"):
        data["themes"] = fields["themes"]
    if fields.get("status_text"):
        data["status_text"] = fields["status_text"]
    data["detail_read_by"] = read_by
    return RawEvent(**data)


def _incomplete(ev: RawEvent) -> bool:
    return not ev.start_text or not ev.eligibility_text


async def enrich_details(client: WebClient, events: list[RawEvent], req: SearchRequest, settings: Settings, progress=None) -> tuple[list[RawEvent], dict[str, str]]:
    """Open each event's own page with TinyFetch; use TinyAgent for a capped number of pages TinyFetch could not read."""
    need = [e for e in events if e.event_url and e.detail_read_by is None]
    urls = list(dict.fromkeys(e.event_url for e in need))
    pages: dict[str, FetchedPage] = {}
    errors: dict[str, str] = {}
    if urls:
        got, errors = await client.fetch(urls, purpose="Read hackathon / tech event details: dates, deadline, eligibility, team size, prizes")
        for p in got:
            pages[p.url] = p
            pages.setdefault(p.final_url, p)
    out: list[RawEvent] = []
    for ev in events:
        page = pages.get(ev.event_url or "")
        if page is not None and page.text.strip():
            fields = extract_fields(page.text, title=None, links=page.links, page_url=page.final_url)
            ev = _merge_detail(ev, fields, "tinyfetch")
            ev = ev.model_copy(update={"description": page.text[:1500]})
        out.append(ev)
    if progress:
        await progress(f"Read {len(pages)} event pages with TinyFetch ({len(errors)} could not be read)")

    # TinyAgent fallback, capped, for events still missing key facts; most relevant first.
    budget = settings.max_agent_detail_runs
    if budget <= 0:
        return out, errors
    wanted = set(req.interests)
    candidates = [i for i, e in enumerate(out) if e.event_url and _incomplete(e)]
    candidates.sort(key=lambda i: -len(wanted & set(interest_tags(out[i].name, " ".join(out[i].themes)))))
    chosen = candidates[:budget]
    if not chosen:
        return out, errors
    if progress:
        await progress(f"Using TinyAgent on {len(chosen)} event pages that TinyFetch could not fully read")

    async def run(i: int) -> None:
        ev = out[i]
        goal = (
            "Read this hackathon / tech event page (open tabs such as 'Overview', 'Eligibility', 'Prizes' or 'FAQ' if the "
            "details are there). Return the event name, organiser, event dates, registration deadline, mode or venue, "
            "the eligibility rules verbatim, team size, fee, prizes, themes or tracks, and the URL behind the register / "
            "apply button (do not click submit). Also copy any status such as 'Registrations closed'. " + _RULES
        )
        try:
            result = await client.agent(url=ev.event_url, goal=goal, output_schema=DETAIL_SCHEMA, stealth=False)
        except TinyFishError as exc:
            errors[ev.event_url] = str(exc)
            return
        item = result if "name" in result else (_items(result, "events") or [{}])[0]
        extra = _raw_from_item(item, Source(ev.source, ev.source, ev.source_kind, True, "agent_listing"), ev.event_url, ev.retrieved_at)
        if extra is None:
            return
        fields = {
            "organiser": extra.organiser, "dates_text": extra.start_text, "deadline_text": extra.deadline_text,
            "mode_text": extra.mode_text, "location_text": extra.location_text, "registration_url": extra.registration_url,
            "eligibility_text": extra.eligibility_text, "team_size_text": extra.team_size_text, "fee_text": extra.fee_text,
            "prize_text": extra.prize_text, "themes": extra.themes, "status_text": extra.status_text,
        }
        out[i] = _merge_detail(ev, {k: v for k, v in fields.items() if v}, "tinyagent")

    await asyncio.gather(*(run(i) for i in chosen))
    return out, errors

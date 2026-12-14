"""The seven-stage pipeline. `run_scan` is an async generator of progress messages, so the UI can
show partial results while TinyFish agents are still working (runs take ~15-60 s each).

  1 input & profile   -> models.SearchRequest (validated by pydantic)
  2 discovery         -> extract.discover_source       (TinyAgent / TinySearch)
  3 extraction        -> extract.enrich_details        (TinyFetch, capped TinyAgent fallback)
  4 normalisation     -> dedupe.dedupe                 (ISO dates in IST, fuzzy merge)
  5 enrichment, rank  -> eligibility.apply, ranking.rank
  6 verification      -> verify.verify                 (TinyFetch, at run time)
  7 presentation      -> app.py / export.py
"""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import AsyncIterator
from datetime import datetime, timedelta
from typing import Any

from . import eligibility, ranking
from .config import IST, Settings
from .dedupe import dedupe
from .extract import discover_source, enrich_details
from .models import Event, RawEvent, ScanResult, SearchRequest, SourceReport
from .normalize import parse_date
from .sources import Source, load_sources, select_sources
from .tinyfish_client import TinyFishError, WebClient
from .verify import verify


def in_window(ev: Event, req: SearchRequest, now: datetime) -> tuple[bool, str]:
    """Upcoming within the window? Events with no dates are kept (and marked) rather than dropped."""
    horizon = now + timedelta(days=req.window_days)
    start = parse_date(ev.start_date, now) if ev.start_date else None
    deadline = parse_date(ev.registration_deadline, now) if ev.registration_deadline != "not stated" else None
    if start and start.dt > horizon and not (deadline and deadline.dt <= horizon):
        return False, f"Starts {start.dt.date().isoformat()}, after the {req.window_days}-day window."
    return True, ""


def rescore(result: ScanResult, req: SearchRequest, now: datetime | None = None) -> ScanResult:
    """Re-run eligibility and ranking for a new profile / interests on events already read. No TinyFish calls."""
    now = now or datetime.now(IST)
    everything = result.events + result.excluded
    keep, out = [], []
    for ev in everything:
        if ev.status in ("closed", "cancelled"):
            out.append(ev)
            continue
        ok, why = in_window(ev, req, now)
        if ok:
            keep.append(ev)
        else:
            ev.notes = [n for n in ev.notes if not n.startswith("Outside window")] + [f"Outside window: {why}"]
            out.append(ev)
    eligibility.apply(keep + out, req.profile)
    ranked = ranking.rank(keep, req, now)
    ranking.rank(out, req, now)
    return result.model_copy(update={"request": req, "events": ranked, "excluded": out,
                                     "explanation": explain(ranked, result.sources, req)})


def explain(events: list[Event], sources: list[SourceReport], req: SearchRequest) -> str:
    open_n = sum(1 for e in events if e.status == "open")
    ok_sources = [s for s in sources if s.status == "ok"]
    msg = f"{len(events)} upcoming events from {len(ok_sources)} sources; {open_n} verified open."
    if len(events) < 15:
        failed = [s.label for s in sources if s.status in ("failed", "empty")]
        msg += (f" Fewer than 15 events: the {req.window_days}-day window and the selected sources list only these"
                + (f"; these sources returned nothing or failed: {', '.join(failed)}" if failed else "") + ".")
    return msg


async def run_scan(client: WebClient, req: SearchRequest, settings: Settings, *, now: datetime | None = None,
                   sources: list[Source] | None = None) -> AsyncIterator[dict[str, Any]]:
    now = now or datetime.now(IST)
    scan_started = datetime.now(IST)
    srcs = sources if sources is not None else select_sources(load_sources(), req.sources)
    result = ScanResult(scan_id=uuid.uuid4().hex[:12], request=req, started_at=scan_started.isoformat(timespec="seconds"))
    reports = {s.id: SourceReport(source=s.id, label=s.label, kind=s.kind) for s in srcs}
    result.sources = list(reports.values())
    yield {"type": "start", "scan_id": result.scan_id, "sources": [r.model_dump() for r in result.sources]}

    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()
    raws: list[RawEvent] = []

    async def progress(message: str) -> None:
        await queue.put({"type": "log", "message": message})

    # ---- stages 2 + 3a: each source on its own, bounded by a timeout; one failure never stops the scan
    async def one_source(src: Source) -> None:
        rep = reports[src.id]
        rep.status = "running"
        await queue.put({"type": "source", "source": rep.model_dump()})
        t0 = time.monotonic()
        try:
            found, method, note = await asyncio.wait_for(discover_source(client, src, req, settings, now), timeout=settings.source_timeout_s)
            rep.method, rep.message = method, note
            rep.events_found = len(found)
            rep.status = "ok" if found else "empty"
            raws.extend(found)
            preview = [{"name": r.name, "source": r.source, "dates": r.start_text, "url": r.event_url} for r in found]
            await queue.put({"type": "partial", "source": src.id, "events": preview})
        except asyncio.TimeoutError:
            rep.status, rep.message = "failed", f"timed out after {settings.source_timeout_s}s"
        except TinyFishError as exc:
            rep.status = "failed"
            rep.message = ("blocked (reported, not bypassed): " if exc.blocked else "") + str(exc)[:300]
        except Exception as exc:  # noqa: BLE001 - a bug in one source must not kill the scan
            rep.status, rep.message = "failed", f"{type(exc).__name__}: {exc}"[:300]
        rep.duration_s = round(time.monotonic() - t0, 1)
        await queue.put({"type": "source", "source": rep.model_dump()})

    tasks = [asyncio.create_task(one_source(s)) for s in srcs]
    done = asyncio.gather(*tasks)
    while not done.done() or not queue.empty():
        try:
            yield await asyncio.wait_for(queue.get(), timeout=0.5)
        except asyncio.TimeoutError:
            continue
    await done

    async def drain(coro):
        task = asyncio.ensure_future(coro)
        while not task.done() or not queue.empty():
            try:
                msg = await asyncio.wait_for(queue.get(), timeout=0.5)
                yield msg
            except asyncio.TimeoutError:
                continue
        yield {"type": "_result", "value": task.result()}

    # ---- stage 3b: read each event's own page
    yield {"type": "stage", "stage": "extraction", "message": f"Reading {len(raws)} event pages"}
    detailed: list[RawEvent] = raws
    async for msg in drain(enrich_details(client, raws, req, settings, progress)):
        if msg["type"] == "_result":
            detailed = msg["value"][0]
        else:
            yield msg

    # ---- stage 4: normalise + de-duplicate
    events, merged = dedupe(detailed, now)
    yield {"type": "stage", "stage": "normalisation", "message": f"{len(events)} distinct events after merging {merged} duplicates"}

    # ---- window filter, then stage 6: verify
    in_win, outside = [], []
    for ev in events:
        ok, why = in_window(ev, req, now)
        if ok:
            in_win.append(ev)
        else:
            ev.notes.append(f"Outside window: {why}")
            outside.append(ev)
    yield {"type": "stage", "stage": "verification", "message": f"Verifying {len(in_win)} registration links"}
    async for msg in drain(verify(client, in_win, now, scan_started, progress)):
        if msg["type"] != "_result":
            yield msg

    # ---- stage 5: eligibility + ranking
    upcoming = [e for e in in_win if e.status not in ("closed", "cancelled")]
    past = [e for e in in_win if e.status in ("closed", "cancelled")] + outside
    eligibility.apply(upcoming + past, req.profile)
    result.events = ranking.rank(upcoming, req, now)
    result.excluded = ranking.rank(past, req, now)
    result.finished_at = datetime.now(IST).isoformat(timespec="seconds")
    stats = client.stats.as_dict()
    stats.update({
        "raw_listings": len(raws), "duplicates_merged": merged, "events": len(result.events),
        "open": sum(1 for e in result.events if e.status == "open"),
        "excluded_closed_or_outside_window": len(result.excluded),
    })
    result.stats = stats
    result.explanation = explain(result.events, result.sources, req)
    yield {"type": "done", "result": result.model_dump(mode="json")}

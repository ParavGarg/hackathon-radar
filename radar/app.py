"""FastAPI server: the web UI plus a small JSON API.

  GET  /                          web UI
  GET  /api/meta                  interests, sources and whether a TinyFish key is configured
  POST /api/scan                  run a scan; streams progress as NDJSON (one JSON object per line)
  POST /api/scan/{id}/rescore     new interests / profile on the same events, no new TinyFish calls
  GET  /api/scan/{id}/export.csv | export.json | export.ics | digest.txt
"""

from __future__ import annotations

import json
import logging
from collections import OrderedDict
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import __version__
from .config import IST, load_settings
from .export import digest, to_csv, to_ics, to_json
from .models import INTEREST_TAGS, ScanResult, SearchRequest
from .pipeline import rescore, run_scan
from .sources import load_sources
from .tinyfish_client import TinyFishClient

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
log = logging.getLogger("radar")

STATIC = Path(__file__).resolve().parent.parent / "static"
settings = load_settings()
app = FastAPI(title="Hackathon Radar", version=__version__)
app.mount("/static", StaticFiles(directory=STATIC), name="static")

_client: TinyFishClient | None = None
SCANS: OrderedDict[str, ScanResult] = OrderedDict()  # recent scans, in memory only (no personal data on disk)
MAX_SCANS = 20


def client() -> TinyFishClient:
    global _client
    if _client is None:
        if not settings.tinyfish_api_key:
            raise HTTPException(503, "TINYFISH_API_KEY is not set. Copy .env.example to .env, add your key and restart.")
        _client = TinyFishClient(settings)
    return _client


@app.get("/")
def index() -> FileResponse:
    return FileResponse(STATIC / "index.html")


@app.get("/api/health")
def health() -> dict:
    return {"ok": True, "version": __version__, "tinyfish_key_configured": bool(settings.tinyfish_api_key)}


@app.get("/api/meta")
def meta() -> dict:
    return {
        "interests": INTEREST_TAGS,
        "sources": [{"id": s.id, "label": s.label, "kind": s.kind, "enabled": s.enabled, "strategy": s.strategy, "url": s.url}
                    for s in load_sources()],
        "tinyfish_key_configured": bool(settings.tinyfish_api_key),
        "defaults": SearchRequest().model_dump(),
    }


@app.post("/api/scan")
async def scan(req: SearchRequest) -> StreamingResponse:
    tf = client()

    async def stream():
        async for msg in run_scan(tf, req, settings):
            if msg["type"] == "done":
                result = ScanResult.model_validate(msg["result"])
                SCANS[result.scan_id] = result
                while len(SCANS) > MAX_SCANS:
                    SCANS.popitem(last=False)
            yield json.dumps(msg, ensure_ascii=False, default=str) + "\n"

    return StreamingResponse(stream(), media_type="application/x-ndjson", headers={"Cache-Control": "no-store"})


def _scan(scan_id: str) -> ScanResult:
    if scan_id not in SCANS:
        raise HTTPException(404, "Scan not found (results are kept in memory for the current session only).")
    return SCANS[scan_id]


@app.post("/api/scan/{scan_id}/rescore")
def rescore_scan(scan_id: str, req: SearchRequest) -> dict:
    updated = rescore(_scan(scan_id), req, datetime.now(IST))
    SCANS[scan_id] = updated
    return updated.model_dump(mode="json")


def _download(body: str, media: str, name: str) -> Response:
    return Response(body, media_type=media, headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/scan/{scan_id}/export.csv")
def export_csv(scan_id: str, include_excluded: bool = False) -> Response:
    r = _scan(scan_id)
    return _download(to_csv(r.events + (r.excluded if include_excluded else [])), "text/csv; charset=utf-8", f"hackathon-radar-{scan_id}.csv")


@app.get("/api/scan/{scan_id}/export.json")
def export_json(scan_id: str) -> Response:
    return _download(to_json(_scan(scan_id)), "application/json", f"hackathon-radar-{scan_id}.json")


@app.get("/api/scan/{scan_id}/export.ics")
def export_ics(scan_id: str) -> Response:
    r = _scan(scan_id)
    events = [e for e in r.events if e.eligibility_label != "not_eligible"]
    return _download(to_ics(events), "text/calendar; charset=utf-8", f"hackathon-radar-{scan_id}.ics")


@app.get("/api/scan/{scan_id}/digest.txt")
def export_digest(scan_id: str) -> PlainTextResponse:
    return PlainTextResponse(digest(_scan(scan_id)))

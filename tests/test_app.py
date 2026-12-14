import json

from fastapi.testclient import TestClient

import radar.app as app_module
from radar.pipeline import run_scan as real_run_scan
from radar.sources import Source
from test_pipeline import DEVFOLIO, web


def test_meta_and_index():
    c = TestClient(app_module.app)
    assert c.get("/").status_code == 200
    meta = c.get("/api/meta").json()
    assert "ai-ml" in meta["interests"]
    assert {"devfolio", "unstop", "luma"} <= {s["id"] for s in meta["sources"]}


def test_scan_requires_a_key(monkeypatch):
    monkeypatch.setattr(app_module, "_client", None)
    monkeypatch.setattr(app_module, "settings", app_module.settings.__class__(**{**app_module.settings.__dict__, "tinyfish_api_key": None}))
    r = TestClient(app_module.app).post("/api/scan", json={})
    assert r.status_code == 503 and "TINYFISH_API_KEY" in r.json()["detail"]


def test_invalid_input_is_rejected():
    r = TestClient(app_module.app).post("/api/scan", json={"interests": ["cooking"]})
    assert r.status_code == 422


def test_scan_stream_and_exports(monkeypatch, settings, now):
    fake = web()
    monkeypatch.setattr(app_module, "_client", fake)

    async def scan_with_test_sources(client, req, _settings):
        async for m in real_run_scan(client, req, settings, now=now, sources=[DEVFOLIO]):
            yield m

    monkeypatch.setattr(app_module, "run_scan", scan_with_test_sources)
    c = TestClient(app_module.app)
    with c.stream("POST", "/api/scan", json={"interests": ["ai-ml"]}) as r:
        lines = [json.loads(l) for l in r.iter_lines() if l]
    assert lines[0]["type"] == "start" and lines[-1]["type"] == "done"
    sid = lines[-1]["result"]["scan_id"]
    assert c.get(f"/api/scan/{sid}/export.csv").text.startswith("event_name,")
    assert c.get(f"/api/scan/{sid}/export.ics").text.startswith("BEGIN:VCALENDAR")
    assert json.loads(c.get(f"/api/scan/{sid}/export.json").text)["scan_id"] == sid
    assert "Hackathon Radar" in c.get(f"/api/scan/{sid}/digest.txt").text
    re = c.post(f"/api/scan/{sid}/rescore", json={"interests": ["web3"]})
    assert re.status_code == 200 and re.json()["request"]["interests"] == ["web3"]
    assert c.get("/api/scan/nope/export.csv").status_code == 404

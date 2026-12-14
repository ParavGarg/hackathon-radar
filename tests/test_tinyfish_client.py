"""Contract test: our wrapper drives the real `tinyfish` SDK correctly.

The SDK's HTTP layer is stubbed, so this checks request shapes, SDK-side validation, response parsing,
caching and error handling offline, without spending credits.
"""

import httpx
import pytest

from radar.tinyfish_client import TinyFishClient, TinyFishError


@pytest.fixture
def stub(monkeypatch):
    sent = []
    replies = {}

    async def fake_request(self, method, url, *, json=None, params=None, **_):
        # Stub the HTTP transport only: the SDK's validation, retries and error mapping still run.
        full = str(self.base_url).rstrip("/") + "/" + str(url).lstrip("/") if not str(url).startswith("http") else str(url)
        sent.append({"method": method, "path": full, "json": json, "params": params})
        key = next(k for k in replies if k in full)
        status, body = replies[key]
        return httpx.Response(status, json=body, request=httpx.Request(method, full))

    monkeypatch.setattr(httpx.AsyncClient, "request", fake_request)
    return sent, replies


def make(settings):
    return TinyFishClient(settings.__class__(**{**settings.__dict__, "tinyfish_api_key": "tf_test_key", "cache_ttl_s": 600}))


async def test_search_fetch_agent_contract(stub, settings):
    sent, replies = stub
    replies["search"] = (200, {"query": "q", "total_results": 1, "page": 0, "results": [
        {"position": 1, "site_name": "x.test", "snippet": "s", "title": "T", "url": "https://x.test/e"}]})
    replies["fetch"] = (200, {"results": [{"url": "https://x.test/e", "final_url": "https://x.test/e", "title": "Event",
                                           "text": "# Event\nRegister now", "format": "markdown", "links": ["https://x.test/register"]}],
                              "errors": [{"url": "https://bad.test", "error": "timeout"}]})
    replies["automation/run"] = (200, {"status": "COMPLETED", "run_id": "r1", "result": {"events": [{"name": "A", "event_url": "https://a"}]},
                                       "error": None, "num_of_steps": 7})
    c = make(settings)

    hits = await c.search("hackathon December 2026", location="IN", after_date="2026-10-01", include_domains="devfolio.co")
    assert hits[0].url == "https://x.test/e"
    assert sent[-1]["params"]["include_domains"] == "devfolio.co" and sent[-1]["params"]["location"] == "IN"

    pages, errors = await c.fetch(["https://x.test/e", "https://bad.test"], purpose="read event")
    assert pages[0].links == ["https://x.test/register"] and errors == {"https://bad.test": "timeout"}
    assert sent[-1]["json"]["format"] == "markdown" and sent[-1]["json"]["links"] is True

    out = await c.agent(url="https://devfolio.co/hackathons", goal="list", output_schema={"type": "object", "properties": {}}, stealth=True)
    body = sent[-1]["json"]
    assert out["events"][0]["name"] == "A"
    assert body["browser_profile"] == "stealth" and body["proxy_config"]["country_code"] == "IN"
    assert body["output_schema"]["type"] == "object"

    # Cached: the same calls again make no new HTTP requests.
    n = len(sent)
    await c.search("hackathon December 2026", location="IN", after_date="2026-10-01", include_domains="devfolio.co")
    await c.fetch(["https://x.test/e"], purpose="read event")
    await c.agent(url="https://devfolio.co/hackathons", goal="list", output_schema={"type": "object", "properties": {}}, stealth=True)
    assert len(sent) == n and c.stats.cache_hits == 3
    # A fresh fetch (verification) bypasses the cache.
    await c.fetch(["https://x.test/e"], purpose="verify", fresh=True)
    assert len(sent) == n + 1 and sent[-1]["json"]["ttl"] == 0


async def test_failed_agent_run_is_reported_as_blocked(stub, settings):
    _, replies = stub
    replies["automation/run"] = (200, {"status": "FAILED", "run_id": "r2", "result": None, "num_of_steps": 2,
                                       "error": {"message": "CAPTCHA challenge detected", "category": "AGENT_FAILURE"}})
    with pytest.raises(TinyFishError) as err:
        await make(settings).agent(url="https://unstop.com/hackathons", goal="g", output_schema={"type": "object"})
    assert err.value.blocked


async def test_bad_key_is_a_clear_error(stub, settings):
    _, replies = stub
    replies["search"] = (401, {"error": {"message": "invalid key"}})
    with pytest.raises(TinyFishError, match="invalid TINYFISH_API_KEY"):
        await make(settings).search("x")


def test_missing_key_refuses_to_start(settings):
    with pytest.raises(RuntimeError, match="TINYFISH_API_KEY"):
        TinyFishClient(settings)

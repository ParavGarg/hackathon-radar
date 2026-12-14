"""Test double for the TinyFish client.

Used ONLY by the test suite to check the pipeline logic offline. The app itself never imports this file
and never falls back to canned data: without a TinyFish key it refuses to scan.
"""

from __future__ import annotations

import time
from typing import Any

from radar.tinyfish_client import CallStats, FetchedPage, SearchHit, TinyFishError


class FakeWeb:
    def __init__(self, *, agent: dict[str, Any] | None = None, pages: dict[str, str] | None = None,
                 links: dict[str, list[str]] | None = None, search: dict[str, list[str]] | None = None,
                 fail_agent: set[str] | None = None, fail_fetch: set[str] | None = None):
        self.agent_results = agent or {}
        self.pages = pages or {}
        self.links = links or {}
        self.search_results = search or {}
        self.fail_agent = fail_agent or set()
        self.fail_fetch = fail_fetch or set()
        self.stats = CallStats()
        self.calls: list[tuple[str, Any]] = []

    async def search(self, query: str, **kwargs: Any) -> list[SearchHit]:
        self.stats.search += 1
        self.calls.append(("search", query, kwargs))
        domains = kwargs.get("include_domains", "")
        urls = self.search_results.get(domains or "*", [])
        return [SearchHit(title=u, url=u, snippet="", site_name=u, date=None) for u in urls]

    async def fetch(self, urls: list[str], *, purpose: str, fresh: bool = False):
        self.calls.append(("fetch", tuple(urls), fresh))
        self.stats.fetch_urls += len(urls)
        pages, errors = [], {}
        for u in urls:
            if u in self.fail_fetch or u not in self.pages:
                errors[u] = "timeout"
                continue
            text = self.pages[u]
            title = text.splitlines()[0].lstrip("# ").strip() if text else None
            pages.append(FetchedPage(url=u, final_url=u, title=title, text=text, links=self.links.get(u, []), fetched_at=time.time()))
        return pages, errors

    async def agent(self, *, url: str, goal: str, output_schema: dict[str, Any], stealth: bool = False) -> dict[str, Any]:
        self.stats.agent += 1
        self.calls.append(("agent", url, stealth))
        if url in self.fail_agent:
            raise TinyFishError(f"TinyAgent {url}: CAPTCHA shown", blocked=True)
        if url not in self.agent_results:
            raise TinyFishError(f"TinyAgent {url}: no result")
        return self.agent_results[url]

"""Thin, economical wrapper around the official TinyFish SDK.

* bounded concurrency (separate limits for TinyAgent and TinyFetch)
* a timeout on every call
* retries only on transient failures (rate limit, connection, 5xx)
* a session cache, so the same page / query is never paid for twice
* a call counter, shown in the UI so the cost of a scan is visible
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from .config import Settings

log = logging.getLogger("radar.tinyfish")


class TinyFishError(Exception):
    """A TinyFish call failed. `blocked` is True when the site refused access (bot wall, login, CAPTCHA)."""

    def __init__(self, message: str, *, blocked: bool = False):
        super().__init__(message)
        self.blocked = blocked


@dataclass
class FetchedPage:
    url: str
    final_url: str
    title: str | None
    text: str
    links: list[str]
    fetched_at: float


@dataclass
class SearchHit:
    title: str
    url: str
    snippet: str
    site_name: str
    date: str | None


@dataclass
class CallStats:
    search: int = 0
    fetch_urls: int = 0
    agent: int = 0
    cache_hits: int = 0
    failures: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, int]:
        return {
            "tinysearch_calls": self.search,
            "tinyfetch_urls": self.fetch_urls,
            "tinyagent_runs": self.agent,
            "cache_hits": self.cache_hits,
            "failed_calls": self.failures,
        }


class WebClient(Protocol):
    """What the pipeline needs from TinyFish. Tests provide a fake that implements this."""

    stats: CallStats

    async def search(self, query: str, **kwargs: Any) -> list[SearchHit]: ...

    async def fetch(self, urls: list[str], *, purpose: str, fresh: bool = False) -> tuple[list[FetchedPage], dict[str, str]]: ...

    async def agent(self, *, url: str, goal: str, output_schema: dict[str, Any], stealth: bool = False) -> dict[str, Any]: ...


_BLOCK_WORDS = ("captcha", "blocked", "access denied", "forbidden", "403", "bot", "login required", "cloudflare")


class _Cache:
    def __init__(self, ttl_s: int, cache_dir: str | None):
        self.ttl = ttl_s
        self.mem: dict[str, tuple[float, Any]] = {}
        self.dir = cache_dir
        if cache_dir:
            os.makedirs(cache_dir, exist_ok=True)

    @staticmethod
    def key(*parts: Any) -> str:
        return hashlib.sha256(json.dumps(parts, sort_keys=True, default=str).encode()).hexdigest()

    def get(self, key: str) -> Any | None:
        if self.ttl <= 0:
            return None
        hit = self.mem.get(key)
        if hit is None and self.dir:
            path = os.path.join(self.dir, key + ".json")
            if os.path.exists(path):
                try:
                    with open(path, encoding="utf-8") as fh:
                        stored = json.load(fh)
                    hit = (stored["t"], stored["v"])
                    self.mem[key] = hit
                except (OSError, ValueError, KeyError):
                    hit = None
        if hit is None:
            return None
        stored_at, value = hit
        if time.time() - stored_at > self.ttl:
            self.mem.pop(key, None)
            return None
        return value

    def put(self, key: str, value: Any) -> None:
        now = time.time()
        self.mem[key] = (now, value)
        if self.dir:
            try:
                with open(os.path.join(self.dir, key + ".json"), "w", encoding="utf-8") as fh:
                    json.dump({"t": now, "v": value}, fh)
            except OSError:
                pass


class TinyFishClient:
    """Production client backed by `tinyfish.AsyncTinyFish`."""

    def __init__(self, settings: Settings):
        if not settings.tinyfish_api_key:
            raise RuntimeError("TINYFISH_API_KEY is not set. Copy .env.example to .env and add your key.")
        from tinyfish import AsyncTinyFish  # imported lazily so tests never need the network

        self._sdk = AsyncTinyFish(api_key=settings.tinyfish_api_key, timeout=settings.agent_timeout_s + 30, max_retries=0)
        self.settings = settings
        self._agent_sem = asyncio.Semaphore(settings.agent_concurrency)
        self._fetch_sem = asyncio.Semaphore(settings.fetch_concurrency)
        self._search_sem = asyncio.Semaphore(4)
        self._cache = _Cache(settings.cache_ttl_s, settings.cache_dir)
        self.stats = CallStats()

    # ---------- retry helper ----------
    async def _with_retry(self, label: str, call, *, timeout: float, attempts: int = 2):
        import tinyfish

        transient = (tinyfish.RateLimitError, tinyfish.APIConnectionError, tinyfish.InternalServerError, asyncio.TimeoutError)
        delay = 2.0
        for attempt in range(1, attempts + 1):
            try:
                return await asyncio.wait_for(call(), timeout=timeout)
            except transient as exc:  # retry only on transient failures
                if attempt == attempts:
                    self.stats.failures += 1
                    raise TinyFishError(f"{label}: {type(exc).__name__} after {attempts} attempts") from exc
                retry_after = getattr(getattr(exc, "response", None), "headers", {}) or {}
                wait = float(retry_after.get("retry-after", delay)) if hasattr(retry_after, "get") else delay
                log.warning("%s transient failure (%s), retrying in %.0fs", label, type(exc).__name__, wait)
                await asyncio.sleep(min(wait, 15))
                delay *= 2
            except tinyfish.PaymentRequiredError as exc:
                self.stats.failures += 1
                raise TinyFishError(f"{label}: TinyFish wallet is out of credits") from exc
            except tinyfish.AuthenticationError as exc:
                self.stats.failures += 1
                raise TinyFishError(f"{label}: invalid TINYFISH_API_KEY") from exc
            except tinyfish.APIError as exc:
                self.stats.failures += 1
                raise TinyFishError(f"{label}: {exc}") from exc

    # ---------- TinySearch ----------
    async def search(self, query: str, **kwargs: Any) -> list[SearchHit]:
        key = self._cache.key("search", query, kwargs)
        cached = self._cache.get(key)
        if cached is not None:
            self.stats.cache_hits += 1
            return [SearchHit(**h) for h in cached]
        async with self._search_sem:
            self.stats.search += 1
            resp = await self._with_retry(
                f"TinySearch '{query}'",
                lambda: self._sdk.search.query(query, **kwargs),
                timeout=45,
            )
        hits = [
            SearchHit(title=r.title, url=r.url, snippet=r.snippet, site_name=r.site_name, date=r.date)
            for r in resp.results
        ]
        self._cache.put(key, [h.__dict__ for h in hits])
        return hits

    # ---------- TinyFetch ----------
    async def fetch(self, urls: list[str], *, purpose: str, fresh: bool = False) -> tuple[list[FetchedPage], dict[str, str]]:
        """Fetch up to N URLs (batched by 10). Returns (pages, {url: error})."""
        pages: list[FetchedPage] = []
        errors: dict[str, str] = {}
        todo: list[str] = []
        for url in dict.fromkeys(urls):
            cached = None if fresh else self._cache.get(self._cache.key("fetch", url))
            if cached is not None:
                self.stats.cache_hits += 1
                pages.append(FetchedPage(**cached))
            else:
                todo.append(url)

        async def run_batch(batch: list[str]) -> None:
            async with self._fetch_sem:
                self.stats.fetch_urls += len(batch)
                try:
                    resp = await self._with_retry(
                        "TinyFetch",
                        lambda: self._sdk.fetch.get_contents(
                            batch,
                            purpose=purpose,
                            format="markdown",
                            links=True,
                            image_links=False,
                            per_url_timeout_ms=self.settings.fetch_timeout_ms,
                            ttl=0 if fresh else None,
                        ),
                        timeout=self.settings.fetch_timeout_ms / 1000 + 30,
                    )
                except TinyFishError as exc:
                    for u in batch:
                        errors[u] = str(exc)
                    return
            now = time.time()
            for r in resp.results:
                page = FetchedPage(
                    url=r.url,
                    final_url=r.final_url or r.url,
                    title=r.title,
                    text=r.text or "",
                    links=list(r.links or []),
                    fetched_at=now,
                )
                pages.append(page)
                self._cache.put(self._cache.key("fetch", r.url), page.__dict__)
            for e in resp.errors:
                errors[e.url] = e.error

        batches = [todo[i : i + 10] for i in range(0, len(todo), 10)]
        await asyncio.gather(*(run_batch(b) for b in batches))
        return pages, errors

    # ---------- TinyAgent ----------
    async def agent(self, *, url: str, goal: str, output_schema: dict[str, Any], stealth: bool = False) -> dict[str, Any]:
        from tinyfish import AgentConfig, BrowserProfile, ProxyConfig, RunStatus

        key = self._cache.key("agent", url, goal, output_schema)
        cached = self._cache.get(key)
        if cached is not None:
            self.stats.cache_hits += 1
            return cached
        async with self._agent_sem:
            self.stats.agent += 1
            resp = await self._with_retry(
                f"TinyAgent {url}",
                lambda: self._sdk.agent.run(
                    url=url,
                    goal=goal,
                    output_schema=output_schema,
                    browser_profile=BrowserProfile.STEALTH if (stealth and self.settings.stealth) else BrowserProfile.LITE,
                    proxy_config=ProxyConfig(enabled=True, country_code="IN") if stealth else None,
                    agent_config=AgentConfig(max_duration_seconds=self.settings.agent_timeout_s),
                ),
                timeout=self.settings.agent_timeout_s + 20,
                attempts=2,
            )
        if resp.status != RunStatus.COMPLETED or resp.result is None:
            message = resp.error.message if resp.error else f"run ended with status {resp.status}"
            self.stats.failures += 1
            raise TinyFishError(f"TinyAgent {url}: {message}", blocked=any(w in message.lower() for w in _BLOCK_WORDS))
        result = dict(resp.result)
        self._cache.put(key, result)
        return result

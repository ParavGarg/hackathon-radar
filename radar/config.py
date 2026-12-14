"""Runtime settings, read from environment variables (see .env.example)."""

from __future__ import annotations

import os
from dataclasses import dataclass
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()

IST = ZoneInfo("Asia/Kolkata")


def _int(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, default))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    tinyfish_api_key: str | None
    # How many TinyAgent runs may be in flight at once (they cost credits).
    agent_concurrency: int
    # How many TinyFetch batches may be in flight at once.
    fetch_concurrency: int
    # Hard wall-clock limit for one source (listing + fallback), in seconds.
    source_timeout_s: int
    # Wall-clock limit for one TinyAgent run, in seconds.
    agent_timeout_s: int
    # Per-URL timeout for TinyFetch, in milliseconds.
    fetch_timeout_ms: int
    # Max event cards collected per listing source.
    max_events_per_source: int
    # Max extra TinyAgent runs used to complete events whose detail page could not be read by TinyFetch.
    max_agent_detail_runs: int
    # Session cache lifetime, in seconds.
    cache_ttl_s: int
    # Optional on-disk cache directory, so a restart does not spend credits again.
    cache_dir: str | None
    # Ask TinyFish for the stealth browser profile on sites with bot protection.
    stealth: bool


def load_settings() -> Settings:
    return Settings(
        tinyfish_api_key=os.getenv("TINYFISH_API_KEY") or None,
        agent_concurrency=max(1, _int("RADAR_AGENT_CONCURRENCY", 3)),
        fetch_concurrency=max(1, _int("RADAR_FETCH_CONCURRENCY", 3)),
        source_timeout_s=max(30, _int("RADAR_SOURCE_TIMEOUT_S", 240)),
        agent_timeout_s=max(20, _int("RADAR_AGENT_TIMEOUT_S", 180)),
        fetch_timeout_ms=max(5000, _int("RADAR_FETCH_TIMEOUT_MS", 30000)),
        max_events_per_source=max(5, _int("RADAR_MAX_EVENTS_PER_SOURCE", 25)),
        max_agent_detail_runs=max(0, _int("RADAR_MAX_AGENT_DETAIL_RUNS", 6)),
        cache_ttl_s=max(0, _int("RADAR_CACHE_TTL_S", 1800)),
        cache_dir=os.getenv("RADAR_CACHE_DIR") or None,
        stealth=os.getenv("RADAR_STEALTH", "auto").lower() != "off",
    )

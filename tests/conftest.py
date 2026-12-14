import sys
from datetime import datetime
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from radar.config import IST, Settings  # noqa: E402


@pytest.fixture
def now() -> datetime:
    return datetime(2026, 12, 14, 12, 0, tzinfo=IST)


@pytest.fixture
def settings() -> Settings:
    return Settings(
        tinyfish_api_key=None, agent_concurrency=2, fetch_concurrency=2, source_timeout_s=30, agent_timeout_s=20,
        fetch_timeout_ms=5000, max_events_per_source=25, max_agent_detail_runs=2, cache_ttl_s=0, cache_dir=None, stealth=True,
    )

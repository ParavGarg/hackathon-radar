"""Source registry (where to look). Loaded from sources.json; holds no event data."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

_PATH = Path(__file__).with_name("sources.json")


@dataclass(frozen=True)
class Source:
    id: str
    label: str
    kind: str  # platform | community | college
    enabled: bool
    strategy: str  # agent_listing | search_discovery
    url: str | None = None
    listing_hint: str = ""
    search_domains: tuple[str, ...] = ()
    queries: tuple[str, ...] = ()
    exclude_domains: tuple[str, ...] = ()
    max_pages: int = 10
    stealth: bool = False
    extra: dict = field(default_factory=dict)


def load_sources(path: Path | None = None) -> list[Source]:
    with open(path or _PATH, encoding="utf-8") as fh:
        data = json.load(fh)
    out = []
    for s in data["sources"]:
        out.append(
            Source(
                id=s["id"],
                label=s["label"],
                kind=s["kind"],
                enabled=bool(s.get("enabled", True)),
                strategy=s["strategy"],
                url=s.get("url"),
                listing_hint=s.get("listing_hint", ""),
                search_domains=tuple(s.get("search_domains", [])),
                queries=tuple(s.get("queries", [])),
                exclude_domains=tuple(s.get("exclude_domains", [])),
                max_pages=int(s.get("max_pages", 10)),
                stealth=bool(s.get("stealth", False)),
            )
        )
    return out


def select_sources(all_sources: list[Source], wanted: list[str] | None) -> list[Source]:
    if wanted is None:
        return [s for s in all_sources if s.enabled]
    ids = set(wanted)
    return [s for s in all_sources if s.id in ids]

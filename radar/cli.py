"""Command-line scan, handy for demos and for judges who prefer a terminal.

    python -m radar.cli --interests ai-ml,web --days 60 --year 2 --team 3 --out results
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from .config import load_settings
from .export import digest, to_csv, to_ics, to_json
from .models import INTEREST_TAGS, ScanResult, SearchRequest, StudentProfile
from .sources import load_sources
from .tinyfish_client import TinyFishClient
from .pipeline import run_scan


def parse_args(argv: list[str]) -> argparse.Namespace:
    p = argparse.ArgumentParser(prog="radar", description="Find hackathons a student can actually join (TinyFish on the live web).")
    p.add_argument("--interests", default="ai-ml,web", help=f"comma-separated, from: {', '.join(INTEREST_TAGS)}")
    p.add_argument("--days", type=int, default=60, help="time window in days (default 60)")
    p.add_argument("--mode", default="any", choices=["any", "online", "hybrid", "on-site"])
    p.add_argument("--region", default="", help="preferred region / city, e.g. Chennai")
    p.add_argument("--institution", default="Vellore Institute of Technology, Vellore")
    p.add_argument("--year", type=int, default=2, help="year of study")
    p.add_argument("--degree", default="ug", choices=["ug", "pg", "phd"])
    p.add_argument("--team", type=int, default=1, help="team size")
    p.add_argument("--sources", default=None, help="comma-separated source ids (default: all enabled). Known: "
                   + ", ".join(s.id for s in load_sources()))
    p.add_argument("--out", default="results", help="output file prefix (writes .json, .csv, .ics, .txt)")
    return p.parse_args(argv)


async def main(argv: list[str]) -> int:
    args = parse_args(argv)
    req = SearchRequest(
        window_days=args.days,
        interests=[t for t in args.interests.split(",") if t],
        mode=args.mode,
        region=args.region,
        profile=StudentProfile(institution=args.institution, year_of_study=args.year, degree_level=args.degree, team_size=args.team),
        sources=args.sources.split(",") if args.sources else None,
    )
    try:
        client = TinyFishClient(load_settings())
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    result: ScanResult | None = None
    async for msg in run_scan(client, req, load_settings()):
        kind = msg["type"]
        if kind == "source":
            s = msg["source"]
            if s["status"] != "running":
                print(f"  [{s['status']:>6}] {s['label']}: {s['events_found']} events {s['method']} {s['message']}".rstrip())
            else:
                print(f"  [  ... ] {s['label']}")
        elif kind in ("stage", "log"):
            print(f"• {msg['message']}")
        elif kind == "done":
            result = ScanResult.model_validate(msg["result"])
    if result is None:
        return 1
    out = Path(args.out)
    out.with_suffix(".json").write_text(to_json(result), encoding="utf-8")
    out.with_suffix(".csv").write_text(to_csv(result.events), encoding="utf-8")
    out.with_suffix(".ics").write_text(to_ics([e for e in result.events if e.eligibility_label != "not_eligible"]), encoding="utf-8")
    out.with_suffix(".txt").write_text(digest(result), encoding="utf-8")
    print()
    print(digest(result))
    print(f"\n{result.explanation}\nTinyFish usage: {result.stats}")
    print(f"Wrote {out}.json, {out}.csv, {out}.ics, {out}.txt")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main(sys.argv[1:])))

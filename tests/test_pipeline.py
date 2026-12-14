"""End-to-end pipeline test with an offline stand-in for TinyFish (see fakes.py)."""

from fakes import FakeWeb

from radar.models import ScanResult, SearchRequest, StudentProfile
from radar.pipeline import rescore, run_scan
from radar.sources import Source

DEVFOLIO = Source("devfolio", "Devfolio", "platform", True, "agent_listing", url="https://devfolio.test/hackathons")
UNSTOP = Source("unstop", "Unstop", "platform", True, "agent_listing", url="https://unstop.test/hackathons", stealth=True)
LUMA = Source("luma", "Luma", "platform", True, "agent_listing", url="https://luma.test/discover", search_domains=("luma.test",))
COLLEGE = Source("college_web", "College sites", "college", True, "search_discovery",
                 queries=("{interest} hackathon {month_year}",), exclude_domains=("devfolio.test",), max_pages=5)


def web():
    return FakeWeb(
        agent={
            "https://devfolio.test/hackathons": {"events": [
                {"name": "HackNova 2027", "event_url": "https://hacknova.test/", "dates_text": "Jan 10 - 12, 2027",
                 "mode_or_location_text": "Online", "themes": ["GenAI", "Web"], "prize_text": "₹1,00,000 prize pool"},
                {"name": "Old Hack", "event_url": "https://old.test/", "dates_text": "Nov 1, 2026", "status_text": "Ended"},
                {"name": "Far Future Hack", "event_url": "https://far.test/", "dates_text": "Jun 1, 2027"},
            ]},
        },
        fail_agent={"https://unstop.test/hackathons", "https://luma.test/discover"},
        search={
            "*": ["https://college.test/techfest", "https://devfolio.test/excluded"],
            "luma.test": ["https://luma.test/ai-night"],
        },
        pages={
            "https://hacknova.test/": "# HackNova 2027\nEligibility\nOpen to all college students.\nTeam size: 2-4 members\nRegister now",
            "https://college.test/techfest": "# CodeStorm Hackathon | ABC College\nDates: 20 - 21 Jan 2027\nRegistration closes: 10 Jan 2027\n"
                                             "Venue: ABC College, Chennai\nEligibility\nOnly for students of ABC College.\nRegister now",
            "https://luma.test/ai-night": "# AI Hack Night\nWhen: Dec 19, 2026 6:00 PM IST\nOnline event on Zoom\nhackathon for builders\nRSVP",
        },
    )


async def collect(client, req, settings, now, sources):
    msgs = [m async for m in run_scan(client, req, settings, now=now, sources=sources)]
    return msgs, ScanResult.model_validate(msgs[-1]["result"])


async def test_full_scan(settings, now):
    client = web()
    req = SearchRequest(interests=["ai-ml"], profile=StudentProfile(team_size=3))
    msgs, result = await collect(client, req, settings, now, [DEVFOLIO, UNSTOP, LUMA, COLLEGE])

    reports = {s.source: s for s in result.sources}
    assert reports["devfolio"].status == "ok" and reports["devfolio"].events_found == 3
    assert reports["unstop"].status == "failed" and "blocked" in reports["unstop"].message  # reported, scan continued
    assert reports["luma"].status == "ok" and "fallback" in reports["luma"].method
    assert reports["college_web"].status == "ok"

    by_name = {e.event_name: e for e in result.events}
    assert "HackNova 2027" in by_name and by_name["HackNova 2027"].status == "open"
    assert by_name["HackNova 2027"].eligibility_label == "eligible"
    assert by_name["HackNova 2027"].team_size == "Team size: 2-4 members"
    assert by_name["CodeStorm Hackathon"].eligibility_label == "not_eligible"
    assert by_name["CodeStorm Hackathon"].registration_deadline == "2027-01-10"
    assert by_name["AI Hack Night"].start_date == "2026-12-19T18:00+05:30"

    excluded = {e.event_name: e for e in result.excluded}
    assert excluded["Old Hack"].status == "closed"                    # never shown as open
    assert any("Outside window" in n for n in excluded["Far Future Hack"].notes)
    assert all(e.status != "open" for e in result.excluded)
    assert "https://devfolio.test/excluded" not in {u for c in client.calls if c[0] == "fetch" for u in c[1]}
    assert any(m["type"] == "partial" for m in msgs)                  # partial results streamed
    assert result.stats["tinyagent_runs"] >= 3


async def test_rescore_changes_ranking_without_new_calls(settings, now):
    client = web()
    _, result = await collect(client, SearchRequest(interests=["ai-ml"]), settings, now, [DEVFOLIO, LUMA, COLLEGE])
    calls_before = len(client.calls)
    other = SearchRequest(interests=["web"], profile=StudentProfile(institution="ABC College", team_size=2))
    updated = rescore(result, other, now)
    assert len(client.calls) == calls_before
    code = next(e for e in updated.events if e.event_name == "CodeStorm Hackathon")
    assert code.eligibility_label == "eligible"
    assert [e.id for e in updated.events] != [e.id for e in result.events] or code.eligibility_label != "not_eligible"


async def test_every_source_failing_is_explained(settings, now):
    client = FakeWeb(fail_agent={DEVFOLIO.url})
    _, result = await collect(client, SearchRequest(), settings, now, [DEVFOLIO])
    assert result.events == []
    assert "Fewer than 15 events" in result.explanation and "Devfolio" in result.explanation

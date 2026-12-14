from datetime import timedelta

from fakes import FakeWeb

from radar.export import digest, to_csv, to_ics
from radar.models import Event, ScanResult, SearchRequest, StudentProfile
from radar.ranking import rank
from radar.verify import verify


def ev(i, **kw):
    base = dict(id=str(i), event_name=f"Event {i}", retrieved_at="2026-12-14T11:00:00+05:30")
    base.update(kw)
    return Event(**base)


async def test_verification_rules(now):
    events = [
        ev(1, start_date="2026-12-01", event_url="https://a.test/1"),  # past
        ev(2, start_date="2027-01-10", registration_deadline="2026-12-10", event_url="https://a.test/2"),  # deadline passed
        ev(3, start_date="2027-01-10", event_url="https://a.test/3"),  # page says closed
        ev(4, start_date="2027-01-10", event_url="https://a.test/4"),  # page says register now
        ev(5, start_date="2027-01-10", event_url="https://a.test/5"),  # cannot be opened
        ev(6, start_date="2027-01-10", event_url="https://a.test/6"),  # live but silent
        ev(7, start_date="2027-01-10", registration_deadline="2026-12-30", registration_url="https://a.test/7"),
        ev(8, start_date="2027-01-10", event_url="https://a.test/8"),  # cancelled
    ]
    web = FakeWeb(pages={
        "https://a.test/3": "Registrations closed. Thanks!",
        "https://a.test/4": "Big hack. Register now!",
        "https://a.test/6": "About the event",
        "https://a.test/7": "Fill the form",
        "https://a.test/8": "This event has been cancelled",
    })
    await verify(web, events, now, now - timedelta(minutes=5))
    status = {e.id: e.status for e in events}
    assert status == {"1": "closed", "2": "closed", "3": "closed", "4": "open", "5": "unverified",
                      "6": "unverified", "7": "open", "8": "cancelled"}
    assert events[3].registration_url == "https://a.test/4" and events[3].verified_at
    assert events[6].days_remaining == 16
    # The past and already-closed events were never fetched (economy of calls).
    fetched = {u for c in web.calls if c[0] == "fetch" for u in c[1]}
    assert "https://a.test/1" not in fetched and "https://a.test/2" not in fetched


def test_different_profiles_give_different_rankings(now):
    def events():
        return [
            ev("ai", event_name="GenAI Hackathon", interest_tags=["ai-ml"], status="open", eligibility_label="eligible", mode="online"),
            ev("w3", event_name="Solana Buildathon", interest_tags=["web3"], status="open", eligibility_label="eligible", mode="online"),
            ev("sec", event_name="CTF Night", interest_tags=["security"], status="open", eligibility_label="eligible", mode="online"),
        ]
    ai = rank(events(), SearchRequest(interests=["ai-ml"]), now)
    w3 = rank(events(), SearchRequest(interests=["web3", "security"]), now)
    assert ai[0].id == "ai"
    assert w3[0].id in {"w3", "sec"} and w3[-1].id == "ai"
    assert "matches AI & machine learning" in ai[0].rank_rationale


def test_open_and_eligible_first(now):
    out = rank([
        ev("a", interest_tags=["ai-ml"], status="unverified", eligibility_label="eligible"),
        ev("b", interest_tags=["ai-ml"], status="open", eligibility_label="not_eligible"),
        ev("c", interest_tags=[], status="open", eligibility_label="unclear"),
    ], SearchRequest(interests=["ai-ml"]), now)
    assert [e.id for e in out] == ["c", "b", "a"]


def test_exports(now):
    e = ev(1, event_name="Hack, with; commas", start_date="2027-01-10", end_date="2027-01-12",
           registration_deadline="2026-12-30T23:59+05:30", status="open", eligibility_label="eligible",
           registration_url="https://a.test/r", venue="VIT, Vellore", days_remaining=16)
    csv_text = to_csv([e])
    assert csv_text.splitlines()[0].startswith("event_name,organiser,type,start_date")
    ics = to_ics([e], now)
    assert ics.startswith("BEGIN:VCALENDAR\r\n") and ics.endswith("END:VCALENDAR\r\n")
    assert "DTSTART;VALUE=DATE:20270110" in ics and "DTEND;VALUE=DATE:20270113" in ics
    assert "DTSTART:20261230T182900Z" in ics  # deadline converted from IST to UTC
    assert "SUMMARY:Hack\\, with\\; commas" in ics
    assert all(len(line.encode()) <= 75 for line in ics.split("\r\n"))
    result = ScanResult(scan_id="s", request=SearchRequest(profile=StudentProfile()), started_at="2026-12-14T12:00:00+05:30", events=[e])
    assert "Hack, with; commas" in digest(result)

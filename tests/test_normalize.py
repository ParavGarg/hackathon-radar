import pytest

from radar.normalize import (
    canonical_name,
    classify_type,
    interest_tags,
    normalise_fee,
    normalise_mode,
    normalise_region,
    parse_date,
    parse_date_range,
    parse_prize_inr,
    parse_team_size,
)


@pytest.mark.parametrize(
    "text,start,end",
    [
        ("Jan 10 - 12, 2027", "2027-01-10", "2027-01-12"),
        ("10-12 Jan 2027", "2027-01-10", "2027-01-12"),
        ("Dec 28, 2026 - Jan 2, 2027", "2026-12-28", "2027-01-02"),
        ("Dec 28 - Jan 2", "2026-12-28", "2027-01-02"),
        ("2027-01-10 - 2027-01-12", "2027-01-10", "2027-01-12"),
        ("20th January 2027", "2027-01-20", None),
        ("20/01/2027", "2027-01-20", None),  # Indian day-first
        ("Jan 5", "2027-01-05", None),  # no year, already past this year -> next year
    ],
)
def test_date_ranges(text, start, end, now):
    s, e = parse_date_range(text, now)
    assert s is not None and s.iso() == start
    assert (e.iso() if e else None) == end


def test_time_zones_convert_to_ist(now):
    d = parse_date("Starts Feb 3 2027 9:00 AM PST", now)
    assert d.iso() == "2027-02-03T22:30+05:30"
    assert d.source_tz == "PST"
    z = parse_date("2026-12-20T10:00:00Z", now)
    assert z.iso() == "2026-12-20T15:30+05:30"
    ist = parse_date("Sat, Dec 20, 10:00 AM GMT+5:30", now)
    assert ist.iso() == "2026-12-20T10:00+05:30" and ist.source_tz is None


@pytest.mark.parametrize("text", ["Coming soon", "12", "", None, "TBA"])
def test_unreadable_dates_are_none(text, now):
    assert parse_date(text, now) is None


def test_date_only_deadline_means_end_of_day(now):
    d = parse_date("14 Dec 2026", now)
    assert d.end_of_day() > now


def test_prizes():
    assert parse_prize_inr("Prize pool of ₹1,50,000") == 150000
    assert parse_prize_inr("$10K in prizes") == 850000
    assert parse_prize_inr("Prizes worth 2 lakhs INR") == 200000
    assert parse_prize_inr("Swags and goodies") is None


def test_team_size():
    assert parse_team_size("Teams of 2-4 members") == (2, 4)
    assert parse_team_size("up to four members") == (None, 4)
    assert parse_team_size("Individual or team (max 3)") == (1, 3)
    assert parse_team_size("anything") == (None, None)


def test_mode_region_fee():
    assert normalise_mode("Offline") == "on-site"
    assert normalise_mode("Online + offline finale") == "hybrid"
    assert normalise_mode(None) == "not stated"
    assert normalise_region("on-site", "VIT Vellore, Tamil Nadu") == "India"
    assert normalise_region("online", None) == "Online"
    assert normalise_region("on-site", "San Francisco, CA") == "International / other"
    assert normalise_fee("Free registration") == "Free"
    assert normalise_fee("Registration fee ₹200 per team") == "Registration fee ₹200 per team"
    assert normalise_fee(None) == "not stated"


def test_type_and_interests():
    assert classify_type("Smart India Hackathon") == "hackathon"
    assert classify_type("Google Cloud Study Jam") == "workshop"
    assert classify_type("CTF Challenge") == "competition"
    assert classify_type("DevFest Chennai") == "conference"
    assert interest_tags("GenAI Hackathon", "Web3 track, UI/UX") == ["ai-ml", "web3", "design"]
    assert "ai-ml" not in interest_tags("Fair play rules")  # 'ai' inside a word must not match


def test_canonical_name():
    assert canonical_name("HackVIT 2027 - 3rd Edition") == canonical_name("The HackVIT'27") == "hackvit"


def test_page_parser_reads_only_labelled_values():
    from radar.page_parser import extract_fields

    text = ("# CodeStorm | ABC College\nThis is an online event hosted on Zoom.\nRegistration closes: 10 Jan 2027\n"
            "## Eligibility\nOpen to all undergraduate students.\nTeams of 2 to 4 members\nPrize pool: ₹50,000\n"
            "## Tracks\nAI\nFintech\n## FAQ\nRegister now")
    f = extract_fields(text, title="CodeStorm | ABC College", links=["https://abc.test/register"], page_url="https://abc.test/e")
    assert f["name"] == "CodeStorm"
    assert f["deadline_text"].startswith("10 Jan 2027")
    assert "online event" in f["mode_text"].lower()
    assert f["eligibility_text"].startswith("Open to all undergraduate")
    assert f["themes"] == ["AI", "Fintech"]
    assert f["registration_url"] == "https://abc.test/register"
    assert "prize_text" in f and "organiser" not in f  # nothing invented

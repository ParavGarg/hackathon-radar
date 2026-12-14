from datetime import datetime

from radar.config import IST
from radar.dedupe import dedupe
from radar.eligibility import classify, matches_institution
from radar.models import NOT_STATED, Event, RawEvent, StudentProfile


def raw(source, name, **kw):
    base = dict(source=source, source_kind="platform", found_on=f"https://{source}.example/list", name=name,
                retrieved_at=datetime(2026, 12, 14, 11, 0, tzinfo=IST))
    base.update(kw)
    return RawEvent(**base)


def test_cross_listed_event_is_merged_and_keeps_every_link(now):
    events, merged = dedupe([
        raw("devfolio", "HackNova 2027", event_url="https://hacknova.devfolio.co/", start_text="Jan 10 - 12, 2027"),
        raw("unstop", "HackNova '27 - National Hackathon", event_url="https://unstop.com/hackathons/hacknova-123",
            start_text="11 Jan 2027", eligibility_text="Open to all college students", organiser="ABC Institute"),
        raw("devfolio", "Completely Different Buildathon", event_url="https://other.devfolio.co/", start_text="Jan 20, 2027"),
    ], now)
    assert merged == 1
    nova = next(e for e in events if "HackNova" in e.event_name)
    assert {s.source for s in nova.sources} == {"devfolio", "unstop"}
    assert nova.eligibility_text == "Open to all college students"
    assert any("disagree" in n for n in nova.notes)  # the 1-day difference is reported, not hidden


def test_same_name_different_dates_are_not_merged(now):
    events, merged = dedupe([
        raw("gdg", "DevFest 2026", organiser="GDG Chennai", start_text="Dec 20, 2026"),
        raw("gdg", "DevFest 2026", organiser="GDG Pune", start_text="Jan 25, 2027"),
    ], now)
    assert merged == 0 and len(events) == 2


def test_same_url_always_merges(now):
    _, merged = dedupe([
        raw("luma", "AI Build Night", event_url="https://lu.ma/abc"),
        raw("college_web", "AI Build Night @ Campus", event_url="https://lu.ma/abc/"),
    ], now)
    assert merged == 1


def event(**kw):
    base = dict(id="x", event_name="Test Hack", retrieved_at="2026-12-14T11:00:00+05:30")
    base.update(kw)
    return Event(**base)


VIT = StudentProfile(year_of_study=2, team_size=3)


def test_no_text_is_unclear_not_guessed():
    v = classify(event(), VIT)
    assert v.label == "unclear" and "does not state" in v.reason


def test_open_to_all():
    assert classify(event(eligibility_text="Open to all college students across India"), VIT).label == "eligible"


def test_other_institution_only():
    v = classify(event(eligibility_text="Only for students of IIT Madras."), VIT)
    assert v.label == "not_eligible" and "IIT Madras" in v.reason


def test_own_institution_only():
    assert classify(event(eligibility_text="Open only to students of VIT Vellore."), VIT).label == "eligible"
    assert matches_institution("Vellore Institute of Technology", VIT)


def test_final_year_only_vs_second_year():
    v = classify(event(eligibility_text="Final year students only."), VIT)
    assert v.label == "not_eligible" and "year 2" in v.reason


def test_year_range_includes_profile():
    assert classify(event(eligibility_text="Open to 1st to 3rd year students"), VIT).label == "eligible"


def test_women_only_depends_on_what_the_student_shared():
    e = event(eligibility_text="Women-only hackathon for students")
    assert classify(e, VIT).label == "unclear"
    assert classify(e, VIT.model_copy(update={"women_only_eligible": True})).label == "eligible"
    assert classify(e, VIT.model_copy(update={"women_only_eligible": False})).label == "not_eligible"


def test_team_size_out_of_range():
    v = classify(event(team_size="Teams of 1-2", team_min=1, team_max=2, eligibility_text="Open to all"), VIT)
    assert v.label == "not_eligible" and "at most 2" in v.reason


def test_school_and_professionals():
    assert classify(event(eligibility_text="For high school students in classes 9-12"), VIT).label == "not_eligible"
    assert classify(event(eligibility_text="Working professionals only"), VIT).label == "not_eligible"


def test_generic_students_is_likely():
    assert classify(event(eligibility_text="Students can participate in teams."), VIT).label == "likely_eligible"


def test_unrecognised_text_is_unclear():
    assert classify(event(eligibility_text="See the rulebook PDF."), VIT).label == "unclear"


def test_country_restriction():
    assert classify(event(eligibility_text="Open to residents of the United States only."), VIT).label == "unclear"
    assert classify(event(eligibility_text="Indian citizens only"), VIT).label == "likely_eligible"


def test_not_stated_constant_untouched():
    assert event().eligibility_text == NOT_STATED


def test_solo_student_and_team_minimum_is_a_caveat_not_a_no():
    v = classify(event(team_size="Teams of 2-4", team_min=2, team_max=4, eligibility_text="Open to all students"),
                 StudentProfile(team_size=1))
    assert v.label == "likely_eligible" and "1 more teammate" in v.reason

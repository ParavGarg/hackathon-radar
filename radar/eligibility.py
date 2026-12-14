"""Stage 5a: decide whether the student can join, from the eligibility text as written on the source.

Rule-based and transparent: each rule quotes the words it matched. When nothing in the text settles the
question the label is "unclear". We never guess.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from rapidfuzz import fuzz

from .models import NOT_STATED, Event, StudentProfile

_YEAR_WORDS = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "fifth": 5, "5th": 5}

OPEN_ALL = re.compile(
    r"open (?:to|for) (?:all|everyone|anyone)|anyone can (?:participate|apply|join|register)|everyone (?:is|can)|"
    r"students (?:from|of) (?:any|all) (?:colleges?|institutions?|universit(?:y|ies))|any (?:college|university|institution)|"
    r"all (?:college |university )?students|no (?:eligibility )?restrictions?|open for all|across (?:all )?(?:colleges|india)|"
    r"all branches|all years|any year|any branch|pan[- ]india",
    re.I,
)
STUDENTS = re.compile(r"\b(students?|undergrad(?:uate)?s?|college|university|b\.?\s?tech|b\.?e\b|engineering)\b", re.I)
INTRA = re.compile(r"\b(intra[- ]?(?:college|university|institute|campus)|internal (?:hackathon|event|competition)|only for (?:our|internal) students)\b", re.I)
INST_RESTRICT = [
    re.compile(r"(?:only|exclusively|restricted)\s+(?:open\s+)?(?:for|to)\s+(?:the\s+)?(?:students|members)\s+(?:of|from|at)\s+(.{3,80}?)(?:[.;,(]|$)", re.I),
    re.compile(r"(?:open|restricted)\s+(?:only\s+)?to\s+(?:the\s+)?(?:students|members)\s+(?:of|from|at)\s+(.{3,80}?)(?:\s+only)?(?:[.;,(]|$)", re.I),
    re.compile(r"(?:only|exclusively)\s+(?:for|to)\s+(.{3,60}?)\s+students", re.I),
    re.compile(r"([A-Z][\w&.' -]{2,60}?)\s+students\s+only", re.I),
]
INSTITUTION_WORDS = re.compile(r"\b(institute|university|college|iit|nit|iiit|bits|vit|srm|manipal|amity|school of|campus|iisc|dtu|nsut|anna)\b", re.I)
WOMEN = re.compile(r"\b(?:women|woman|female|girls?)[- ](?:only|exclusive)\b|\bonly (?:for )?(?:women|females?|girls)\b|\bfor (?:women|girls) (?:in tech|only)\b|\ball[- ](?:women|girls|female)\b|\bwomen[- ]in[- ]tech hackathon\b", re.I)
SCHOOL = re.compile(r"\b(school students|high[- ]school|class(?:es)? (?:[6-9]|1[0-2]|vi|vii|viii|ix|x|xi|xii)\b|grades? (?:[6-9]|1[0-2])\b|k-12)", re.I)
PROFESSIONALS = re.compile(r"\b((?:working )?professionals only|only (?:for )?(?:working )?professionals|startups? only|only (?:for )?startups|\d+\+? years? of (?:work |industry )?experience)", re.I)
FINAL_YEAR = re.compile(r"\b(pre[- ]?final|final)[- ]year\b", re.I)
YEAR_MENTION = re.compile(r"\b(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\b(?:\s*(?:,|and|&|or|to|-|–)\s*\b(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\b)?(?:\s*(?:,|and|&|or)\s*\b(first|second|third|fourth|fifth|1st|2nd|3rd|4th|5th)\b)?[- ]years?\b", re.I)
RESTRICTIVE = re.compile(r"\b(only|exclusively|restricted|must be|eligible|open to|students in|students of|currently in)\b", re.I)
PG_ONLY = re.compile(r"\b(post[- ]?graduates?|pg students|m\.?\s?tech|masters?|mba|ph\.?d)\b[^.]{0,30}\bonly\b|\bonly (?:for )?(?:post[- ]?graduates?|pg|masters|ph\.?d)", re.I)
UG_ONLY = re.compile(r"\b(under[- ]?graduates?|ug students|b\.?\s?tech|bachelor'?s?)\b[^.]{0,30}\bonly\b|\bonly (?:for )?(?:under[- ]?graduates?|ug|bachelor)", re.I)
COUNTRY = re.compile(r"\b(?:only|open to|restricted to)\s+(?:for\s+)?(?:legal\s+)?(?:residents|citizens|nationals|participants based)\s+(?:of|in|from)\s+(?:the\s+)?([A-Z][A-Za-z ]{2,30}?)(?:\s+only)?(?:[.;,(]|$)|\b(Indian) (?:citizens|nationals|residents|students) only\b", re.I)


@dataclass
class Verdict:
    label: str
    reason: str


def _quote(match: re.Match[str] | str) -> str:
    text = match.group(0) if isinstance(match, re.Match) else match
    text = re.sub(r"\s+", " ", text).strip()
    return f"“{text[:90]}”"


def institution_aliases(institution: str) -> set[str]:
    inst = institution.lower().strip()
    aliases = {inst}
    main = re.split(r",| - ", inst)[0].strip()
    aliases.add(main)
    acronym = "".join(w[0] for w in re.findall(r"[a-z]+", main) if w not in {"of", "and", "the", "for", "&"})
    if len(acronym) >= 3:
        aliases.add(acronym)
    if "vellore institute of technology" in inst or re.search(r"\bvit\b", inst):
        aliases |= {"vit", "vit vellore", "vit university", "vellore institute of technology"}
    return {a for a in aliases if a}


def matches_institution(phrase: str, profile: StudentProfile) -> bool:
    phrase_l = phrase.lower()
    for alias in institution_aliases(profile.institution):
        if len(alias) <= 4:
            if re.search(rf"\b{re.escape(alias)}\b", phrase_l):
                return True
        elif fuzz.partial_ratio(alias, phrase_l) >= 90:
            return True
    return False


def _years_allowed(text: str) -> set[int] | None:
    allowed: set[int] = set()
    for m in FINAL_YEAR.finditer(text):
        allowed |= {3} if m.group(1).lower().startswith("pre") else {4, 5}
    for m in YEAR_MENTION.finditer(text):
        words = [w.lower() for w in m.groups() if w]
        nums = [_YEAR_WORDS[w] for w in words]
        joiner = text[m.start() : m.end()].lower()
        if len(nums) == 2 and re.search(r"\bto\b|-|–", joiner):
            allowed |= set(range(min(nums), max(nums) + 1))
        else:
            allowed |= set(nums)
    return allowed or None


def classify(event: Event, profile: StudentProfile) -> Verdict:
    text = "" if event.eligibility_text == NOT_STATED else event.eligibility_text
    blockers: list[str] = []
    unclear: list[str] = []
    positives: list[str] = []

    # Team size (from the event's stated team size).
    if event.team_max is not None and profile.team_size > event.team_max:
        blockers.append(f"Teams of at most {event.team_max} ({_quote(event.team_size)}); your team has {profile.team_size}.")
    caveats: list[str] = []
    if event.team_max is None or profile.team_size <= event.team_max:
        if event.team_min is not None and profile.team_size < event.team_min:
            # Not a hard "no": a solo student can still find teammates before the deadline.
            caveats.append(f"needs teams of at least {event.team_min} ({_quote(event.team_size)}), so you need "
                           f"{event.team_min - profile.team_size} more teammate(s)")

    if not text:
        if blockers:
            return Verdict("not_eligible", blockers[0])
        return Verdict("unclear", "The source does not state who can take part.")

    if m := SCHOOL.search(text):
        if not re.search(r"college|universit|undergrad", text, re.I):
            blockers.append(f"For school students ({_quote(m)}), not college students.")
    if m := PROFESSIONALS.search(text):
        blockers.append(f"For professionals / startups ({_quote(m)}).")
    if m := PG_ONLY.search(text):
        if profile.degree_level == "ug":
            blockers.append(f"Postgraduate-only ({_quote(m)}); your profile is undergraduate.")
        else:
            positives.append(f"open to postgraduates ({_quote(m)})")
    if m := UG_ONLY.search(text):
        if profile.degree_level != "ug":
            blockers.append(f"Undergraduate-only ({_quote(m)}); your profile is {profile.degree_level.upper()}.")
        else:
            positives.append(f"open to undergraduates ({_quote(m)})")

    if m := INTRA.search(text):
        if event.organiser != NOT_STATED and matches_institution(event.organiser, profile):
            positives.append(f"internal event of your institution ({_quote(m)})")
        else:
            blockers.append(f"Internal event for the host institution's students ({_quote(m)}).")
    for rx in INST_RESTRICT:
        m = rx.search(text)
        if not m:
            continue
        phrase = m.group(1)
        if re.search(r"\b(any|all|recogni[sz]ed|accredited|registered|various)\b", phrase, re.I):
            continue
        if not INSTITUTION_WORDS.search(phrase) and not matches_institution(phrase, profile):
            continue
        if matches_institution(phrase, profile):
            positives.append(f"open to your institution ({_quote(m)})")
        else:
            blockers.append(f"Restricted to students of a named institution ({_quote(m)}).")
        break

    if m := WOMEN.search(text):
        if profile.women_only_eligible is True:
            positives.append(f"women-only event and your profile says this applies ({_quote(m)})")
        elif profile.women_only_eligible is False:
            blockers.append(f"Women-only event ({_quote(m)}).")
        else:
            unclear.append(f"Women-only event ({_quote(m)}); your profile does not say whether this applies to you.")

    years = _years_allowed(text) if RESTRICTIVE.search(text) or FINAL_YEAR.search(text) else None
    if years and not OPEN_ALL.search(text):
        if profile.year_of_study in years or (profile.year_of_study >= 4 and 4 in years):
            positives.append(f"open to year {profile.year_of_study} students ({_quote(', '.join(f'year {y}' for y in sorted(years)))})")
        else:
            blockers.append(f"Only for year {'/'.join(str(y) for y in sorted(years))} students; you are in year {profile.year_of_study}.")

    if m := COUNTRY.search(text):
        country = (m.group(1) or m.group(2) or "").strip()
        if INSTITUTION_WORDS.search(country):
            pass  # an institution, handled above
        elif country.lower() in {"india", "indian"}:
            positives.append(f"open in India ({_quote(m)}), assuming you study and live in India")
        else:
            unclear.append(f"Restricted by country ({_quote(m)}); your profile does not include nationality or residence.")

    if m := OPEN_ALL.search(text):
        positives.append(f"open to all ({_quote(m)})")

    if blockers:
        return Verdict("not_eligible", blockers[0])
    if unclear:
        return Verdict("unclear", unclear[0])
    if caveats:
        base = positives[0] if positives else "no rule found that excludes you"
        return Verdict("likely_eligible", f"Likely eligible: {base}, but it {caveats[0]}.")
    if positives:
        assumption = any("assuming" in p for p in positives)
        label = "likely_eligible" if assumption else "eligible"
        return Verdict(label, "Eligible: " + "; ".join(positives[:2]) + "." if label == "eligible" else "Likely eligible: " + "; ".join(positives[:2]) + ".")
    if m := STUDENTS.search(text):
        return Verdict("likely_eligible", f"The source invites students ({_quote(m)}) and no rule found excludes you.")
    return Verdict("unclear", f"Could not match the eligibility wording to your profile: {_quote(text)}.")


def apply(events: list[Event], profile: StudentProfile) -> None:
    for ev in events:
        v = classify(ev, profile)
        ev.eligibility_label = v.label  # type: ignore[assignment]
        ev.eligibility_reason = v.reason

"""Stage 4: turn page text into canonical values.

Dates -> ISO 8601 in IST, mode -> online / hybrid / on-site, prizes -> an approximate INR figure
(for ranking only), team size -> (min, max), event type and interest tags from keywords.

Every parser returns None when it cannot read a value. Nothing is ever guessed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

from dateutil import parser as du_parser

from .config import IST

# ---------------------------------------------------------------- dates

_TZ_ABBR = {
    "IST": 330, "UTC": 0, "GMT": 0, "Z": 0,
    "PST": -480, "PDT": -420, "MST": -420, "MDT": -360, "CST": -360, "CDT": -300,
    "EST": -300, "EDT": -240, "BST": 60, "CET": 60, "CEST": 120, "SGT": 480, "JST": 540,
    "AEST": 600, "AEDT": 660, "GST": 240,
}
_OFFSET_RE = re.compile(r"\b(?:GMT|UTC)\s*([+-])\s*(\d{1,2})(?::?(\d{2}))?\b", re.I)
_ABBR_RE = re.compile(r"\b(" + "|".join(sorted(_TZ_ABBR, key=len, reverse=True)) + r")\b")
_ORDINAL_RE = re.compile(r"\b(\d{1,2})(st|nd|rd|th)\b", re.I)
_WEEKDAY_RE = re.compile(r"\b(mon|tue|tues|wed|thu|thur|thurs|fri|sat|sun)(day|nesday|rsday|urday|sday)?\b\.?,?", re.I)
_NOISE_RE = re.compile(
    r"\b(starts?|starting|ends?|ending|on|from|by|before|deadline|registration|registrations|closes?|closing|"
    r"last date|happening|event date|dates?|till|until|runs?)\b:?",
    re.I,
)
_YEAR_RE = re.compile(r"\b(19|20)\d{2}\b")
_HAS_TIME_RE = re.compile(r"\b\d{1,2}(:\d{2})\s*(am|pm)?\b|\b\d{1,2}\s*(am|pm)\b", re.I)
_MONTHS = "jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec"
_DAY_RANGE_RE = re.compile(
    rf"^\s*(\d{{1,2}})\s*[-–—]\s*(\d{{1,2}})\s+((?:{_MONTHS})[a-z]*)\.?,?\s*(\d{{4}})?\s*$", re.I
)
_MONTH_DAY_RANGE_RE = re.compile(
    rf"^\s*((?:{_MONTHS})[a-z]*)\.?\s+(\d{{1,2}})\s*[-–—]\s*(\d{{1,2}}),?\s*(\d{{4}})?\s*$", re.I
)
_RANGE_SPLIT_RE = re.compile(r"\s+[-–—]\s+|\s*[–—]\s*|\s+to\s+|\s+till\s+|\s+until\s+", re.I)


@dataclass(frozen=True)
class ParsedDate:
    dt: datetime  # timezone-aware, in IST
    has_time: bool
    source_tz: str | None = None  # original zone if it was not IST

    def iso(self) -> str:
        if self.has_time:
            return self.dt.isoformat(timespec="minutes")
        return self.dt.date().isoformat()

    def end_of_day(self) -> datetime:
        """Treat a date-only deadline as the end of that day in IST."""
        if self.has_time:
            return self.dt
        return datetime.combine(self.dt.date(), time(23, 59), tzinfo=IST)


def _extract_tz(text: str) -> tuple[str, timezone | ZoneInfo | None, str | None]:
    m = _OFFSET_RE.search(text)
    if m:
        sign = 1 if m.group(1) == "+" else -1
        minutes = sign * (int(m.group(2)) * 60 + int(m.group(3) or 0))
        return text[: m.start()] + text[m.end() :], timezone(timedelta(minutes=minutes)), m.group(0).strip()
    m = _ABBR_RE.search(text)
    if m and (m.group(1) != "Z"):
        return text[: m.start()] + text[m.end() :], timezone(timedelta(minutes=_TZ_ABBR[m.group(1)])), m.group(1)
    return text, None, None


def _clean(text: str) -> str:
    text = _ORDINAL_RE.sub(r"\1", text)
    text = _WEEKDAY_RE.sub(" ", text)
    text = _NOISE_RE.sub(" ", text)
    text = text.replace("|", " ").replace("•", " ").replace("@", " ")
    return re.sub(r"\s+", " ", text).strip(" ,.-:")


def parse_date(text: str | None, now: datetime, *, year_hint: int | None = None) -> ParsedDate | None:
    """Parse one date / datetime. Returns None if the text does not contain a readable date."""
    if not text or not str(text).strip():
        return None
    raw = str(text).strip()
    low = raw.lower()
    if low in {"today"}:
        return ParsedDate(datetime.combine(now.astimezone(IST).date(), time(0), tzinfo=IST), False)
    if low in {"tomorrow"}:
        return ParsedDate(datetime.combine(now.astimezone(IST).date() + timedelta(days=1), time(0), tzinfo=IST), False)

    # ISO 8601 first: unambiguous.
    try:
        iso = datetime.fromisoformat(raw.replace("Z", "+00:00"))
        has_time = "T" in raw or " " in raw.strip()
        if iso.tzinfo is None:
            iso = iso.replace(tzinfo=IST)
        tz_name = None if iso.utcoffset() == timedelta(minutes=330) else str(iso.tzinfo)
        return ParsedDate(iso.astimezone(IST), has_time, tz_name)
    except ValueError:
        pass

    body, tz, tz_name = _extract_tz(raw)
    body = _clean(body)
    if not body or not re.search(r"\d", body):
        return None
    has_year = bool(_YEAR_RE.search(body))
    has_time = bool(_HAS_TIME_RE.search(body))
    now_ist = now.astimezone(IST)
    default = datetime(year_hint or now_ist.year, 1, 1)
    try:
        # Indian sites write 05/01/2027 as 5 January.
        parsed = du_parser.parse(body, dayfirst=True, fuzzy=True, default=default)
    except (ValueError, OverflowError):
        return None
    if not has_year and not re.search(rf"\b({_MONTHS})", body, re.I) and not re.search(r"\d{1,2}[/.]\d{1,2}", body):
        return None  # a bare number like "12" is not a date
    aware = parsed.replace(tzinfo=tz or IST)
    if tz is not None and aware.utcoffset() == timedelta(minutes=330):
        tz_name = None  # already Indian Standard Time
    result = aware.astimezone(IST)
    if not has_time:
        result = datetime.combine(aware.date(), time(0), tzinfo=IST)
    if not has_year and year_hint is None and result < now_ist - timedelta(days=60):
        # "Jan 10" seen in December means next January.
        try:
            result = result.replace(year=result.year + 1)
        except ValueError:
            return None
    return ParsedDate(result, has_time, tz_name)


def parse_date_range(text: str | None, now: datetime) -> tuple[ParsedDate | None, ParsedDate | None]:
    """Parse 'Jan 10 - 12, 2027', '10-12 Jan 2027', 'Dec 28, 2026 - Jan 2, 2027', or a single date."""
    if not text or not str(text).strip():
        return None, None
    raw = _ORDINAL_RE.sub(r"\1", str(text).strip())
    raw = _WEEKDAY_RE.sub(" ", raw)
    raw = re.sub(r"\s+", " ", raw).strip()

    m = _DAY_RANGE_RE.match(raw)
    if m:
        d1, d2, mon, yr = m.groups()
        tail = f"{mon} {yr or ''}".strip()
        return parse_date(f"{d1} {tail}", now), parse_date(f"{d2} {tail}", now)
    m = _MONTH_DAY_RANGE_RE.match(raw)
    if m:
        mon, d1, d2, yr = m.groups()
        tail = f", {yr}" if yr else ""
        return parse_date(f"{mon} {d1}{tail}", now), parse_date(f"{mon} {d2}{tail}", now)

    # Don't split ISO dates on their hyphens.
    parts = [p for p in _RANGE_SPLIT_RE.split(raw) if p.strip()]
    if len(parts) == 2:
        left, right = parts
        _, tz, tz_name = _extract_tz(raw)
        if tz_name and tz_name not in left:
            left = f"{left} {tz_name}"
        end = parse_date(right, now)
        year_hint = end.dt.year if end and _YEAR_RE.search(right) and not _YEAR_RE.search(left) else None
        start = parse_date(left, now, year_hint=year_hint)
        if start and end and end.dt < start.dt and not _YEAR_RE.search(left):
            # "Dec 28 - Jan 2, 2027": the start belongs to the previous year.
            try:
                start = ParsedDate(start.dt.replace(year=start.dt.year - 1), start.has_time, start.source_tz)
            except ValueError:
                pass
        if start and end is None and re.fullmatch(r"\d{1,2}", right.strip(" ,")):
            try:
                end = ParsedDate(start.dt.replace(day=int(right.strip(" ,"))), start.has_time, start.source_tz)
            except ValueError:
                end = None
        return start, end
    single = parse_date(raw, now)
    return single, None


# ---------------------------------------------------------------- mode, region

def normalise_mode(*texts: str | None) -> str:
    blob = " ".join(t for t in texts if t).lower()
    if not blob.strip():
        return "not stated"
    if "hybrid" in blob or ("online" in blob and re.search(r"offline|in[- ]person|on[- ]?site", blob)):
        return "hybrid"
    if re.search(r"\b(online|virtual|remote|digital|zoom|discord)\b", blob):
        return "online"
    if re.search(r"\b(offline|in[- ]person|on[- ]?site|venue|campus|physical)\b", blob):
        return "on-site"
    return "not stated"


_INDIAN_PLACES = (
    "india", "vellore", "chennai", "bengaluru", "bangalore", "hyderabad", "mumbai", "pune", "delhi", "noida",
    "gurugram", "gurgaon", "kolkata", "ahmedabad", "jaipur", "kochi", "coimbatore", "trichy", "tiruchirappalli",
    "chandigarh", "bhubaneswar", "indore", "lucknow", "goa", "manipal", "kharagpur", "kanpur", "roorkee",
    "guwahati", "warangal", "surathkal", "mangalore", "mangaluru", "mysore", "mysuru", "visakhapatnam", "vizag",
    "amaravati", "patna", "bhopal", "nagpur", "thiruvananthapuram", "trivandrum", "madurai", "vijayawada",
    "tamil nadu", "karnataka", "kerala", "maharashtra", "telangana", "andhra pradesh", "gujarat", "rajasthan",
    "west bengal", "odisha", "punjab", "haryana", "uttar pradesh", "madhya pradesh", "bihar", "assam",
)


def normalise_region(mode: str, location: str | None) -> str:
    loc = (location or "").strip()
    low = loc.lower()
    if mode == "online" and (not loc or re.search(r"online|virtual|remote", low)):
        return "Online"
    if not loc or re.fullmatch(r"(online|virtual|remote|tba|tbd|to be announced)", low):
        return "Online" if mode == "online" else "not stated"
    if any(re.search(rf"\b{re.escape(p)}\b", low) for p in _INDIAN_PLACES):
        return "India"
    return "International / other"


# ---------------------------------------------------------------- money, team size, fee

# Approximate conversion rates, used ONLY to compare prize pools when ranking. Displayed prizes are always verbatim.
_FX_TO_INR = {"inr": 1.0, "usd": 85.0, "eur": 92.0, "gbp": 108.0}
_CURRENCY_RE = re.compile(
    r"(?P<cur>₹|rs\.?|inr|\$|usd|us\$|€|eur|£|gbp)\s*(?P<num>\d[\d,]*(?:\.\d+)?)\s*(?P<suf>k|lakhs?|lacs?|l|cr|crores?|m|mn|million)?\b"
    r"|(?P<num2>\d[\d,]*(?:\.\d+)?)\s*(?P<suf2>k|lakhs?|lacs?|l|cr|crores?|m|mn|million)?\s*(?P<cur2>inr|usd|rupees|dollars|eur|gbp)\b",
    re.I,
)
_SUFFIX_MULT = {"k": 1e3, "l": 1e5, "lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "cr": 1e7, "crore": 1e7,
                "crores": 1e7, "m": 1e6, "mn": 1e6, "million": 1e6}


def _cur_key(cur: str) -> str:
    cur = cur.lower().rstrip(".")
    if cur in {"₹", "rs", "inr", "rupees"}:
        return "inr"
    if cur in {"$", "usd", "us$", "dollars"}:
        return "usd"
    if cur in {"€", "eur"}:
        return "eur"
    return "gbp"


def parse_prize_inr(text: str | None) -> float | None:
    """Largest money amount in the text, converted to approximate INR. None if no amount is stated."""
    if not text:
        return None
    best = None
    for m in _CURRENCY_RE.finditer(text):
        num = m.group("num") or m.group("num2")
        cur = m.group("cur") or m.group("cur2")
        suf = (m.group("suf") or m.group("suf2") or "").lower()
        try:
            value = float(num.replace(",", ""))
        except ValueError:
            continue
        value *= _SUFFIX_MULT.get(suf, 1)
        value *= _FX_TO_INR[_cur_key(cur)]
        if best is None or value > best:
            best = value
    return best


_WORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8}


def parse_team_size(text: str | None) -> tuple[int | None, int | None]:
    if not text:
        return None, None
    low = text.lower()
    for word, n in _WORDS.items():
        low = re.sub(rf"\b{word}\b", str(n), low)
    m = re.search(r"(\d{1,2})\s*(?:-|–|to)\s*(\d{1,2})\s*(?:members?|participants?|people|persons?)?", low)
    if m and int(m.group(1)) <= int(m.group(2)) <= 15:
        return int(m.group(1)), int(m.group(2))
    m = re.search(r"(?:up to|upto|max(?:imum)?(?: of)?|at most|not more than)\s*(\d{1,2})", low)
    if m:
        return (1 if re.search(r"individual|solo", low) else None), int(m.group(1))
    m = re.search(r"(?:min(?:imum)?(?: of)?|at least)\s*(\d{1,2})", low)
    if m:
        return int(m.group(1)), None
    m = re.search(r"teams? of (\d{1,2})\b", low)
    if m:
        return int(m.group(1)), int(m.group(1))
    if re.search(r"\b(individual|solo)\b", low) and "team" not in low:
        return 1, 1
    return None, None


def normalise_fee(text: str | None) -> str:
    if not text or not text.strip():
        return "not stated"
    low = text.lower()
    if re.search(r"\b(free|no (registration )?fee|zero fee|free of cost)\b", low):
        return "Free"
    if _CURRENCY_RE.search(text):
        return text.strip()[:120]
    return "not stated"


# ---------------------------------------------------------------- type and interests

def classify_type(name: str, *texts: str | None) -> str:
    blob = " ".join([name, *[t for t in texts if t]]).lower()
    name_low = name.lower()
    if re.search(r"hack|buildathon|build-a-thon|codeathon|makeathon|datathon", name_low):
        return "hackathon"
    if re.search(r"ideathon|challenge|contest|competition|\bctf\b|capture the flag|olympiad|case study", name_low):
        return "competition"
    if re.search(r"workshop|bootcamp|webinar|masterclass|study jam|session", name_low):
        return "workshop"
    if re.search(r"conference|summit|meetup|devfest|\bcon\b|expo|symposium|io extended|tech talk", name_low):
        return "conference"
    if re.search(r"hackathon", blob):
        return "hackathon"
    return "other"


INTEREST_KEYWORDS: dict[str, tuple[str, ...]] = {
    "ai-ml": ("ai", "artificial intelligence", "machine learning", "ml", "genai", "generative", "llm", "deep learning",
              "computer vision", "nlp", "agent", "agents", "gemini", "neural", "openai"),
    "web": ("web", "frontend", "front-end", "backend", "full stack", "fullstack", "react", "javascript", "next.js",
            "node", "website", "saas"),
    "web3": ("web3", "blockchain", "crypto", "defi", "ethereum", "solana", "polygon", "nft", "smart contract", "dao",
             "aptos", "starknet", "bitcoin"),
    "security": ("security", "cyber", "cybersecurity", "ctf", "infosec", "ethical hacking", "privacy", "forensics"),
    "design": ("design", "ui", "ux", "ui/ux", "figma", "product design", "designathon"),
    "mobile": ("mobile", "android", "ios", "flutter", "react native", "app development"),
    "cloud-devops": ("cloud", "devops", "kubernetes", "docker", "aws", "gcp", "google cloud", "azure", "serverless"),
    "data": ("data", "data science", "analytics", "datathon", "big data", "visualization", "kaggle"),
    "iot-hardware": ("iot", "hardware", "embedded", "robotics", "arduino", "raspberry", "drone", "electronics", "makeathon"),
    "fintech": ("fintech", "finance", "payments", "banking", "upi", "trading"),
    "health": ("health", "healthcare", "medtech", "medical", "biotech", "wellness"),
    "sustainability": ("sustainability", "climate", "green", "energy", "environment", "sdg", "agritech", "agriculture"),
    "open": ("open innovation", "open theme", "any theme", "open track", "social good", "smart india"),
}


def interest_tags(*texts: str | None) -> list[str]:
    blob = " " + " ".join(t for t in texts if t).lower() + " "
    tags = []
    for tag, words in INTEREST_KEYWORDS.items():
        if any(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", blob) for w in words):
            tags.append(tag)
    return tags


def canonical_name(name: str) -> str:
    """Name used for de-duplication: lower case, no year, no edition numbers, no filler words."""
    low = name.lower()
    low = re.sub(r"\b(19|20)\d{2}\b|'\d{2}\b", " ", low)
    low = re.sub(r"\b(\d+(st|nd|rd|th)?\s+edition|season\s*\d+|v\d+(\.\d+)?)\b", " ", low)
    low = re.sub(r"[^a-z0-9 ]+", " ", low)
    low = re.sub(r"\b(the|a|an|presents|by|edition|official|registration|register|india)\b", " ", low)
    return re.sub(r"\s+", " ", low).strip()


def today_ist(now: datetime) -> date:
    return now.astimezone(IST).date()

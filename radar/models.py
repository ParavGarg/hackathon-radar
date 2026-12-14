"""Typed request and result objects (stage 1 of the pipeline + the output schema)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

NOT_STATED = "not stated"

INTEREST_TAGS: dict[str, str] = {
    "ai-ml": "AI & machine learning",
    "web": "Web development",
    "web3": "Web3 & blockchain",
    "security": "Security",
    "design": "Design / UI-UX",
    "mobile": "Mobile apps",
    "cloud-devops": "Cloud & DevOps",
    "data": "Data science & analytics",
    "iot-hardware": "IoT & hardware",
    "fintech": "Fintech",
    "health": "Health tech",
    "sustainability": "Climate & sustainability",
    "open": "Open innovation / any theme",
}

ModePref = Literal["any", "online", "hybrid", "on-site"]
EventMode = Literal["online", "hybrid", "on-site", "not stated"]
EventType = Literal["hackathon", "workshop", "conference", "competition", "other"]
EligibilityLabel = Literal["eligible", "likely_eligible", "not_eligible", "unclear"]
EventStatus = Literal["open", "closed", "cancelled", "unverified"]


class StudentProfile(BaseModel):
    institution: str = Field("Vellore Institute of Technology, Vellore", min_length=2, max_length=200)
    year_of_study: int = Field(2, ge=1, le=6)
    degree_level: Literal["ug", "pg", "phd"] = "ug"
    team_size: int = Field(1, ge=1, le=10)
    # Only used to interpret "women only" events. None = not shared, so such events are labelled "unclear".
    women_only_eligible: bool | None = None


class SearchRequest(BaseModel):
    window_days: int = Field(60, ge=1, le=180)
    interests: list[str] = Field(default_factory=lambda: ["ai-ml", "web"], min_length=1)
    mode: ModePref = "any"
    region: str = Field("", max_length=100)
    profile: StudentProfile = Field(default_factory=StudentProfile)
    sources: list[str] | None = None  # None = all enabled-by-default sources

    @field_validator("interests")
    @classmethod
    def _known_interests(cls, value: list[str]) -> list[str]:
        cleaned = []
        for tag in value:
            tag = tag.strip().lower()
            if tag not in INTEREST_TAGS:
                raise ValueError(f"unknown interest '{tag}'. Known: {', '.join(INTEREST_TAGS)}")
            if tag not in cleaned:
                cleaned.append(tag)
        return cleaned

    @field_validator("region")
    @classmethod
    def _strip_region(cls, value: str) -> str:
        return value.strip()


class RawEvent(BaseModel):
    """One event as read from one source, before normalisation. All text is as shown on the page."""

    source: str
    source_kind: str
    found_on: str  # URL of the page the card/result was read from
    name: str
    event_url: str | None = None
    registration_url: str | None = None
    organiser: str | None = None
    start_text: str | None = None
    end_text: str | None = None
    deadline_text: str | None = None
    mode_text: str | None = None
    location_text: str | None = None
    eligibility_text: str | None = None
    team_size_text: str | None = None
    fee_text: str | None = None
    prize_text: str | None = None
    themes: list[str] = Field(default_factory=list)
    status_text: str | None = None
    description: str | None = None
    retrieved_at: datetime
    detail_read_by: str | None = None  # "tinyfetch" / "tinyagent" once the detail page was read


class SourceLink(BaseModel):
    source: str
    url: str


class Event(BaseModel):
    """The output schema from the bounty brief, plus ranking fields."""

    id: str
    event_name: str
    organiser: str = NOT_STATED
    type: EventType = "other"
    start_date: str | None = None  # ISO 8601 in IST
    end_date: str | None = None
    registration_deadline: str = NOT_STATED  # ISO 8601 in IST or "not stated"
    mode: EventMode = "not stated"
    venue: str = NOT_STATED
    region: str = NOT_STATED
    eligibility_text: str = NOT_STATED
    eligibility_label: EligibilityLabel = "unclear"
    eligibility_reason: str = ""
    team_size: str = NOT_STATED
    fee: str = NOT_STATED
    prize_pool: str = NOT_STATED
    themes: list[str] = Field(default_factory=list)
    interest_tags: list[str] = Field(default_factory=list)
    event_url: str | None = None
    registration_url: str | None = None
    sources: list[SourceLink] = Field(default_factory=list)
    retrieved_at: str
    status: EventStatus = "unverified"
    status_reason: str = ""
    verified_at: str | None = None
    days_remaining: int | None = None
    rank_score: float = 0.0
    rank_rationale: str = ""
    notes: list[str] = Field(default_factory=list)

    # Parsed helpers (not exported to CSV, kept in JSON for transparency)
    prize_inr_estimate: float | None = None
    team_min: int | None = None
    team_max: int | None = None
    status_hint: str | None = None  # status label copied from the listing / page, e.g. "Registrations closed"


class SourceReport(BaseModel):
    source: str
    label: str
    kind: str
    status: Literal["pending", "running", "ok", "empty", "failed", "skipped"] = "pending"
    events_found: int = 0
    method: str = ""
    message: str = ""
    duration_s: float | None = None


class ScanResult(BaseModel):
    scan_id: str
    request: SearchRequest
    started_at: str
    finished_at: str | None = None
    events: list[Event] = Field(default_factory=list)
    excluded: list[Event] = Field(default_factory=list)  # closed / past / outside window, kept for transparency
    sources: list[SourceReport] = Field(default_factory=list)
    stats: dict[str, int] = Field(default_factory=dict)
    explanation: str = ""

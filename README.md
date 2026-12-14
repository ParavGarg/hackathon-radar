# 📡 Hackathon Radar

> **Never miss an event you could have joined.**
> An agent that finds, de-duplicates, verifies and ranks upcoming hackathons and tech events that a **VIT Vellore** student can actually join. It uses **TinyFish** on the live web for every result.

Built at the **TinyFish × GDG Build Day**, GDG on Campus, VIT Vellore. Bounty 3: *Hackathon Radar*.

**Demo video:** _add link_ · **Team:** _add names_

---

## Contents

- [The problem](#the-problem)
- [What it does](#what-it-does)
- [How it uses TinyFish](#how-it-uses-tinyfish)
- [Architecture](#architecture)
- [Sources](#sources)
- [Eligibility reasoning](#eligibility-reasoning)
- [Ranking](#ranking)
- [Output schema](#output-schema)
- [Quick start](#quick-start)
- [Using it](#using-it)
- [Requirements coverage](#requirements-coverage)
- [Edge cases](#edge-cases)
- [Trust, safety and responsible use](#trust-safety-and-responsible-use)
- [Cost and reliability](#cost-and-reliability)
- [Tests](#tests)
- [Project structure](#project-structure)
- [Known limitations](#known-limitations)
- [Roadmap](#roadmap)

---

## The problem

Hackathons are announced on Devfolio, Unstop, Luma, Devpost, MLH, GDG pages and dozens of college websites. The same event appears in several places with slightly different names and dates. Eligibility is free text ("final year only", "students of X institute only", "teams of 2–4"), dates come in every format and time zone, and the registration deadline is often not the event date. Events also close, get postponed or are cancelled while their listings stay online. Students usually find the right event after registration has closed.

## What it does

You give it a time window (default **60 days**), your interests, an optional mode/region preference and a short profile (institution, year, degree level, team size). Then it:

1. **Collects** listings live from Devfolio, Unstop, Luma, Devpost, MLH and GDG Community. It also searches the open web for college and community event pages.
2. **Reads each event's own page** for dates, deadline, mode, venue, eligibility, team size, fee, prizes, themes and the registration link.
3. **Normalises** all dates to **ISO 8601 in IST** (converting from PST, UTC, GMT+x and others) and standardises the mode to online, hybrid or on-site.
4. **Merges cross-listed events** using fuzzy name matching plus dates and organiser, **keeping every source link**. When sources disagree on dates it says so.
5. **Labels eligibility** for your profile as `eligible`, `likely_eligible`, `not_eligible` or `unclear`, with a one-sentence reason that quotes the source.
6. **Verifies at run time** that each registration link opens and registration is still open, and computes the **days remaining**.
7. **Ranks** by interest match, deadline urgency, prize pool, effort and eligibility, and **shows why** for every event.
8. **Presents** a filterable list and a month **calendar view**, with **CSV, JSON and .ics** export and a copy-paste **digest** for WhatsApp or email.

Two extras that go beyond the brief:

- **Re-rank without re-scraping.** After a scan you can change interests or profile and click *Re-rank*. Eligibility and ranking are recomputed on the events already read, with **zero new TinyFish calls**.
- **Live progress and cost meter.** Each source shows its status, method and timing while it runs, partial results stream in, and the summary shows how many TinyAgent runs, TinyFetch URLs and TinySearch calls the scan used.

> **Design principle:** when the source text does not settle eligibility, the label is **`unclear`**, not a guess. A closed or past event is **never** shown as open. Closed and out-of-window events are listed separately for transparency.

## How it uses TinyFish

All web access goes through the official Python SDK ([`tinyfish`](https://pypi.org/project/tinyfish/)) in [`radar/tinyfish_client.py`](radar/tinyfish_client.py). Each job uses the cheapest tool that can do it.

| TinyFish tool | Where | Why this tool |
|---|---|---|
| **TinyAgent** (`agent.run` with `output_schema`) | Listing pages of Devfolio, Unstop, Luma, Devpost, MLH and GDG: apply "upcoming / open" filters, scroll or paginate, and return every event card as structured JSON | These pages are dynamic and need clicks, filters and infinite scroll |
| **TinySearch** (`search.query`) | Finding college and community event pages on the open web (India-targeted, recent). Also the fallback when a platform's TinyAgent run fails or returns nothing (domain-restricted search) | Cheap discovery; no browser needed |
| **TinyFetch** (`fetch.get_contents`, markdown, batches of 10) | Reading every event's own page for details, and **re-opening registration links** during verification | Cheap; pages that need no interaction |
| **TinyAgent** again (capped) | Only for event pages TinyFetch could not read well enough (still missing dates or eligibility). At most `RADAR_MAX_AGENT_DETAIL_RUNS` (default 6) per scan, most relevant first | Spends agent credits only where needed |

Unstop is requested with the **stealth browser profile** and an India proxy. Any block (CAPTCHA, login wall, bot check) is **reported in the UI as a failed source, never bypassed**.

TinyMonitor, TinyResearch, TinySet and TinyBrowser are **not** used.

## Architecture

The code follows the seven-stage reference pipeline. Each stage is a separate module with its own tests.

```
 ┌──────────────────┐   ┌───────────────────┐   ┌───────────────────┐   ┌────────────────────┐
 │ 1 Input/profile  │──▶│ 2 Discovery       │──▶│ 3 Extraction      │──▶│ 4 Normalisation    │
 │ models.py        │   │ extract.py        │   │ extract.py        │   │ normalize.py       │
 │ pydantic checks  │   │ TinyAgent listing │   │ TinyFetch pages,  │   │ dedupe.py          │
 │                  │   │ TinySearch (web,  │   │ page_parser.py,   │   │ ISO dates in IST,  │
 │                  │   │ fallback)         │   │ capped TinyAgent  │   │ fuzzy merge        │
 └──────────────────┘   └───────────────────┘   └───────────────────┘   └─────────┬──────────┘
                                                                                  │
 ┌──────────────────┐   ┌───────────────────┐   ┌──────────────────────────────┐  │
 │ 7 Presentation   │◀──│ 5 Eligibility and │◀──│ 6 Verification               │◀─┘
 │ app.py, static/  │   │   ranking         │   │ verify.py: re-open links     │
 │ export.py, cli.py│   │ eligibility.py    │   │ with TinyFetch, open/closed/ │
 │ CSV JSON .ics    │   │ ranking.py        │   │ cancelled/unverified         │
 └──────────────────┘   └───────────────────┘   └──────────────────────────────┘
```

| Stage | Module | What it does |
|---|---|---|
| 1. Input & profile | [`radar/models.py`](radar/models.py) | `SearchRequest` and `StudentProfile` (pydantic). Rejects unknown interests and out-of-range values |
| 2. Discovery | [`radar/extract.py`](radar/extract.py) `discover_source` | TinyAgent listing per platform, TinySearch for open-web college/community pages, TinySearch fallback per platform |
| 3. Extraction | [`radar/extract.py`](radar/extract.py) `enrich_details`, [`radar/page_parser.py`](radar/page_parser.py) | TinyFetch each event page. The parser only reads values the page labels ("Registration closes:", an "Eligibility" heading, …) and keeps the text verbatim |
| 4. Normalisation | [`radar/normalize.py`](radar/normalize.py), [`radar/dedupe.py`](radar/dedupe.py) | Dates and ranges to ISO in IST, mode, region, team size, fee, prize (INR estimate), event type, interest tags; union-find de-duplication |
| 5. Enrichment & ranking | [`radar/eligibility.py`](radar/eligibility.py), [`radar/ranking.py`](radar/ranking.py) | Eligibility label and reason; 0–100 score with rationale |
| 6. Verification | [`radar/verify.py`](radar/verify.py) | Date checks, then re-open each registration link and read open/closed/cancelled markers |
| 7. Presentation & export | [`radar/app.py`](radar/app.py), [`static/`](static), [`radar/export.py`](radar/export.py), [`radar/cli.py`](radar/cli.py) | Web UI with streamed progress, list and calendar views, filters, CSV / JSON / .ics / digest, CLI |

[`radar/pipeline.py`](radar/pipeline.py) runs the stages as an async generator, so progress and partial results stream to the browser as NDJSON.

**Stack:** Python 3.11+, FastAPI and Uvicorn, the official `tinyfish` SDK, RapidFuzz (fuzzy matching), python-dateutil, and a plain HTML/CSS/JavaScript front end with no build step.

## Sources

Sources live in [`radar/sources.json`](radar/sources.json). That file says **where to look** and contains **no event names, dates or links**. Nothing about events is hardcoded anywhere.

| Source | Kind | Default | How it's read |
|---|---|---|---|
| [Devfolio](https://devfolio.co/hackathons) | platform | on | TinyAgent (filters + scroll), TinySearch fallback |
| [Unstop](https://unstop.com/hackathons) | platform | on | TinyAgent with stealth profile, TinySearch fallback |
| [Luma](https://luma.com/discover) | platform | on | TinyAgent (search / categories, India or online), TinySearch fallback |
| [Devpost](https://devpost.com/hackathons) | community | on | TinyAgent (upcoming + open filters), TinySearch fallback |
| [Major League Hacking](https://mlh.io) | community | on | TinyAgent (navigates to the current season's events), TinySearch fallback |
| [GDG Community](https://gdg.community.dev/events/) | community | on | TinyAgent (upcoming events, India / online), TinySearch fallback |
| [Hack2skill](https://hack2skill.com) | community | off | TinyAgent, TinySearch fallback |
| College & community websites | college | on | TinySearch (India, recent) for queries built from your interests and the current/next month, then TinyFetch. Platform and social-media domains are excluded |

Sources can be switched on and off per scan in the UI or with `--sources` on the CLI.

## Eligibility reasoning

[`radar/eligibility.py`](radar/eligibility.py) reads the eligibility text exactly as the source wrote it and applies transparent rules. Every rule quotes the words it matched.

| Rule | Example source text | Result for a 2nd-year VIT UG student |
|---|---|---|
| Open to everyone | "Open to all college students" | `eligible` |
| Named institution | "Only for students of IIT Madras" | `not_eligible` |
| Your institution | "Open only to students of VIT Vellore" | `eligible` |
| Intra-college event | "Intra-college hackathon" (organiser is not your institution) | `not_eligible` |
| Year of study | "Final year students only" / "1st to 3rd year" | `not_eligible` / `eligible` |
| Degree level | "Postgraduates only" | `not_eligible` |
| School or professionals | "Classes 9–12", "Working professionals only" | `not_eligible` |
| Team size above maximum | "Teams of 1–2" with a team of 3 | `not_eligible` |
| Team size below minimum | "Teams of 2–4" when solo | `likely_eligible` (needs teammates) |
| Women-only | "Women-only hackathon" | `unclear` unless you set the optional profile choice |
| Country | "Residents of the United States only" / "Indian citizens only" | `unclear` / `likely_eligible` |
| Only "students" mentioned | "Students can participate" | `likely_eligible` |
| No text, or wording not recognised | (nothing) / "See the rulebook PDF" | `unclear` |

## Ranking

[`radar/ranking.py`](radar/ranking.py) gives each event a score from 0 to 100:

| Factor | Points | How |
|---|---|---|
| Interest match | up to 40 | 28 for one matched interest, +6 for each extra one. Open-theme events get 15; events with no stated themes get 8 |
| Deadline urgency | up to 25 | Days to deadline (or to start if no deadline): ≤3 → 25, ≤7 → 22, ≤14 → 18, ≤30 → 12, ≤60 → 8, more → 4; none stated → 5 |
| Prize pool | up to 15 | ≥₹10 L → 15, ≥₹2 L → 12, ≥₹50 k → 9, ≥₹10 k → 6, smaller → 4; not stated → 3 |
| Effort / fit | up to 10 | Mode vs. your preference, +2 if it is in your preferred region, −3 on-site abroad, −2 for events over 3 days, −2 for a paid entry |
| Eligibility | up to 10 | eligible 10, likely 7, unclear 4, not eligible 0 |

Results are ordered by status first (verified open, then unverified). Within each status, not-eligible events come last, and the rest are sorted by score. Each card shows the breakdown, for example: *matches AI & machine learning (+28) · registration closes in 5 days (+22) · prizes ₹1,00,000 (+9) · online (+10) · eligible (+10)*.

Prize amounts in other currencies are converted to INR at fixed approximate rates (USD 85, EUR 92, GBP 108) **only to compare prizes**. The prize shown is always the source's own text.

## Output schema

Every event has these fields (CSV and JSON export):

| Field | Description |
|---|---|
| `event_name`, `organiser` | As published |
| `type` | `hackathon`, `workshop`, `conference`, `competition` or `other` |
| `start_date`, `end_date` | ISO 8601 in IST (`YYYY-MM-DD`, or with time `YYYY-MM-DDTHH:MM+05:30`) |
| `registration_deadline` | ISO date in IST or `not stated` |
| `days_remaining` | Days until the registration deadline (when stated) |
| `mode`, `venue`, `region` | `online` / `hybrid` / `on-site` / `not stated`, venue as published, `India` / `Online` / `International / other` |
| `eligibility_text` | Eligibility exactly as written on the source |
| `eligibility_label`, `eligibility_reason` | `eligible`, `likely_eligible`, `not_eligible` or `unclear`, with the reason |
| `team_size`, `fee`, `prize_pool` | As stated, otherwise `not stated` |
| `themes` | Tracks or topics |
| `event_url`, `registration_url` | Event page and registration link |
| `sources` | Every platform the event was found on, with its URL |
| `retrieved_at`, `verified_at` | When the event was read, and when its link was checked |
| `status`, `status_reason` | `open`, `closed`, `cancelled` or `unverified`, and why |
| `rank_score`, `rank_rationale` | Score and its breakdown |
| `notes` | For example "Sources disagree on the start date: devfolio says …, unstop says …" |

The JSON export also contains the request, a per-source report (status, method, events found, duration, error) and TinyFish usage counts.

## Quick start

**Requirements:** Python 3.11 or newer, and a TinyFish API key from [agent.tinyfish.ai/api-keys](https://agent.tinyfish.ai/api-keys).

```bash
git clone https://github.com/<your-<ParavGarg>>/hackathon-radar.git
```

```bash
cd hackathon-radar
```

```bash
python -m venv .venv
```

```bash
source .venv/bin/activate
```

(On Windows: `.venv\Scripts\activate`)

```bash
pip install -r requirements.txt
```

```bash
cp .env.example .env
```

Open `.env` and set `TINYFISH_API_KEY=...`. The file is git-ignored, so the key never enters the repository.

**Run the web app:**

```bash
uvicorn radar.app:app --port 8000
```

Then open http://localhost:8000.

**Or run from the terminal:**

```bash
python -m radar.cli --interests ai-ml,web --days 60 --year 2 --team 3 --out results
```

This prints the progress and a digest, and writes `results.json`, `results.csv`, `results.ics` and `results.txt`. Run `python -m radar.cli --help` for all options (mode, region, institution, degree, sources).

Without a key the app starts, shows a red "TINYFISH_API_KEY missing" badge and refuses to scan. It **never** falls back to sample data.

## Using it

1. Choose the **time window**, **interests** and, optionally, **mode** and **region**.
2. Fill in your **profile**: institution (default: VIT Vellore), year, degree level, team size, and optionally whether women-only events apply to you.
3. Pick the **sources** and click **Scan the live web**. A full scan takes a few minutes because agents work on real websites. Each source shows its progress, and events found so far appear as each source finishes.
4. **Filter** by text, eligibility, status, mode or type. Switch between the **List** and **Calendar** views.
5. **Export** CSV, JSON or `.ics` (event days plus a deadline reminder one day before), or **copy the digest**.
6. Change interests or profile and click **Re-rank (no new calls)** to see a different ranking instantly.

## Requirements coverage

| ID | Requirement | Where it is met |
|---|---|---|
| FR-3.1 | Devfolio, Unstop, Luma + ≥3 college/community sites | `sources.json`: Devpost, MLH, GDG Community (+ optional Hack2skill) and open-web college/community discovery |
| FR-3.2 | Remove duplicates, keep every source link | `dedupe.py`: URL match or fuzzy name ≥ 88 + start dates within 3 days (or organiser match); merged event keeps all `sources` |
| FR-3.3 | Eligibility label + reason; `unclear` over guessing | `eligibility.py` (see table above) |
| FR-3.4 | Never show a closed/past event as open | `verify.py`: past end date or deadline → `closed` before any fetch; "registrations closed" / "cancelled" on the page → `closed` / `cancelled`; such events go to a separate section |
| FR-3.5 | Different results for different interests/profiles | `ranking.py` and `eligibility.py` depend on both; tested in `test_verify_rank_export.py` and `test_pipeline.py` |
| FR-3.6 | Working registration link verified at run time for every open event | `open` is set only when the registration page was read by TinyFetch during this scan and shows no closed marker |
| FR-3.7 | Export CSV or JSON and a calendar file | `export.py`: CSV, JSON, RFC 5545 `.ics` |
| FR-3.8 | Never register the user | Agent goals forbid logging in, signing up, RSVPing or submitting forms; Fetch and Search only read |

When fewer than 15 events are found, the summary explains why and names the sources that failed or returned nothing (acceptance criterion 1).

## Edge cases

| Case | Behaviour |
|---|---|
| "Coming soon" or no dates | Kept, with dates `not stated`; status stays `unverified` unless the registration page shows it is open |
| Registration closed but event still in the future | `closed` (deadline passed, or the page says so) |
| Cancelled or postponed | `cancelled`, from the listing label or the page text |
| Paid or invite-only events | `fee` shows the stated fee; paid entry lowers the effort score |
| Restricted to institutions, genders or years | Matched against the profile; see [Eligibility reasoning](#eligibility-reasoning) |
| Online events in other time zones | Converted to IST, with a note naming the original zone |
| Same event under different names or dates on two platforms | Merged (dates within 3 days); a note shows each source's date when they disagree |
| Same name, different events (e.g. DevFests of different chapters) | Not merged when dates differ by more than 3 days or organisers differ |
| Source blocked, login wall or CAPTCHA | Reported as a failed source with the reason; the other sources continue |
| A source times out | Stopped after `RADAR_SOURCE_TIMEOUT_S`; reported; the scan continues |

## Trust, safety and responsible use

- **No fabricated data.** Every value comes from a page read during the scan. Missing values are `not stated`. Search snippets are never used as evidence; only fetched pages are.
- **Provenance everywhere.** Each event shows every source link, `retrieved_at` and `verified_at`.
- **Honest uncertainty.** `unclear` eligibility and `unverified` status are normal results, not errors.
- **Read-only.** No logins, sign-ups, registrations or form submissions.
- **Site rules respected.** Blocks are reported, never bypassed. Concurrency is limited and results are cached, so no page is processed twice for the same query.
- **Privacy.** The profile is used only for the current scan. Scans are kept in server memory (last 20) and are not written to disk or logged.
- **XSS-safe UI.** Scraped text is inserted with `textContent`, and only `http(s)` links are rendered.
- **Secrets.** `TINYFISH_API_KEY` is read from the environment / `.env` (git-ignored).
- **Informational only.** Results are time-stamped. Always confirm on the official page before acting.

## Cost and reliability

- **Cheapest tool first.** TinySearch and TinyFetch do discovery and reading; TinyAgent is used only for dynamic listing pages and a capped number of hard detail pages.
- **Session cache** for every Search, Fetch and Agent call (`RADAR_CACHE_TTL_S`, default 30 min), optionally on disk (`RADAR_CACHE_DIR`) so restarts don't spend credits again. Verification bypasses the cache unless the page was read earlier in the same scan.
- **Bounded concurrency**: 3 agent runs and 3 fetch batches at once by default.
- **Timeouts** per agent run, per fetched URL and per source.
- **Retries only on transient failures** (rate limit, connection error, 5xx), with backoff. Out-of-credits and invalid-key errors are reported clearly.
- **Fault isolation.** One failing source never stops the scan.
- **Streaming.** Progress and partial results reach the browser while agents run.
- **Re-rank** reuses the events already read for new profiles at no cost.

## Tests

```bash
pip install -r requirements-dev.txt
```

```bash
pytest
```

The 53 tests run offline in a few seconds:

| File | Covers |
|---|---|
| `test_normalize.py` | Date ranges, year rollover, time-zone conversion to IST, prizes, team size, mode/region/fee, event type, interest tags, the page parser |
| `test_dedupe_eligibility.py` | Cross-listed merges with all links kept, same-name different-event cases, every eligibility rule |
| `test_verify_rank_export.py` | Each verification outcome (closed / open / cancelled / unverified), different profiles giving different rankings, CSV / .ics / digest |
| `test_pipeline.py` | A full scan: a blocked source reported while others continue, the TinySearch fallback, de-duplication, the window filter, past events never open, re-rank with no new calls |
| `test_tinyfish_client.py` | Contract test against the real `tinyfish` SDK with only the HTTP transport stubbed: request shapes, caching, fresh verification fetches, blocked runs, bad keys |
| `test_app.py` | API: streaming scan, exports, re-rank, input validation, refusing to scan without a key |

`tests/fakes.py` is an offline stand-in for TinyFish that **only the tests** use. The app never imports it.

## Project structure

```
hackathon-radar/
├── radar/
│   ├── app.py              FastAPI server and API
│   ├── cli.py              command-line scan
│   ├── config.py           settings from environment variables
│   ├── models.py           request, profile, event and report types
│   ├── sources.json        where to look (no event data)
│   ├── sources.py          loads sources.json
│   ├── tinyfish_client.py  TinyFish SDK wrapper: limits, timeouts, retries, cache, usage counts
│   ├── extract.py          stages 2-3: listings, web discovery, detail pages
│   ├── page_parser.py      reads labelled fields from page text
│   ├── normalize.py        dates (IST), mode, region, prizes, team size, type, interests
│   ├── dedupe.py           fuzzy merge of cross-listed events
│   ├── eligibility.py      eligibility labels and reasons
│   ├── verify.py           run-time link and status checks
│   ├── ranking.py          score and rationale
│   ├── export.py           CSV, JSON, .ics, digest
│   └── pipeline.py         runs the seven stages and streams progress
├── static/                 index.html, app.js, style.css (no build step)
├── tests/                  offline test suite
├── .env.example
├── requirements.txt
├── requirements-dev.txt
└── pytest.ini
```

## Known limitations

- **Live-site variability.** Platform layouts change. When a TinyAgent listing fails or returns nothing, the TinySearch fallback finds fewer events, and the UI says which method was used.
- **Pattern-based page reading.** `page_parser.py` reads only labelled values. Details shown only in images or PDFs, or in unusual wording, come out as `not stated`. The capped TinyAgent detail pass covers some of these.
- **Eligibility rules are English-only patterns.** Unusual wording is labelled `unclear` rather than guessed.
- **Date-only times are taken as IST.** When a page gives a date without a time zone, it is treated as an Indian date.
- **Results are kept in memory only**, so they reset when the server restarts. Use the exports to keep them.

## Roadmap

- TinyMonitor watch on the sources, with an alert when a new matching event appears
- Weekly digest sent by email or Telegram
- One-click "add to Google Calendar"
- Team-formation helper for students looking for teammates for the same event

## Acknowledgements

- [TinyFish](https://tinyfish.ai) for the web agent platform and SDK
- GDG on Campus, VIT Vellore, for the TinyFish × GDG Build Day
- Built with AI-assisted development, as permitted by the event rules

---

<sub>Hackathon Radar reads and reports only. Event details are time-stamped and informational. Always confirm on the official event page before registering.</sub>

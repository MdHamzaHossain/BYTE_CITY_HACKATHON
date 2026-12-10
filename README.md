# Night Watch: fraud decisions for Byte City Bank

Team **TableTurners** (Hamza Hossain, Talal Abid, Abdullah Ahsan), Byte City Mission 01.

- **Live:** https://byte-city-night-watch-jm89.onrender.com (`GET /health` → `{"status":"ok"}`)
- **Endpoints:** `GET /health`, `POST /decide`
- **Code commit:** `2abeaed` (branch `main`, auto-deployed)

## Tech stack

| Part | Choice |
|---|---|
| Language | Python 3.12 |
| Web | FastAPI 0.166.0 on Uvicorn 0.56.0, one worker |
| Rule reading | Hand-written English → rule compiler (`app/parser.py`), no model or API at request time |
| State | In memory, one object per night (`app/night.py`) |
| Hosting | Render free tier, Singapore, auto-deploy from `main` |

## Setup and run

```bash
git clone <this repo> && cd <repo>
python -m venv .venv && . .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
uvicorn app.main:app --port 8000 --workers 1
curl http://localhost:8000/health
# {"status":"ok"}
```

## API

| Method | Path | Behaviour |
|---|---|---|
| GET | `/health` | `200 {"status":"ok"}` |
| POST | `/decide` | One event per call. `200` with the decision body, `ACK` for non-money events. |
| | | `400 {"error": MALFORMED_JSON / MISSING_FIELD / INVALID_FIELD / UNKNOWN_TYPE / UNKNOWN_SESSION / UNKNOWN_ACCOUNT}` |
| | | `409 {"error": PAYLOAD_MISMATCH / STALE_SEQ}` for a changed duplicate or a seq already given up |

How a night is handled:
- **Ordering:** events are put back in seq order. Out-of-order events wait. A missing seq is given up after the gap timeout, and late copies get `STALE_SEQ`. A duplicate replays its first answer exactly.
- **Money pipeline:** credit money in, then check freeze and funds, then evaluate the rules (strictest decision wins: DECLINE > HOLD > APPROVE; reasons come from the matched rules with that decision, in rule order), then check the hourly hold limit, then apply freeze and the money effect. Analyst verdicts release or capture holds, and a FRAUD verdict marks the payee.
- **Rules:** English rule texts are compiled once per SESSION_START / RULES_UPDATE. A condition the parser can't read becomes a fact the keyword table doesn't define, so it reads as missing and the rule never matches by accident.
- **Facts:** every fact or feature read by an enabled rule is reported, `null` when missing.

## Environment variables

| Variable | Default | Purpose |
|---|---|---|
| `PORT` | set by Render | Port Uvicorn listens on |

No secrets are used.

## How to test

```bash
python verify/verify.py https://byte-city-night-watch-jm89.onrender.com
# PASS 1021/1021 on https://byte-city-night-watch-jm89.onrender.com (...)
python verify/test_parser.py
# PASS 288/288
python verify/test_engine.py
# PASS: 0 problems
```

| Suite | What it checks |
|---|---|
| `verify/verify.py` | Replays `verify/cases.json` and every `verify/extra/*.json` against a URL. Nights get fresh session ids. Out-of-order waves are sent concurrently. Bodies are compared strictly on keys and JSON types (`explanation` ignored). |
| `verify/extra/` | Ordering, duplicates, lost and stale seqs, ledger and holds, freezes, hold capacity, analyst verdicts, feature windows exactly at W and W+1 s, validation of every field (missing, null, wrong type, invalid UTF-8), config edge cases |
| `verify/test_parser.py` | 288 rule texts → exact compiled rules, written by three independent sources. Cases outside the desk's wording conventions are listed with reasons in `verify/parser/REJECTED.md`. |
| `verify/test_engine.py` | Offline: feature values computed by hand, every operator, rule combination and stop, ledger audit |
| `verify/sync_cases.py` | Pulls a teammate's case files into `verify/`. Never overwrites files we have corrected. |

Measured on the live URL: typical response 80–150 ms. The slowest responses (~1.6 s) are deliberate gap-timeout waits.

## AI tools used

| Tool | Model | Used for |
|---|---|---|
| Claude Code | Claude Opus 5.5, Claude Sonnet 5.5 | Contract extraction, all of `app/`, verify scripts, deployment |
| Claude Code (teammate) | Claude Opus 5.5 | Night and parser test cases, spec audit |
| puku-cli (two seats) | puku-ai-2.7 | Independent adversarial test cases (night, validation and parser sets) |

Every generated test expectation was checked against the spec before use. Wrong ones were corrected (with a note in the case's `why`) or dropped.

## Known limitations

- State lives in memory. A restart during a night loses that night. We don't deploy during evaluation, and a keep-alive ping keeps the free instance warm.
- Rule texts are compiled once and cached. A very large new ruleset (1000 rules) takes about 1.5 s to compile, and other requests wait while it does.
- The parser follows the desk's published wording conventions. A sentence outside them compiles to a never-matching condition rather than a guess.

## Credits

[FastAPI](https://fastapi.tiangolo.com) and [Uvicorn](https://www.uvicorn.org) (both BSD-licensed), hosted on [Render](https://render.com). All project code was written during the event by team TableTurners (Hamza Hossain, Talal Abid, Abdullah Ahsan) with the AI tools above.

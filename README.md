# Night Watch: fraud decisions for Byte City Bank

Team **TableTurners** (Hamza Hossain, Talal Abid, Abdullah Ahsan), Byte City Mission 01.

- **Live:** https://byte-city-night-watch-jm89.onrender.com (`GET /health` → `{"status":"ok"}`)
- **Endpoints:** `GET /health`, `POST /decide`
- **Code commit:** `2abeaed` (branch `main`, auto-deployed)

## How it works

```mermaid
flowchart TD
    A["POST /decide"] --> V{"Valid?"}
    V -- no --> E["400 with error code"]
    V -- yes --> S{"Where is this seq?"}
    S -- "same duplicate" --> R["Replay first answer"]
    S -- "changed duplicate" --> M["409 PAYLOAD_MISMATCH"]
    S -- "already given up" --> T["409 STALE_SEQ"]
    S -- "too early" --> W["Wait for the gap, give up after timeout"]
    W --> K
    S -- "next in order" --> K{"Event type"}
    K -- "session start, rules update" --> C["Compile English rules"] --> ACK["ACK"]
    K -- "analyst verdict" --> H["Release or capture the hold"] --> ACK
    K -- "login, SIM swap, other" --> N["Add to night history"] --> ACK
    K -- "money in" --> I["Credit the account"] --> D["Decision response"]
    K -- "money out" --> F{"Account frozen?"}
    F -- yes --> D
    F -- no --> B{"Enough funds?"}
    B -- no --> D
    B -- yes --> L["Evaluate rules over facts and features"]
    L --> Q["Hourly hold capacity, then freeze"]
    Q --> G["Update the ledger"] --> D
```

| Step | Code |
|---|---|
| Validation | `app/validate.py` |
| Ordering, money pipeline, holds, verdicts | `app/night.py` |
| English → rule | `app/parser.py` |
| Rule evaluation and features | `app/rules.py`, `app/features.py` |

**Ordering.** Each night has its own sequencer. An early event waits for the missing one; a single timer gives it up after the gap timeout, and a late copy gets `STALE_SEQ`. A duplicate replays the first answer exactly, even if the rules changed since.

**Rules.** The strictest decision among matched rules wins (DECLINE > HOLD > APPROVE), and reasons come only from the matched rules with that decision. Rule texts are compiled at SESSION_START / RULES_UPDATE and cached.

**Facts.** Every fact or feature read by any enabled rule is reported, `null` when missing.

## What we did differently

### 1. We compile English ourselves, with no model at request time
A rule is read in layers: quoted values are set aside, the outcome is read from the desk's fixed words, the grouping ("both", "either", "all of these", "it is not the case that") becomes a tree, and each condition becomes one `fact · operator · value`. Same text in, same rule out, in milliseconds.

> If the customer's SIM was swapped 60 minutes ago or less, and it's a transfer to a payee they have never paid before, and on top of both of those either the amount is 50000 Taka or more or the account has already sent 1 or more outgoing payments (transfers, MFS cash-outs, card payments or bill payments) in the 10 minutes before this one, then decline it as an account takeover, freeze the account, and don't check any further rules.

becomes

```json
{"when": {"all": [
   {"fact": "f.mins_since_sim_swap", "op": "lte", "value": 60},
   {"fact": "counterparty.is_new", "op": "eq", "value": true},
   {"any": [{"fact": "event.amount", "op": "gte", "value": 50000},
            {"fact": "f.out_count_10m", "op": "gte", "value": 1}]}]},
 "then": {"decision": "DECLINE", "reason": "ACCOUNT_TAKEOVER", "freeze": true},
 "stop": true}
```

### 2. Features are matched by meaning, not by memorised sentences
Each of the 49 features is one declarative entry in `app/features.py`: event types, shared key (account, customer, card, device, payee), time window, aggregation, filter, and whether the current event counts. The parser extracts those same attributes from a phrase and looks for the entry that fits, so a new wording of a known feature still lands on it. A window the table does not define is treated as an undefined fact rather than rounded to a near one.

### 3. Many adversaries, one referee
Test cases came from our own session, a teammate's Claude (including a red-team pass against the live API) and puku, a different vendor's model. The problem statement was the referee: when a case failed, we checked it against the spec, then fixed either the code or the expectation. This loop found real parser bugs, such as a quoted value with no "is" ("used at the merchant \"M-66\"") silently never matching.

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

AI-written expectations were treated as claims, not truth: each failing one was checked against the spec, then the code was fixed or the case was corrected (noted in its `why`) or dropped.

## Known limitations

- State lives in memory. A restart during a night loses that night. We don't deploy during evaluation, and a keep-alive ping keeps the free instance warm.
- Rule texts are compiled once and cached. A very large new ruleset (1000 rules) takes about 1.5 s to compile, and other requests wait while it does.
- The parser is built for the desk's published wording conventions. A phrase it cannot place is treated as a missing value, and a rule whose outcome it cannot read never matches. A wording we did not foresee can still be misread.

## Credits

[FastAPI](https://fastapi.tiangolo.com) and [Uvicorn](https://www.uvicorn.org) (both BSD-licensed), hosted on [Render](https://render.com). All project code was written during the event by team TableTurners (Hamza Hossain, Talal Abid, Abdullah Ahsan) with the AI tools above.

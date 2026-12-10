#!/usr/bin/env python3
"""Offline engine checks (no server): python verify/test_engine.py

Expected values below are worked out by hand from the contract, not copied from output.
The parser is replaced by a fixed text -> compiled-rule table where a test needs rules.
"""
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app import night as night_mod, parser, rules  # noqa: E402
from app.features import BUILTINS, FEATURES  # noqa: E402
from app.validate import validate_event  # noqa: E402

FAILS = []


def check(label, expected, actual):
    if expected != actual or type(expected) is not type(actual):
        FAILS.append(f"{label}: expected {expected!r}, got {actual!r}")


async def run_events(events, fixture=None):
    """Feed events in seq order through validation + one Night; return {seq: (status, body)}."""
    parser.parse_rule = (lambda text: fixture.get(text)) if fixture else (lambda text: None)
    rules._parse_cached.cache_clear()  # compiled texts are cached; fixtures change per scenario
    nights, out = {}, {}
    for raw in events:
        event = validate_event(json.loads(json.dumps(raw)), nights)
        if event["type"] == "SESSION_START":
            nights[event["session_id"]] = night_mod.Night(event["session_id"], event["config"])
        out[event["seq"]] = await nights[event["session_id"]].submit(event)
    for n in nights.values():
        check("ledger audit", {}, n.audit_at_end if hasattr(n, "audit_at_end") else n.audit())
    return out


def leaf(fact, op, value=None):
    return {"fact": fact, "op": op, "value": value}


def compiled(when, decision="APPROVE", reason="NONE", freeze=False, stop=False):
    return {"when": when, "then": {"decision": decision, "reason": reason, "freeze": freeze},
            "stop": stop}


# ------------------------------------------------------------------- Night 0
def night0():
    cases = json.loads((ROOT / "verify" / "cases.json").read_text(encoding="utf-8"))["cases"]
    deliveries = next(c for c in cases if c["name"] == "night0-P-03")["deliveries"]
    events = sorted((d["event"] for d in deliveries), key=lambda e: e["seq"])
    texts = [r["text"] for e in events for r in
             (e.get("config", {}).get("rules") or e.get("rules") or {}).get("rules", [])]
    ato02 = compiled({"all": [leaf("f.mins_since_sim_swap", "lte", 60),
                              leaf("counterparty.is_new", "eq", True),
                              {"any": [leaf("event.amount", "gte", 50000),
                                       leaf("f.out_count_10m", "gte", 1)]}]},
                     "DECLINE", "ACCOUNT_TAKEOVER", True, True)
    ato03 = compiled({"all": [leaf("f.failed_logins_45m", "gte", 2),
                              leaf("f.mins_since_sim_swap", "lte", 60)]},
                     "HOLD", "ACCOUNT_TAKEOVER")
    fixture = {texts[0]: ato02, texts[1]: ato02, texts[2]: ato03}
    got = asyncio.run(run_events(events, fixture))
    for d in deliveries:
        seq = d["event"]["seq"]
        status, body = got[seq]
        check(f"night0 seq {seq} status", d["status"], status)
        expected = {k: v for k, v in d["body"].items() if k != "explanation"}
        check(f"night0 seq {seq} body", expected,
              {k: v for k, v in body.items() if k != "explanation"})


# ------------------------------------------------------------------- features
def cust(n, home="Rajshahi"):
    return {"id": f"C-{n}", "segment": "SALARIED", "age_band": "26-35", "account_age_days": 900,
            "last_active_days": 1, "avg_monthly_out": 20000, "home_geo": home}


def ev(seq, hm, etype, **kw):
    ts = f"2026-12-10T{hm}:00+06:00"
    return {"session_id": "T-F", "seq": seq, "type": etype, "ts": ts, "received_at": ts, **kw}


def transfer(seq, hm, acct, amt, to, first_seen, device="D-1", geo="Dhaka", memo=None):
    return ev(seq, hm, "TRANSFER", customer=cust(acct[2:]), account_id=acct, amount=amt,
              rail="NPSB", device_id=device, geo=geo, memo=memo,
              counterparty={"account_id": to, "bank": "B", "name": "N",
                            "first_seen": first_seen})


def features():
    every = sorted(BUILTINS | set(FEATURES))
    reads_all = compiled({"any": [leaf(n, "is_missing") for n in every + ["f.out_count_45m"]]})
    start = ev(1, "22:00", "SESSION_START", config={
        "night_start": "2026-12-10T22:00:00+06:00", "night_end": "2026-12-11T04:00:00+06:00",
        "hold_capacity_per_hour": 5, "gap_timeout_ms": 1500,
        "accounts": [{"account_id": "A-1", "customer_id": "C-1", "balance": 100000},
                     {"account_id": "A-2", "customer_id": "C-2", "balance": 100000}],
        "rules": {"version": "T", "default": {"decision": "APPROVE", "reason": "NONE"},
                  "rules": [{"id": "ALL", "priority": 1, "enabled": True, "text": "ALL"}]}})
    c1 = cust(1)
    events = [
        start,
        ev(2, "22:00", "LOGIN", customer=c1, device_id="D-1", geo="Dhaka", success=False),
        ev(3, "22:10", "LOGIN", customer=c1, device_id="D-2", geo="Dhaka", success=False),
        ev(4, "22:15", "LOGIN", customer=c1, device_id="D-1", geo="Dhaka", success=True),
        ev(5, "22:20", "SIM_SWAP", customer=c1),
        ev(6, "22:21", "BENEFICIARY_ADD", customer=c1,
           beneficiary={"account_id": "X-7", "bank": "B", "name": "N"}),
        transfer(7, "22:25", "A-1", 20000, "X-7", None, memo="gift"),
        ev(8, "22:30", "CARD_TXN", customer=c1, account_id="A-1", amount=50, card_id="K-1",
           merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="POS"),
        ev(9, "22:35", "CARD_TXN", customer=c1, account_id="A-1", amount=80, card_id="K-1",
           merchant={"id": "M", "category": "GROCERY", "country": "BD"}, entry_mode="ONLINE"),
        ev(10, "22:40", "MFS_CASHOUT", customer=c1, account_id="A-1", amount=5000,
           agent_id="AG-1", geo="Dhaka", memo="cash"),
        transfer(11, "22:45", "A-2", 1000, "X-7", "2026-12-01"),
        transfer(12, "22:55", "A-1", 3000, "X-7", "2026-11-30", geo="Rajshahi"),
    ]
    got = asyncio.run(run_events(events, {"ALL": reads_all}))
    facts12 = got[12][1]["facts"]
    check("undefined feature not reported", False, "f.out_count_45m" in facts12)
    check("every keyword reported", sorted(every), sorted(facts12))
    expect12 = {
        "f.failed_logins_60m": 2, "f.failed_logins_45m": 1, "f.failed_logins_20m": 0,
        "f.failed_25m": 0, "f.mins_since_fail": 45, "f.mins_since_login": 40,
        "f.mins_since_sim_swap": 35, "counterparty.mins_since_beneficiary_add": 34,
        "f.devices_60m": 2, "f.dev_people_60m": 2, "f.dev_fail_30m": 0, "f.dev_big_60m": 1,
        "f.out_count_30m": 4, "f.out_count_25m": 3, "f.out_cnt_60m": 4,
        "f.out_sum_30m": 25130, "f.out_sum_30m_inc": 28130, "f.out_new_sum_90m": 20000,
        "f.tr_max_60m": 20000, "f.mins_since_out": 15, "f.last_memo": "gift",
        "f.last_out_memo": "cash", "f.senders_to_cp_60m": 2, "f.payers_60m": 2,
        "f.senders_15m": 2, "f.cp_senders_30m": 2, "f.cust_amt_60m": 20000,
        "f.agents_90m": 1, "f.cash_count_60m": 1, "f.cashouts_10m": 0, "f.cash_max_45m": 5000,
        "f.card_30m": None, "f.small_card_10m": None, "f.card_max_120m": None,
        "f.bills_20m": 0, "f.mins_since_reset": None, "f.last_reset_method": None,
        "f.new_device": None, "f.mins_since_device_change": None,
        "account.balance": 74870, "txn.hour": 22, "txn.geo_is_home": True,
        "txn.amount_pct_of_monthly_avg": 15, "counterparty.is_new": False,
        "counterparty.first_seen_days": 10, "counterparty.confirmed_fraud": False,
    }
    for name, value in expect12.items():
        check(f"seq 12 {name}", value, facts12.get(name))
    facts9 = got[9][1]["facts"]
    expect9 = {"f.card_30m": 1, "f.small_card_10m": 1, "f.card_max_120m": 80,
               "f.card_max_30m": 50, "f.card_cnt_5m": 1, "txn.geo_is_home": None,
               "counterparty.is_new": None, "f.dev_big_60m": None, "f.agents_90m": 0}
    for name, value in expect9.items():
        check(f"seq 9 {name}", value, facts9.get(name))
    facts10 = got[10][1]["facts"]
    check("seq 10 agents incl current", 1, facts10.get("f.agents_90m"))
    check("seq 10 device feature missing on cash-out", None, facts10.get("f.dev_fail_30m"))


# ------------------------------------------------------------------- operators
def operators():
    L = rules._leaf
    cases = [
        (True, "eq", 1, False), (1, "eq", True, False), (True, "eq", True, True),
        (None, "neq", "x", False), (None, "not_in", ["x"], False), (None, "is_missing", None, True),
        ("7000", "gte", 5, False), (True, "gt", 0, False), (5, "gte", 5, True), (5, "gt", 5, False),
        (5, "in", ["5", 5.0], True), (5, "in", ["5"], False), (5, "not_in", ["5"], True),
        ("x", "in", [], False), ("x", "not_in", [], True),
        ("Send BKASH now", "contains_any", ["bkash"], True), ("abc", "contains_any", [], False),
        ("abc", "contains_any", [""], True), (5, "contains_any", ["5"], False),
        ("ক়", "contains_any", ["ড়"], False),
        ("Café", "contains_any", ["CAFÉ"], True),
        ("a", "neq", "b", True), ("a", "neq", 1, False), (2 ** 40, "gt", 2 ** 33, True),
    ]
    for fact, op, value, want in cases:
        check(f"leaf {fact!r} {op} {value!r}", want, L(fact, op, value))
    get = {"x": 1}.get
    check("empty all", True, rules._holds({"all": []}, get))
    check("empty any", False, rules._holds({"any": []}, get))
    check("not over missing neq", True, rules._holds({"not": leaf("y", "neq", 1)}, get))


def combination():
    rs = rules.Ruleset("APPROVE", "NONE", [
        {**compiled(leaf("event.amount", "gt", 0), "HOLD", "MULE_ACTIVITY"), "id": "r1"},
        {**compiled(leaf("event.amount", "gt", 0), "DECLINE", "ACCOUNT_TAKEOVER", True), "id": "r2"},
        {**compiled(leaf("event.amount", "gt", 0), "APPROVE", "MULE_ACTIVITY"), "id": "r3"},
        {**compiled(leaf("event.amount", "gt", 0), "APPROVE", "NONE"), "id": "r4"},
    ])
    ctx = {"event": {"type": "TRANSFER", "amount": 5}, "night": None, "available": 9}
    # organizers: reason_codes only from matched rules with the winning decision
    check("combine", ("DECLINE", ["ACCOUNT_TAKEOVER"], ["r1", "r2", "r3", "r4"], True, {}),
          rules.evaluate(rs, ctx))
    rs.rules[0]["stop"] = True
    check("stop on match", ("HOLD", ["MULE_ACTIVITY"], ["r1"], False, {}), rules.evaluate(rs, ctx))
    raw = {"default": {"decision": "HOLD", "reason": "CARD_TESTING"},
           "rules": [{"id": "b", "priority": 1, "enabled": True, "text": "B"},
                     {"id": "a", "priority": 1, "enabled": True, "text": "A"},
                     {"id": "z", "priority": 0, "enabled": False, "text": "Z"}]}
    parser.parse_rule = {"A": compiled(leaf("event.amount", "gt", 100)),
                         "B": compiled(leaf("event.amount", "gt", 100)), "Z": None}.get
    rules._parse_cached.cache_clear()
    rs2 = rules.compile_ruleset(raw)
    check("priority tie by id, disabled skipped", ["a", "b"], [r["id"] for r in rs2.rules])
    check("default when nothing matches", ("HOLD", ["CARD_TESTING"], [], False, {}),
          rules.evaluate(rs2, ctx))


def builder_nights():
    """Ledger audit over the builder nights (seq order, valid events only)."""
    data = json.loads((ROOT / "verify" / "extra" / "builder.json").read_text(encoding="utf-8"))
    for case in data["cases"]:
        if case.get("kind") != "night":
            continue
        seen, events = set(), []
        valid = [d for d in case["deliveries"] if d["status"] == 200]
        for d in sorted(valid, key=lambda d: d["event"]["seq"]):
            if d["event"]["seq"] not in seen:
                seen.add(d["event"]["seq"])
                events.append(d["event"])
        asyncio.run(run_events(events))


if __name__ == "__main__":
    night0()
    features()
    operators()
    combination()
    builder_nights()
    for line in FAILS:
        print("FAIL", line)
    print(f"{'FAIL' if FAILS else 'PASS'}: {len(FAILS)} problems")
    sys.exit(1 if FAILS else 0)

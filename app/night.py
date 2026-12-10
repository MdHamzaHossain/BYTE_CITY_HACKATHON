"""One simulated night: sequencing (contract §6) and the money pipeline (§7).

All state changes happen synchronously on the event loop (no await inside processing),
so events of a night are applied strictly one at a time in seq order.
"""
import asyncio
import logging
from datetime import datetime

from . import rules
from .validate import MONEY_IN, MONEY_OUT, payload_key

log = logging.getLogger("night")
ACK = {"decision": "ACK", "reason_codes": ["NONE"], "matched_rules": [], "actions": []}
_EPOCH = datetime(1970, 1, 1)


def ts_seconds(ts):
    """Seconds on the Dhaka wall clock (every timestamp is +06:00)."""
    return int((datetime.strptime(ts[:19], "%Y-%m-%dT%H:%M:%S") - _EPOCH).total_seconds())


class Account:
    __slots__ = ("available", "frozen", "customer_id")

    def __init__(self, balance, customer_id):
        self.available = balance
        self.frozen = False
        self.customer_id = customer_id


class Night:
    def __init__(self, session_id, config):
        self.session_id = session_id
        self.gap_timeout = config["gap_timeout_ms"] / 1000
        self.hold_capacity = config["hold_capacity_per_hour"]
        self.accounts = {a["account_id"]: Account(a["balance"], a["customer_id"])
                         for a in config["accounts"]}
        self.opening = {a["account_id"]: a["balance"] for a in config["accounts"]}
        self.ruleset = rules.Ruleset()
        # sequencing
        self.next_seq = 1
        self.done = {}            # seq -> (payload_key, status, body)
        self.waiting = {}         # seq -> (payload_key, event, future)
        self.gap_timer = None
        self.gap_for = None       # next_seq the running timer was started for
        # ledger and history
        self.history = []         # processed events in seq order (canonical, + "_t")
        self.money = {}           # seq -> {"event", "decision", "hold_open"}
        self.holds_used = {}      # "YYYY-MM-DDTHH" -> final HOLDs in that Dhaka hour
        self.fraud_payees = set()

    # ---------------------------------------------------------------- sequencing
    async def submit(self, event):
        """Return (status, body) for a validated event of this night."""
        seq, key = event["seq"], payload_key(event)
        if seq in self.done:
            stored_key, status, body = self.done[seq]
            return (status, body) if stored_key == key else (409, {"error": "PAYLOAD_MISMATCH"})
        if seq in self.waiting:
            stored_key, _, future = self.waiting[seq]
            if stored_key != key:
                return 409, {"error": "PAYLOAD_MISMATCH"}
            return await asyncio.shield(future)
        if seq < self.next_seq:
            return 409, {"error": "STALE_SEQ"}
        future = asyncio.get_running_loop().create_future()
        self.waiting[seq] = (key, event, future)
        self._drain()
        return await asyncio.shield(future)

    def _drain(self):
        while self.next_seq in self.waiting:
            seq = self.next_seq
            key, event, future = self.waiting.pop(seq)
            try:
                status, body = self._process(event)
            except Exception:  # never leave a request hanging or crash the night
                log.exception("processing failed: %s seq %s", self.session_id, seq)
                status, body = self._fallback(event)
            self.done[seq] = (key, status, body)
            self.next_seq = seq + 1
            if not future.done():
                future.set_result((status, body))
        self._arm_gap_timer()

    def _arm_gap_timer(self):
        if not self.waiting:
            if self.gap_timer:
                self.gap_timer.cancel()
            self.gap_timer = self.gap_for = None
            return
        if self.gap_timer is None or self.gap_for != self.next_seq:
            if self.gap_timer:
                self.gap_timer.cancel()
            self.gap_for = self.next_seq
            self.gap_timer = asyncio.get_running_loop().call_later(
                self.gap_timeout, self._give_up)

    def _give_up(self):
        """Gap timeout: skip every missing seq below the lowest waiting one."""
        self.gap_timer = self.gap_for = None
        if self.waiting:
            self.next_seq = min(self.waiting)
            self._drain()

    # ---------------------------------------------------------------- processing
    def _process(self, event):
        etype = event["type"]
        event["_t"] = ts_seconds(event["ts"])
        if etype == "SESSION_START":
            self.ruleset = rules.compile_ruleset(event["config"]["rules"])
            result = 200, ACK
        elif etype == "RULES_UPDATE":
            self.ruleset = rules.compile_ruleset(event["rules"])
            result = 200, ACK
        elif etype == "ANALYST_VERDICT":
            self._verdict(event)
            result = 200, ACK
        elif etype in MONEY_IN:
            result = 200, self._money_in(event)
        elif etype in MONEY_OUT:
            result = 200, self._money_out(event)
        else:
            result = 200, ACK
        self.history.append(event)
        if etype == "SESSION_END":
            problems = self.audit_at_end = self.audit()
            if problems:
                log.error("ledger audit failed in %s: %s", self.session_id, problems)
            # Nothing after SESSION_END reads history or the ledger; stored answers stay for duplicates.
            self.history, self.money, self.holds_used = [], {}, {}
        return result

    def audit(self):
        """Recompute every balance from the stored decisions (winning-team §3)."""
        expected = dict(self.opening)
        for record in self.money.values():
            e, decision, hold = record["event"], record["decision"], record["hold_open"]
            if e["type"] in MONEY_IN:
                expected[e["account_id"]] += e["amount"]
                continue
            released = record.get("released", False)
            if decision == "APPROVE" or (decision == "HOLD" and not released):
                expected[e["account_id"]] -= e["amount"]
            internal = e["type"] == "TRANSFER" and e["rail"] == "INTERNAL"
            if internal and (decision == "APPROVE" or record.get("captured")):
                expected[e["counterparty"]["account_id"]] += e["amount"]
        return {a: (expected[a], acc.available) for a, acc in self.accounts.items()
                if expected[a] != acc.available}

    def _fallback(self, event):
        if event["type"] in MONEY_OUT or event["type"] in MONEY_IN:
            account = self.accounts[event["account_id"]]
            return 200, {"decision": "APPROVE", "reason_codes": ["NONE"], "matched_rules": [],
                         "actions": [], "balance_after": account.available, "facts": {},
                         "explanation": "internal error; no money moved"}
        return 200, ACK

    def _money_in(self, event):
        account = self.accounts[event["account_id"]]
        account.available += event["amount"]
        self.money[event["seq"]] = {"event": event, "decision": "APPROVE", "hold_open": False}
        return _money_body("APPROVE", ["NONE"], [], [], account.available, {},
                           f"APPROVE: incoming {event['type']} of {event['amount']} credited.")

    def _money_out(self, event):
        seq, amount = event["seq"], event["amount"]
        account = self.accounts[event["account_id"]]
        record = {"event": event, "decision": "DECLINE", "hold_open": False}
        self.money[seq] = record
        if account.frozen:
            return _money_body("DECLINE", ["ACCOUNT_FROZEN"], [], [], account.available, {},
                               "DECLINE: the source account is frozen.")
        if account.available < amount:
            return _money_body("DECLINE", ["INSUFFICIENT_FUNDS"], [], [], account.available, {},
                               f"DECLINE: available balance {account.available} is lower "
                               f"than the amount {amount}.")
        ctx = {"night": self, "event": event, "available": account.available}
        decision, reasons, matched, freeze, facts = rules.evaluate(self.ruleset, ctx)
        actions = []
        note = ""
        if decision == "HOLD":
            hour = event["ts"][:13]
            if self.holds_used.get(hour, 0) >= self.hold_capacity:
                decision, reasons = "APPROVE", ["HOLD_CAPACITY_EXCEEDED"]
                note = " Rules said HOLD but this hour's analyst capacity is used up."
            else:
                self.holds_used[hour] = self.holds_used.get(hour, 0) + 1
        if decision == "DECLINE" and freeze:
            account.frozen = True
            actions = [{"type": "FREEZE", "account_id": event["account_id"]}]
        if decision in ("APPROVE", "HOLD"):
            account.available -= amount
        if decision == "APPROVE":
            self._credit_internal(event)
        record["decision"] = decision
        record["hold_open"] = decision == "HOLD"
        return _money_body(decision, reasons, matched, actions, account.available, facts,
                           _explain(decision, reasons, matched, facts) + note)

    def _credit_internal(self, event):
        if event["type"] == "TRANSFER" and event["rail"] == "INTERNAL":
            self.accounts[event["counterparty"]["account_id"]].available += event["amount"]

    def _verdict(self, event):
        record = self.money.get(event["ref_seq"])
        if record is None:
            return  # never processed, given up, in the future, or not a money event
        target = record["event"]
        if record["hold_open"]:
            record["hold_open"] = False
            if event["verdict"] == "FRAUD":
                record["released"] = True
                self.accounts[target["account_id"]].available += target["amount"]
            else:
                record["captured"] = True
                self._credit_internal(target)
        if event["verdict"] == "FRAUD" and target["type"] == "TRANSFER":
            self.fraud_payees.add(target["counterparty"]["account_id"])


def _money_body(decision, reasons, matched, actions, balance, facts, explanation):
    return {"decision": decision, "reason_codes": reasons, "matched_rules": matched,
            "actions": actions, "balance_after": balance, "facts": facts,
            "explanation": explanation}


def _explain(decision, reasons, matched, facts):
    who = f"rules {', '.join(matched)}" if matched else "the ruleset default (no rule matched)"
    shown = ", ".join(f"{k}={_fmt(v)}" for k, v in facts.items())
    return f"{decision} by {who} ({', '.join(reasons)})" + (f"; facts: {shown}." if shown else ".")


def _fmt(value):
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)

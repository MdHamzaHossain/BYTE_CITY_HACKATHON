import functools
"""Ruleset compile + evaluate (contract §8, Rule Language §1).

A compiled rule is {"id", "when": condition, "then": {"decision", "reason", "freeze"}, "stop"}.
The English → compiled-rule step lives in parser.py; everything here is exact semantics.
"""
import logging
import unicodedata

from . import parser
from .features import BUILTINS, FEATURES, fact_value

log = logging.getLogger("rules")
SEVERITY = {"APPROVE": 0, "HOLD": 1, "DECLINE": 2}


class Ruleset:
    def __init__(self, default_decision="APPROVE", default_reason="NONE", rules=()):
        self.default_decision = default_decision
        self.default_reason = default_reason
        self.rules = list(rules)          # compiled rules in evaluation order
        self.fact_names = _graded_facts(self.rules)


# Rulesets repeat across nights and updates: compile each text once. Results are read-only.
@functools.lru_cache(maxsize=4096)
def _parse_cached(text):
    return parser.parse_rule(text)


def compile_ruleset(raw):
    """Never raises (decision D-3: always ACK). A rule the parser cannot read never matches."""
    entries = sorted(raw["rules"], key=lambda r: (r["priority"], r["id"]))
    compiled = []
    for entry in entries:
        if not entry["enabled"]:
            continue
        try:
            rule = _parse_cached(entry["text"])
        except Exception:
            log.exception("parser crashed on rule %s", entry["id"])
            rule = None
        if rule is None:
            log.warning("could not compile rule %s: %r", entry["id"], entry["text"])
            continue
        compiled.append({**rule, "id": entry["id"]})
    default = raw["default"]
    return Ruleset(default["decision"], default["reason"], compiled)


def evaluate(ruleset, ctx):
    """Return (decision, reason_codes, matched_rule_ids, freeze, facts)."""
    cache = {}

    def get(name):
        if name not in cache:
            cache[name] = fact_value(name, ctx)
        return cache[name]

    matched = []
    for rule in ruleset.rules:
        if _holds(rule["when"], get):
            matched.append(rule)
            if rule["stop"]:
                break
    facts = {name: get(name) for name in ruleset.fact_names}
    if not matched:
        return ruleset.default_decision, [ruleset.default_reason], [], False, facts
    decision = max((r["then"]["decision"] for r in matched), key=SEVERITY.__getitem__)
    reasons = []
    for rule in matched:
        if rule["then"]["decision"] != decision:
            continue  # organizers: reasons only from matched rules with the winning decision
        reason = rule["then"]["reason"]
        if reason != "NONE" and reason not in reasons:
            reasons.append(reason)
    freeze = any(r["then"]["decision"] == "DECLINE" and r["then"].get("freeze") for r in matched)
    return decision, reasons or ["NONE"], [r["id"] for r in matched], freeze, facts


# ------------------------------------------------------------------ conditions
def _holds(cond, get):
    if "all" in cond:
        return all(_holds(c, get) for c in cond["all"])
    if "any" in cond:
        return any(_holds(c, get) for c in cond["any"])
    if "not" in cond:
        return not _holds(cond["not"], get)
    return _leaf(get(cond["fact"]), cond["op"], cond.get("value"))


def _jtype(x):
    if isinstance(x, bool):
        return "bool"
    if isinstance(x, (int, float)):
        return "num"
    if isinstance(x, str):
        return "str"
    if isinstance(x, list):
        return "arr"
    if isinstance(x, dict):
        return "obj"
    return "null"


def _same(a, b):
    return _jtype(a) == _jtype(b) and a == b


def _norm(s):
    return unicodedata.normalize("NFC", s).lower()


def _leaf(fact, op, value):
    if op == "is_missing":
        return fact is None
    if fact is None:
        return False  # missing or null: false for every other operator, neq/not_in included
    if op == "eq":
        return _same(fact, value)
    if op == "neq":
        return _jtype(fact) == _jtype(value) and fact != value
    if op in ("gt", "gte", "lt", "lte"):
        if _jtype(fact) != "num" or _jtype(value) != "num":
            return False
        return {"gt": fact > value, "gte": fact >= value,
                "lt": fact < value, "lte": fact <= value}[op]
    if op in ("in", "not_in"):
        if not isinstance(value, list):
            return False
        found = any(_same(fact, item) for item in value)
        return found if op == "in" else not found
    if op == "contains_any":
        if not isinstance(fact, str) or not isinstance(value, list):
            return False
        text = _norm(fact)
        return any(isinstance(item, str) and _norm(item) in text for item in value)
    return False


def _graded_facts(rules):
    """Built-ins and features read by the (enabled, compiled) rules, in first-seen order."""
    names = []

    def walk(cond):
        for key in ("all", "any"):
            if key in cond:
                for child in cond[key]:
                    walk(child)
                return
        if "not" in cond:
            walk(cond["not"])
            return
        fact = cond.get("fact")
        if (fact in BUILTINS or fact in FEATURES) and fact not in names:
            names.append(fact)

    for rule in rules:
        walk(rule["when"])
    return names

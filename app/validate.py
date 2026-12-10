"""Request validation (contract §2, §3, §5) and canonical event form.

validate_event() returns either an error code or a canonical event: a copy that holds
only the fields the spec lists for the event's type (unlisted fields are ignored).
"""
import json
import re
from datetime import datetime

MONEY_IN = {"SALARY_CREDIT", "REMITTANCE_IN"}
MONEY_OUT = {"TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY"}
DECISIONS = {"APPROVE", "HOLD", "DECLINE"}
RULE_REASONS = {"ACCOUNT_TAKEOVER", "MULE_ACTIVITY", "SOCIAL_ENGINEERING_SCAM",
                "CARD_TESTING", "DORMANT_REACTIVATION", "NONE"}

_TS_RE = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\+06:00\Z")
_DATE_RE = re.compile(r"\d{4}-\d{2}-\d{2}\Z")


class Invalid(Exception):
    def __init__(self, code):
        self.code = code


# --- leaf validators: return True when the (non-null) value is acceptable -------------
def S(v):
    return type(v) is str


def INT(v):
    return type(v) is int  # bool is not an int here, 5.0 is not an int


def NN(v):
    return type(v) is int and v >= 0


def POS(v):
    return type(v) is int and v > 0


def BOOL(v):
    return type(v) is bool


def enum(*values):
    allowed = set(values)
    return lambda v: type(v) is str and v in allowed


def TS(v):
    if type(v) is not str or not _TS_RE.match(v):
        return False
    try:
        datetime.strptime(v[:19], "%Y-%m-%dT%H:%M:%S")
    except ValueError:
        return False
    return True


def DATE(v):
    if type(v) is not str or not _DATE_RE.match(v):
        return False
    try:
        datetime.strptime(v, "%Y-%m-%d")
    except ValueError:
        return False
    return True


class Opt:
    """May be absent or null (memo)."""
    def __init__(self, spec):
        self.spec = spec


class Nullable:
    """Key required, value may be null (counterparty.first_seen)."""
    def __init__(self, spec):
        self.spec = spec


class ListOf:
    def __init__(self, spec):
        self.spec = spec


CUSTOMER = {
    "id": S,
    "segment": enum("STUDENT", "SALARIED", "BUSINESS", "ELDERLY", "EXPAT_FAMILY", "GENERAL"),
    "age_band": enum("18-25", "26-35", "36-45", "46-59", "60+"),
    "account_age_days": NN,
    "last_active_days": NN,
    "avg_monthly_out": NN,
    "home_geo": S,
}
RULESET = {
    "version": S,
    "default": {"decision": enum(*DECISIONS), "reason": enum(*RULE_REASONS)},
    "rules": ListOf({"id": S, "priority": INT, "enabled": BOOL, "text": S}),
}
CONFIG = {
    "night_start": TS,
    "night_end": TS,
    "hold_capacity_per_hour": NN,
    "gap_timeout_ms": NN,
    "accounts": ListOf({"account_id": S, "customer_id": S, "balance": NN}),
    "rules": RULESET,
}
def PRESENT(v):
    return True  # any non-null value; membership is checked as UNKNOWN_TYPE (lead: "type": 5 -> UNKNOWN_TYPE)


ENVELOPE = {"session_id": S, "seq": POS, "type": PRESENT, "ts": TS, "received_at": TS}
TYPES = {
    "SESSION_START": {"config": CONFIG},
    "SESSION_END": {},
    "RULES_UPDATE": {"rules": RULESET},
    "ANALYST_VERDICT": {"ref_seq": POS, "verdict": enum("FRAUD", "LEGIT")},
    "LOGIN": {"customer": CUSTOMER, "device_id": S, "geo": S, "success": BOOL},
    "DEVICE_CHANGE": {"customer": CUSTOMER, "old_device_id": S, "new_device_id": S},
    "SIM_SWAP": {"customer": CUSTOMER},
    "PASSWORD_RESET": {"customer": CUSTOMER, "device_id": S, "method": S},
    "BENEFICIARY_ADD": {"customer": CUSTOMER,
                        "beneficiary": {"account_id": S, "bank": S, "name": S}},
    "TRANSFER": {"customer": CUSTOMER, "account_id": S, "amount": POS,
                 "rail": enum("NPSB", "BEFTN", "RTGS", "INTERNAL"), "device_id": S, "geo": S,
                 "counterparty": {"account_id": S, "bank": S, "name": S,
                                  "first_seen": Nullable(DATE)},
                 "memo": Opt(S)},
    "MFS_CASHOUT": {"customer": CUSTOMER, "account_id": S, "amount": POS, "agent_id": S,
                    "geo": S, "memo": Opt(S)},
    "CARD_TXN": {"customer": CUSTOMER, "account_id": S, "amount": POS, "card_id": S,
                 "merchant": {"id": S, "category": S, "country": S},
                 "entry_mode": enum("ONLINE", "POS")},
    "BILL_PAY": {"customer": CUSTOMER, "account_id": S, "amount": POS, "biller_category": S},
    "SALARY_CREDIT": {"customer": CUSTOMER, "account_id": S, "amount": POS, "source": S},
    "REMITTANCE_IN": {"customer": CUSTOMER, "account_id": S, "amount": POS,
                      "source_country": S},
}


def _walk(obj, spec):
    """Check obj (a dict) against spec; return the canonical copy or raise Invalid."""
    out = {}
    for key, rule in spec.items():
        value = obj.get(key)
        if isinstance(rule, Opt):
            if value is None:
                out[key] = None
                continue
            rule = rule.spec
        elif isinstance(rule, Nullable):
            if key not in obj:
                raise Invalid("MISSING_FIELD")
            if value is None:
                out[key] = None
                continue
            rule = rule.spec
        elif value is None:
            raise Invalid("MISSING_FIELD")
        out[key] = _check(value, rule)
    return out


def _check(value, rule):
    if isinstance(rule, dict):
        if type(value) is not dict:
            raise Invalid("INVALID_FIELD")
        return _walk(value, rule)
    if isinstance(rule, ListOf):
        if type(value) is not list:
            raise Invalid("INVALID_FIELD")
        return [_check(item, rule.spec) for item in value]
    if not rule(value):
        raise Invalid("INVALID_FIELD")
    return value


def _no_constants(name):
    raise ValueError(name)


def parse_body(raw):
    """Return a dict, or raise Invalid('MALFORMED_JSON')."""
    try:
        data = json.loads(raw.decode("utf-8"), parse_constant=_no_constants)
    except (ValueError, UnicodeDecodeError, RecursionError):
        raise Invalid("MALFORMED_JSON")
    if type(data) is not dict:
        raise Invalid("MALFORMED_JSON")
    return data


def validate_event(data, nights):
    """Validate one event against the contract. Returns the canonical event.

    nights: mapping session_id -> Night (for UNKNOWN_SESSION / UNKNOWN_ACCOUNT).
    """
    envelope = _walk(data, ENVELOPE)
    etype = envelope["type"]
    if type(etype) is not str or etype not in TYPES:
        raise Invalid("UNKNOWN_TYPE")
    night = nights.get(envelope["session_id"])
    if etype != "SESSION_START" and night is None:
        raise Invalid("UNKNOWN_SESSION")
    event = {**envelope, **_walk(data, TYPES[etype])}
    if etype == "SESSION_START" and event["seq"] != 1:
        raise Invalid("INVALID_FIELD")
    if etype in MONEY_IN or etype in MONEY_OUT:
        accounts = night.accounts
        if event["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
        if etype == "TRANSFER" and event["rail"] == "INTERNAL" \
                and event["counterparty"]["account_id"] not in accounts:
            raise Invalid("UNKNOWN_ACCOUNT")
    return event


def payload_key(event):
    """What two deliveries of one seq must share to count as duplicates (decision D-4)."""
    return json.dumps({k: v for k, v in event.items() if k != "received_at"},
                      sort_keys=True, ensure_ascii=False, separators=(",", ":"))

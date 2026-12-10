"""Every fact a rule can read (Rule Language §1.5, §1.6 and the keyword table).

fact_value(name, ctx) returns the value or None (missing). ctx = {"night", "event", "available"}.
History = night.history: every processed event of the night in seq order (current excluded).
"""
from datetime import date

OUT = ("TRANSFER", "MFS_CASHOUT", "CARD_TXN", "BILL_PAY")

EVENT_FIELDS = {
    "event.type", "event.amount", "event.account_id", "event.customer.id",
    "event.customer.segment", "event.customer.age_band", "event.customer.account_age_days",
    "event.customer.last_active_days", "event.customer.avg_monthly_out",
    "event.customer.home_geo", "event.geo", "event.device_id", "event.rail", "event.memo",
    "event.counterparty.account_id", "event.counterparty.bank", "event.counterparty.name",
    "event.counterparty.first_seen", "event.agent_id", "event.card_id", "event.merchant.id",
    "event.merchant.category", "event.merchant.country", "event.entry_mode",
    "event.biller_category", "event.source", "event.source_country", "event.success",
    "event.old_device_id", "event.new_device_id", "event.method",
    "event.beneficiary.account_id", "event.beneficiary.bank", "event.beneficiary.name",
    "event.ref_seq", "event.verdict",
}

BUILTINS = {
    "account.balance", "txn.hour", "txn.geo_is_home", "txn.amount_pct_of_monthly_avg",
    "counterparty.is_new", "counterparty.first_seen_days", "counterparty.confirmed_fraud",
    "counterparty.mins_since_beneficiary_add",
}


def path(event, dotted):
    value = event
    for part in dotted.split("."):
        if not isinstance(value, dict):
            return None
        value = value.get(part)
    return value


KEYS = {
    "account": lambda e: e.get("account_id"),
    "customer": lambda e: path(e, "customer.id"),
    "card": lambda e: e.get("card_id"),
    "device": lambda e: e.get("device_id"),
    "payee": lambda e: path(e, "counterparty.account_id"),
}


def _failed(e):
    return e.get("success") is False


def _succeeded(e):
    return e.get("success") is True


class Feature:
    """types counted, shared key, window in minutes (None = latest earlier event),
    whether the current event counts, an optional filter, and the aggregate."""

    def __init__(self, types, key, window, agg, field=None, include_current=False, where=None,
                 filt=None):
        self.types = set(types)
        self.key = key
        self.window = window
        self.agg = agg            # count | sum | max | distinct | last | mins_since
        self.field = field        # for distinct / last
        self.include_current = include_current
        self.where = where
        self.filt = filt or {_failed: "failed", _succeeded: "success"}.get(where)

    def qualifies(self, e):
        return e["type"] in self.types and (self.where is None or self.where(e))

    def value(self, night, event):
        key_of = KEYS[self.key]
        key = key_of(event)
        if key is None:
            return None
        t = event["_t"]

        def same_key(e):
            other = key_of(e)
            return other is not None and type(other) is type(key) and other == key

        if self.window is None:  # latest earlier event: last / mins_since
            for e in reversed(night.history):
                if self.qualifies(e) and same_key(e):
                    if self.agg == "mins_since":
                        return (t - e["_t"]) // 60
                    return path(e, self.field)
            return None

        low = t - self.window * 60
        picked = [e for e in night.history
                  if low <= e["_t"] <= t and self.qualifies(e) and same_key(e)]
        if self.include_current and self.qualifies(event):
            picked.append(event)
        if self.agg == "count":
            return len(picked)
        amounts = [e["amount"] for e in picked if type(e.get("amount")) is int]
        if self.agg == "sum":
            return sum(amounts)
        if self.agg == "max":
            return max(amounts) if amounts else None
        if self.agg == "distinct":
            values = {(type(v).__name__, v) for v in (path(e, self.field) for e in picked)
                      if v is not None}
            return len(values)
        raise ValueError(self.agg)


F = Feature
FEATURES = {
    "f.agents_90m": F(["MFS_CASHOUT"], "account", 90, "distinct", "agent_id", True),
    "f.bills_20m": F(["BILL_PAY"], "account", 20, "count"),
    "f.card_30m": F(["CARD_TXN"], "card", 30, "count"),
    "f.card_cnt_5m": F(["CARD_TXN"], "card", 5, "count"),
    "f.card_count_10m": F(["CARD_TXN"], "card", 10, "count"),
    "f.card_max_120m": F(["CARD_TXN"], "card", 120, "max", include_current=True),
    "f.card_max_30m": F(["CARD_TXN"], "card", 30, "max"),
    "f.card_txn_15m": F(["CARD_TXN"], "card", 15, "count"),
    "f.cash_count_60m": F(["MFS_CASHOUT"], "customer", 60, "count"),
    "f.cash_max_45m": F(["MFS_CASHOUT"], "account", 45, "max"),
    "f.cashouts_10m": F(["MFS_CASHOUT"], "account", 10, "count"),
    "f.cp_senders_30m": F(["TRANSFER"], "payee", 30, "distinct", "account_id", True),
    "f.cust_amt_60m": F(["TRANSFER", "LOGIN"], "customer", 60, "sum"),
    "f.dev_big_60m": F(["TRANSFER", "MFS_CASHOUT"], "device", 60, "count",
                       where=lambda e: type(e.get("amount")) is int and e["amount"] >= 10000,
                       filt="big"),
    "f.dev_fail_30m": F(["LOGIN"], "device", 30, "count", where=_failed),
    "f.dev_people_60m": F(["LOGIN", "TRANSFER"], "device", 60, "distinct", "customer.id"),
    "f.devices_60m": F(["LOGIN"], "customer", 60, "distinct", "device_id"),
    "f.failed_25m": F(["LOGIN"], "customer", 25, "count", where=_failed),
    "f.last_memo": F(["TRANSFER"], "account", None, "last", "memo"),
    "f.last_out_memo": F(["TRANSFER", "MFS_CASHOUT"], "account", None, "last", "memo"),
    "f.last_reset_method": F(["PASSWORD_RESET"], "customer", None, "last", "method"),
    "f.mins_since_device_change": F(["DEVICE_CHANGE"], "customer", None, "mins_since"),
    "f.mins_since_fail": F(["LOGIN"], "customer", None, "mins_since", where=_failed),
    "f.mins_since_login": F(["LOGIN"], "customer", None, "mins_since", where=_succeeded),
    "f.mins_since_out": F(OUT, "account", None, "mins_since"),
    "f.mins_since_reset": F(["PASSWORD_RESET"], "customer", None, "mins_since"),
    "f.mins_since_sim_swap": F(["SIM_SWAP"], "customer", None, "mins_since"),
    "f.new_device": F(["DEVICE_CHANGE"], "customer", None, "last", "new_device_id"),
    "f.out_cnt_60m": F(OUT, "account", 60, "count"),
    "f.out_new_sum_90m": F(["TRANSFER"], "account", 90, "sum",
                           where=lambda e: path(e, "counterparty.first_seen") is None,
                           filt="newpayee"),
    "f.out_sum_30m_inc": F(OUT, "account", 30, "sum", include_current=True),
    "f.payers_60m": F(["TRANSFER"], "payee", 60, "distinct", "account_id"),
    "f.senders_15m": F(["TRANSFER"], "payee", 15, "distinct", "account_id", True),
    "f.senders_to_cp_60m": F(["TRANSFER"], "payee", 60, "distinct", "account_id", True),
    "f.small_card_10m": F(["CARD_TXN"], "card", 10, "count",
                          where=lambda e: type(e.get("amount")) is int and e["amount"] <= 100,
                          filt="small"),
    "f.tr_max_60m": F(["TRANSFER"], "account", 60, "max"),
}
for _n in (20, 30, 45, 60):
    FEATURES[f"f.failed_logins_{_n}m"] = F(["LOGIN"], "customer", _n, "count", where=_failed)
for _n in (10, 15, 20, 25, 30):
    FEATURES[f"f.out_count_{_n}m"] = F(OUT, "account", _n, "count")
for _n in (15, 30, 60, 90):
    FEATURES[f"f.out_sum_{_n}m"] = F(OUT, "account", _n, "sum")


def fact_value(name, ctx):
    event = ctx["event"]
    if name in EVENT_FIELDS:
        return path(event, name[6:])
    feature = FEATURES.get(name)
    if feature is not None:
        return feature.value(ctx["night"], event)
    if name not in BUILTINS:
        return None  # anything the keyword table does not define is missing
    etype = event["type"]
    if etype not in OUT:
        return None
    if name == "account.balance":
        return ctx["available"]
    if name == "txn.hour":
        return int(event["ts"][11:13])
    if name == "txn.geo_is_home":
        geo = event.get("geo")
        return None if geo is None else geo == path(event, "customer.home_geo")
    if name == "txn.amount_pct_of_monthly_avg":
        return event["amount"] * 100 // max(1, path(event, "customer.avg_monthly_out") or 0)
    if etype != "TRANSFER":
        return None
    payee = path(event, "counterparty.account_id")
    first_seen = path(event, "counterparty.first_seen")
    if name == "counterparty.is_new":
        return first_seen is None
    if name == "counterparty.first_seen_days":
        if first_seen is None:
            return None
        return (date.fromisoformat(event["ts"][:10]) - date.fromisoformat(first_seen)).days
    if name == "counterparty.confirmed_fraud":
        return payee in ctx["night"].fraud_payees
    if name == "counterparty.mins_since_beneficiary_add":
        customer = path(event, "customer.id")
        for e in reversed(ctx["night"].history):
            if e["type"] == "BENEFICIARY_ADD" and path(e, "customer.id") == customer \
                    and path(e, "beneficiary.account_id") == payee:
                return (event["_t"] - e["_t"]) // 60
        return None
    return None

"""Ruleset compile + evaluate (contract §8). Task 2 stub: no compiled rules yet, so every
event that reaches the engine gets the ruleset default. Task 3/4 fill in the evaluator,
facts and the English parser behind the same two functions."""


class Ruleset:
    def __init__(self, default_decision="APPROVE", default_reason="NONE", rules=()):
        self.default_decision = default_decision
        self.default_reason = default_reason
        self.rules = list(rules)          # compiled rules in evaluation order
        self.fact_names = []              # built-ins/features read by enabled rules


def compile_ruleset(raw):
    """Never raises (decision D-3: always ACK)."""
    default = raw["default"]
    return Ruleset(default["decision"], default["reason"])


def evaluate(ruleset, ctx):
    """Return (decision, reason_codes, matched_rule_ids, freeze, facts)."""
    reason = ruleset.default_reason
    return ruleset.default_decision, [reason], [], False, {}

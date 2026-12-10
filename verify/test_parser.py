#!/usr/bin/env python3
"""Parser corpus check (no server): python verify/test_parser.py [-v]

Reads verify/parser/*.json: [{"text", "expect": compiled rule, "why"}].
Any fact outside the keyword table counts as "undefined" (both read as missing).
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.features import BUILTINS, EVENT_FIELDS, FEATURES  # noqa: E402
from app.parser import parse_rule  # noqa: E402

KNOWN = BUILTINS | EVENT_FIELDS | set(FEATURES)


def norm(node):
    if isinstance(node, dict):
        if "fact" in node:
            fact = node["fact"] if node["fact"] in KNOWN else "undefined"
            value = None if node["op"] == "is_missing" else node.get("value")
            return {"fact": fact, "op": node["op"], "value": value}
        return {k: norm(v) for k, v in node.items()}
    if isinstance(node, list):
        return [norm(x) for x in node]
    return node


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    verbose = "-v" in sys.argv
    total = passed = 0
    for path in sorted((ROOT / "verify" / "parser").glob("*.json")):
        for case in json.loads(path.read_text(encoding="utf-8-sig")):
            total += 1
            expect = norm(case["expect"])
            expect["then"].setdefault("freeze", False)
            try:
                got = norm(parse_rule(case["text"]))
            except Exception as err:  # report, keep going
                got = f"CRASH {type(err).__name__}: {err}"
            if got == expect:
                passed += 1
                continue
            print(f"FAIL {path.name}: {case['text']}")
            if verbose:
                print(f"     want {json.dumps(expect, ensure_ascii=False)}")
                print(f"     got  {json.dumps(got, ensure_ascii=False)}")
    print(f"PASS {passed}/{total}")
    sys.exit(0 if passed == total else 1)


if __name__ == "__main__":
    main()

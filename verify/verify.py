#!/usr/bin/env python3
"""Replay verify/cases.json and verify/extra/*.json against a running service.

Usage: python verify/verify.py <base-url> [name-filter]
Stdlib only. Exit code 1 if anything fails.
"""
import concurrent.futures
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

TIMEOUT_S = 8
SLOW_MS = 4000
HERE = Path(__file__).resolve().parent


def send(base, method, path, body=None, timeout=TIMEOUT_S):
    """Return (status, parsed_json_or_None, raw_text, milliseconds)."""
    # surrogateescape lets a case carry deliberately invalid UTF-8 bytes in raw_body
    data = body.encode("utf-8", "surrogateescape") if isinstance(body, str) else body
    req = urllib.request.Request(base + path, data=data, method=method,
                                 headers={"Content-Type": "application/json"})
    start = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as err:
        status, raw = err.code, err.read()
    except Exception as err:  # timeout, refused, DNS
        return None, None, f"{type(err).__name__}: {err}", (time.perf_counter() - start) * 1000
    ms = (time.perf_counter() - start) * 1000
    text = raw.decode("utf-8", "replace")
    try:
        return status, json.loads(text), text, ms
    except ValueError:
        return status, None, text, ms


def diff(expected, actual, ignore=(), where="body"):
    """Strict comparison: same keys, same JSON types, same order in arrays."""
    if isinstance(expected, dict) and isinstance(actual, dict):
        out = []
        out += [f"{where}.{k}: missing" for k in expected if k not in actual and k not in ignore]
        out += [f"{where}.{k}: unexpected {actual[k]!r}" for k in actual if k not in expected and k not in ignore]
        for key in expected:
            if key in actual and key not in ignore:
                out += diff(expected[key], actual[key], (), f"{where}.{key}")
        return out
    if isinstance(expected, list) and isinstance(actual, list) and len(expected) == len(actual):
        return [d for i, (e, a) in enumerate(zip(expected, actual))
                for d in diff(e, a, (), f"{where}[{i}]")]
    if type(expected) is type(actual) and expected == actual:
        return []
    return [f"{where}: expected {expected!r}, got {actual!r}"]


def check(result, status, body, ignore):
    got_status, got_body, raw, ms = result
    if got_status is None:
        return [raw]
    problems = []
    if got_status != status:
        problems.append(f"status: expected {status}, got {got_status} {raw[:200]}")
    elif got_body is None:
        problems.append(f"not JSON: {raw[:200]}")
    elif body is not None:
        problems += diff(body, got_body, ignore)
    return problems


class Report:
    def __init__(self):
        self.total = self.passed = 0
        self.slowest = (0.0, "")

    def add(self, label, problems, ms):
        self.total += 1
        self.slowest = max(self.slowest, (ms, label))
        if not problems:
            self.passed += 1
        slow = f" SLOW {ms:.0f}ms" if ms > SLOW_MS else ""
        print(f"{'FAIL' if problems else 'PASS'} {label} ({ms:.0f}ms){slow}")
        for line in problems:
            print(f"     {line}")


def run_single(base, case, report):
    body = case.get("raw_body")
    if body is None and "body" in case:
        body = json.dumps(case["body"], ensure_ascii=False)
    result = send(base, case.get("method", "POST"), case.get("path", "/decide"), body)
    problems = check(result, case["status"], case.get("expect"), case.get("ignore", ["explanation"]))
    report.add(case["name"], problems, result[3])


def run_night(base, case, report):
    run_id = uuid.uuid4().hex[:8]
    ignore = case.get("ignore", ["explanation"])
    waves = case.get("waves", [])

    def deliver(item, delay_ms):
        time.sleep(delay_ms / 1000)
        if "raw_body" in item:
            return send(base, "POST", "/decide", item["raw_body"])
        event = item["event"]
        if case.get("rewrite_session", True) and isinstance(event, dict) \
                and isinstance(event.get("session_id"), str):
            event = {**event, "session_id": f"{event['session_id']}-{run_id}"}
        return send(base, "POST", "/decide", json.dumps(event, ensure_ascii=False))

    def label(item):
        event = item.get("event") if isinstance(item.get("event"), dict) else {}
        return f"{case['name']} seq {event.get('seq')} {event.get('type')}"

    # Consecutive non-"seq" deliveries with the same wave and block go out together.
    groups = []
    for item in case["deliveries"]:
        key = (item.get("wave", "seq"), item.get("block"))
        if not isinstance(key[1], int):
            key = ("seq", None)  # "dup" or any wave without a block number: one at a time
        if key[0] != "seq" and groups and groups[-1][0] == key:
            groups[-1][1].append(item)
        else:
            groups.append((key, [item]))

    for (kind, block), items in groups:
        if kind == "seq":
            result = deliver(items[0], items[0].get("delay_ms", 0))
            report.add(label(items[0]),
                       check(result, items[0]["status"], items[0].get("body"), ignore), result[3])
            continue
        spec = waves[block] if isinstance(block, int) and block < len(waves) else {}
        order = spec.get("order", [])
        stagger = spec.get("stagger_ms", 50)
        items = sorted(items, key=lambda i: order.index(i["event"].get("seq"))
                       if i.get("event", {}).get("seq") in order else len(order))
        with concurrent.futures.ThreadPoolExecutor(max_workers=len(items)) as pool:
            futures = [pool.submit(deliver, item, n * stagger + item.get("delay_ms", 0))
                       for n, item in enumerate(items)]
            for item, future in zip(items, futures):
                result = future.result()
                report.add(label(item),
                           check(result, item["status"], item.get("body"), ignore), result[3])


def load_cases():
    files = [HERE / "cases.json", *sorted((HERE / "extra").glob("*.json"))]
    for path in files:
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except ValueError as err:
            sys.exit(f"{path}: invalid JSON: {err}")
        for case in (data if isinstance(data, list) else data["cases"]):
            if "deliveries" in case and "kind" not in case:  # Night 0 layout
                case = {"name": f"{path.stem}:{case.get('night', 'night')}", "kind": "night",
                        "waves": case.get("waves", []), "deliveries": case["deliveries"]}
            yield case


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    base = sys.argv[1].rstrip("/")
    only = sys.argv[2] if len(sys.argv) > 2 else ""

    deadline = time.time() + 90  # the grader allows the same for cold starts
    while send(base, "GET", "/health", timeout=15)[0] != 200:
        if time.time() > deadline:
            sys.exit(f"FAIL {base}/health did not return 200 within 90 s")
        time.sleep(3)

    report = Report()
    for case in load_cases():
        if only in case["name"]:
            (run_night if case.get("kind") == "night" else run_single)(base, case, report)
    ms, label = report.slowest
    print(f"\nPASS {report.passed}/{report.total} on {base} (slowest {ms:.0f}ms: {label})")
    sys.exit(0 if report.passed == report.total and report.total else 1)


if __name__ == "__main__":
    main()

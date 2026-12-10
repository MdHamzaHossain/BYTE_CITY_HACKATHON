#!/usr/bin/env python3
"""Pull teammate case files from a plain directory-listing server into verify/.

Usage: python verify/sync_cases.py <base-url>
Fetches <base-url>/verify/extra/*.json and <base-url>/verify/parser/*.json, checks each
parses as JSON in a known layout, and writes new or changed files only. Stdlib only.
Prints NEW / CHANGED / same per file; exit 1 if any download or JSON check failed.
"""
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
FOLDERS = ("extra", "parser")


def get(url, timeout=90, tries=3):
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=timeout) as resp:
                return resp.read()
        except Exception:
            if attempt == tries - 1:
                raise


def check_layout(folder, data):
    items = data if isinstance(data, list) else data.get("cases")
    if not isinstance(items, list) or not items:
        return "not a non-empty list"
    if folder == "parser":
        bad = [i for i, c in enumerate(items) if not {"text", "expect"} <= set(c)]
        return f"parser cases without text/expect: {bad[:5]}" if bad else None
    bad = [i for i, c in enumerate(items) if "deliveries" not in c and "status" not in c]
    return f"cases without deliveries/status: {bad[:5]}" if bad else None


def main():
    sys.stdout.reconfigure(encoding="utf-8")
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    base = sys.argv[1].rstrip("/")
    failed = False
    for folder in FOLDERS:
        listing_url = f"{base}/verify/{folder}/"
        try:
            listing = get(listing_url).decode("utf-8", "replace")
        except Exception as err:
            print(f"FAIL list {listing_url}: {err}")
            failed = True
            continue
        names = sorted({urllib.parse.unquote(n) for n in re.findall(r'href="([^"/?]+\.json)"', listing)})
        for name in names:
            if name.startswith(("builder", "puku_")) or name == "cases.json":
                continue  # ours: never pulled back from the teammate
            if not re.fullmatch(r"[\w .-]+\.json", name) or name.startswith("."):
                print(f"SKIP {folder}/{name}: unsafe name")
                continue
            try:
                raw = get(f"{listing_url}{urllib.parse.quote(name)}")
                data = json.loads(raw.decode("utf-8-sig"))
            except Exception as err:
                print(f"FAIL {folder}/{name}: {err}")
                failed = True
                continue
            problem = check_layout(folder, data)
            if problem:
                print(f"FAIL {folder}/{name}: {problem}")
                failed = True
                continue
            target = HERE / folder / name
            old = target.read_bytes() if target.exists() else None
            if old == raw:
                print(f"same    {folder}/{name}")
                continue
            if old and b"builder correction" in old and b"builder correction" not in raw:
                print(f"KEPT    {folder}/{name}: local builder corrections; ask the teammate to apply them")
                continue
            target.write_bytes(raw)
            print(f"{'CHANGED' if old else 'NEW    '} {folder}/{name}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()

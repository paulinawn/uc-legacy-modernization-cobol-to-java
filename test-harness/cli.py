#!/usr/bin/env python3
"""CardDemo migration test harness CLI.

  python test-harness/cli.py parse  <file> [--copybook CVACT01Y] [-o out.json]
  python test-harness/cli.py parse  --all [--out-dir golden-files]
  python test-harness/cli.py layout <copybook> [--record NAME]
  python test-harness/cli.py diff   <expected> <actual> [--key F ...] [--mask P ...]
                                    [--tolerance 0.01] [--copybook CPY]
  python test-harness/cli.py reconcile [--data-dir app/data/ASCII] [--golden-dir golden-files]

Exit status: 0 = pass, 1 = mismatches / failed checks, 2 = usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from compare import DEFAULT_MASKS, diff  # noqa: E402
from copybook_parser import REPO_ROOT, load_layout  # noqa: E402
from datasets import ASCII_DIR, DATASETS, GOLDEN_DIR, lookup  # noqa: E402
from reconcile import load_seed, run_seed_checks, sum_fields  # noqa: E402
from record_parser import load_records, parse_file, to_json  # noqa: E402


def _rel(path: str) -> str:
    return os.path.relpath(os.path.abspath(path), REPO_ROOT)


def _parse_one(path: str, copybook: str = None):
    if copybook:
        parsed = parse_file(path, copybook)
    else:
        ds = lookup(path)
        parsed = parse_file(path, ds["copybook"], lrecl=ds["lrecl"])
    meta = parsed["_meta"]
    meta["source_file"] = _rel(path)
    ds = DATASETS.get(os.path.basename(path))
    if ds:
        meta["dataset"] = ds["dsn"]
        meta["key_fields"] = ds["key"]
    amount_fields = [f["name"] for f in meta["fields"]
                     if f["type"] == "numeric" and f["scale"] and not f["filler"]]
    meta["amount_totals"] = {k: str(v) for k, v in sum_fields(parsed, amount_fields).items()}
    return parsed


def cmd_parse(args) -> int:
    if args.all:
        os.makedirs(args.out_dir, exist_ok=True)
        for name in DATASETS:
            parsed = _parse_one(os.path.join(args.data_dir, name))
            out = os.path.join(args.out_dir, os.path.splitext(name)[0] + ".json")
            with open(out, "w", encoding="utf-8") as fh:
                fh.write(to_json(parsed) + "\n")
            print(f"{name} -> {_rel(out)} ({parsed['_meta']['record_count']} records)")
        return 0
    if not args.file:
        print("parse: give a file or --all", file=sys.stderr)
        return 2
    text = to_json(_parse_one(args.file, args.copybook))
    if args.output:
        with open(args.output, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
    else:
        print(text)
    return 0


def cmd_layout(args) -> int:
    print(json.dumps(load_layout(args.copybook, args.record), indent=2))
    return 0


def cmd_diff(args) -> int:
    exp = load_records(args.expected, args.copybook)
    act = load_records(args.actual, args.copybook)
    key = args.key
    if key is None and not args.positional:
        try:
            key = lookup(exp["_meta"]["source_file"])["key"]
        except (KeyError, TypeError):
            key = None
    masks = list(DEFAULT_MASKS if args.mask is None else args.mask)
    mism = diff(exp, act, key_fields=key, masks=masks, tolerance=args.tolerance)
    print(json.dumps({"mismatch_count": len(mism), "key_fields": key, "masks": masks,
                      "mismatches": mism[: args.limit]}, indent=2))
    return 1 if mism else 0


def cmd_reconcile(args) -> int:
    expected_counts = None
    if args.golden_dir and os.path.isdir(args.golden_dir):
        expected_counts = {}
        for name in DATASETS:
            g = os.path.join(args.golden_dir, os.path.splitext(name)[0] + ".json")
            if os.path.exists(g):
                with open(g, encoding="utf-8") as fh:
                    expected_counts[name] = json.load(fh)["_meta"]["record_count"]
    results = run_seed_checks(load_seed(args.data_dir), expected_counts)
    failed = [r for r in results if not r.passed]
    print(json.dumps({"checks": len(results), "failed": len(failed),
                      "results": [r.as_dict() for r in (failed if args.failures_only else results)]},
                     indent=2, default=str))
    return 1 if failed else 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    sp = sub.add_parser("parse", help="parse fixed-width file(s) to JSON")
    sp.add_argument("file", nargs="?")
    sp.add_argument("--copybook")
    sp.add_argument("-o", "--output")
    sp.add_argument("--all", action="store_true", help="parse every seed file")
    sp.add_argument("--data-dir", default=ASCII_DIR)
    sp.add_argument("--out-dir", default=GOLDEN_DIR)
    sp.set_defaults(func=cmd_parse)

    sl = sub.add_parser("layout", help="print a copybook layout")
    sl.add_argument("copybook")
    sl.add_argument("--record")
    sl.set_defaults(func=cmd_layout)

    sd = sub.add_parser("diff", help="field-level diff of two outputs")
    sd.add_argument("expected")
    sd.add_argument("actual")
    sd.add_argument("--copybook", help="layout for fixed-width inputs (default: by file name)")
    sd.add_argument("--key", nargs="+", help="key fields (default: dataset primary key)")
    sd.add_argument("--positional", action="store_true", help="match records by position")
    sd.add_argument("--mask", nargs="*", help=f"field patterns to ignore (default: {' '.join(DEFAULT_MASKS)})")
    sd.add_argument("--tolerance", type=float, default=0.0, help="absolute numeric tolerance")
    sd.add_argument("--limit", type=int, default=200)
    sd.set_defaults(func=cmd_diff)

    sr = sub.add_parser("reconcile", help="run reconciliation checks")
    sr.add_argument("--data-dir", default=ASCII_DIR)
    sr.add_argument("--golden-dir", default=GOLDEN_DIR)
    sr.add_argument("--failures-only", action="store_true")
    sr.set_defaults(func=cmd_reconcile)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env python3
"""CardDemo migration test harness CLI.

  python test-harness/cli.py parse  <file> [--copybook CVACT01Y] [-o out.json]
  python test-harness/cli.py parse  --all [--out-dir golden-files]
  python test-harness/cli.py layout <copybook> [--record NAME]
  python test-harness/cli.py diff   <expected> <actual> [--key F ...] [--mask P ...]
                                    [--tolerance FIELD=0.01 ...] [--format-waiver P ...]
                                    [--copybook CPY] [--binary --recfm FB --codepage ebcdic]
  python test-harness/cli.py reconcile [--data-dir app/data/ASCII] [--golden-dir golden-files]
  python test-harness/cli.py posttran model     --out-dir DIR [--data-dir app/data/ASCII]
  python test-harness/cli.py posttran reconcile --before DIR --after DIR [--rc 4]
                                    [--processed N --rejected M]

Exit status: 0 = pass, 1 = mismatches / failed checks, 2 = usage error.
"""
from __future__ import annotations

import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from compare import DEFAULT_MASKS, diff, failures, summarize  # noqa: E402
from copybook_parser import REPO_ROOT, load_layout  # noqa: E402
from datasets import ASCII_DIR, DATASETS, GOLDEN_DIR, lookup  # noqa: E402
from posttran_model import run_posttran  # noqa: E402
from reconcile import load_seed, reconcile_posttran, run_seed_checks, sum_fields  # noqa: E402
from record_parser import (load_records, parse_binary_file, parse_file, to_json,  # noqa: E402
                           write_text_file)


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


def _load_side(path, args):
    if args.binary and not path.endswith(".json"):
        cpy = args.copybook or lookup(path)["copybook"]
        return parse_binary_file(path, cpy, record=args.record, recfm=args.recfm,
                                 codepage=args.codepage)
    if args.record and not path.endswith(".json"):
        return parse_file(path, args.copybook, record=args.record)
    return load_records(path, args.copybook)


def _parse_tolerance(items):
    tol = {}
    for item in items or []:
        if "=" not in item:
            raise SystemExit(f"--tolerance takes FIELD_PATTERN=VALUE, got {item!r}")
        pat, val = item.split("=", 1)
        tol[pat] = val
    return tol


def cmd_diff(args) -> int:
    exp = _load_side(args.expected, args)
    act = _load_side(args.actual, args)
    key = args.key
    if key is None and not args.positional:
        try:
            key = lookup(exp["_meta"]["source_file"])["key"]
        except (KeyError, TypeError):
            key = None
    masks = list(DEFAULT_MASKS if args.mask is None else args.mask)
    mism = diff(exp, act, key_fields=key, masks=masks, tolerance=_parse_tolerance(args.tolerance),
                format_waivers=args.format_waiver or [])
    print(json.dumps({**summarize(mism), "key_fields": key, "masks": masks,
                      "format_waivers": args.format_waiver or [],
                      "mismatches": mism[: args.limit]}, indent=2, default=str))
    return 1 if failures(mism) else 0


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


POSTTRAN_BEFORE = {"dalytran": "dailytran.txt", "xref": "cardxref.txt",
                   "acct": "acctdata.txt", "tcatbal": "tcatbal.txt"}
POSTTRAN_AFTER = {"transact": "transact.txt", "rejects": "dalyrejs.txt",
                  "acct": "acctdata.txt", "tcatbal": "tcatbal.txt"}


def _load_dir(directory, names):
    return {k: load_records(os.path.join(directory, f)) for k, f in names.items()}


def cmd_posttran(args) -> int:
    if args.action == "model":
        before = _load_dir(args.data_dir, POSTTRAN_BEFORE)
        out = run_posttran(before["dalytran"], before["xref"], before["acct"], before["tcatbal"])
        os.makedirs(args.out_dir, exist_ok=True)
        for key, fname, cpy in (("transact", "transact.txt", "CVTRA05Y"),
                                ("rejects", "dalyrejs.txt", "DALYREJS"),
                                ("acct", "acctdata.txt", "CVACT01Y"),
                                ("tcatbal", "tcatbal.txt", "CVTRA01Y")):
            write_text_file(os.path.join(args.out_dir, fname), out[key], load_layout(cpy))
        print(json.dumps({"out_dir": _rel(args.out_dir), **out["counts"], "rc": out["rc"]}))
        return 0
    if not (args.before and args.after):
        print("posttran reconcile: --before and --after are required", file=sys.stderr)
        return 2
    sysout = None
    if args.processed is not None or args.rejected is not None:
        sysout = {"processed": args.processed, "rejected": args.rejected}
    results = reconcile_posttran(_load_dir(args.before, POSTTRAN_BEFORE),
                                 _load_dir(args.after, POSTTRAN_AFTER), rc=args.rc, sysout=sysout,
                                 replay=not args.no_replay)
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
    sd.add_argument("--record", help="01-level record name inside the copybook")
    sd.add_argument("--positional", action="store_true", help="match records by position")
    sd.add_argument("--mask", nargs="*", help=f"field patterns to ignore (default: {' '.join(DEFAULT_MASKS)})")
    sd.add_argument("--tolerance", nargs="*", metavar="FIELD=VALUE",
                    help="per-field numeric tolerance (no global tolerance; default exact)")
    sd.add_argument("--format-waiver", nargs="*", metavar="PATTERN",
                    help="fields whose FORMAT_DIFFs (same value, other encoding) are accepted")
    sd.add_argument("--binary", action="store_true", help="mainframe-format input (COMP/COMP-3, no newlines)")
    sd.add_argument("--recfm", default="FB", help="F/FB or V/VB (with RDWs) for --binary")
    sd.add_argument("--codepage", default="ascii", help="ascii or ebcdic (cp037) for --binary")
    sd.add_argument("--limit", type=int, default=200)
    sd.set_defaults(func=cmd_diff)

    sr = sub.add_parser("reconcile", help="run reconciliation checks")
    sr.add_argument("--data-dir", default=ASCII_DIR)
    sr.add_argument("--golden-dir", default=GOLDEN_DIR)
    sr.add_argument("--failures-only", action="store_true")
    sr.set_defaults(func=cmd_reconcile)

    sp2 = sub.add_parser("posttran", help="POSTTRAN reference model and reconciliation")
    sp2.add_argument("action", choices=["model", "reconcile"])
    sp2.add_argument("--data-dir", default=ASCII_DIR, help="model: input directory")
    sp2.add_argument("--out-dir", default="posttran-out", help="model: output directory")
    sp2.add_argument("--before", help="reconcile: dir with dailytran/cardxref/acctdata/tcatbal .txt")
    sp2.add_argument("--after", help="reconcile: dir with transact/dalyrejs/acctdata/tcatbal .txt")
    sp2.add_argument("--rc", type=int, help="POSTTRAN step return code")
    sp2.add_argument("--processed", type=int, help="SYSOUT 'TRANSACTIONS PROCESSED'")
    sp2.add_argument("--rejected", type=int, help="SYSOUT 'TRANSACTIONS REJECTED'")
    sp2.add_argument("--no-replay", action="store_true", help="skip the rule-replay check")
    sp2.add_argument("--failures-only", action="store_true")
    sp2.set_defaults(func=cmd_posttran)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

"""Batch reconciliation checks over parsed CardDemo datasets.

Each check returns a ``CheckResult(name, passed, details)``. ``run_seed_checks``
runs the full suite over the nine ASCII seed files.
"""
from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Dict, Iterable, List, Optional, Sequence

from datasets import ASCII_DIR, DATASETS
from record_parser import parse_file


@dataclass
class CheckResult:
    name: str
    passed: bool
    details: Dict = field(default_factory=dict)

    def as_dict(self) -> Dict:
        return {"name": self.name, "passed": self.passed, "details": self.details}


def _recs(parsed) -> List[Dict]:
    return parsed["records"] if isinstance(parsed, dict) else parsed


def _norm(v):
    if isinstance(v, str):
        return v.rstrip()
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return Decimal(str(v))
    return v


def check_count(name: str, parsed, expected: int, delta: int = 0) -> CheckResult:
    """Record count == expected + delta (e.g. out = in - rejects)."""
    actual = len(_recs(parsed))
    return CheckResult(f"count:{name}", actual == expected + delta,
                       {"expected": expected + delta, "actual": actual})


def check_count_balance(name: str, inputs: int, outputs: Dict[str, int]) -> CheckResult:
    """inputs == sum of outputs (e.g. DALYTRAN = posted + rejected)."""
    total = sum(outputs.values())
    return CheckResult(f"balance:{name}", inputs == total,
                       {"inputs": inputs, "outputs": outputs, "outputs_total": total})


def sum_fields(parsed, fields: Iterable[str]) -> Dict[str, Decimal]:
    sums = {}
    for f in fields:
        total = Decimal(0)
        for r in _recs(parsed):
            v = r.get(f)
            if v is not None:
                total += _norm(v)
        sums[f] = total
    return sums


def check_sum(name: str, parsed, fld: str, expected: Optional[Decimal] = None,
              tolerance: Decimal = Decimal(0)) -> CheckResult:
    total = sum_fields(parsed, [fld])[fld]
    ok = True if expected is None else abs(total - Decimal(str(expected))) <= tolerance
    return CheckResult(f"sum:{name}.{fld}", ok,
                       {"sum": str(total), "expected": None if expected is None else str(expected)})


def check_numeric_valid(name: str, parsed, numeric_fields: Sequence[str]) -> CheckResult:
    bad = [(i, f) for i, r in enumerate(_recs(parsed)) for f in numeric_fields
           if r.get(f) is None]
    return CheckResult(f"numeric:{name}", not bad, {"invalid_or_blank": bad[:20],
                                                    "count": len(bad)})


def check_ref(name: str, child, child_fields: Sequence[str], parent,
              parent_fields: Sequence[str]) -> CheckResult:
    """Every child (composite) key exists among parent keys."""
    keys = {tuple(_norm(r.get(f)) for f in parent_fields) for r in _recs(parent)}
    orphans = []
    for i, r in enumerate(_recs(child)):
        k = tuple(_norm(r.get(f)) for f in child_fields)
        if k not in keys:
            orphans.append({"record_index": i, "key": [str(x) for x in k]})
    return CheckResult(f"ref:{name}", not orphans,
                       {"orphans": orphans[:20], "orphan_count": len(orphans),
                        "child_count": len(_recs(child))})


def check_unique(name: str, parsed, key_fields: Sequence[str]) -> CheckResult:
    counts = Counter(tuple(_norm(r.get(f)) for f in key_fields) for r in _recs(parsed))
    dups = {"|".join(str(x) for x in k): n for k, n in counts.items() if n > 1}
    return CheckResult(f"unique:{name}", not dups, {"duplicates": dups, "key": list(key_fields)})


def check_record_length(name: str, parsed) -> CheckResult:
    """Physical lines must not exceed LRECL; short lines may only omit FILLER."""
    meta = parsed["_meta"]
    ok = meta["long_records"] == 0
    if meta["short_records"]:
        last_data_end = max(f["offset"] + f["length"] for f in meta["fields"] if not f["filler"])
        ok = ok and _min_line_length(meta["source_file"]) >= last_data_end
    return CheckResult(f"length:{name}", ok,
                       {k: meta[k] for k in ("record_length", "layout_length", "short_records",
                                             "long_records")})


def _min_line_length(path: str) -> int:
    with open(path, encoding="latin-1") as fh:
        return min(len(l.rstrip("\r\n")) for l in fh if l.strip())


def load_seed(data_dir: str = ASCII_DIR) -> Dict[str, Dict]:
    return {f: parse_file(os.path.join(data_dir, f), ds["copybook"], lrecl=ds["lrecl"])
            for f, ds in DATASETS.items()}


def run_seed_checks(data: Optional[Dict[str, Dict]] = None,
                    expected_counts: Optional[Dict[str, int]] = None) -> List[CheckResult]:
    d = data or load_seed()
    acct, card, cust, xref = d["acctdata.txt"], d["carddata.txt"], d["custdata.txt"], d["cardxref.txt"]
    dtran, ttype, tcatg = d["dailytran.txt"], d["trantype.txt"], d["trancatg.txt"]
    results: List[CheckResult] = []
    for f, parsed in d.items():
        exp = (expected_counts or {}).get(f)
        if exp is not None:
            results.append(check_count(f, parsed, exp))
        results.append(check_record_length(f, parsed))
        results.append(check_unique(f, parsed, DATASETS[f]["key"]))
        numeric = [fl["name"] for fl in parsed["_meta"]["fields"]
                   if fl["type"] == "numeric" and not fl["filler"]]
        results.append(check_numeric_valid(f, parsed, numeric))
    for fld in ("ACCT-CURR-BAL", "ACCT-CREDIT-LIMIT", "ACCT-CASH-CREDIT-LIMIT",
                "ACCT-CURR-CYC-CREDIT", "ACCT-CURR-CYC-DEBIT"):
        results.append(check_sum("acctdata.txt", acct, fld))
    results.append(check_sum("dailytran.txt", dtran, "DALYTRAN-AMT"))
    results.append(check_sum("tcatbal.txt", d["tcatbal.txt"], "TRAN-CAT-BAL"))
    results += [
        check_ref("cardxref.XREF-ACCT-ID->acctdata.ACCT-ID", xref, ["XREF-ACCT-ID"], acct, ["ACCT-ID"]),
        check_ref("cardxref.XREF-CUST-ID->custdata.CUST-ID", xref, ["XREF-CUST-ID"], cust, ["CUST-ID"]),
        check_ref("carddata.CARD-NUM->cardxref.XREF-CARD-NUM", card, ["CARD-NUM"], xref, ["XREF-CARD-NUM"]),
        check_ref("carddata.CARD-ACCT-ID->acctdata.ACCT-ID", card, ["CARD-ACCT-ID"], acct, ["ACCT-ID"]),
        check_ref("dailytran.DALYTRAN-CARD-NUM->cardxref.XREF-CARD-NUM", dtran,
                  ["DALYTRAN-CARD-NUM"], xref, ["XREF-CARD-NUM"]),
        check_ref("dailytran.DALYTRAN-TYPE-CD->trantype.TRAN-TYPE", dtran,
                  ["DALYTRAN-TYPE-CD"], ttype, ["TRAN-TYPE"]),
        check_ref("dailytran.(TYPE-CD,CAT-CD)->trancatg", dtran,
                  ["DALYTRAN-TYPE-CD", "DALYTRAN-CAT-CD"], tcatg, ["TRAN-TYPE-CD", "TRAN-CAT-CD"]),
        check_ref("trancatg.TRAN-TYPE-CD->trantype.TRAN-TYPE", tcatg, ["TRAN-TYPE-CD"],
                  ttype, ["TRAN-TYPE"]),
        check_ref("tcatbal.TRANCAT-ACCT-ID->acctdata.ACCT-ID", d["tcatbal.txt"],
                  ["TRANCAT-ACCT-ID"], acct, ["ACCT-ID"]),
        check_ref("tcatbal.(TYPE-CD,CD)->trancatg", d["tcatbal.txt"],
                  ["TRANCAT-TYPE-CD", "TRANCAT-CD"], tcatg, ["TRAN-TYPE-CD", "TRAN-CAT-CD"]),
        check_ref("discgrp.(TYPE-CD,CAT-CD)->trancatg", d["discgrp.txt"],
                  ["DIS-TRAN-TYPE-CD", "DIS-TRAN-CAT-CD"], tcatg, ["TRAN-TYPE-CD", "TRAN-CAT-CD"]),
    ]
    return results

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


# --- POSTTRAN (CBTRN02C) ---------------------------------------------------
ACCT_BALANCE_FIELDS = ("ACCT-CURR-BAL", "ACCT-CURR-CYC-CREDIT", "ACCT-CURR-CYC-DEBIT")
VALID_REJECT_REASONS = {100, 101, 102, 103}
DALYTRAN_TO_TRAN = {"TRAN-" + f: "DALYTRAN-" + f for f in (
    "ID", "TYPE-CD", "CAT-CD", "SOURCE", "DESC", "AMT", "MERCHANT-ID", "MERCHANT-NAME",
    "MERCHANT-CITY", "MERCHANT-ZIP", "CARD-NUM", "ORIG-TS", "PROC-TS")}
_DB2_TS = __import__("re").compile(r"^\d{4}-\d{2}-\d{2}-\d{2}\.\d{2}\.\d{2}\.\d{6}$")


def _D(v) -> Decimal:
    return Decimal(0) if v is None else _norm(v) if not isinstance(v, Decimal) else v


def reconcile_posttran(before: Dict, after: Dict, rc: Optional[int] = None,
                       sysout: Optional[Dict[str, int]] = None,
                       expected_reasons: Optional[Dict[int, int]] = None,
                       replay: bool = True) -> List[CheckResult]:
    """Money-conservation and integrity checks for one POSTTRAN run.

    before: {"dalytran", "xref", "acct", "tcatbal"} (parsed inputs / before-images)
    after:  {"transact", "rejects", "acct", "tcatbal"} (parsed outputs / after-images)
    sysout: {"processed": n, "rejected": m} from the job log; rc: step return code.
    """
    from compare import diff, failures  # local import keeps module deps one-way

    dt, xref = _recs(before["dalytran"]), _recs(before["xref"])
    tx, rej = _recs(after["transact"]), _recs(after["rejects"])
    acct_b = {_D(r["ACCT-ID"]): r for r in _recs(before["acct"])}
    acct_a = {_D(r["ACCT-ID"]): r for r in _recs(after["acct"])}
    tkey = lambda r: (_D(r["TRANCAT-ACCT-ID"]), _norm(r["TRANCAT-TYPE-CD"]), _D(r["TRANCAT-CD"]))  # noqa: E731
    tcat_b = {tkey(r): r for r in _recs(before["tcatbal"])}
    tcat_a = {tkey(r): r for r in _recs(after["tcatbal"])}
    card_acct = {_norm(r["XREF-CARD-NUM"]): _D(r["XREF-ACCT-ID"]) for r in xref}
    results: List[CheckResult] = []

    # 1. record counts: every input lands exactly once
    results.append(check_count_balance("posttran.records", len(dt),
                                       {"transact": len(tx), "dalyrejs": len(rej)}))
    in_ids = Counter(_norm(r["DALYTRAN-ID"]) for r in dt)
    out_ids = Counter([_norm(r["TRAN-ID"]) for r in tx] + [_norm(r["DALYTRAN-ID"]) for r in rej])
    lost = sorted(set(in_ids) - set(out_ids))
    extra = sorted(set(out_ids) - set(in_ids))
    twice = sorted(k for k, n in out_ids.items() if n > in_ids.get(k, 0))
    results.append(CheckResult("posttran.each_input_lands_once", not (lost or extra or twice),
                               {"lost": lost[:20], "unknown": extra[:20], "duplicated": twice[:20]}))
    results.append(check_unique("posttran.TRAN-ID", tx, ["TRAN-ID"]))
    if sysout is not None:
        ok = sysout.get("processed") == len(dt) and sysout.get("rejected") == len(rej)
        results.append(CheckResult("posttran.sysout_counts", ok,
                                   {"sysout": sysout, "files": {"processed": len(dt), "rejected": len(rej)}}))
    if rc is not None:
        results.append(CheckResult("posttran.rc_iff_rejects", (rc == 4) == (len(rej) > 0) and rc in (0, 4),
                                   {"rc": rc, "rejects": len(rej)}))

    # 2. amounts: posted = accepted input, exactly
    posted_ids = {_norm(r["TRAN-ID"]) for r in tx}
    accepted = [r for r in dt if _norm(r["DALYTRAN-ID"]) in posted_ids]
    s_acc = sum((_D(r["DALYTRAN-AMT"]) for r in accepted), Decimal(0))
    s_tx = sum((_D(r["TRAN-AMT"]) for r in tx), Decimal(0))
    s_rej = sum((_D(r["DALYTRAN-AMT"]) for r in rej), Decimal(0))
    s_in = sum((_D(r["DALYTRAN-AMT"]) for r in dt), Decimal(0))
    results.append(CheckResult("posttran.sum_posted_eq_accepted", s_acc == s_tx,
                               {"accepted_dalytran": str(s_acc), "transact": str(s_tx)}))
    results.append(CheckResult("posttran.sum_in_eq_posted_plus_rejected", s_in == s_tx + s_rej,
                               {"input": str(s_in), "posted": str(s_tx), "rejected": str(s_rej)}))

    # 3. field carry-through DALYTRAN -> TRANSACT (only PROC-TS is generated)
    mism = failures(diff(accepted, tx, key_fields=["DALYTRAN-ID"], masks=["DALYTRAN-PROC-TS"],
                         field_map=DALYTRAN_TO_TRAN, check_format=False))
    mism = [m for m in mism if m["field_name"] not in ("<missing>", "<extra>")]
    results.append(CheckResult("posttran.fields_carried_through", not mism,
                               {"mismatches": mism[:20], "count": len(mism)}))
    bad_ts = [_norm(r["TRAN-ID"]) for r in tx if not _DB2_TS.match(str(r.get("TRAN-PROC-TS") or ""))]
    results.append(CheckResult("posttran.TRAN-PROC-TS_format", not bad_ts, {"bad": bad_ts[:20]}))

    # 4. referential integrity of posted transactions
    orphan = [_norm(r["TRAN-ID"]) for r in tx
              if card_acct.get(_norm(r["TRAN-CARD-NUM"])) not in acct_b]
    results.append(CheckResult("posttran.posted_card_resolves_to_account", not orphan,
                               {"orphans": orphan[:20]}))

    # 5. per-account balance delta and cycle split
    exp_bal: Dict = {}
    exp_cr: Dict = {}
    exp_db: Dict = {}
    for r in tx:
        a, amt = card_acct.get(_norm(r["TRAN-CARD-NUM"])), _D(r["TRAN-AMT"])
        exp_bal[a] = exp_bal.get(a, Decimal(0)) + amt
        if amt >= 0:
            exp_cr[a] = exp_cr.get(a, Decimal(0)) + amt
        else:
            exp_db[a] = exp_db.get(a, Decimal(0)) + amt
    bal_bad, split_bad = [], []
    for a in set(acct_b) | set(acct_a):
        b, x = acct_b.get(a), acct_a.get(a)
        if b is None or x is None:
            bal_bad.append({"acct": str(a), "error": "account added or removed"})
            continue
        d_bal = _D(x["ACCT-CURR-BAL"]) - _D(b["ACCT-CURR-BAL"])
        if d_bal != exp_bal.get(a, Decimal(0)):
            bal_bad.append({"acct": str(a), "delta": str(d_bal), "expected": str(exp_bal.get(a, 0))})
        d_cr = _D(x["ACCT-CURR-CYC-CREDIT"]) - _D(b["ACCT-CURR-CYC-CREDIT"])
        d_db = _D(x["ACCT-CURR-CYC-DEBIT"]) - _D(b["ACCT-CURR-CYC-DEBIT"])
        if d_cr != exp_cr.get(a, Decimal(0)) or d_db != exp_db.get(a, Decimal(0)):
            split_bad.append({"acct": str(a), "d_credit": str(d_cr), "exp_credit": str(exp_cr.get(a, 0)),
                              "d_debit": str(d_db), "exp_debit": str(exp_db.get(a, 0))})
    results.append(CheckResult("posttran.account_balance_delta", not bal_bad, {"bad": bal_bad[:20]}))
    results.append(CheckResult("posttran.cycle_credit_debit_split", not split_bad, {"bad": split_bad[:20]}))
    untouched = failures(diff(list(acct_b.values()), list(acct_a.values()), key_fields=["ACCT-ID"],
                              masks=list(ACCT_BALANCE_FIELDS), check_format=False))
    results.append(CheckResult("posttran.account_other_fields_unchanged", not untouched,
                               {"mismatches": untouched[:20]}))

    # 6. TCATBAL cross-foot per (acct, type, cat), including created records
    exp_t: Dict = {}
    for r in tx:
        k = (card_acct.get(_norm(r["TRAN-CARD-NUM"])), _norm(r["TRAN-TYPE-CD"]), _D(r["TRAN-CAT-CD"]))
        exp_t[k] = exp_t.get(k, Decimal(0)) + _D(r["TRAN-AMT"])
    t_bad = []
    for k in set(tcat_b) | set(tcat_a) | set(exp_t):
        before_bal = _D(tcat_b[k]["TRAN-CAT-BAL"]) if k in tcat_b else Decimal(0)
        if k not in tcat_a:
            t_bad.append({"key": [str(x) for x in k], "error": "missing after run"})
            continue
        delta = _D(tcat_a[k]["TRAN-CAT-BAL"]) - before_bal
        if delta != exp_t.get(k, Decimal(0)):
            t_bad.append({"key": [str(x) for x in k], "delta": str(delta), "expected": str(exp_t.get(k, 0))})
    created = sorted(set(tcat_a) - set(tcat_b))
    stray = [k for k in created if k not in exp_t]
    results.append(CheckResult("posttran.tcatbal_crossfoot", not t_bad and not stray,
                               {"bad": t_bad[:20], "created": len(created), "created_without_posting": len(stray)}))

    # 7. three-way grand total: TRANSACT = delta ACCT-CURR-BAL = delta TRAN-CAT-BAL
    d_acct = sum((_D(r["ACCT-CURR-BAL"]) for r in acct_a.values()), Decimal(0)) - \
        sum((_D(r["ACCT-CURR-BAL"]) for r in acct_b.values()), Decimal(0))
    d_tcat = sum((_D(r["TRAN-CAT-BAL"]) for r in tcat_a.values()), Decimal(0)) - \
        sum((_D(r["TRAN-CAT-BAL"]) for r in tcat_b.values()), Decimal(0))
    results.append(CheckResult("posttran.money_conserved_3way", s_tx == d_acct == d_tcat,
                               {"transact": str(s_tx), "delta_acct_curr_bal": str(d_acct),
                                "delta_tran_cat_bal": str(d_tcat)}))

    # 8. rejects: enumerable non-zero reasons, distribution
    reasons = Counter(int(_D(r.get("WS-VALIDATION-FAIL-REASON"))) for r in rej)
    bad_reason = {k: n for k, n in reasons.items() if k not in VALID_REJECT_REASONS}
    results.append(CheckResult("posttran.reject_reasons_valid", not bad_reason,
                               {"distribution": dict(reasons), "invalid": bad_reason}))
    if expected_reasons is not None:
        results.append(CheckResult("posttran.reject_reason_distribution",
                                   dict(reasons) == {int(k): v for k, v in expected_reasons.items()},
                                   {"actual": dict(reasons), "expected": expected_reasons}))

    # 9. replay the documented rules on the before-images and compare decisions
    if replay:
        from posttran_model import run_posttran
        model = run_posttran(dt, xref, list(acct_b.values()), list(tcat_b.values()))
        exp_dec = {_norm(r["TRAN-ID"]): 0 for r in model["transact"]}
        exp_dec.update({_norm(r["DALYTRAN-ID"]): int(r["WS-VALIDATION-FAIL-REASON"]) for r in model["rejects"]})
        act_dec = {_norm(r["TRAN-ID"]): 0 for r in tx}
        act_dec.update({_norm(r["DALYTRAN-ID"]): int(_D(r.get("WS-VALIDATION-FAIL-REASON"))) for r in rej})
        drift = [{"id": k, "expected": exp_dec.get(k), "actual": act_dec.get(k)}
                 for k in sorted(set(exp_dec) | set(act_dec)) if exp_dec.get(k) != act_dec.get(k)]
        results.append(CheckResult("posttran.decisions_match_rules", not drift,
                                   {"drift": drift[:20], "count": len(drift)}))
    return results

"""Executable specification of CBTRN02C (POSTTRAN), derived from reading the
COBOL. It is the oracle for golden/differential POSTTRAN runs and the
reconciliation replay check. Validate it against a real COBOL run before
treating its output as authoritative.

Rules, in program order:
  100 card not in XREF; 101 account not found;
  102 CYC-CREDIT - CYC-DEBIT + AMT > CREDIT-LIMIT;
  103 ACCT-EXPIRAION-DATE < ORIG-TS(1:10)  (overwrites 102);
  posted: TCATBAL[acct,type,cat] += amt (created if missing);
          CURR-BAL += amt; amt >= 0 -> CYC-CREDIT += amt else CYC-DEBIT += amt;
          TRAN = DALYTRAN fields, TRAN-PROC-TS = current DB2 timestamp.
  RC = 4 when any reject, else 0.
"""
from __future__ import annotations

import copy
import datetime as _dt
from decimal import Decimal
from typing import Dict, List, Optional

REASONS = {
    100: "INVALID CARD NUMBER FOUND",
    101: "ACCOUNT RECORD NOT FOUND",
    102: "OVERLIMIT TRANSACTION",
    103: "TRANSACTION RECEIVED AFTER ACCT EXPIRATION",
    109: "ACCOUNT RECORD NOT FOUND",  # REWRITE failure; transaction is still posted
}
TRAN_FIELDS = ["ID", "TYPE-CD", "CAT-CD", "SOURCE", "DESC", "AMT", "MERCHANT-ID",
               "MERCHANT-NAME", "MERCHANT-CITY", "MERCHANT-ZIP", "CARD-NUM", "ORIG-TS"]


def db2_timestamp(now: Optional[_dt.datetime] = None) -> str:
    """Z-GET-DB2-FORMAT-TIMESTAMP: YYYY-MM-DD-HH.MM.SS.hh0000 (hundredths + '0000')."""
    n = now or _dt.datetime.now()
    return n.strftime("%Y-%m-%d-%H.%M.%S.") + f"{n.microsecond // 10000:02d}0000"


def _recs(x) -> List[Dict]:
    return x["records"] if isinstance(x, dict) and "records" in x else list(x)


def _d(v) -> Decimal:
    return v if isinstance(v, Decimal) else Decimal(str(v or 0))


def run_posttran(dalytran, xref, acct, tcatbal, now: Optional[_dt.datetime] = None) -> Dict:
    xref_by_card = {r["XREF-CARD-NUM"]: r for r in _recs(xref)}
    accounts = {int(r["ACCT-ID"]): copy.deepcopy(r) for r in _recs(acct)}
    tcat = {(int(r["TRANCAT-ACCT-ID"]), r["TRANCAT-TYPE-CD"], int(r["TRANCAT-CD"])): copy.deepcopy(r)
            for r in _recs(tcatbal)}
    proc_ts = db2_timestamp(now)
    posted, rejects = [], []
    for d in _recs(dalytran):
        reason = 0
        amt = _d(d["DALYTRAN-AMT"])
        x = xref_by_card.get(d["DALYTRAN-CARD-NUM"])
        a = None
        if x is None:
            reason = 100
        else:
            a = accounts.get(int(x["XREF-ACCT-ID"]))
            if a is None:
                reason = 101
            else:
                temp = _d(a["ACCT-CURR-CYC-CREDIT"]) - _d(a["ACCT-CURR-CYC-DEBIT"]) + amt
                if not _d(a["ACCT-CREDIT-LIMIT"]) >= temp:
                    reason = 102
                if not a["ACCT-EXPIRAION-DATE"] >= d["DALYTRAN-ORIG-TS"][:10]:
                    reason = 103
        if reason:
            rej = {k: v for k, v in d.items() if k != "_raw"}
            rej["WS-VALIDATION-FAIL-REASON"] = Decimal(reason)
            rej["WS-VALIDATION-FAIL-REASON-DESC"] = REASONS[reason]
            rejects.append(rej)
            continue
        acct_id = int(x["XREF-ACCT-ID"])
        key = (acct_id, d["DALYTRAN-TYPE-CD"], int(d["DALYTRAN-CAT-CD"]))
        if key not in tcat:
            tcat[key] = {"TRANCAT-ACCT-ID": Decimal(acct_id), "TRANCAT-TYPE-CD": key[1],
                         "TRANCAT-CD": Decimal(key[2]), "TRAN-CAT-BAL": Decimal("0.00")}
        tcat[key]["TRAN-CAT-BAL"] = _d(tcat[key]["TRAN-CAT-BAL"]) + amt
        a["ACCT-CURR-BAL"] = _d(a["ACCT-CURR-BAL"]) + amt
        if amt >= 0:
            a["ACCT-CURR-CYC-CREDIT"] = _d(a["ACCT-CURR-CYC-CREDIT"]) + amt
        else:
            a["ACCT-CURR-CYC-DEBIT"] = _d(a["ACCT-CURR-CYC-DEBIT"]) + amt
        tran = {"TRAN-" + f: d["DALYTRAN-" + f] for f in TRAN_FIELDS}
        tran["TRAN-PROC-TS"] = proc_ts
        posted.append(tran)
    strip = lambda r: {k: v for k, v in r.items() if k != "_raw"}  # noqa: E731
    return {
        "transact": sorted(posted, key=lambda r: r["TRAN-ID"]),  # KSDS order
        "rejects": rejects,                                     # input order
        "acct": [strip(accounts[k]) for k in sorted(accounts)],
        "tcatbal": [strip(tcat[k]) for k in sorted(tcat)],
        "counts": {"processed": len(_recs(dalytran)), "rejected": len(rejects)},
        "rc": 4 if rejects else 0,
    }

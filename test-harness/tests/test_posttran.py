import copy
import json
import os
import subprocess
import sys
from decimal import Decimal

import pytest

from copybook_parser import REPO_ROOT
from posttran_model import db2_timestamp, run_posttran
from reconcile import load_seed, reconcile_posttran

CLI = os.path.join(REPO_ROOT, "test-harness", "cli.py")


@pytest.fixture(scope="module")
def run():
    d = load_seed()
    before = {"dalytran": d["dailytran.txt"], "xref": d["cardxref.txt"],
              "acct": d["acctdata.txt"], "tcatbal": d["tcatbal.txt"]}
    out = run_posttran(before["dalytran"], before["xref"], before["acct"], before["tcatbal"])
    return before, out


def _after(out):
    return {k: copy.deepcopy(out[k]) for k in ("transact", "rejects", "acct", "tcatbal")}


def _failed(before, after, **kw):
    return {r.name for r in reconcile_posttran(before, after, **kw) if not r.passed}


def test_model_on_seed(run):
    _, out = run
    assert out["counts"] == {"processed": 300, "rejected": 38} and out["rc"] == 4
    assert {int(r["WS-VALIDATION-FAIL-REASON"]) for r in out["rejects"]} == {102}
    assert len(out["transact"]) == 262
    assert sum(r["TRAN-AMT"] for r in out["transact"]) == Decimal("77954.70")


def test_db2_timestamp_format():
    import datetime
    assert db2_timestamp(datetime.datetime(2026, 12, 4, 9, 5, 7, 123456)) == "2026-12-04-09.05.07.120000"


def test_reconciliation_passes_on_model_output(run):
    before, out = run
    assert _failed(before, _after(out), rc=4, sysout=out["counts"], expected_reasons={102: 38}) == set()


def test_cycle_sign_split_corruption_detected(run):
    before, out = run
    after = _after(out)
    tx = next(t for t in after["transact"] if t["TRAN-AMT"] < 0)
    acct_id = next(x["XREF-ACCT-ID"] for x in before["xref"]["records"] if x["XREF-CARD-NUM"] == tx["TRAN-CARD-NUM"])
    a = next(r for r in after["acct"] if r["ACCT-ID"] == acct_id)
    a["ACCT-CURR-CYC-DEBIT"] -= tx["TRAN-AMT"]   # debit posted to the credit bucket
    a["ACCT-CURR-CYC-CREDIT"] += tx["TRAN-AMT"]
    assert _failed(before, after, replay=False) == {"posttran.cycle_credit_debit_split"}


def test_one_cent_in_transact_detected(run):
    before, out = run
    after = _after(out)
    after["transact"][0]["TRAN-AMT"] += Decimal("0.01")
    failed = _failed(before, after)
    assert {"posttran.sum_posted_eq_accepted", "posttran.fields_carried_through",
            "posttran.money_conserved_3way", "posttran.account_balance_delta",
            "posttran.tcatbal_crossfoot"} <= failed


def test_dropped_transaction_detected(run):
    before, out = run
    after = _after(out)
    after["transact"].pop()
    assert {"balance:posttran.records", "posttran.each_input_lands_once"} <= _failed(before, after)


def test_balance_update_skipped_detected(run):
    before, out = run
    after = _after(out)
    after["acct"] = copy.deepcopy(before["acct"]["records"])  # 2800 path broken
    assert {"posttran.account_balance_delta", "posttran.money_conserved_3way"} <= _failed(before, after)


def test_missing_created_tcatbal_detected(run):
    before, out = run
    after = _after(out)
    seed_keys = {(r["TRANCAT-ACCT-ID"], r["TRANCAT-TYPE-CD"], r["TRANCAT-CD"]) for r in before["tcatbal"]["records"]}
    after["tcatbal"] = [r for r in after["tcatbal"]
                        if (r["TRANCAT-ACCT-ID"], r["TRANCAT-TYPE-CD"], r["TRANCAT-CD"]) in seed_keys]
    assert "posttran.tcatbal_crossfoot" in _failed(before, after)


def test_orig_ts_and_text_must_carry_through(run):
    before, out = run
    after = _after(out)
    after["transact"][5]["TRAN-ORIG-TS"] = "2022-06-11 00:00:00.000000"
    after["transact"][6]["TRAN-DESC"] = after["transact"][6]["TRAN-DESC"][:10]
    assert _failed(before, after, replay=False) == {"posttran.fields_carried_through"}


def test_wrong_reason_code_and_rc_detected(run):
    before, out = run
    after = _after(out)
    after["rejects"][0]["WS-VALIDATION-FAIL-REASON"] = Decimal(109)
    failed = _failed(before, after, rc=0)
    assert {"posttran.reject_reasons_valid", "posttran.decisions_match_rules",
            "posttran.rc_iff_rejects"} <= failed


def test_untouched_account_fields_must_not_change(run):
    before, out = run
    after = _after(out)
    after["acct"][3]["ACCT-CREDIT-LIMIT"] += 1
    assert "posttran.account_other_fields_unchanged" in _failed(before, after)


def test_cli_model_then_reconcile_through_fixed_width_files(tmp_path):
    out_dir = tmp_path / "after"
    r = subprocess.run([sys.executable, CLI, "posttran", "model", "--out-dir", str(out_dir)],
                       capture_output=True, text=True, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stderr
    assert (out_dir / "dalyrejs.txt").read_text().split("\n")[0].__len__() == 430
    r = subprocess.run([sys.executable, CLI, "posttran", "reconcile", "--before", "app/data/ASCII",
                        "--after", str(out_dir), "--rc", "4", "--processed", "300", "--rejected", "38"],
                       capture_output=True, text=True, cwd=REPO_ROOT)
    assert r.returncode == 0, r.stdout
    assert json.loads(r.stdout)["failed"] == 0

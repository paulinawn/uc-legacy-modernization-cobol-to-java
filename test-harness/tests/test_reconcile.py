import copy
import json
import os

import pytest

from datasets import GOLDEN_DIR
from reconcile import (check_count, check_count_balance, check_ref, check_sum,
                       check_unique, load_seed, run_seed_checks)


@pytest.fixture(scope="module")
def seed():
    return load_seed()


def test_all_seed_reconciliation_checks_pass(seed):
    golden_counts = {}
    for name in seed:
        with open(os.path.join(GOLDEN_DIR, name.replace(".txt", ".json")), encoding="utf-8") as fh:
            golden_counts[name] = json.load(fh)["_meta"]["record_count"]
    results = run_seed_checks(seed, golden_counts)
    failed = [r.as_dict() for r in results if not r.passed]
    assert not failed
    names = {r.name for r in results}
    for required in ("ref:cardxref.XREF-ACCT-ID->acctdata.ACCT-ID",
                     "ref:cardxref.XREF-CUST-ID->custdata.CUST-ID",
                     "ref:carddata.CARD-NUM->cardxref.XREF-CARD-NUM",
                     "ref:dailytran.DALYTRAN-CARD-NUM->cardxref.XREF-CARD-NUM",
                     "ref:dailytran.DALYTRAN-TYPE-CD->trantype.TRAN-TYPE",
                     "ref:dailytran.(TYPE-CD,CAT-CD)->trancatg"):
        assert required in names
    assert sum(1 for n in names if n.startswith("count:")) == 9
    assert sum(1 for n in names if n.startswith("unique:")) == 9


def test_seed_amount_totals(seed):
    assert check_sum("acct", seed["acctdata.txt"], "ACCT-CURR-BAL", "12269.00").passed
    assert check_sum("acct", seed["acctdata.txt"], "ACCT-CREDIT-LIMIT", "233711.00").passed
    assert check_sum("dt", seed["dailytran.txt"], "DALYTRAN-AMT", "104801.54").passed
    assert not check_sum("dt", seed["dailytran.txt"], "DALYTRAN-AMT", "104801.55").passed


def test_orphan_xref_detected(seed):
    xref = copy.deepcopy(seed["cardxref.txt"])
    xref["records"][0]["XREF-ACCT-ID"] = 99999999999
    res = check_ref("x", xref, ["XREF-ACCT-ID"], seed["acctdata.txt"], ["ACCT-ID"])
    assert not res.passed and res.details["orphan_count"] == 1


def test_orphan_dalytran_category_detected(seed):
    dt = copy.deepcopy(seed["dailytran.txt"])
    dt["records"][5]["DALYTRAN-CAT-CD"] = 9999
    res = check_ref("d", dt, ["DALYTRAN-TYPE-CD", "DALYTRAN-CAT-CD"], seed["trancatg.txt"],
                    ["TRAN-TYPE-CD", "TRAN-CAT-CD"])
    assert res.details["orphans"][0]["record_index"] == 5


def test_duplicate_key_detected(seed):
    acct = copy.deepcopy(seed["acctdata.txt"])
    acct["records"].append(acct["records"][0])
    res = check_unique("a", acct, ["ACCT-ID"])
    assert not res.passed and res.details["duplicates"] == {"1": 2}


def test_count_checks():
    assert check_count("x", [1, 2, 3], 4, delta=-1).passed
    assert check_count_balance("posttran", 300, {"posted": 290, "rejected": 10}).passed
    assert not check_count_balance("posttran", 300, {"posted": 290, "rejected": 9}).passed

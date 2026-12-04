import copy
import os
from decimal import Decimal

from compare import diff
from datasets import ASCII_DIR
from record_parser import parse_file


def _dalytran():
    return parse_file(os.path.join(ASCII_DIR, "dailytran.txt"), "CVTRA06Y")


def test_identical_outputs_have_no_mismatches():
    assert diff(_dalytran(), _dalytran(), key_fields=["DALYTRAN-ID"]) == []


def test_timestamp_masked_and_amount_reported_with_offset():
    exp, act = _dalytran(), _dalytran()
    act["records"][3]["DALYTRAN-PROC-TS"] = "2026-12-04-10.00.00.000000"
    act["records"][3]["DALYTRAN-AMT"] = Decimal("1.23")
    mism = diff(exp, act, key_fields=["DALYTRAN-ID"])
    assert len(mism) == 1
    m = mism[0]
    assert m["field_name"] == "DALYTRAN-AMT" and m["offset"] == 132 and m["record_index"] == 3
    assert m["key"] == exp["records"][3]["DALYTRAN-ID"]
    assert m["actual"] == "1.23"
    # no masks -> the timestamp difference is reported too
    assert {x["field_name"] for x in diff(exp, act, key_fields=["DALYTRAN-ID"], masks=[])} == {
        "DALYTRAN-AMT", "DALYTRAN-PROC-TS"}


def test_numeric_tolerance():
    exp, act = _dalytran(), _dalytran()
    act["records"][0]["DALYTRAN-AMT"] += Decimal("0.01")
    assert len(diff(exp, act)) == 1
    assert diff(exp, act, tolerance=0.01) == []
    assert diff(exp, act, tolerance={"*-AMT": "0.01"}) == []


def test_trailing_spaces_normalized_and_json_numbers_compare_to_decimals():
    exp = [{"A": "abc", "N": 194.0}]
    act = [{"A": "abc   ", "N": Decimal("194.00")}]
    assert diff(exp, act) == []


def test_missing_and_extra_records_by_key():
    exp, act = _dalytran(), copy.deepcopy(_dalytran())
    removed = act["records"].pop(0)
    act["records"].append(dict(removed, **{"DALYTRAN-ID": "9999999999999999"}))
    kinds = sorted(m["field_name"] for m in diff(exp, act, key_fields=["DALYTRAN-ID"]))
    assert kinds == ["<extra>", "<missing>"]


def test_positional_length_mismatch():
    exp = [{"A": 1}, {"A": 2}]
    assert [m["field_name"] for m in diff(exp, exp[:1])] == ["<missing>"]

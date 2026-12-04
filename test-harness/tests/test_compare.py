import copy
import os
from decimal import Decimal

import pytest

from compare import FORMAT_DIFF, VALUE_DIFF, diff, failures, summarize
from datasets import ASCII_DIR
from record_parser import parse_file, parse_record


def _num(name, offset, length, scale=0):
    return {"name": name, "offset": offset, "length": length, "type": "numeric", "usage": "DISPLAY",
            "signed": True, "scale": scale, "digits": length, "filler": False, "redefines": None}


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
    assert m["kind"] == VALUE_DIFF and m["expected_raw"] == exp["records"][3]["_raw"]["DALYTRAN-AMT"]


def test_one_cent_is_a_value_diff_and_no_global_tolerance():
    exp, act = _dalytran(), _dalytran()
    act["records"][0]["DALYTRAN-AMT"] += Decimal("0.01")
    mism = diff(exp, act)
    assert [m["kind"] for m in mism] == [VALUE_DIFF] and failures(mism) == mism
    with pytest.raises(ValueError):
        diff(exp, act, tolerance=0.01)
    # a tolerance can only be granted per field, as an explicit waiver
    assert diff(exp, act, tolerance={"DALYTRAN-AMT": "0.01"}) == []
    assert len(diff(exp, act, tolerance={"DIS-INT-RATE": "0.01"})) == 1


def test_orig_ts_is_compared_by_default():
    exp, act = _dalytran(), _dalytran()
    act["records"][0]["DALYTRAN-ORIG-TS"] = "2022-06-11 00:00:00.000000"
    assert [m["field_name"] for m in diff(exp, act)] == ["DALYTRAN-ORIG-TS"]
    assert diff(exp, act, masks=["*-PROC-TS", "*-ORIG-TS"]) == []


def test_sign_convention_is_a_format_diff_and_can_be_waived():
    exp = [{"AMT": Decimal("-919.00"), "_raw": {"AMT": "0000009190}"}}]
    act = [{"AMT": Decimal("-919.00"), "_raw": {"AMT": "-0000091900"}}]
    mism = diff(exp, act)
    assert [(m["kind"], m["waived"]) for m in mism] == [(FORMAT_DIFF, False)]
    assert failures(mism)
    waived = diff(exp, act, format_waivers=["AMT"])
    assert waived[0]["waived"] and failures(waived) == []
    assert summarize(waived) == {"value_diffs": 0, "format_diffs": 0,
                                 "waived_format_diffs": 1, "failures": 0}


def test_negative_zero_equals_zero():
    exp = parse_record("0000{", {"length": 5, "fields": [_num("N", 0, 5)]})
    act = parse_record("0000}", {"length": 5, "fields": [_num("N", 0, 5)]})
    assert exp["N"] == act["N"] == 0
    assert [m["kind"] for m in diff([exp], [act])] == [FORMAT_DIFF]


def test_field_map_compares_dalytran_to_tran_names():
    dt = _dalytran()["records"][:2]
    tx = [{k.replace("DALYTRAN-", "TRAN-"): v for k, v in r.items() if k != "_raw"} for r in dt]
    fmap = {k: "DALYTRAN-" + k[len("TRAN-"):] for k in tx[0]}
    assert diff(dt, tx, key_fields=["DALYTRAN-ID"], field_map=fmap, check_format=False) == []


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


def test_numeric_text_is_decoded_for_numeric_pic_fields():
    exp = _dalytran()
    act = copy.deepcopy(exp)
    act["records"][1]["DALYTRAN-AMT"] = "-919.00"   # e.g. a Java JSON export
    act["records"][1].pop("_raw")
    assert diff(exp, act, key_fields=["DALYTRAN-ID"]) == []

import glob
import os

import pytest

from copybook_parser import DEFAULT_CPY_DIR, analyze_pic, load_layout, parse_copybook
from datasets import DATASETS


def _field(layout, name):
    return next(f for f in layout["fields"] if f["name"] == name)


def test_every_copybook_parses():
    paths = glob.glob(os.path.join(DEFAULT_CPY_DIR, "*.cpy")) + glob.glob(os.path.join(DEFAULT_CPY_DIR, "*.CPY"))
    assert paths
    for p in paths:
        parse_copybook(p)


@pytest.mark.parametrize("filename,ds", sorted(DATASETS.items()))
def test_layout_length_matches_readme_lrecl(filename, ds):
    assert load_layout(ds["copybook"])["length"] == ds["lrecl"]


def test_account_record_offsets():
    lay = load_layout("CVACT01Y")
    expected = [("ACCT-ID", 0, 11), ("ACCT-ACTIVE-STATUS", 11, 1), ("ACCT-CURR-BAL", 12, 12),
                ("ACCT-CREDIT-LIMIT", 24, 12), ("ACCT-CASH-CREDIT-LIMIT", 36, 12),
                ("ACCT-OPEN-DATE", 48, 10), ("ACCT-EXPIRAION-DATE", 58, 10),
                ("ACCT-REISSUE-DATE", 68, 10), ("ACCT-CURR-CYC-CREDIT", 78, 12),
                ("ACCT-CURR-CYC-DEBIT", 90, 12), ("ACCT-ADDR-ZIP", 102, 10),
                ("ACCT-GROUP-ID", 112, 10), ("FILLER", 122, 178)]
    assert [(f["name"], f["offset"], f["length"]) for f in lay["fields"]] == expected
    bal = _field(lay, "ACCT-CURR-BAL")
    assert (bal["signed"], bal["digits"], bal["scale"]) == (True, 12, 2)
    assert lay["fields"][-1]["filler"]


def test_dalytran_offsets_match_jcl_sort_and_aix_keys():
    lay = load_layout("CVTRA06Y")
    # CREASTMT SORT FIELDS=(263,16,...) and TRANREPT TRAN-PROC-DT,305 are 1-based
    assert _field(lay, "DALYTRAN-CARD-NUM")["offset"] == 262
    assert _field(lay, "DALYTRAN-PROC-TS")["offset"] == 304  # TRANSACT AIX KEYS(26 304)
    assert _field(lay, "DALYTRAN-AMT")["scale"] == 2


def test_group_keys_and_xref_aix_offset():
    assert _field(load_layout("CVACT03Y"), "XREF-ACCT-ID")["offset"] == 25  # AIX KEYS(11,25)
    assert _field(load_layout("CVACT02Y"), "CARD-ACCT-ID")["offset"] == 16  # AIX KEYS(11 16)
    tcat = load_layout("CVTRA01Y")
    key = next(g for g in tcat["groups"] if g["name"] == "TRAN-CAT-KEY")
    assert (key["offset"], key["length"]) == (0, 17)  # KSDS KEYS(17 0)


def test_redefines_and_comp_usage():
    lay = load_layout("CVEXPORT")
    assert lay["length"] == 500
    assert _field(lay, "EXPORT-SEQUENCE-NUM")["length"] == 4
    assert _field(lay, "EXPORT-DATE")["redefines"] == "EXPORT-TIMESTAMP"
    assert _field(lay, "EXPORT-TIMESTAMP")["redefined_by"]
    acct_bal = _field(lay, "EXP-ACCT-CURR-BAL")
    assert acct_bal["usage"] == "COMP-3" and acct_bal["length"] == 7
    assert acct_bal["offset"] == _field(lay, "EXPORT-RECORD-DATA")["offset"] + 12
    assert _field(lay, "EXP-CUST-ADDR-LINE(3)")["offset"] == _field(lay, "EXP-CUST-ADDR-LINE(1)")["offset"] + 100


def test_commarea_contract():
    lay = load_layout("COCOM01Y")
    assert lay["length"] == 160
    assert _field(lay, "CDEMO-USER-TYPE")["offset"] == 32
    assert _field(lay, "CDEMO-ACCT-ID")["offset"] == 118
    assert _field(lay, "CDEMO-LAST-MAPSET")["offset"] == 153


def test_multiple_01_levels_and_edited_pics():
    names = [l["record"] for l in parse_copybook("CVTRA07Y")]
    assert names[:2] == ["REPORT-NAME-HEADER", "TRANSACTION-DETAIL-REPORT"]
    amt = _field(load_layout("CVTRA07Y", "TRANSACTION-DETAIL-REPORT"), "TRAN-REPORT-AMT")
    assert amt["type"] == "numeric-edited" and amt["length"] == 15


@pytest.mark.parametrize("pic,usage,length,scale,signed", [
    ("X(10)", "DISPLAY", 10, 0, False), ("9(11)", "DISPLAY", 11, 0, False),
    ("S9(10)V99", "DISPLAY", 12, 2, True), ("S9(04)V99", "DISPLAY", 6, 2, True),
    ("S9(10)V99", "COMP-3", 7, 2, True), ("9(09)", "COMP", 4, 0, False),
    ("9(4)", "BINARY", 2, 0, False), ("XX", "DISPLAY", 2, 0, False),
])
def test_analyze_pic(pic, usage, length, scale, signed):
    info = analyze_pic(pic, usage)
    assert (info["length"], info["scale"], info["signed"]) == (length, scale, signed)


@pytest.mark.parametrize("mapset", ["COUSR00", "COUSR01", "COUSR02", "COUSR03"])
def test_bms_symbolic_map_input_output_overlay(mapset):
    path = os.path.join(DEFAULT_CPY_DIR, "..", "cpy-bms", mapset + ".CPY")
    ai, ao = parse_copybook(path)[:2]
    assert ai["record"].endswith("I") and ao["record"].endswith("O")
    assert ai["length"] == ao["length"]

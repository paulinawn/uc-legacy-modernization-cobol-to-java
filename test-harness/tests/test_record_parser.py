import os
from decimal import Decimal

import pytest

from datasets import ASCII_DIR, DATASETS
from record_parser import DecodeError, decode_comp3, decode_zoned, parse_file, sign_style

EXPECTED_COUNTS = {"acctdata.txt": 50, "carddata.txt": 50, "custdata.txt": 50,
                   "cardxref.txt": 50, "dailytran.txt": 300, "discgrp.txt": 51,
                   "trancatg.txt": 18, "trantype.txt": 7, "tcatbal.txt": 50}


@pytest.mark.parametrize("raw,scale,expected", [
    ("00000001940{", 2, Decimal("194.00")),     # trailing overpunch +0
    ("00000005047G", 2, Decimal("504.77")),     # trailing overpunch +7
    ("0000009190}", 2, Decimal("-919.00")),     # trailing overpunch -0
    ("0000000123N", 2, Decimal("-12.35")),      # trailing overpunch -5
    ("-00000012345", 2, Decimal("-123.45")),    # leading separate sign
    ("+00000012345", 2, Decimal("123.45")),
    ("00000012345-", 2, Decimal("-123.45")),    # trailing separate sign
    ("J0000012345", 2, Decimal("-100000123.45")),  # leading overpunch -1
    ("000000012345", 2, Decimal("123.45")),     # unsigned digits
    ("00000000001", 0, Decimal(1)),
])
def test_decode_zoned(raw, scale, expected):
    assert decode_zoned(raw, scale) == expected


def test_decode_zoned_blank_and_invalid():
    assert decode_zoned("      ", 2) is None
    with pytest.raises(DecodeError):
        decode_zoned("12A4", 0)
    with pytest.raises(DecodeError):
        decode_zoned("0000}", 0, signed=False)


def test_sign_style():
    assert sign_style("0000{") == "trailing-overpunch"
    assert sign_style("-0001") == "leading-separate"
    assert sign_style("00012") == "unsigned-digits"


def test_decode_comp3():
    assert decode_comp3(bytes([0x12, 0x34, 0x5D]), 2) == Decimal("-123.45")


@pytest.mark.parametrize("filename", sorted(DATASETS))
def test_parse_every_seed_file(filename):
    ds = DATASETS[filename]
    parsed = parse_file(os.path.join(ASCII_DIR, filename), ds["copybook"], lrecl=ds["lrecl"])
    meta = parsed["_meta"]
    assert meta["record_count"] == EXPECTED_COUNTS[filename] == len(parsed["records"])
    assert meta["long_records"] == 0
    for rec in parsed["records"]:
        assert all(not k.startswith("FILLER") for k in rec)
        for f in meta["fields"]:
            if f["type"] == "numeric" and not f["filler"]:
                assert rec[f["name"]] is not None, (filename, f["name"])


def test_account_amounts_decoded():
    recs = parse_file(os.path.join(ASCII_DIR, "acctdata.txt"), "CVACT01Y")["records"]
    first = recs[0]
    assert first["ACCT-ID"] == 1
    assert first["ACCT-CURR-BAL"] == Decimal("194.00")
    assert first["ACCT-CREDIT-LIMIT"] == Decimal("2020.00")
    assert first["_raw"]["ACCT-CURR-BAL"] == "00000001940{"


def test_negative_daily_transaction_amounts():
    recs = parse_file(os.path.join(ASCII_DIR, "dailytran.txt"), "CVTRA06Y")["records"]
    assert recs[1]["DALYTRAN-AMT"] == Decimal("-919.00")
    assert recs[1]["_raw"]["DALYTRAN-AMT"] == "0000009190}"
    assert sum(r["DALYTRAN-AMT"] for r in recs) == Decimal("104801.54")


def test_short_xref_lines_are_padded():
    parsed = parse_file(os.path.join(ASCII_DIR, "cardxref.txt"), "CVACT03Y")
    assert parsed["_meta"]["short_records"] == 50  # 36-byte lines, FILLER trimmed
    assert parsed["records"][0]["XREF-ACCT-ID"] == 50


def test_crlf_files():
    parsed = parse_file(os.path.join(ASCII_DIR, "trancatg.txt"), "CVTRA04Y")
    assert parsed["records"][0]["TRAN-CAT-TYPE-DESC"] == "Regular Sales Draft"

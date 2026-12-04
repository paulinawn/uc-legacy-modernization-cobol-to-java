"""Mainframe-format outputs: COMP-3 / COMP fields, VB records, EBCDIC."""
from decimal import Decimal

from compare import FORMAT_DIFF, diff, failures
from copybook_parser import load_layout
from record_parser import (encode_binary_record, encode_record, encode_zoned, parse_binary_file,
                           parse_binary_record, parse_record)

OUT = load_layout("CBACT01O", "OUT-ACCT-REC")
ARR = load_layout("CBACT01O", "ARR-ARRAY-REC")
VALUES = {"OUT-ACCT-ID": 1, "OUT-ACCT-ACTIVE-STATUS": "Y", "OUT-ACCT-CURR-BAL": Decimal("194.00"),
          "OUT-ACCT-CREDIT-LIMIT": Decimal("2020.00"), "OUT-ACCT-CASH-CREDIT-LIMIT": Decimal("1020.00"),
          "OUT-ACCT-OPEN-DATE": "2014-11-20", "OUT-ACCT-EXPIRAION-DATE": "2025-05-20",
          "OUT-ACCT-REISSUE-DATE": "2025-05-20", "OUT-ACCT-CURR-CYC-CREDIT": Decimal("0.00"),
          "OUT-ACCT-CURR-CYC-DEBIT": Decimal("2525.00"), "OUT-ACCT-GROUP-ID": "A000000000"}


def test_cbact01c_layouts_match_jcl_lrecl():
    assert OUT["length"] == 107 and ARR["length"] == 110  # READACCT.jcl DCBs
    assert load_layout("CBACT01O", "VBRC-REC2")["length"] == 39
    debit = next(f for f in OUT["fields"] if f["name"] == "OUT-ACCT-CURR-CYC-DEBIT")
    assert (debit["usage"], debit["length"], debit["offset"]) == ("COMP-3", 7, 90)


def test_comp3_record_round_trip(tmp_path):
    rec = encode_binary_record(VALUES, OUT)
    assert len(rec) == 107 and rec[90:97].hex() == "0000000252500c"
    path = tmp_path / "pscomp.bin"
    path.write_bytes(rec * 3)
    parsed = parse_binary_file(str(path), "CBACT01O", "OUT-ACCT-REC")
    assert parsed["_meta"]["record_count"] == 3
    assert parsed["records"][0]["OUT-ACCT-CURR-CYC-DEBIT"] == Decimal("2525.00")
    assert parsed["records"][0]["OUT-ACCT-CURR-BAL"] == Decimal("194.00")


def test_packed_vs_display_is_format_diff_not_value_diff():
    cobol = parse_binary_record(encode_binary_record(VALUES, OUT), OUT)
    java_display = dict(cobol, **{"_raw": dict(cobol["_raw"], **{
        "OUT-ACCT-CURR-CYC-DEBIT": encode_zoned(Decimal("2525.00"), 12, 2)})})
    mism = diff([cobol], [java_display])
    assert [(m["field_name"], m["kind"]) for m in mism] == [("OUT-ACCT-CURR-CYC-DEBIT", FORMAT_DIFF)]
    assert failures(diff([cobol], [java_display], format_waivers=["OUT-ACCT-CURR-CYC-DEBIT"])) == []
    wrong = dict(java_display, **{"OUT-ACCT-CURR-CYC-DEBIT": Decimal("2525.01")})
    assert diff([cobol], [wrong])[0]["kind"] == "VALUE_DIFF"


def test_occurs_array_with_comp3(tmp_path):
    vals = {"ARR-ACCT-ID": 7, "ARR-ACCT-CURR-BAL(1)": Decimal("1.00"),
            "ARR-ACCT-CURR-CYC-DEBIT(1)": Decimal("1005.00"),
            "ARR-ACCT-CURR-BAL(3)": Decimal("-1025.00"), "ARR-ACCT-CURR-CYC-DEBIT(3)": Decimal("-2500.00")}
    rec = parse_binary_record(encode_binary_record(vals, ARR), ARR)
    assert rec["ARR-ACCT-CURR-CYC-DEBIT(3)"] == Decimal("-2500.00")
    assert rec["ARR-ACCT-CURR-BAL(3)"] == Decimal("-1025.00")
    assert rec["_raw"]["ARR-ACCT-CURR-CYC-DEBIT(1)"] == "x'0000000100500c'"


def test_variable_records_with_rdw(tmp_path):
    rec1 = encode_binary_record({"VB1-ACCT-ID": 1, "VB1-ACCT-ACTIVE-STATUS": "Y"},
                                load_layout("CBACT01O", "VBRC-REC1"))
    data = b"".join((len(r) + 4).to_bytes(2, "big") + b"\0\0" + r for r in (rec1, rec1))
    path = tmp_path / "vb.bin"
    path.write_bytes(data)
    parsed = parse_binary_file(str(path), "CBACT01O", "VBRC-REC1", recfm="VB")
    assert [r["VB1-ACCT-ID"] for r in parsed["records"]] == [1, 1]


def test_ebcdic_display_record():
    lay = load_layout("CVACT03Y")
    text = encode_record({"XREF-CARD-NUM": "0500024453765740", "XREF-CUST-ID": 50, "XREF-ACCT-ID": 50}, lay)
    rec = parse_binary_record(text.encode("cp037"), lay, codepage="ebcdic")
    assert rec["XREF-CARD-NUM"] == "0500024453765740" and rec["XREF-ACCT-ID"] == 50


def test_encode_record_round_trips_seed_layout():
    lay = load_layout("CVTRA06Y")
    line = open(__import__("datasets").ASCII_DIR + "/dailytran.txt", encoding="latin-1").readline().rstrip("\n")
    rec = parse_record(line, lay)
    assert encode_record(rec, lay) == line.ljust(350)

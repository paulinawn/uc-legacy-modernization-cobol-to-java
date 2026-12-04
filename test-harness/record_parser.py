"""Read fixed-width CardDemo files and slice records per a copybook layout.

ASCII seed files are DISPLAY format, one record per line (LF or CRLF).
Signed zoned decimals are decoded from any of:

* trailing overpunch: last byte ``{ A-I`` (+0..+9) or ``} J-R`` (-0..-9)
* leading overpunch (same alphabet on the first byte)
* separate leading/trailing ``+`` / ``-`` sign
* plain unsigned digits

and the implied decimal point (``V``) is applied, giving ``decimal.Decimal``.
Lines shorter than LRECL are right-padded with spaces (the ASCII export
trims trailing FILLER on some files, e.g. cardxref.txt is 36 bytes/line).
"""
from __future__ import annotations

import json
from decimal import Decimal
from typing import Dict, Iterator, List, Optional, Tuple

from copybook_parser import data_fields, load_layout

POS_OVERPUNCH = {"{": 0, **{chr(ord("A") + i): i + 1 for i in range(9)}}
NEG_OVERPUNCH = {"}": 0, **{chr(ord("J") + i): i + 1 for i in range(9)}}
# EBCDIC-to-ASCII transfers sometimes leave lowercase/other forms; p-y are the
# ASCII-overpunch negatives used by some toolchains (GnuCOBOL -fsign=ascii).
ASCII_NEG = {chr(ord("p") + i): i for i in range(10)}


class DecodeError(ValueError):
    pass


def decode_zoned(raw: str, scale: int = 0, signed: bool = True) -> Optional[Decimal]:
    """Decode a DISPLAY numeric (zoned) value. Blank -> None."""
    s = raw.strip()
    if not s:
        return None
    sign = 1
    if s[0] in "+-":
        sign, s = (-1 if s[0] == "-" else 1), s[1:]
    elif s[-1] in "+-":
        sign, s = (-1 if s[-1] == "-" else 1), s[:-1]
    if s and not s[-1].isdigit():
        ch = s[-1]
        if ch in POS_OVERPUNCH:
            s = s[:-1] + str(POS_OVERPUNCH[ch])
        elif ch in NEG_OVERPUNCH:
            s, sign = s[:-1] + str(NEG_OVERPUNCH[ch]), -1
        elif ch in ASCII_NEG:
            s, sign = s[:-1] + str(ASCII_NEG[ch]), -1
    if s and not s[0].isdigit():
        ch = s[0]
        if ch in POS_OVERPUNCH:
            s = str(POS_OVERPUNCH[ch]) + s[1:]
        elif ch in NEG_OVERPUNCH:
            s, sign = str(NEG_OVERPUNCH[ch]) + s[1:], -1
    if not s.isdigit():
        raise DecodeError(f"not a zoned decimal: {raw!r}")
    if sign < 0 and not signed:
        raise DecodeError(f"negative value in unsigned field: {raw!r}")
    value = Decimal(int(s)) * sign
    return value.scaleb(-scale) if scale else value


def sign_style(raw: str) -> str:
    """Classify how a signed DISPLAY value encodes its sign."""
    s = raw.strip()
    if not s:
        return "blank"
    if s[0] in "+-":
        return "leading-separate"
    if s[-1] in "+-":
        return "trailing-separate"
    if s[-1] in POS_OVERPUNCH or s[-1] in NEG_OVERPUNCH or s[-1] in ASCII_NEG:
        return "trailing-overpunch"
    if s[0] in POS_OVERPUNCH or s[0] in NEG_OVERPUNCH:
        return "leading-overpunch"
    return "unsigned-digits"


def decode_comp3(data: bytes, scale: int = 0) -> Decimal:
    nibbles = "".join(f"{b:02x}" for b in data)
    digits, sign = nibbles[:-1], nibbles[-1]
    value = Decimal(int(digits or "0")) * (-1 if sign in "bd" else 1)
    return value.scaleb(-scale) if scale else value


def decode_field(field: Dict, raw: str):
    if field["type"] == "numeric":
        if field["usage"] != "DISPLAY":
            return raw  # binary/packed fields cannot survive an ASCII text export
        return decode_zoned(raw, field["scale"], field["signed"])
    return raw.rstrip()


def iter_lines(path: str) -> Iterator[Tuple[int, str]]:
    with open(path, encoding="latin-1", newline="") as fh:
        data = fh.read()
    for i, line in enumerate(data.replace("\r\n", "\n").split("\n")):
        if line == "" and i > 0:
            continue
        yield i, line


def parse_record(line: str, layout: Dict, include_filler: bool = False,
                 keep_raw: bool = True) -> Dict:
    rec = line.ljust(layout["length"])
    out, raw = {}, {}
    for f in data_fields(layout, include_filler=include_filler):
        chunk = rec[f["offset"]:f["offset"] + f["length"]]
        out[f["name"]] = decode_field(f, chunk)
        if keep_raw and f["type"] == "numeric":
            raw[f["name"]] = chunk
    if keep_raw and raw:
        out["_raw"] = raw
    return out


def parse_file(path: str, copybook: str, record: Optional[str] = None,
               lrecl: Optional[int] = None, include_filler: bool = False) -> Dict:
    """Parse a fixed-width file; returns {"_meta": ..., "records": [...]}."""
    layout = load_layout(copybook, record)
    lrecl = lrecl or layout["length"]
    records, short, long_, nonblank_filler = [], 0, 0, 0
    signs: Dict[str, int] = {}
    fillers = [f for f in layout["fields"] if f["filler"]]
    for _, line in iter_lines(path):
        if len(line) < lrecl:
            short += 1
        elif len(line) > lrecl:
            long_ += 1
        padded = line.ljust(lrecl)
        if any(padded[f["offset"]:f["offset"] + f["length"]].strip() for f in fillers):
            nonblank_filler += 1
        for f in data_fields(layout):
            if f["type"] == "numeric" and f["signed"]:
                st = sign_style(padded[f["offset"]:f["offset"] + f["length"]])
                signs[st] = signs.get(st, 0) + 1
        records.append(parse_record(padded, layout, include_filler))
    meta = {
        "source_file": path,
        "copybook": layout["copybook"],
        "record_name": layout["record"],
        "record_length": lrecl,
        "layout_length": layout["length"],
        "record_count": len(records),
        "short_records": short,
        "long_records": long_,
        "records_with_nonblank_filler": nonblank_filler,
        "sign_encodings": signs,
        "fields": [{k: f[k] for k in ("name", "offset", "length", "pic", "type",
                                      "signed", "scale", "usage", "filler")}
                   for f in layout["fields"] if not f["redefines"]],
    }
    return {"_meta": meta, "records": records}


class DecimalEncoder(json.JSONEncoder):
    def default(self, o):
        if isinstance(o, Decimal):
            return int(o) if o == o.to_integral_value() and o.as_tuple().exponent >= 0 else float(o)
        return super().default(o)


def to_json(parsed: Dict, indent: int = 2) -> str:
    return json.dumps(parsed, cls=DecimalEncoder, indent=indent, ensure_ascii=False)


def load_records(path: str, copybook: Optional[str] = None) -> Dict:
    """Load a golden JSON file, or parse a fixed-width file with ``copybook``."""
    if path.endswith(".json"):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    if copybook is None:
        from datasets import lookup
        ds = lookup(path)
        return parse_file(path, ds["copybook"], lrecl=ds["lrecl"])
    return parse_file(path, copybook)

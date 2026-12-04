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
    if value == 0:
        value = Decimal(0)  # COBOL -0 ("}") equals +0; the encoding stays in _raw
    return value.scaleb(-scale) if scale else value


def encode_zoned(value, digits: int, scale: int = 0, signed: bool = True,
                 style: str = "trailing-overpunch") -> str:
    """Encode a number as DISPLAY zoned text (inverse of decode_zoned)."""
    d = Decimal(str(value)).scaleb(scale)
    if d != d.to_integral_value():
        raise ValueError(f"{value} has more than {scale} decimals")
    n = int(d)
    if n < 0 and not signed:
        raise ValueError(f"negative value for unsigned field: {value}")
    body = str(abs(n)).rjust(digits, "0")
    if len(body) > digits:
        raise ValueError(f"{value} overflows {digits} digits")
    if not signed:
        return body
    if style == "trailing-overpunch":
        table = "}JKLMNOPQR" if n < 0 else "{ABCDEFGHI"
        return body[:-1] + table[int(body[-1])]
    if style == "leading-separate":
        return ("-" if n < 0 else "+") + body
    if style == "trailing-separate":
        return body + ("-" if n < 0 else "+")
    raise ValueError(f"unknown sign style {style}")


def encode_comp3(value, digits: int, scale: int = 0, signed: bool = True) -> bytes:
    n = int(Decimal(str(value)).scaleb(scale))
    nib = str(abs(n)).rjust(digits, "0")
    if len(nib) % 2 == 0:
        nib = "0" + nib
    sign = ("d" if n < 0 else "c") if signed else "f"
    return bytes.fromhex(nib + sign)


def decode_binary(data: bytes, scale: int = 0, signed: bool = True) -> Decimal:
    value = Decimal(int.from_bytes(data, "big", signed=signed))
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
    nibbles = data.hex()
    digits, sign = nibbles[:-1], nibbles[-1]
    if not digits.isdigit() or sign not in "abcdef":
        raise DecodeError(f"invalid packed decimal: {nibbles}")
    value = Decimal(int(digits or "0")) * (-1 if sign in "bd" else 1)
    if value == 0:
        value = Decimal(0)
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
    """Decimals become JSON numbers. Copybook amounts have <= 15 significant
    digits, so the float form round-trips exactly; load with ``load_records``
    (``parse_float=Decimal``) to get exact decimals back."""

    def default(self, o):
        if isinstance(o, Decimal):
            if o == o.to_integral_value() and o.as_tuple().exponent >= 0:
                return int(o)
            if len(o.as_tuple().digits) > 15 or Decimal(repr(float(o))) != o:
                raise ValueError(f"{o} cannot be represented exactly as a JSON number")
            return float(o)
        return super().default(o)


def to_json(parsed: Dict, indent: int = 2) -> str:
    return json.dumps(parsed, cls=DecimalEncoder, indent=indent, ensure_ascii=False)


def load_records(path: str, copybook: Optional[str] = None) -> Dict:
    """Load a golden JSON file, or parse a fixed-width file with ``copybook``."""
    if path.endswith(".json"):
        with open(path, encoding="utf-8") as fh:
            return json.load(fh, parse_float=Decimal)
    if copybook is None:
        from datasets import lookup
        ds = lookup(path)
        return parse_file(path, ds["copybook"], lrecl=ds["lrecl"])
    return parse_file(path, copybook)


# --- binary / mainframe-format files -------------------------------------
CODEPAGES = {"ascii": "latin-1", "ebcdic": "cp037"}


def iter_binary_records(path: str, lrecl: int, recfm: str = "FB") -> Iterator[bytes]:
    """Yield raw records of a fixed (F/FB) or variable (V/VB, with RDWs) file."""
    with open(path, "rb") as fh:
        data = fh.read()
    if recfm.upper().startswith("V"):
        pos = 0
        while pos + 4 <= len(data):
            length = int.from_bytes(data[pos:pos + 2], "big")
            if length < 4:
                raise DecodeError(f"bad RDW at byte {pos}")
            yield data[pos + 4:pos + length]
            pos += length
        return
    if len(data) % lrecl:
        raise DecodeError(f"{path}: size {len(data)} is not a multiple of LRECL {lrecl}")
    for pos in range(0, len(data), lrecl):
        yield data[pos:pos + lrecl]


def parse_binary_record(data: bytes, layout: Dict, codepage: str = "ascii") -> Dict:
    """Slice a raw record; DISPLAY fields use ``codepage``, COMP/COMP-3 are binary."""
    enc = CODEPAGES.get(codepage, codepage)
    rec = data.ljust(layout["length"], " ".encode(enc))
    out, raw = {}, {}
    for f in data_fields(layout):
        chunk = rec[f["offset"]:f["offset"] + f["length"]]
        if f["type"] == "numeric" and f["usage"] in ("COMP-3", "PACKED-DECIMAL"):
            out[f["name"]], raw[f["name"]] = decode_comp3(chunk, f["scale"]), "x'" + chunk.hex() + "'"
            continue
        if f["type"] == "numeric" and f["usage"] != "DISPLAY":
            out[f["name"]] = decode_binary(chunk, f["scale"], f["signed"])
            raw[f["name"]] = "x'" + chunk.hex() + "'"
            continue
        text = chunk.decode(enc)
        out[f["name"]] = decode_field(f, text)
        if f["type"] == "numeric":
            raw[f["name"]] = text
    if raw:
        out["_raw"] = raw
    return out


def parse_binary_file(path: str, copybook: str, record: Optional[str] = None,
                      lrecl: Optional[int] = None, recfm: str = "FB",
                      codepage: str = "ascii") -> Dict:
    """Parse a mainframe-format file (no line ends; may contain COMP/COMP-3)."""
    layout = load_layout(copybook, record)
    lrecl = lrecl or layout["length"]
    records = [parse_binary_record(r, layout, codepage)
               for r in iter_binary_records(path, lrecl, recfm)]
    meta = {"source_file": path, "copybook": layout["copybook"], "record_name": layout["record"],
            "record_length": lrecl, "layout_length": layout["length"], "recfm": recfm,
            "codepage": codepage, "record_count": len(records),
            "fields": [{k: f[k] for k in ("name", "offset", "length", "pic", "type", "signed",
                                          "scale", "usage", "filler")}
                       for f in layout["fields"] if not f["redefines"]]}
    return {"_meta": meta, "records": records}


def encode_record(values: Dict, layout: Dict, sign_style_: str = "trailing-overpunch") -> str:
    """Build a DISPLAY-format fixed-width record (text) from field values."""
    buf = [" "] * layout["length"]
    for f in data_fields(layout):
        if f["type"] == "numeric" and f["usage"] != "DISPLAY":
            raise ValueError(f"{f['name']}: use encode_binary_record for {f['usage']}")
        v = values.get(f["name"])
        if f["type"] == "numeric":
            text = encode_zoned(v or 0, f["digits"], f["scale"], f["signed"], sign_style_)
        else:
            text = ("" if v is None else str(v))[:f["length"]].ljust(f["length"])
        buf[f["offset"]:f["offset"] + f["length"]] = list(text)
    return "".join(buf)


def encode_binary_record(values: Dict, layout: Dict, codepage: str = "ascii") -> bytes:
    """Build a raw record including COMP/COMP-3 fields."""
    enc = CODEPAGES.get(codepage, codepage)
    buf = bytearray(" ".encode(enc) * layout["length"])
    for f in data_fields(layout):
        v = values.get(f["name"])
        if f["type"] == "numeric" and f["usage"] in ("COMP-3", "PACKED-DECIMAL"):
            chunk = encode_comp3(v or 0, f["digits"], f["scale"], f["signed"])
        elif f["type"] == "numeric" and f["usage"] != "DISPLAY":
            n = int(Decimal(str(v or 0)).scaleb(f["scale"]))
            chunk = n.to_bytes(f["length"], "big", signed=f["signed"])
        elif f["type"] == "numeric":
            chunk = encode_zoned(v or 0, f["digits"], f["scale"], f["signed"]).encode(enc)
        else:
            chunk = ("" if v is None else str(v))[:f["length"]].ljust(f["length"]).encode(enc)
        buf[f["offset"]:f["offset"] + f["length"]] = chunk
    return bytes(buf)


def write_text_file(path: str, records: List[Dict], layout: Dict) -> None:
    with open(path, "w", encoding="latin-1", newline="\n") as fh:
        for r in records:
            fh.write(encode_record(r, layout) + "\n")

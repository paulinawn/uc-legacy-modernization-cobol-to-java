"""Typed, field-by-field comparison of two parsed outputs.

Values are compared after decoding through the copybook (PIC-driven):

* ``X`` fields: right-trimmed, then compared exactly (padding never differs).
* ``9`` / ``S9(n)V99`` fields: compared as exact ``Decimal`` values, so
  ``00000001234{`` (overpunch), ``+00000012340`` and ``123.40`` are equal.
* Masked fields (fnmatch patterns, default ``*-PROC-TS``) are skipped.

Each difference is classified:

* ``VALUE_DIFF``  the decoded values differ: always a failure.
* ``FORMAT_DIFF`` the values are equal but the stored encoding differs (sign
  convention, packed vs display, leading zeros) as recorded in ``_raw``.
  It fails unless the field matches an explicit ``format_waivers`` pattern.

There is no global numeric tolerance. A tolerance can only be granted per
field pattern (``tolerance={"DIS-INT-RATE": "0.01"}``), and it should be
documented as a waiver.

Mismatch dicts: ``{kind, record_index, key, field_name, offset, expected,
actual, expected_raw, actual_raw, waived}``.
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from fnmatch import fnmatchcase
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

VALUE_DIFF = "VALUE_DIFF"
FORMAT_DIFF = "FORMAT_DIFF"

# Only processing timestamps are generated at run time. ORIG-TS is carried
# through by POSTTRAN and must match; mask it explicitly where a program
# generates it (INTCALC: --mask '*-PROC-TS' '*-ORIG-TS').
DEFAULT_MASKS = ("*-PROC-TS",)


def _to_decimal(v) -> Optional[Decimal]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, int):
        return Decimal(v)
    if isinstance(v, float):
        return Decimal(repr(v))
    return None


def _norm(v):
    if isinstance(v, str):
        return v.rstrip()
    d = _to_decimal(v)
    return d if d is not None else v


def _match(name: str, patterns: Iterable[str]) -> bool:
    return any(fnmatchcase(name, p) for p in patterns)


def _tol_for(name: str, tolerance: Optional[Mapping[str, object]]) -> Decimal:
    for pat, val in (tolerance or {}).items():
        if fnmatchcase(name, pat):
            return Decimal(str(val))
    return Decimal(0)


def _check_tolerance(tolerance) -> None:
    if tolerance is None or isinstance(tolerance, Mapping):
        return
    if Decimal(str(tolerance)) == 0:
        return
    raise ValueError("global numeric tolerance is not allowed; pass a per-field "
                     "mapping such as {'DIS-INT-RATE': '0.01'}")


def _records(obj) -> List[Dict]:
    return obj["records"] if isinstance(obj, dict) and "records" in obj else list(obj)


def _offsets(obj) -> Dict[str, int]:
    if isinstance(obj, dict) and "_meta" in obj:
        return {f["name"]: f["offset"] for f in obj["_meta"].get("fields", [])}
    return {}


def _numeric_fields(obj) -> set:
    if isinstance(obj, dict) and "_meta" in obj:
        return {f["name"] for f in obj["_meta"].get("fields", []) if f["type"] == "numeric"}
    return set()


def _coerce(v, numeric: bool):
    """Numeric PIC fields given as text (e.g. "-919.00") are compared as decimals."""
    if numeric and isinstance(v, str) and v.strip():
        try:
            return Decimal(v.strip())
        except InvalidOperation:
            return v
    return v


def _key(rec: Dict, key_fields: Sequence[str]):
    return tuple(_norm(rec.get(k)) for k in key_fields)


def _fmt_key(key) -> Optional[str]:
    return None if key is None else "|".join(str(k) for k in key)


def _json_safe(v):
    return str(v) if isinstance(v, Decimal) else v


def _rename(rec: Dict, field_map: Optional[Mapping[str, str]]) -> Dict:
    """Rename actual-side fields to expected-side names (e.g. TRAN-AMT -> DALYTRAN-AMT)."""
    if not field_map:
        return rec
    out = {field_map.get(k, k): v for k, v in rec.items() if k != "_raw"}
    if "_raw" in rec:
        out["_raw"] = {field_map.get(k, k): v for k, v in rec["_raw"].items()}
    return out


def compare_records(exp: Dict, act: Dict, masks: Iterable[str] = DEFAULT_MASKS,
                    tolerance: Optional[Mapping[str, object]] = None,
                    offsets: Optional[Dict[str, int]] = None, index: int = 0, key=None,
                    format_waivers: Iterable[str] = (), fields: Optional[Iterable[str]] = None,
                    check_format: bool = True, numeric: Optional[set] = None) -> List[Dict]:
    masks, format_waivers, offsets, numeric = list(masks), list(format_waivers), offsets or {}, numeric or set()
    if fields is None:
        names = [n for n in exp if not n.startswith("_")]
        names += [n for n in act if not n.startswith("_") and n not in exp]
    else:
        names = list(fields)
    eraw, araw = exp.get("_raw", {}), act.get("_raw", {})
    out = []
    for name in names:
        if _match(name, masks):
            continue
        e = _norm(_coerce(exp.get(name), name in numeric))
        a = _norm(_coerce(act.get(name), name in numeric))
        kind = None
        if e != a:
            de, da = _to_decimal(e), _to_decimal(a)
            try:
                within = de is not None and da is not None and abs(de - da) <= _tol_for(name, tolerance)
            except InvalidOperation:
                within = False
            if not within:
                kind = VALUE_DIFF
        if kind is None and check_format and name in eraw and name in araw and eraw[name] != araw[name]:
            kind = FORMAT_DIFF
        if kind is None:
            continue
        out.append({"kind": kind, "record_index": index, "key": _fmt_key(key), "field_name": name,
                    "offset": offsets.get(name), "expected": _json_safe(exp.get(name)),
                    "actual": _json_safe(act.get(name)), "expected_raw": eraw.get(name),
                    "actual_raw": araw.get(name),
                    "waived": kind == FORMAT_DIFF and _match(name, format_waivers)})
    return out


def _record_level(kind_name: str, index: int, key) -> Dict:
    missing = kind_name == "<missing>"
    return {"kind": VALUE_DIFF, "record_index": index, "key": _fmt_key(key),
            "field_name": kind_name, "offset": None,
            "expected": "record" if missing else None, "actual": None if missing else "record",
            "expected_raw": None, "actual_raw": None, "waived": False}


def diff(expected, actual, key_fields: Optional[Sequence[str]] = None,
         masks: Iterable[str] = DEFAULT_MASKS, tolerance: Optional[Mapping[str, object]] = None,
         format_waivers: Iterable[str] = (), field_map: Optional[Mapping[str, str]] = None,
         fields: Optional[Iterable[str]] = None, check_format: bool = True) -> List[Dict]:
    """Return all VALUE_DIFF / FORMAT_DIFF mismatches between two parsed outputs.

    ``field_map`` renames actual-side fields to expected-side names; ``key_fields``
    use expected-side names. ``fields`` restricts the comparison to those names.
    """
    _check_tolerance(tolerance)
    tolerance = tolerance if isinstance(tolerance, Mapping) else None
    masks, format_waivers = list(masks), list(format_waivers)
    offsets = _offsets(expected) or _offsets(actual)
    erecs = _records(expected)
    arecs = [_rename(r, field_map) for r in _records(actual)]
    numeric = _numeric_fields(expected) | _numeric_fields(actual)
    kw = dict(masks=masks, tolerance=tolerance, offsets=offsets, format_waivers=format_waivers,
              fields=fields, check_format=check_format, numeric=numeric)
    out: List[Dict] = []
    if not key_fields:
        for i in range(max(len(erecs), len(arecs))):
            if i >= len(arecs):
                out.append(_record_level("<missing>", i, None))
            elif i >= len(erecs):
                out.append(_record_level("<extra>", i, None))
            else:
                out += compare_records(erecs[i], arecs[i], index=i, **kw)
        return out
    aidx: Dict = {}
    for j, r in enumerate(arecs):
        aidx.setdefault(_key(r, key_fields), j)
    ekeys = set()
    for i, r in enumerate(erecs):
        k = _key(r, key_fields)
        ekeys.add(k)
        j = aidx.get(k)
        if j is None:
            out.append(_record_level("<missing>", i, k))
        else:
            out += compare_records(r, arecs[j], index=i, key=k, **kw)
    for j, r in enumerate(arecs):
        k = _key(r, key_fields)
        if k not in ekeys:
            out.append(_record_level("<extra>", j, k))
    return out


def failures(mismatches: Iterable[Dict]) -> List[Dict]:
    """Mismatches that fail a test: every VALUE_DIFF and every unwaived FORMAT_DIFF."""
    return [m for m in mismatches if not m.get("waived")]


def summarize(mismatches: Iterable[Dict]) -> Dict[str, int]:
    ms = list(mismatches)
    return {"value_diffs": sum(1 for m in ms if m["kind"] == VALUE_DIFF),
            "format_diffs": sum(1 for m in ms if m["kind"] == FORMAT_DIFF and not m["waived"]),
            "waived_format_diffs": sum(1 for m in ms if m["waived"]),
            "failures": len(failures(ms))}

"""Field-by-field comparison of two parsed outputs (golden JSON or fixed-width).

Mismatches are reported as dicts::

    {"record_index", "key", "field_name", "offset", "expected", "actual"}

* masks: field names or fnmatch patterns (e.g. ``*-PROC-TS``) whose values
  are ignored (timestamps, generated IDs).
* tolerance: absolute numeric tolerance (default 0 = exact match), either a
  single value or a per-field mapping / pattern mapping.
* key_fields: match records by key instead of position; records present on
  only one side are reported with field_name ``<missing>`` / ``<extra>``.
Trailing spaces in alphanumeric values are always normalized (FILLER/padding).
"""
from __future__ import annotations

from decimal import Decimal, InvalidOperation
from fnmatch import fnmatchcase
from typing import Dict, Iterable, List, Optional, Sequence, Union

DEFAULT_MASKS = ("*-PROC-TS", "*-ORIG-TS", "*-TIMESTAMP")

Tolerance = Union[int, float, Decimal, Dict[str, Union[int, float, Decimal]]]


def _to_decimal(v) -> Optional[Decimal]:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, Decimal):
        return v
    if isinstance(v, (int, float)):
        return Decimal(str(v))
    return None


def _norm(v):
    if isinstance(v, str):
        return v.rstrip()
    d = _to_decimal(v)
    return d if d is not None else v


def _masked(name: str, masks: Iterable[str]) -> bool:
    return any(fnmatchcase(name, m) for m in masks)


def _tol_for(name: str, tolerance: Tolerance) -> Decimal:
    if isinstance(tolerance, dict):
        for pat, val in tolerance.items():
            if fnmatchcase(name, pat):
                return Decimal(str(val))
        return Decimal(0)
    return Decimal(str(tolerance or 0))


def _records(obj) -> List[Dict]:
    return obj["records"] if isinstance(obj, dict) and "records" in obj else list(obj)


def _offsets(obj) -> Dict[str, int]:
    if isinstance(obj, dict) and "_meta" in obj:
        return {f["name"]: f["offset"] for f in obj["_meta"].get("fields", [])}
    return {}


def _key(rec: Dict, key_fields: Sequence[str]):
    return tuple(_norm(rec.get(k)) for k in key_fields)


def _fmt_key(key) -> Optional[str]:
    if key is None:
        return None
    return "|".join(str(k) for k in key)


def _json_safe(v):
    if isinstance(v, Decimal):
        return str(v)
    return v


def compare_records(exp: Dict, act: Dict, masks: Iterable[str], tolerance: Tolerance,
                    offsets: Dict[str, int], index: int, key=None) -> List[Dict]:
    out = []
    names = [n for n in exp if not n.startswith("_")]
    names += [n for n in act if not n.startswith("_") and n not in exp]
    for name in names:
        if _masked(name, masks):
            continue
        e, a = _norm(exp.get(name)), _norm(act.get(name))
        if e == a:
            continue
        de, da = _to_decimal(e), _to_decimal(a)
        if de is not None and da is not None:
            try:
                if abs(de - da) <= _tol_for(name, tolerance):
                    continue
            except InvalidOperation:
                pass
        out.append({"record_index": index, "key": _fmt_key(key), "field_name": name,
                    "offset": offsets.get(name), "expected": _json_safe(exp.get(name)),
                    "actual": _json_safe(act.get(name))})
    return out


def diff(expected, actual, key_fields: Optional[Sequence[str]] = None,
         masks: Iterable[str] = DEFAULT_MASKS, tolerance: Tolerance = 0) -> List[Dict]:
    """Return a list of field-level mismatches between two parsed outputs."""
    masks = list(masks)
    offsets = _offsets(expected) or _offsets(actual)
    erecs, arecs = _records(expected), _records(actual)
    mismatches: List[Dict] = []
    if not key_fields:
        for i in range(max(len(erecs), len(arecs))):
            if i >= len(arecs):
                mismatches.append({"record_index": i, "key": None, "field_name": "<missing>",
                                   "offset": None, "expected": "record", "actual": None})
            elif i >= len(erecs):
                mismatches.append({"record_index": i, "key": None, "field_name": "<extra>",
                                   "offset": None, "expected": None, "actual": "record"})
            else:
                mismatches += compare_records(erecs[i], arecs[i], masks, tolerance, offsets, i)
        return mismatches
    aidx = {}
    for j, r in enumerate(arecs):
        aidx.setdefault(_key(r, key_fields), j)
    seen = set()
    for i, r in enumerate(erecs):
        k = _key(r, key_fields)
        j = aidx.get(k)
        if j is None:
            mismatches.append({"record_index": i, "key": _fmt_key(k), "field_name": "<missing>",
                               "offset": None, "expected": "record", "actual": None})
            continue
        seen.add(k)
        mismatches += compare_records(r, arecs[j], masks, tolerance, offsets, i, k)
    for j, r in enumerate(arecs):
        k = _key(r, key_fields)
        if k not in seen and k not in {_key(e, key_fields) for e in erecs}:
            mismatches.append({"record_index": j, "key": _fmt_key(k), "field_name": "<extra>",
                               "offset": None, "expected": None, "actual": "record"})
    return mismatches

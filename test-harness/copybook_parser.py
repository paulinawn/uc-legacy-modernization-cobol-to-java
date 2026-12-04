"""Parse COBOL copybooks (app/cpy/*.cpy) into machine-checkable record layouts.

Supports level numbers 01-49 (66/77/88 are skipped), PIC clauses
(X(n), A(n), 9(n), S9(n)V9(m), repeated symbols such as XX / 999 / V99,
and numeric-edited pictures like -ZZZ,ZZZ.99), USAGE COMP / COMP-3 / BINARY,
OCCURS n TIMES (expanded), REDEFINES (offsets reset, fields marked) and FILLER.

A layout is a dict::

    {"copybook": "CVACT01Y", "record": "ACCOUNT-RECORD", "length": 300,
     "fields": [ {name, level, offset, length, pic, type, signed, digits,
                  scale, usage, filler, redefines, redefined_by, group,
                  path}, ... ]}

Only elementary items are listed in ``fields``; ``groups`` lists group items.
Offsets are 0-based byte offsets within the record.
"""
from __future__ import annotations

import os
import re
import sys
from typing import Dict, List, Optional

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DEFAULT_CPY_DIR = os.path.join(REPO_ROOT, "app", "cpy")
# Layouts of program-local records (FD/WORKING-STORAGE, not in a copybook),
# e.g. the 430-byte DALYREJS record and CBACT01C's output files.
LOCAL_LAYOUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "layouts")
SEARCH_DIRS = (DEFAULT_CPY_DIR, os.path.join(REPO_ROOT, "app", "cpy-bms"), LOCAL_LAYOUT_DIR)

_PIC_REPEAT = re.compile(r"([A-Z9])\((\d+)\)")


class CopybookError(ValueError):
    pass


def _source_text(lines: List[str]) -> str:
    """Return the COBOL text area (cols 8-72) with comment lines removed."""
    out = []
    for raw in lines:
        line = raw.rstrip("\r\n")
        if len(line) >= 7 and line[6] in "*/":
            continue
        if not line[:6].strip().isdigit() and line[:6].strip() and len(line) > 6 and line[6] != " ":
            # free-format line without a sequence area
            pass
        out.append(line[7:72] if len(line) > 7 else "")
    return "\n".join(out)


def _statements(text: str) -> List[str]:
    """Split source text into period-terminated statements, quote aware."""
    stmts, buf, quote = [], [], None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            buf.append(ch)
            if ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch == "." and (i + 1 == len(text) or text[i + 1].isspace()):
            stmt = " ".join("".join(buf).split())
            if stmt:
                stmts.append(stmt)
            buf = []
        else:
            buf.append(ch)
        i += 1
    tail = " ".join("".join(buf).split())
    if tail:
        stmts.append(tail)
    return stmts


def expand_pic(pic: str) -> str:
    pic = pic.upper()
    return _PIC_REPEAT.sub(lambda m: m.group(1) * int(m.group(2)), pic)


def analyze_pic(pic: str, usage: str = "DISPLAY") -> Dict:
    """Return type/length/digits/scale for a PIC string and usage."""
    exp = expand_pic(pic)
    info = {"pic": pic, "usage": usage, "signed": False, "digits": 0, "scale": 0}
    if set(exp) <= set("XA"):
        info.update(type="alphanumeric", length=len(exp))
        return info
    if re.fullmatch(r"S?9*V?9*P*", exp):
        signed = exp.startswith("S")
        body = exp[1:] if signed else exp
        int_part, _, dec_part = body.partition("V")
        digits = int_part.count("9") + dec_part.count("9")
        scale = dec_part.count("9")
        info.update(type="numeric", signed=signed, digits=digits, scale=scale)
        if usage in ("COMP-3", "PACKED-DECIMAL"):
            info["length"] = digits // 2 + 1
        elif usage in ("COMP", "COMP-4", "COMP-5", "BINARY"):
            info["length"] = 2 if digits <= 4 else 4 if digits <= 9 else 8
        else:
            # SIGN IS SEPARATE is not used in CardDemo; sign is overpunched.
            info["length"] = digits
        return info
    # numeric-edited picture (report lines): one byte per symbol except V
    scale = len(exp.split(".", 1)[1]) if "." in exp else 0
    info.update(type="numeric-edited", length=len(exp.replace("V", "")),
                digits=sum(exp.count(c) for c in "9Z*"), scale=scale,
                signed=any(c in exp for c in "+-") or exp.endswith(("CR", "DB")))
    return info


_ENTRY = re.compile(r"^(\d{1,2})\s+([A-Z0-9][A-Z0-9-]*)?(.*)$", re.I)


def _parse_entry(stmt: str) -> Optional[Dict]:
    m = _ENTRY.match(stmt)
    if not m:
        return None
    level = int(m.group(1))
    name = (m.group(2) or "FILLER").upper()
    rest = m.group(3)
    if name in ("PIC", "PICTURE", "REDEFINES", "OCCURS", "VALUE"):
        rest = name + " " + rest
        name = "FILLER"
    # strip VALUE literals so their content can't confuse clause parsing
    clauses = re.sub(r"'[^']*'|\"[^\"]*\"", "''", rest).upper()
    entry = {"level": level, "name": name, "pic": None, "usage": "DISPLAY",
             "occurs": 1, "redefines": None}
    pm = re.search(r"\bPIC(?:TURE)?\s+(?:IS\s+)?(\S+)", clauses)
    if pm:
        entry["pic"] = pm.group(1)
    um = re.search(r"\b(COMP-3|COMP-4|COMP-5|COMP|BINARY|PACKED-DECIMAL)\b", clauses)
    if um:
        entry["usage"] = um.group(1)
    rm = re.search(r"\bREDEFINES\s+([A-Z0-9-]+)", clauses)
    if rm:
        entry["redefines"] = rm.group(1)
    om = re.search(r"\bOCCURS\s+(\d+)", clauses)
    if om:
        entry["occurs"] = int(om.group(1))
    return entry


def _build_tree(entries: List[Dict]) -> List[Dict]:
    roots, stack = [], []
    for e in entries:
        e["children"] = []
        while stack and stack[-1]["level"] >= e["level"]:
            stack.pop()
        if stack:
            stack[-1]["children"].append(e)
        else:
            roots.append(e)
        stack.append(e)
    return roots


def _size(node: Dict) -> int:
    if not node["children"]:
        if not node["pic"]:
            return 0
        return analyze_pic(node["pic"], node["usage"])["length"] * node["occurs"]
    end, offsets = 0, {}
    for child in node["children"]:
        start = offsets.get(child["redefines"], end) if child["redefines"] else end
        offsets[child["name"]] = start
        size = _size(child)
        if child["redefines"]:
            end = max(end, start + size)
        else:
            end = start + size
    return end * node["occurs"]


def _layout(node: Dict, base: int, path: List[str], fields: List[Dict],
            groups: List[Dict], redefined: Optional[str], suffix: str = "") -> None:
    unit = _size(node) // max(node["occurs"], 1)
    for i in range(node["occurs"]):
        sfx = suffix + (f"({i + 1})" if node["occurs"] > 1 else "")
        start = base + i * unit
        name = node["name"] + sfx if node["name"] != "FILLER" else "FILLER"
        if not node["children"]:
            info = analyze_pic(node["pic"], node["usage"]) if node["pic"] else {
                "pic": None, "usage": node["usage"], "type": "alphanumeric",
                "length": 0, "signed": False, "digits": 0, "scale": 0}
            fields.append({
                "name": name, "level": node["level"], "offset": start,
                "length": info["length"], "pic": info["pic"], "type": info["type"],
                "signed": info["signed"], "digits": info["digits"],
                "scale": info["scale"], "usage": info["usage"],
                "filler": node["name"] == "FILLER",
                "redefines": node["redefines"] or redefined,
                "group": path[-1] if path else None, "path": "/".join(path + [name]),
            })
            continue
        groups.append({"name": name, "level": node["level"], "offset": start,
                       "length": unit, "redefines": node["redefines"] or redefined,
                       "path": "/".join(path + [name])})
        end, offsets = start, {}
        for child in node["children"]:
            cstart = offsets.get(child["redefines"], end) if child["redefines"] else end
            offsets[child["name"]] = cstart
            _layout(child, cstart, path + [name], fields, groups,
                    child["redefines"] or redefined if child["redefines"] else redefined,
                    sfx)
            csize = _size(child)
            end = max(end, cstart + csize) if child["redefines"] else cstart + csize


def parse_copybook_text(text: str, copybook: str = "") -> List[Dict]:
    """Parse copybook source and return one layout per 01-level record."""
    stmts = _statements(_source_text(text.splitlines()))
    entries = []
    for s in stmts:
        e = _parse_entry(s)
        if e is None or e["level"] in (66, 77, 88):
            continue
        entries.append(e)
    if entries and entries[0]["level"] != 1:
        # copybook fragment without an 01 header: wrap it
        entries.insert(0, {"level": 1, "name": copybook or "RECORD", "pic": None,
                           "usage": "DISPLAY", "occurs": 1, "redefines": None})
    layouts = []
    for root in _build_tree(entries):
        fields, groups = [], []
        _layout(root, 0, [], fields, groups, None)
        if not root["children"] and fields:
            fields[0]["group"] = None
        redefined_names = {f["redefines"] for f in fields + groups if f["redefines"]}
        for f in fields:
            f["redefined_by"] = f["name"] in redefined_names or any(
                g["name"] in redefined_names and f["path"].startswith(g["path"] + "/")
                for g in groups)
        layouts.append({"copybook": copybook, "record": root["name"],
                        "length": _size(root), "fields": fields, "groups": groups})
    return layouts


def find_copybook(name_or_path: str, cpy_dir: Optional[str] = None) -> str:
    if os.path.exists(name_or_path):
        return name_or_path
    dirs = (cpy_dir,) if cpy_dir else SEARCH_DIRS
    for d in dirs:
        for ext in (".cpy", ".CPY", ""):
            cand = os.path.join(d, name_or_path + ext)
            if os.path.isfile(cand):
                return cand
    raise CopybookError(f"copybook not found: {name_or_path}")


def parse_copybook(name_or_path: str, cpy_dir: Optional[str] = None) -> List[Dict]:
    path = find_copybook(name_or_path, cpy_dir)
    name = os.path.splitext(os.path.basename(path))[0].upper()
    with open(path, encoding="latin-1") as fh:
        return parse_copybook_text(fh.read(), name)


def load_layout(copybook: str, record: Optional[str] = None,
                cpy_dir: Optional[str] = None) -> Dict:
    """Return the layout of ``record`` (default: first 01 level) in ``copybook``."""
    layouts = parse_copybook(copybook, cpy_dir)
    if not layouts:
        raise CopybookError(f"no 01-level records in {copybook}")
    if record is None:
        return layouts[0]
    for lay in layouts:
        if lay["record"] == record.upper():
            return lay
    raise CopybookError(f"record {record} not in {copybook}")


def data_fields(layout: Dict, include_filler: bool = False,
                include_redefines: bool = False) -> List[Dict]:
    """Elementary fields that carry data: no FILLER, no REDEFINES overlays."""
    return [f for f in layout["fields"]
            if (include_filler or not f["filler"])
            and (include_redefines or not f["redefines"])]


if __name__ == "__main__":
    import json
    for arg in sys.argv[1:] or ["CVACT01Y"]:
        print(json.dumps(parse_copybook(arg), indent=2))

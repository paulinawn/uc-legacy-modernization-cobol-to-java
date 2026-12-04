import json
import os
import subprocess
import sys

import pytest

from compare import diff
from copybook_parser import REPO_ROOT
from datasets import ASCII_DIR, DATASETS, GOLDEN_DIR
from record_parser import load_records

CLI = os.path.join(REPO_ROOT, "test-harness", "cli.py")


@pytest.mark.parametrize("filename", sorted(DATASETS))
def test_golden_file_matches_seed_data(filename):
    golden = load_records(os.path.join(GOLDEN_DIR, filename.replace(".txt", ".json")))
    fresh = load_records(os.path.join(ASCII_DIR, filename))
    meta = golden["_meta"]
    assert meta["copybook"] == DATASETS[filename]["copybook"]
    assert meta["record_length"] == DATASETS[filename]["lrecl"]
    assert meta["record_count"] == len(golden["records"])
    assert diff(golden, fresh, key_fields=DATASETS[filename]["key"], masks=[]) == []
    for rec in golden["records"]:
        assert set(rec.get("_raw", {})) <= set(rec)


def _run(*args):
    return subprocess.run([sys.executable, CLI, *args], capture_output=True, text=True, cwd=REPO_ROOT)


def test_cli_reconcile_passes():
    res = _run("reconcile", "--failures-only")
    assert res.returncode == 0, res.stdout
    assert json.loads(res.stdout)["failed"] == 0


def test_cli_diff_golden_vs_seed():
    res = _run("diff", "golden-files/acctdata.json", "app/data/ASCII/acctdata.txt")
    assert res.returncode == 0, res.stdout
    assert json.loads(res.stdout)["failures"] == 0


def test_cli_diff_reports_mismatch(tmp_path):
    with open(os.path.join(GOLDEN_DIR, "acctdata.json"), encoding="utf-8") as fh:
        data = json.load(fh)
    data["records"][2]["ACCT-CURR-BAL"] = 0
    alt = tmp_path / "acct.json"
    alt.write_text(json.dumps(data))
    res = _run("diff", "golden-files/acctdata.json", str(alt))
    assert res.returncode == 1
    m = json.loads(res.stdout)["mismatches"][0]
    assert (m["field_name"], m["offset"], m["record_index"], m["kind"]) == ("ACCT-CURR-BAL", 12, 2, "VALUE_DIFF")
    assert _run("diff", "golden-files/acctdata.json", str(alt), "--tolerance", "ACCT-CURR-BAL=99999").returncode == 0


def test_cli_parse_and_layout(tmp_path):
    out = tmp_path / "x.json"
    assert _run("parse", "app/data/ASCII/trantype.txt", "-o", str(out)).returncode == 0
    assert json.loads(out.read_text())["_meta"]["record_count"] == 7
    lay = json.loads(_run("layout", "CVTRA05Y").stdout)
    assert lay["length"] == 350

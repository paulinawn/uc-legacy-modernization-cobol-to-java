# CardDemo migration test harness

Stdlib-only Python 3.8+ (pytest is only needed to run `tests/`). See `../TEST_STRATEGY.md`.

| Module | Purpose |
|---|---|
| `copybook_parser.py` | Parse `app/cpy/*.cpy` into layouts: field, level, offset, length, PIC, signed/digits/scale, usage (COMP/COMP-3), FILLER, REDEFINES (`redefines` / `redefined_by`), OCCURS (expanded as `NAME(n)`), multiple 01 levels |
| `record_parser.py` | Read fixed-width files (LF/CRLF, short lines padded), decode zoned decimals (trailing/leading overpunch, separate sign) with implied V, emit `{"_meta", "records"}` |
| `compare.py` | Typed field-level diff. PIC-driven: X trimmed, numerics as exact Decimal. Classifies `VALUE_DIFF` (always fails) vs `FORMAT_DIFF` (same value, other encoding; fails unless `format_waivers`). Masks (default `*-PROC-TS`), per-field tolerance only, `field_map` renames, keyed or positional matching |
| `reconcile.py` | Counts, count balance, sums, referential integrity, duplicate keys, numeric validity, record length (`run_seed_checks()`), and `reconcile_posttran()`: input conservation, three-way money conservation, cycle split, TCATBAL cross-foot, field carry-through, reject reasons, rule replay |
| `posttran_model.py` | Executable spec of CBTRN02C (POSTTRAN), used as the oracle and replay |
| `layouts/` | Program-local record layouts: `DALYREJS` (430), `CBACT01O` (CBACT01C outputs with COMP-3, OCCURS, VB) |
| `datasets.py` | Seed file -> copybook / LRECL / key / DSN registry |
| `cli.py` | `parse`, `layout`, `diff`, `reconcile` |

```bash
python test-harness/cli.py parse app/data/ASCII/acctdata.txt            # copybook from registry
python test-harness/cli.py parse out/tranfile.txt --copybook CVTRA05Y -o out/tranfile.json
python test-harness/cli.py parse --all                                  # rebuild golden-files/
python test-harness/cli.py layout CVEXPORT
python test-harness/cli.py diff golden-files/acctdata.json java-out/acctdata.txt --copybook CVACT01Y
python test-harness/cli.py diff exp.json act.json --key TRAN-ID --mask '*-PROC-TS' '*-ORIG-TS'
python test-harness/cli.py diff cobol.bin java.bin --binary --copybook CBACT01O --record OUT-ACCT-REC \
    --format-waiver OUT-ACCT-CURR-CYC-DEBIT       # packed vs display accepted for this field only
python test-harness/cli.py reconcile --failures-only
python test-harness/cli.py posttran model --out-dir /tmp/posttran-expected
python test-harness/cli.py posttran reconcile --before app/data/ASCII --after /tmp/posttran-expected --rc 4
python -m pytest test-harness/tests -q
```

Exit codes: `0` pass, `1` mismatches or failed checks, `2` usage error.

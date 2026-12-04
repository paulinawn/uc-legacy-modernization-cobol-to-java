# CardDemo migration test harness

Stdlib-only Python 3.8+ (pytest is only needed to run `tests/`). See `../TEST_STRATEGY.md`.

| Module | Purpose |
|---|---|
| `copybook_parser.py` | Parse `app/cpy/*.cpy` into layouts: field, level, offset, length, PIC, signed/digits/scale, usage (COMP/COMP-3), FILLER, REDEFINES (`redefines` / `redefined_by`), OCCURS (expanded as `NAME(n)`), multiple 01 levels |
| `record_parser.py` | Read fixed-width files (LF/CRLF, short lines padded), decode zoned decimals (trailing/leading overpunch, separate sign) with implied V, emit `{"_meta", "records"}` |
| `compare.py` | Field-level diff: masks (fnmatch), numeric tolerance (global or per pattern), keyed or positional matching; mismatches `{record_index, key, field_name, offset, expected, actual}` |
| `reconcile.py` | Counts, count balance, sums, referential integrity, duplicate keys, numeric validity, record length; `run_seed_checks()` |
| `datasets.py` | Seed file -> copybook / LRECL / key / DSN registry |
| `cli.py` | `parse`, `layout`, `diff`, `reconcile` |

```bash
python test-harness/cli.py parse app/data/ASCII/acctdata.txt            # copybook from registry
python test-harness/cli.py parse out/tranfile.txt --copybook CVTRA05Y -o out/tranfile.json
python test-harness/cli.py parse --all                                  # rebuild golden-files/
python test-harness/cli.py layout CVEXPORT
python test-harness/cli.py diff golden-files/acctdata.json java-out/acctdata.txt --copybook CVACT01Y
python test-harness/cli.py diff exp.json act.json --key TRAN-ID --mask '*-TS' --tolerance 0
python test-harness/cli.py reconcile --failures-only
python -m pytest test-harness/tests -q
```

Exit codes: `0` pass, `1` mismatches or failed checks, `2` usage error.

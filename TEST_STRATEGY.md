# CardDemo COBOL -> Java Migration Test Strategy

This document defines how we prove that the future Java implementation of
CardDemo behaves the same as the COBOL/CICS/JCL system in `app/`. The
supporting infrastructure lives in:

| Path | Purpose |
|---|---|
| `test-harness/` | Python (stdlib-only) copybook parser, fixed-width record parser, field-level comparator, reconciliation checks, CLI and pytest suite |
| `golden-files/` | JSON baselines of every ASCII seed file in `app/data/ASCII/`, parsed with its copybook |
| `RECONCILIATION_CHECKS.md` | Per-JCL inputs, outputs, reconciliation checks and business rules |

```bash
pip install pytest                                   # only test dependency
python -m pytest test-harness/tests -q               # run the suite
python test-harness/cli.py parse --all               # regenerate golden-files/
python test-harness/cli.py diff EXPECTED ACTUAL      # field-level diff (JSON or fixed-width)
python test-harness/cli.py reconcile                 # seed-data reconciliation
```

The strategy has four layers: golden-file, differential, batch reconciliation,
and contract tests. Every layer compares parsed fields, never raw text.

---

## 1. Golden-file (characterization) tests

Golden files freeze what the COBOL system does today. The Java code has to
reproduce them before it can replace any part of the system.

### 1.1 Inputs

| Input | Source | Golden baseline |
|---|---|---|
| Account master | `app/data/ASCII/acctdata.txt` (CVACT01Y, 300) | `golden-files/acctdata.json` |
| Card master | `carddata.txt` (CVACT02Y, 150) | `carddata.json` |
| Customer master | `custdata.txt` (CVCUS01Y, 500) | `custdata.json` |
| Card cross-reference | `cardxref.txt` (CVACT03Y, 50) | `cardxref.json` |
| Daily transactions (posting input) | `dailytran.txt` (CVTRA06Y, 350) | `dailytran.json` |
| Disclosure groups | `discgrp.txt` (CVTRA02Y, 50) | `discgrp.json` |
| Transaction categories | `trancatg.txt` (CVTRA04Y, 60) | `trancatg.json` |
| Transaction types | `trantype.txt` (CVTRA03Y, 60) | `trantype.json` |
| Category balances | `tcatbal.txt` (CVTRA01Y, 50) | `tcatbal.json` |
| User security | in-stream data in `app/jcl/DUSRSECJ.jcl` (CSUSR01Y, 80) | captured per §1.3 |

The EBCDIC files in `app/data/EBCDIC/` hold the same data for mainframe runs.
Only the ASCII files are parsed into golden files.

### 1.2 Batch programs under golden test

Each scenario starts from the seed state: load with ACCTFILE, CARDFILE,
CUSTFILE, XREFFILE, TRANFILE, DISCGRP, TCATBALF, TRANCATG and TRANTYPE, and
use `dailytran.txt` as `AWS.M2.CARDDEMO.DALYTRAN.PS`. Run the job on the
mainframe (or GnuCOBOL), download every output dataset in ASCII, parse it with
`test-harness`, and commit it under `golden-files/<job>/`.

| Program (JCL) | Captured outputs | Notes / masks |
|---|---|---|
| `CBTRN02C` (POSTTRAN) | `TRANSACT.VSAM.KSDS` (CVTRA05Y), `DALYREJS(+1)` (350-byte DALYTRAN plus an 80-byte trailer: `9(4)` reason and `X(76)` description), updated `ACCTDATA` and `TCATBALF` KSDS unloads, SYSOUT counts, RC (4 when any reject) | Mask `TRAN-PROC-TS` (set from `FUNCTION CURRENT-DATE`). `DALYTRAN-PROC-TS` is blank in the seed input. |
| `CBACT04C` (INTCALC, `PARM='2022071800'`) | `SYSTRAN(+1)` interest transactions (CVTRA05Y), updated `ACCTDATA` | Mask `TRAN-ORIG-TS` and `TRAN-PROC-TS`. `TRAN-ID` = PARM date + a 6-digit sequence, so it is deterministic and compared exactly. |
| `CBSTM03A` + `CBSTM03B` (CREASTMT) | `STATEMNT.PS` (80-byte text), `STATEMNT.HTML` (100-byte), `TRXFL.VSAM.KSDS` | Statements are text. Normalize trailing spaces and compare line by line per statement block (one block per xref record). Amounts are extracted from the lines and compared numerically. |
| `CBTRN03C` (TRANREPT) | `TRANSACT.DALY(+1)` (sorted/filtered CVTRA05Y), `TRANREPT(+1)` (133-byte report, CVTRA07Y lines) | The header date range comes from `DATEPARM`. Compare detail lines with the `TRANSACTION-DETAIL-REPORT` layout. Page, account and grand totals are compared numerically. |
| `COUSR00C`-`COUSR03C` (online user CRUD) | USRSEC KSDS unload (CSUSR01Y) after each scripted step, plus the BMS screen buffer (COUSR0xAO maps) and the `WS-MESSAGE` text | See §1.3 |

### 1.3 Online chain COUSR00C-COUSR03C

The user-administration programs run under CICS (transactions CU00-CU03) and
share the COMMAREA `COCOM01Y`. All four use the `USRSEC` KSDS (`SEC-USR-ID`
key, CSUSR01Y). Scripted scenarios, starting from the 10 users loaded by DUSRSECJ:

| # | Program / keys | Expected state change / message |
|---|---|---|
| U1 | COUSR00C list, ENTER / PF7 / PF8, select `U` / `D` | STARTBR/READNEXT/READPREV pages through the users in key order. Golden output: the screen rows. Selecting `U` XCTLs to COUSR02C and `D` to COUSR03C. |
| U2 | COUSR01C add a valid user, ENTER | WRITE adds 1 record. Message `User <id> has been added ...`. |
| U3 | COUSR01C add a duplicate ID | No change. Message `User ID already exist...`. |
| U4 | COUSR01C with each required field empty | No change. Messages such as `First Name can NOT be empty...` and `User Type can NOT be empty...`. |
| U5 | COUSR02C read, modify, PF5 | REWRITE changes only the edited fields. Message `User <id> has been updated ...`. |
| U6 | COUSR02C PF5 with no changes | No change. Message `Please modify to update ...`. |
| U7 | COUSR03C read, PF5 delete | DELETE removes 1 record. Message `User <id> has been deleted ...`. |
| U8 | PF3 / PF12 from each screen | XCTL back to the caller in `CDEMO-FROM-PROGRAM`. COMMAREA fields are preserved. |

Golden output for each step is the parsed USRSEC unload, plus the screen
fields and message. For the Java version, the same scenarios run against the
REST/UI layer and the user repository. The comparator matches records on
`SEC-USR-ID`.

### 1.4 Comparison rules

Golden tests use `test-harness/compare.py`, never a raw text diff:

* Records are sliced by copybook. Alphanumeric values are right-trimmed, so
  trailing FILLER and space padding never cause a diff. FILLER is not compared.
* The comparison policy comes from each field's PIC:
  * `X` fields are right-trimmed and then compared exactly.
  * `9` and `S9(n)V99` fields are decoded to exact `Decimal` values and
    compared with no tolerance. Decoding covers trailing or leading
    overpunch, separate sign, the implied V, COMP and COMP-3. Golden JSON is
    loaded with `parse_float=Decimal`, so floats never enter a comparison.
  * `00000001940{`, `+00000019400` and `194.00` are therefore equal, and
    `-0` (`}`) equals `0`.
* Each difference is classified:
  * `VALUE_DIFF`: the decoded values differ. This always fails.
  * `FORMAT_DIFF`: the values are equal but the stored encoding in `_raw`
    differs, for example `0000009190}` vs `-0000091900`, or packed vs display
    `CURR-CYC-DEBIT` in CBACT01C. This fails until the field is whitelisted
    with `--format-waiver FIELD`.
* There is no global numeric tolerance, and `diff(tolerance=0.01)` raises an
  error. A tolerance can only be granted per field
  (`--tolerance DIS-INT-RATE=0.01`), and each one is a documented waiver.
* Only `*-PROC-TS` is masked by default. `TRAN-ORIG-TS` is carried through
  unchanged by POSTTRAN and is compared. Mask ORIG-TS explicitly for programs
  that generate it (INTCALC: `--mask '*-PROC-TS' '*-ORIG-TS'`). A masked field
  must still be present, and its format is checked separately
  (`posttran.TRAN-PROC-TS_format`).
* Records are matched by primary key (`--key`, defaulting to the dataset key)
  so that ordering differences surface as `<missing>`/`<extra>` and not as
  cascades. When output order is itself a requirement (sorted GDGs, reports),
  run a separate positional diff (`--positional`).
* Each mismatch is reported as
  `{kind, record_index, key, field_name, offset, expected, actual, expected_raw, actual_raw, waived}`.
* Mainframe-format outputs (binary COMP/COMP-3, RECFM V/VB with RDWs, EBCDIC)
  are parsed with `diff --binary --recfm VB --codepage ebcdic`. Program-local
  record layouts (the DALYREJS record, CBACT01C's PSCOMP/ARRYPS/VBPS) live in
  `test-harness/layouts/`.

---

## 2. Differential tests

Differential tests run COBOL and Java side by side on identical inputs.

### 2.1 Execution

1. **Provision two environments from the same seed.** The reference is either
   the mainframe (z/OS + CICS, via AWS Mainframe Modernization or a z/OS test
   LPAR) or GnuCOBOL 3.x with the CardDemo batch programs compiled using
   `-fsign=EBCDIC` semantics for overpunch. The candidate is the Java
   implementation backed by its database or files.
2. **Load identical inputs.** Use the ASCII seed files for GnuCOBOL and Java,
   and the EBCDIC files for z/OS (download outputs with ASCII translation).
3. **Run the job chain** in scheduler order (`app/scheduler/CardDemo.controlm`,
   `CardDemo.ca7`):
   * Daily: CLOSEFIL -> TRANBKP -> WAITSTEP -> OPENFIL, then POSTTRAN.
   * Monthly: CLOSEFIL -> INTCALC -> COMBTRAN -> WAITSTEP -> OPENFIL.
   * Then CREASTMT and TRANREPT.
4. **Capture outputs from both sides.** Capture every output dataset, every
   updated VSAM file (as an IDCAMS REPRO unload), and the Java DB tables
   exported to the copybook layout.
5. **Compare.** Run `cli.py diff` per dataset and `cli.py reconcile` per
   state. A run passes only with zero unexplained mismatches.

### 2.2 Tolerance rules

| Field class | Examples | Rule |
|---|---|---|
| Identifiers and keys | `ACCT-ID`, `CARD-NUM`, `TRAN-ID`, `XREF-*`, `CUST-ID`, `SEC-USR-ID` | Exact |
| Monetary amounts `S9(n)V99` | `ACCT-CURR-BAL`, `TRAN-AMT`, `TRAN-CAT-BAL`, `DALYTRAN-AMT` | Exact (tolerance 0). Java must use `BigDecimal` with scale 2. COBOL `COMPUTE` without `ROUNDED` truncates, so INTCALC interest must use `RoundingMode.DOWN`. |
| Rates | `DIS-INT-RATE S9(4)V99` | Exact |
| Codes and flags | type/category codes, status flags, reject reason `9(4)` | Exact |
| Free text | descriptions, names, addresses | Exact after right-trim |
| Timestamps | `TRAN-PROC-TS`, `TRAN-ORIG-TS` (INTCALC), `EXPORT-TIMESTAMP` | Masked. Format must be valid, and the value must fall inside the run window when checked. |
| Business dates | `ACCT-EXPIRAION-DATE`, report date range, `PARM-DATE` | Exact |
| Report layout | TRANREPT and statement lines | Field-level after slicing. Edited amounts (`-ZZZ,ZZZ,ZZZ.ZZ`) are parsed back to numbers and compared exactly. |
| Record order | sorted outputs (TRANSACT.DALY, TRXFL, COMBINED) | Exact positional order |

Tolerances are configured per field pattern only
(`compare.diff(..., tolerance={"DIS-INT-RATE": "0.01"})`, or on the command line
`--tolerance DIS-INT-RATE=0.01`). A global tolerance is rejected. A non-zero
monetary tolerance needs an explicit, documented waiver. An accepted encoding
difference (for example, Java writing `-` instead of an overpunch) is a
per-field `--format-waiver`, never a tolerance.

### 2.3 DB / VSAM state comparison

Each KSDS maps to a Java table: ACCTDATA, CARDDATA, CUSTDATA, CARDXREF,
TRANSACT, TCATBALF, DISCGRP, TRANTYPE, TRANCATG and USRSEC. After each job:

* Unload the VSAM file and export the table to the same copybook layout.
* Diff them keyed by the KSDS key: (`ACCT-ID`), (`TRANCAT-ACCT-ID`,
  `TRANCAT-TYPE-CD`, `TRANCAT-CD`), and so on.
* Run the reconciliation checks (§3) on both sides and compare the check
  results (counts, sums) between sides as well.

### 2.4 Known legacy behaviours to reproduce or waive explicitly

These were found by reading the COBOL and JCL. Confirm each one with a
reference run before deciding to reproduce or fix it. Each decision is
recorded as a waiver.

* **INTCALC, last account.** The final `PERFORM 1050-UPDATE-ACCOUNT` sits in
  the `ELSE` of the outer `IF END-OF-FILE = 'N'`. That branch is never reached
  after the inner read hits EOF, so the last account in TCATBALF does not seem
  to get its interest or cycle reset rewritten.
* **INTCALC, group ID.** The program reads `ACCT-GROUP-ID`, which is blank in
  all seed accounts. The value `A000000000` sits in `ACCT-ADDR-ZIP`. Every
  lookup therefore misses and falls back to the `DEFAULT` disclosure group.
* **TRANREPT, end of file.** The EOF branch adds the last record's `TRAN-AMT`
  to the page and account totals a second time (`READ ... INTO` keeps the last
  record). It writes page and grand totals but no final account total.
* **TRANREPT, date filter.** CBTRN03C's date filter uses `NEXT SENTENCE`,
  which jumps past `END-PERFORM.`. An out-of-range record would end the loop.
  The SORT INCLUDE in TRANREPT.jcl filters first, so this only shows if the
  `DATEPARM` dates are narrower than the SYMNAMES dates.
* **POSTTRAN, reason codes.** Reject reason 103 (expired account) overwrites
  102 (over limit) when both apply. Reason 109 (account rewrite failed) is set
  after the transaction has already been accepted, so the transaction is still
  written and is not counted as a reject.
* **CREASTMT, table limits.** CBSTM03A holds transactions in a
  51-card x 10-transaction table. Larger inputs overflow it.
* **CREASTMT, PROC-TS.** The OUTREC copies only 50 bytes from position 279,
  which is ORIG-TS plus the first 24 bytes of PROC-TS.

---

## 3. Batch reconciliation

`test-harness/reconcile.py` implements these checks. They run on seed data in
CI (`tests/test_reconcile.py`) and on every differential run. The per-job
definitions are in `RECONCILIATION_CHECKS.md`.

| Check | Implementation | Seed expectation |
|---|---|---|
| Record counts (in = out +/- expected delta) | `check_count(name, parsed, expected, delta)`, `check_count_balance(name, inputs, {outputs})` | acct 50, card 50, cust 50, xref 50, dalytran 300, discgrp 51, trancatg 18, trantype 7, tcatbal 50. POSTTRAN: 300 = posted + rejected. |
| Amount sums of `S9(n)V99` fields | `check_sum`, `sum_fields` | `ACCT-CURR-BAL` 12269.00, `ACCT-CREDIT-LIMIT` 233711.00, `ACCT-CASH-CREDIT-LIMIT` 122148.00, `DALYTRAN-AMT` 104801.54, `TRAN-CAT-BAL` 0.00 |
| Balance deltas | sum(posted amounts) = delta of sum(`ACCT-CURR-BAL`) = delta of sum(`TRAN-CAT-BAL`) | per run |
| Referential integrity | `check_ref` | xref -> account and customer; card -> xref and account; dalytran card -> xref; type -> trantype; (type, cat) -> trancatg; tcatbal -> account and trancatg; discgrp -> trancatg. All pass on seed data. |
| Duplicate keys | `check_unique` on each KSDS key | none |
| Numeric validity | `check_numeric_valid`: every numeric field decodes | all valid |
| Record length | `check_record_length`: no line longer than LRECL. Short lines may only omit trailing FILLER. | `cardxref.txt` lines are 36 bytes (FILLER trimmed) |
| GDG generation counts | List the catalog after each run (`LISTCAT LEVEL(AWS.M2.CARDDEMO.<base>)`). Generations = min(runs, LIMIT). | LIMIT 5: TRANSACT.BKUP, TRANSACT.DALY, TCATBALF.BKUP, SYSTRAN, TRANSACT.COMBINED, DALYREJS, TRANTYPE.BKUP, TRANCATG.PS.BKUP, DISCGRP.BKUP. TRANREPT is 5 (DEFGDGB) or 10 (REPTFILE). |

---

## 4. Contract tests

Contract tests make the data interfaces machine-checkable, so the Java models
cannot drift from the copybooks.

1. **Copybook layouts.** `copybook_parser.py` turns each `app/cpy/*.cpy` and
   `app/cpy-bms/*.CPY` into a schema of field name, level, offset, length, PIC,
   type, sign, digits, implied decimal scale, usage (DISPLAY/COMP/COMP-3),
   FILLER and REDEFINES. The tests assert key offsets against the JCL:
   * `XREF-ACCT-ID` offset 25 = AIX `KEYS(11,25)`
   * `CARD-ACCT-ID` offset 16 = AIX `KEYS(11 16)`
   * `TRAN-PROC-TS` offset 304 = AIX `KEYS(26 304)`
   * card number offset 262 = SORT position 263
   * `TRAN-CAT-KEY` length 17 = `KEYS(17 0)`

   Java entity and record classes are generated from, or validated against,
   `python test-harness/cli.py layout <COPYBOOK>`. A failing layout test blocks
   the build.
2. **File formats.** Every dataset's RECFM and LRECL comes from the README
   dataset table and the JCL DCBs:

   | Dataset | Format | LRECL |
   |---|---|---:|
   | USRSEC | FB | 80 |
   | ACCTDATA | FB | 300 |
   | CARDDATA | FB | 150 |
   | CUSTDATA | FB | 500 |
   | CARDXREF | FB | 50 |
   | DALYTRAN / TRANSACT | FB | 350 |
   | DISCGRP | FB | 50 |
   | TRANCATG | FB | 60 |
   | TRANTYPE | FB | 60 |
   | TCATBALF | FB | 50 |
   | DALYREJS | F | 430 |
   | TRANREPT | FB | 133 |
   | STATEMNT.PS | FB | 80 |
   | STATEMNT.HTML | FB | 100 |
   | EXPORT.DATA | KSDS | 500 |

   `test_layout_length_matches_readme_lrecl` asserts that each copybook length
   equals the LRECL. Java writers must emit exactly LRECL bytes per record.
3. **COMMAREA `COCOM01Y`.** The layout is 160 bytes:
   * `CDEMO-FROM-TRANID`/`PROGRAM`, `CDEMO-TO-*`
   * `CDEMO-USER-ID` and `CDEMO-USER-TYPE` (`A`/`U`)
   * `CDEMO-PGM-CONTEXT` (0 = enter, 1 = re-enter)
   * customer, account and card info
   * `CDEMO-LAST-MAP`/`MAPSET`

   Every Java screen handler accepts and returns this structure. Session state
   must round-trip byte for byte when serialized to the layout. Contract tests
   cover the offsets and the 88-level values.
4. **BMS screen fields.** The symbolic maps in `app/cpy-bms/` (`COUSR0xAI` /
   `COUSR0xAO`) define each field's length (`L`), flag/attribute (`F`/`A`) and
   data (`I`/`O`) slots. Tests check that the input and output maps overlay to
   the same length. Java UI DTOs carry the same field names and maximum lengths
   (for example a user ID of 8, names of 20, password of 8, type of 1, from
   CSUSR01Y). Error messages are compared verbatim.

---

## 5. Workflow and gates

* **PR gate:** `python -m pytest test-harness/tests` must pass. Golden files
  are regenerated only on purpose (`cli.py parse --all`), and the JSON diff is
  reviewed in the PR.
* **Migration gate per program:**
  * Golden tests pass.
  * The differential run shows zero unexplained mismatches.
  * Reconciliation checks are green on both sides.
  * Every deviation from §2.4 has a recorded waiver.
* **Cutover:** run the full scheduler chain in shadow mode (COBOL authoritative,
  Java compared) for N business days with zero mismatches.

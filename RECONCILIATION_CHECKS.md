# Reconciliation Checks per JCL Job

This document covers every member of `app/jcl/`. There are 38 members, not
36: the request's list omits `TRANIDX` and `DEFGDGD` from the count.
Everything here comes from reading the JCL and the programs it runs, in
`app/cbl`, `app/proc` and `app/ctl`.

Conventions:

* Dataset names drop the `AWS.M2.CARDDEMO.` prefix (`ACCTDATA.VSAM.KSDS` means
  `AWS.M2.CARDDEMO.ACCTDATA.VSAM.KSDS`).
* Offsets in JCL `KEYS(len off)` are 0-based. SORT positions are 1-based.
* "Harness" points to the check in `test-harness/reconcile.py` that implements
  or supports the rule (`check_count`, `check_count_balance`, `check_sum`,
  `check_ref`, `check_unique`, `check_record_length`, `check_numeric_valid`),
  or to `compare.diff` for before/after comparisons.
* Seed numbers come from `golden-files/` and are asserted in
  `test-harness/tests`.

Scheduler order (`app/scheduler/CardDemo.controlm`, `CardDemo.ca7`):

| Cycle | Order |
|---|---|
| Daily backup | CLOSEFIL -> TRANBKP -> WAITSTEP -> OPENFIL |
| Daily posting (CA7) | CLOSEFIL -> CBPAUP0J -> POSTTRAN -> WAITSTEP -> ... |
| Weekly | CLOSEFIL -> DISCGRP -> WAITSTEP -> OPENFIL |
| Monthly | CLOSEFIL -> INTCALC -> COMBTRAN -> WAITSTEP -> OPENFIL |

---

## 1. Data-load jobs (IDCAMS DELETE / DEFINE / REPRO)

All of these follow one pattern: delete the cluster, tolerating "not found"
(`IF MAXCC LE 08` or `SET MAXCC = 0`); define the KSDS; then `REPRO` the
sequential `*.PS` seed file into it. Some jobs also close and reopen the CICS
file through SDSF `CEMT`, or build an alternate index.

Common checks for every load job:

| # | Check | How |
|---|---|---|
| L1 | Rows in = rows out | IDCAMS `NUMBER OF RECORDS PROCESSED` equals the PS record count equals a later unload's count (`check_count`) |
| L2 | Keys unique and ascending | `REPRO` into an empty KSDS fails on duplicate or out-of-order keys (`check_unique` on the PS file before the load) |
| L3 | Record length | Every record is exactly `RECORDSIZE` bytes (`check_record_length`). The copybook length equals RECORDSIZE (`test_layout_length_matches_readme_lrecl`). |
| L4 | Content round trip | An unload of the KSDS diffs clean against the golden JSON (`cli.py diff golden-files/<f>.json <unload>`) |
| L5 | AIX completeness | When a job builds an AIX: `BLDINDEX` processed count = base cluster count, and every base record can be reached through the PATH |

### ACCTFILE

| Item | Detail |
|---|---|
| Steps | STEP05 DELETE `ACCTDATA.VSAM.KSDS`, STEP10 DEFINE (`KEYS(11 0)`, `RECORDSIZE(300 300)`), STEP15 `REPRO INFILE(ACCTDATA) OUTFILE(ACCTVSAM)` |
| Input | `ACCTDATA.PS` (CVACT01Y, FB 300) |
| Output | `ACCTDATA.VSAM.KSDS`, key `ACCT-ID` |
| Reconciliation | L1-L4. Seed count 50. `ACCT-CURR-BAL` sum 12269.00, `ACCT-CREDIT-LIMIT` 233711.00, `ACCT-CASH-CREDIT-LIMIT` 122148.00, cycle credit and debit 0.00 (`check_sum`). |
| Rules | Load only. It is the source of truth for POSTTRAN and INTCALC. Seed quirk: `ACCT-GROUP-ID` is blank and `A000000000` sits in `ACCT-ADDR-ZIP`. |

### CARDFILE

| Item | Detail |
|---|---|
| Steps | CLCIFIL SDSF closes CICS files `CARDDAT` and `CARDAIX`. STEP05 deletes the KSDS and `CARDDATA.VSAM.AIX`. STEP10 DEFINE (`KEYS(16 0)`, 150). STEP15 REPRO. STEP40 defines the AIX (`KEYS(11 16)`, `NONUNIQUEKEY`, `UPGRADE`). STEP50 DEFINE PATH `CARDDATA.VSAM.AIX.PATH`. STEP60 BLDINDEX. OPCIFIL reopens the CICS files. |
| Input | `CARDDATA.PS` (CVACT02Y, FB 150) |
| Output | `CARDDATA.VSAM.KSDS` (key `CARD-NUM`), AIX on `CARD-ACCT-ID` (offset 16, length 11), path |
| Reconciliation | L1-L5. Seed count 50. Every `CARD-NUM` is in cardxref and every `CARD-ACCT-ID` is in acctdata (`check_ref`). AIX key count = number of distinct `CARD-ACCT-ID` values. |
| Rules | Cards are browsed by account through the AIX (online COCRDLIC). |

### CUSTFILE

| Item | Detail |
|---|---|
| Steps | Close `CUSTDAT`. STEP05 DELETE. STEP10 DEFINE (`KEYS(9 0)`, 500). STEP15 REPRO. Reopen `CUSTDAT`. |
| Input / Output | `CUSTDATA.PS` (CVCUS01Y, FB 500) -> `CUSTDATA.VSAM.KSDS`, key `CUST-ID` |
| Reconciliation | L1-L4. Seed count 50. Every customer is referenced by at least one xref record (seed: 50 of 50). |
| Rules | Load only. Fields contain PII (`CUST-SSN`, `CUST-GOVT-ISSUED-ID`), so mask them in reports, never in diffs. |

### XREFFILE

| Item | Detail |
|---|---|
| Steps | STEP05 deletes the KSDS and `CARDXREF.VSAM.AIX`. STEP10 DEFINE (`KEYS(16 0)`, 50). STEP15 REPRO. STEP20 AIX (`KEYS(11,25)`, `NONUNIQUEKEY`, `UPGRADE`). STEP25 PATH. STEP30 BLDINDEX. |
| Input / Output | `CARDXREF.PS` (CVACT03Y, FB 50) -> `CARDXREF.VSAM.KSDS` (key `XREF-CARD-NUM`), AIX on `XREF-ACCT-ID` (offset 25) and `CARDXREF.VSAM.AIX.PATH` |
| Reconciliation | L1-L5. Seed count 50. Referential integrity: every `XREF-ACCT-ID` is in acctdata and every `XREF-CUST-ID` is in custdata (`check_ref`, both pass). Seed lines are 36 bytes; the trimmed FILLER is padded back to 50. |
| Rules | Central lookup. POSTTRAN, CREASTMT, TRANREPT and CBEXPORT read by card, and INTCALC reads through the AIX (`XREFFIL1`) by account. |

### TRANFILE

| Item | Detail |
|---|---|
| Steps | Close `TRANSACT` and `CXACAIX`. STEP05 deletes the KSDS and AIX. STEP10 DEFINE (`KEYS(16 0)`, 350). STEP15 `REPRO` from `DALYTRAN.PS.INIT`. STEP20 AIX `TRANSACT.VSAM.AIX` (`KEYS(26 304)`, the `TRAN-PROC-TS` field, non-unique). STEP25 PATH. STEP30 BLDINDEX. Reopen. |
| Input / Output | `DALYTRAN.PS.INIT` (CVTRA06Y layout, FB 350) -> `TRANSACT.VSAM.KSDS` (CVTRA05Y, key `TRAN-ID`) |
| Reconciliation | L1-L5. Count equals the `.INIT` record count. `TRAN-AMT` sum equals the INIT `DALYTRAN-AMT` sum. DALYTRAN and TRAN layouts are byte-compatible (same offsets), and the harness diff should show 0 mismatches under the field mapping `DALYTRAN-*` -> `TRAN-*`. |
| Rules | Initializes the transaction master. The AIX lets online programs browse by processing timestamp. |

### TRANCATG / TRANTYPE / DISCGRP / TCATBALF

| Job | DEFINE | Input -> Output | Seed checks |
|---|---|---|---|
| TRANCATG | `KEYS(6 0)` (`TRAN-TYPE-CD` + `TRAN-CAT-CD`), 60 | `TRANCATG.PS` (CVTRA04Y) -> `TRANCATG.VSAM.KSDS` | 18 rows, unique (type, cat), every type is in trantype |
| TRANTYPE | `KEYS(2 0)`, 60, `SHAREOPTIONS(1 4)` | `TRANTYPE.PS` (CVTRA03Y) -> `TRANTYPE.VSAM.KSDS` | 7 rows, unique `TRAN-TYPE` |
| DISCGRP | `KEYS(16 0)` (group 10 + type 2 + cat 4), 50 | `DISCGRP.PS` (CVTRA02Y) -> `DISCGRP.VSAM.KSDS` | 51 rows: 17 each for `A000000000`, `DEFAULT` and `ZEROAPR`. (type, cat) is in trancatg. A `DEFAULT` row exists for every (type, cat) used in tcatbal, which INTCALC's fallback needs. |
| TCATBALF | `KEYS(17 0)` (acct 11 + type 2 + cat 4), 50 | `TCATBALF.PS` (CVTRA01Y) -> `TCATBALF.VSAM.KSDS` | 50 rows. `TRANCAT-ACCT-ID` is in acctdata and (type, cd) is in trancatg. `TRAN-CAT-BAL` sum 0.00. |

All four use L1-L4. The delete step ends with an unconditional
`SET MAXCC = 0`, so a failed delete is hidden. Reconciliation must therefore
check that the target was really empty before the REPRO: after the load,
count = PS count, not more.

### DUSRSECJ

| Item | Detail |
|---|---|
| Steps | PREDEL IEFBR14 deletes `USRSEC.PS`. STEP01 IEBGENER copies 10 in-stream records into `USRSEC.PS` (FB 80). STEP02 IDCAMS deletes and defines `USRSEC.VSAM.KSDS` (`KEYS(8,0)`, `RECORDSIZE(80,80)`, `REUSE`). STEP03 REPRO PS -> KSDS. |
| Input / Output | In-stream data (CSUSR01Y: `SEC-USR-ID` X(8), `SEC-USR-FNAME` X(20), `SEC-USR-LNAME` X(20), `SEC-USR-PWD` X(8), `SEC-USR-TYPE` X(1)) -> `USRSEC.VSAM.KSDS` |
| Reconciliation | 10 rows in = 10 rows out. Unique `SEC-USR-ID`. Type counts: 5 `A` (ADMIN001-005) and 5 `U` (USER0001-0005). `SEC-USR-TYPE` is in {A, U}. |
| Rules | Seeds sign-on (COSGN00C) and user admin (COUSR00C-03C). Passwords are plaintext in the JCL, so the Java version must hash them, and that needs a documented waiver in the differential test. |

---

## 2. Processing jobs

### POSTTRAN - CBTRN02C (daily transaction posting)

| Item | Detail |
|---|---|
| DDs | `DALYTRAN` = `DALYTRAN.PS` (sequential input). `XREFFILE` = `CARDXREF.VSAM.KSDS` (random by card). `ACCTFILE` = `ACCTDATA.VSAM.KSDS` (I-O, random). `TCATBALF` = `TCATBALF.VSAM.KSDS` (I-O, random). `TRANFILE` = `TRANSACT.VSAM.KSDS` (opened OUTPUT, random write). `DALYREJS` = `DALYREJS(+1)` (new GDG generation, RECFM=F, LRECL=430). |
| Outputs | Posted transactions in TRANSACT, rejects in `DALYREJS(+1)`, updated ACCTDATA and TCATBALF. SYSOUT shows `TRANSACTIONS PROCESSED` and `TRANSACTIONS REJECTED`. RC=4 if any reject, otherwise 0. Any I/O error abends with user code 999 (`CEE3ABD`). |

Business rules, in program order:

1. **Card check (1500-A).** Read XREF by `DALYTRAN-CARD-NUM`. If not found,
   reject with reason `100 INVALID CARD NUMBER FOUND`.
2. **Account check (1500-B).** Read ACCT by `XREF-ACCT-ID`. If not found,
   reject with reason `101 ACCOUNT RECORD NOT FOUND`.
3. **Credit limit.** Compute
   `WS-TEMP-BAL = ACCT-CURR-CYC-CREDIT - ACCT-CURR-CYC-DEBIT + DALYTRAN-AMT`.
   If `ACCT-CREDIT-LIMIT < WS-TEMP-BAL`, reject with
   `102 OVERLIMIT TRANSACTION`.
4. **Expiration.** If `ACCT-EXPIRAION-DATE < DALYTRAN-ORIG-TS(1:10)`, reject
   with `103 TRANSACTION RECEIVED AFTER ACCT EXPIRATION`. This check runs after
   step 3, so it overwrites 102 when both apply.
5. **Valid transactions (2000).**
   * Copy every DALYTRAN field to TRAN. `TRAN-PROC-TS` is set to the current
     timestamp in DB2 format `YYYY-MM-DD-HH.MM.SS.mm0000`.
   * Update TCATBAL keyed (`XREF-ACCT-ID`, type, cat). If the record is
     missing (status 23), create it with balance = amount. Otherwise add the
     amount.
   * Update the account: `ACCT-CURR-BAL += amt`. If `amt >= 0`, then
     `ACCT-CURR-CYC-CREDIT += amt`; else `ACCT-CURR-CYC-DEBIT += amt`. If the
     REWRITE fails, reason 109 is set but the transaction is still posted and
     is not counted as a reject.
   * Write the TRAN record. A duplicate `TRAN-ID` abends the job.
6. **Rejects.** Write the 350-byte DALYTRAN record plus an 80-byte trailer
   (`9(4)` reason, `X(76)` description) to DALYREJS.
7. **Not validated:** `DALYTRAN-TYPE-CD` and `DALYTRAN-CAT-CD` are not checked
   against TRANTYPE or TRANCATG. The harness checks them on the input instead.

Reconciliation checks. All of them are implemented in
`reconcile.reconcile_posttran(before, after, rc, sysout, expected_reasons)`.
Run them with:

```bash
python test-harness/cli.py posttran reconcile --before <inputs dir> --after <outputs dir> \
    --rc <RC> --processed <n> --rejected <m>
```

`posttran_model.py` is an executable version of the rules above (seed result:
262 posted, 38 rejected with reason 102, RC 4). `cli.py posttran model`
writes its expected outputs.

| # | Check | Harness check name |
|---|---|---|
| P1 | `count(DALYTRAN)` = `count(TRANSACT written)` + `count(DALYREJS)` = SYSOUT processed. Rejected = SYSOUT rejected. | `balance:posttran.records`, `posttran.each_input_lands_once`, `posttran.sysout_counts` |
| P2 | `sum(DALYTRAN-AMT)` = sum(posted `TRAN-AMT`) + sum(rejected amounts). Seed input total is 104801.54. Also: sum(accepted DALYTRAN-AMT) = sum(new TRAN-AMT). | `posttran.sum_in_eq_posted_plus_rejected`, `posttran.sum_posted_eq_accepted` |
| P3 | Delta of sum(`ACCT-CURR-BAL`) = sum(posted amounts). The same holds per account. Non-balance account fields must not change. | `posttran.account_balance_delta`, `posttran.account_other_fields_unchanged` |
| P4 | Delta of `ACCT-CURR-CYC-CREDIT` = sum(posted amounts >= 0). Delta of `ACCT-CURR-CYC-DEBIT` = sum(posted amounts < 0), per account (`-0` counts as >= 0, as in COBOL). | `posttran.cycle_credit_debit_split` |
| P5 | Delta of sum(`TRAN-CAT-BAL`) = sum(posted amounts), per (acct, type, cat). New TCATBAL rows = distinct new keys. Three-way total: sum(TRAN-AMT) = delta of ACCT-CURR-BAL = delta of TRAN-CAT-BAL. | `posttran.tcatbal_crossfoot`, `posttran.money_conserved_3way` |
| P6 | Every posted `TRAN-CARD-NUM` is in xref. Every reject with reason 100 is not in xref. Every reject with reason 101 has an xref record but no account. | `posttran.posted_card_resolves_to_account` |
| P7 | Every reject with 102 or 103 meets its condition when recomputed from the before-image of ACCTDATA, taken in input order because balances change as records post. Reasons are in {100, 101, 102, 103}, and the distribution matches the expected one. | `posttran.decisions_match_rules`, `posttran.reject_reasons_valid`, `posttran.reject_reason_distribution` |
| P8 | Posted `TRAN-ID` values are unique, and every posted ID is in DALYTRAN. Every copied field (type, category, description, merchant fields, card, `TRAN-ORIG-TS`) equals its DALYTRAN source exactly. Only `TRAN-PROC-TS` is generated, and it must match `YYYY-MM-DD-HH.MM.SS.ffffff`. | `unique:posttran.TRAN-ID`, `posttran.fields_carried_through`, `posttran.TRAN-PROC-TS_format` |
| P9 | RC = 4 if and only if rejects > 0 | `posttran.rc_iff_rejects` (`--rc`) |
| P10 | One new `DALYREJS` generation per run, and the GDG keeps at most 5 | LISTCAT |

### INTCALC - CBACT04C (monthly interest), `PARM='2022071800'`

| Item | Detail |
|---|---|
| DDs | `TCATBALF` (KSDS, sequential driver). `XREFFILE` (KSDS) with `XREFFIL1` = `CARDXREF.VSAM.AIX.PATH` (alternate key `XREF-ACCT-ID`). `ACCTFILE` (I-O, random). `DISCGRP` (random). `TRANSACT` = `SYSTRAN(+1)` (new GDG, RECFM=F, LRECL=350). |
| Outputs | Interest transactions in `SYSTRAN(+1)` (CVTRA05Y). Updated ACCTDATA. |

Business rules:

1. Read TCATBALF in key order, which groups records by account. When the
   account changes:
   * Rewrite the previous account: `ACCT-CURR-BAL += WS-TOTAL-INT`, and reset
     `ACCT-CURR-CYC-CREDIT` and `ACCT-CURR-CYC-DEBIT` to 0.
   * Read the new account, and read XREF by account through the AIX (the
     first card for the account).
2. Look up the rate in DISCGRP with key (`ACCT-GROUP-ID`, `TRANCAT-TYPE-CD`,
   `TRANCAT-CD`). On status 23, retry with group `DEFAULT`.
3. If `DIS-INT-RATE != 0`:
   * `WS-MONTHLY-INT = TRAN-CAT-BAL * DIS-INT-RATE / 1200`. There is no
     `ROUNDED`, so the result is truncated to 2 decimals.
   * Write a TRAN record:
     * `TRAN-ID` = PARM date (10) + `WS-TRANID-SUFFIX` 9(6), incremented
       per record
     * type `01`, category `05`, source `System`
     * description `Int. for a/c <ACCT-ID>`
     * merchant fields zero or blank
     * card = the xref card
     * ORIG-TS = PROC-TS = current timestamp
4. `1400-COMPUTE-FEES` is an empty stub: no fees are charged.
5. The final rewrite in the `ELSE` branch of `IF END-OF-FILE = 'N'` is never
   reached after the inner read sets EOF. Code reading says the last account
   in TCATBALF is not rewritten. Confirm this with a reference run (see
   TEST_STRATEGY.md §2.4).
6. Seed data: `ACCT-GROUP-ID` is blank, so every lookup falls back to
   `DEFAULT`. All `TRAN-CAT-BAL` values are 0, so no interest records are
   written. Run INTCALC after POSTTRAN for a meaningful test.

Reconciliation checks:

| # | Check |
|---|---|
| I1 | `count(SYSTRAN)` = number of TCATBAL rows with a non-zero rate (after the DEFAULT fallback) |
| I2 | For each interest record, `TRAN-AMT` = trunc2(`TRAN-CAT-BAL` x rate / 1200), recomputed from the TCATBAL and DISCGRP before-images (tolerance 0) |
| I3 | Per account, delta of `ACCT-CURR-BAL` = sum of its interest records. Cycle credit and debit = 0 after the run (except the last account, per rule 5). |
| I4 | sum(SYSTRAN `TRAN-AMT`) = delta of sum(`ACCT-CURR-BAL`) |
| I5 | `TRAN-ID` values are unique and sequential (`2022071800000001`...). Every `TRAN-CARD-NUM` is in xref and its `XREF-ACCT-ID` matches the account in the description. |
| I6 | Every TCATBAL account is in ACCTDATA. A missing account abends the run, so check this before the run (`check_ref`). |

### COMBTRAN - SORT + IDCAMS (merge interest into the master)

| Item | Detail |
|---|---|
| Steps | STEP05R SORT with SORTIN = `TRANSACT.BKUP(0)` concatenated with `SYSTRAN(0)`, `SORT FIELDS=(TRAN-ID,A)` (1,16,CH) -> `TRANSACT.COMBINED(+1)`. STEP10 `REPRO` COMBINED(+1) -> `TRANSACT.VSAM.KSDS`. |
| Inputs | Latest backup (from TRANBKP or TRANREPT) and latest SYSTRAN (INTCALC) |
| Outputs | `TRANSACT.COMBINED(+1)` and the reloaded `TRANSACT.VSAM.KSDS` |
| Reconciliation | `count(COMBINED)` = `count(BKUP(0))` + `count(SYSTRAN(0))`. Amount sum is conserved. The output is sorted ascending by `TRAN-ID` (positional check). `TRAN-ID` is unique, because REPRO into the KSDS rejects duplicates. The KSDS count after REPRO = the COMBINED count; this needs an empty KSDS, which TRANBKP provides. |
| Rules | The monthly chain is INTCALC -> COMBTRAN. Interest transactions become part of the master. |

### CREASTMT - SORT, IDCAMS, CBSTM03A / CBSTM03B (account statements)

| Item | Detail |
|---|---|
| Steps | DELDEF01: delete `TRXFL.SEQ` and `TRXFL.VSAM.KSDS`, then define `TRXFL.VSAM.KSDS` (`KEYS(32 0)`, 350). STEP010 SORT `TRANSACT.VSAM.KSDS` by card number (263,16) then `TRAN-ID` (1,16), with `OUTREC FIELDS=(1:263,16,17:1,262,279:279,50)` -> `TRXFL.SEQ` (FB 350). The OUTREC moves the card number to the front. STEP020 REPRO -> `TRXFL.VSAM.KSDS`. STEP030 IEFBR14 deletes the old `STATEMNT.HTML` and `STATEMNT.PS`. STEP040 CBSTM03A. |
| CBSTM03A DDs | `TRNXFILE` (TRXFL KSDS, sequential, COSTM01 layout), `XREFFILE` (sequential), `CUSTFILE` (random by `XREF-CUST-ID`), `ACCTFILE` (random by `XREF-ACCT-ID`). All I/O goes through the subroutine CBSTM03B. |
| Outputs | `STATEMNT.PS` (FB 80, text statement) and `STATEMNT.HTML` (FB 100) |

Business rules:

* CBSTM03A first loads every TRXFL record into a table of up to 51 cards with
  up to 10 transactions each.
* For each xref record, in card order, it writes a statement with:
  * the customer name and three address lines
  * account ID, current balance and FICO score
  * one line per transaction for that card (ID, description, amount)
  * the total of `TRNX-AMT` for that card
* A customer or account that is not found abends the job.

Reconciliation checks:

| # | Check |
|---|---|
| S1 | `count(TRXFL)` = `count(TRANSACT)`. TRXFL keys (card + tran ID) are unique and sorted. |
| S2 | Statement count = `count(CARDXREF)` (seed: 50) |
| S3 | Per statement: transaction lines = transactions for that card in TRANSACT, and the printed total = sum of their `TRAN-AMT` |
| S4 | Sum of all statement totals = sum(`TRAN-AMT`) over transactions whose card is in xref |
| S5 | Printed balance and FICO score = ACCTDATA and CUSTDATA values (`check_ref` xref -> acct and xref -> cust pass on seed data) |
| S6 | Capacity: distinct cards <= 51 and transactions per card <= 10. These are a pre-run guard and a migration hazard. |
| S7 | OUTREC field mapping: TRXFL bytes 17-278 = TRAN bytes 1-262, and bytes 279-328 = TRAN bytes 279-328 (ORIG-TS plus the first 24 bytes of PROC-TS) |

### TRANREPT - REPROC + SORT + CBTRN03C (transaction detail report)

| Item | Detail |
|---|---|
| Steps | STEP05R `PROC=REPROC`: `REPRO` with `CNTL(REPROCT)` from `TRANSACT.VSAM.KSDS` to `TRANSACT.BKUP(+1)`. A second step, also named STEP05R, SORTs `BKUP(+1)` `FIELDS=(TRAN-CARD-NUM,A)` (263,16,ZD) with `INCLUDE COND` `TRAN-PROC-DT` (305,10) between `2022-01-01` and `2022-07-06` -> `TRANSACT.DALY(+1)`. STEP10R runs CBTRN03C. `app/proc/TRANREPT.prc` holds the same steps as a PROC. |
| CBTRN03C DDs | `TRANFILE` = `TRANSACT.DALY(+1)` (sequential). `CARDXREF`, `TRANTYPE` and `TRANCATG` KSDS (random). `DATEPARM` = `DATEPARM`, an 80-byte record: start date X(10), filler, end date X(10). |
| Output | `TRANREPT(+1)` (FB 133, CVTRA07Y lines) |

Business rules:

* CBTRN03C filters again on `TRAN-PROC-TS(1:10)` within the DATEPARM range.
  The SORT symbols and DATEPARM must agree, because an out-of-range record
  hits `NEXT SENTENCE`, which leaves the read loop.
* Per transaction it looks up:
  * xref by card, for the account ID
  * the type description
  * the category description

  Any lookup miss (status 23) abends the job.
* Output structure:
  * headers on the first line and after every 20 lines
  * one detail line per transaction
  * an account total when the card changes
  * a page total at each page break
  * a grand total, which is the sum of the page totals
* At EOF, the last `TRAN-AMT` is added again before the final page and grand
  totals, and no final account total is written (TEST_STRATEGY.md §2.4).

Reconciliation checks:

| # | Check |
|---|---|
| R1 | `count(BKUP(+1))` = `count(TRANSACT)`. `count(DALY(+1))` = TRANSACT rows with a proc date in range. |
| R2 | DALY(+1) is sorted by card number, positionally |
| R3 | Detail lines = `count(DALY)`. Each detail line's account, type and category descriptions = the lookups. |
| R4 | Sum of detail amounts = sum(DALY `TRAN-AMT`). The grand total = that sum plus the last record's amount (the legacy double count), unless waived. |
| R5 | Each account total = sum of the detail amounts for that card group (except the last group) |
| R6 | Every DALY `TRAN-CARD-NUM` is in xref and every (type, cat) is in trancatg (`check_ref`), so the job cannot abend |
| R7 | One new generation each for BKUP, DALY and TRANREPT |

### TRANBKP - REPROC + IDCAMS (back up and reset the transaction master)

| Item | Detail |
|---|---|
| Steps | STEP05R REPROC: `TRANSACT.VSAM.KSDS` -> `TRANSACT.BKUP(+1)` (FB 350). STEP05 deletes the KSDS and `TRANSACT.VSAM.AIX` (`IF MAXCC LE 08`). STEP10 (`COND=(4,LT)`) redefines an empty KSDS (`KEYS(16 0)`, 350). |
| Reconciliation | `count(BKUP(+1))` = KSDS count before the run. The BKUP amount sum = KSDS sum before. The KSDS count after = 0. The AIX is not rebuilt here; TRANIDX rebuilds it. Confirm the AIX/PATH exists before CICS reopens TRANSACT. |
| Rules | The daily chain is CLOSEFIL -> TRANBKP -> WAITSTEP -> OPENFIL. COMBTRAN later reloads from BKUP(0) + SYSTRAN(0). |

### DALYREJS - GDG base for POSTTRAN rejects

| Item | Detail |
|---|---|
| Steps | IDCAMS `DEFINE GENERATIONDATAGROUP NAME(DALYREJS) LIMIT(5) SCRATCH` |
| Inputs / Outputs | None / catalog entry `DALYREJS` |
| Reconciliation | The GDG base exists before POSTTRAN runs (otherwise `DALYREJS(+1)` allocation fails). Generations <= 5, and the oldest is scratched. |
| Rules | DALYREJS only defines where the rejects go. The rejects themselves are captured by CBTRN02C (reasons 100-103, 350-byte record plus 80-byte trailer, LRECL 430). |

### CBEXPORT - IDCAMS + CBEXPORT (multi-record export)

| Item | Detail |
|---|---|
| Steps | STEP01 deletes and defines `EXPORT.DATA` (KSDS, `KEYS(4 28)`, `RECORDSIZE(500 500)`). STEP02 CBEXPORT. |
| Inputs | `CUSTDATA`, `ACCTDATA`, `CARDXREF`, `TRANSACT` and `CARDDATA` KSDS, read sequentially |
| Output | `EXPORT.DATA` (CVEXPORT, 500 bytes) |

Business rules:

* Records are written in this order: customers `C`, accounts `A`, xrefs `X`,
  transactions `T`, cards `D`.
* Every record gets the same run timestamp, an `EXPORT-SEQUENCE-NUM` (COMP,
  +1 per record), branch `0001` and region `NORTH`.
* Some fields change representation:
  * COMP: `EXP-CUST-ID`, `EXP-XREF-ACCT-ID`, `EXP-CARD-ACCT-ID`,
    `EXP-CARD-CVV-CD`, `EXP-TRAN-MERCHANT-ID`, `EXP-ACCT-CURR-CYC-DEBIT`
  * COMP-3: `EXP-ACCT-CURR-BAL`, `EXP-ACCT-CASH-CREDIT-LIMIT`,
    `EXP-TRAN-AMT`, `EXP-CUST-FICO-CREDIT-SCORE`

Reconciliation checks:

| # | Check |
|---|---|
| E1 | Count per type = source count (seed: C 50, A 50, X 50, D 50, T = TRANSACT count). Total = sum of the type counts = SYSOUT totals. |
| E2 | Sequence numbers run 1..N with no gaps |
| E3 | Amounts are conserved across the packed and binary conversions: sum(`EXP-ACCT-CURR-BAL`) = sum(`ACCT-CURR-BAL`), and sum(`EXP-TRAN-AMT`) = sum(`TRAN-AMT`) |
| E4 | Contract: the KSDS key `KEYS(4 28)` starts 1 byte after `EXPORT-SEQUENCE-NUM` (offset 27 in CVEXPORT). Key uniqueness therefore relies on bytes 2-4 of the sequence number plus the first byte of the branch ID. Verify this before relying on the key. |

### CBIMPORT - CBIMPORT (split the export back into files)

| Item | Detail |
|---|---|
| DDs | `EXPFILE` = `EXPORT.DATA` (sequential input). Outputs: `CUSTOUT` = `CUSTDATA.IMPORT` (FB 500), `ACCTOUT` = `ACCTDATA.IMPORT` (300), `XREFOUT` = `CARDXREF.IMPORT` (50), `TRNXOUT` = `TRANSACT.IMPORT` (350), `ERROUT` = `IMPORT.ERRORS` (132). |
| Rules | Records route by `EXPORT-REC-TYPE`: C -> customers, A -> accounts, X -> xref, T -> transactions, D -> cards (`CARDOUT`). Unknown types go to the error file. `3000-VALIDATE-IMPORT` is a stub that always reports "No validation errors". |
| JCL gap | CBIMPORT also opens `CARDOUT`, but `CBIMPORT.jcl` has no `CARDOUT` DD. The OPEN would fail and the program would abend. Add the DD (FB 150) before running. |

Reconciliation checks:

| # | Check |
|---|---|
| M1 | Total read = sum of the imported counts + errors. Per type, imported = exported (from E1). |
| M2 | Round trip: `cli.py diff` of each `*.IMPORT` against the original seed or golden file shows 0 mismatches (keyed). This proves the COMP and COMP-3 conversions lose nothing. |
| M3 | Errors = unknown record type count (expected 0) |

---

## 3. Utility / infrastructure jobs

| Job | What it does (steps / program) | Inputs -> Outputs | Reconciliation checks | Rules / notes |
|---|---|---|---|---|
| **DEFGDGB** | IDCAMS defines GDG bases `TRANSACT.BKUP`, `TRANSACT.DALY`, `TRANREPT`, `TCATBALF.BKUP`, `SYSTRAN` and `TRANSACT.COMBINED`, each `LIMIT(5) SCRATCH`. `IF LASTCC=12 THEN SET MAXCC=0` tolerates an existing base. | catalog only | All 6 bases exist (LISTCAT). Generation count <= 5 for each after any run. | Must run before TRANBKP, TRANREPT, PRTCATBL, INTCALC and COMBTRAN. |
| **DEFGDGD** | STEP10, 30 and 50 define GDGs `TRANTYPE.BKUP`, `TRANCATG.PS.BKUP` and `DISCGRP.BKUP` (`LIMIT(5) SCRATCH`). STEP20, 40 and 60 use IEBGENER to copy `TRANTYPE.PS`, `TRANCATG.PS` and `DISCGRP.PS` into a new (+1) generation. | PS files -> backup generations (FB 60 / 60 / 50) | Backup count = PS count (7 / 18 / 51). Byte-identical copy (`cli.py diff`, 0 mismatches). Steps 20 and 40 are `COND=(0,NE)`. STEP50 runs regardless of the earlier result. | Supports the optional Db2 transaction-type feature (README "Defines GDG Bases added for Db2"). |
| **OPENFIL** | SDSF `/F CICSAWSA,'CEMT SET FIL(...) OPE'` for TRANSACT, CCXREF, ACCTDAT, CXACAIX and USRSEC | - | `CEMT INQ FIL` shows the 5 files open and enabled | Ends every batch window. CARDDAT and CUSTDAT are reopened by their own load jobs, not here. |
| **CLOSEFIL** | SDSF `CEMT SET FIL(...) CLO` for the same 5 files | - | All 5 closed before the batch jobs that update them start (POSTTRAN, INTCALC, TRANBKP, COMBTRAN, DISCGRP) | Starts every scheduler chain. |
| **TRANIDX** | STEP20 defines AIX `TRANSACT.VSAM.AIX` (`KEYS(26 304)`, `NONUNIQUEKEY`, `UPGRADE`). STEP25 PATH. STEP30 BLDINDEX. | `TRANSACT.VSAM.KSDS` -> AIX + PATH | BLDINDEX count = KSDS count. The AIX key is `TRAN-PROC-TS` (offset 304, 26 bytes), and the contract test asserts that offset. | Needed after TRANBKP or COMBTRAN recreate the KSDS without an AIX. |
| **ESDSRRDS** | PREDEL deletes `ESDSRRDS.PS`. STEP01 IEBGENER writes the 10 in-stream users (same data as DUSRSECJ). STEP02 defines `USRSEC.VSAM.ESDS` (`NONINDEXED`). STEP03 REPRO. STEP04 defines `USRSEC.VSAM.RRDS` (`NUMBERED`). STEP05 REPRO. | in-stream -> PS (FB 80) -> ESDS and RRDS | 10 records in each target. ESDS order = input order. RRDS relative record numbers 1-10 follow input order. Content = USRSEC KSDS content. | Demonstrates ESDS/RRDS dataset types. It has no business logic. |
| **READACCT** | PREDEL deletes 3 outputs. STEP05 runs CBACT01C, which reads `ACCTDATA.VSAM.KSDS` sequentially. | -> `ACCTDATA.PSCOMP` (FB 107: account fields, `CURR-CYC-DEBIT` as COMP-3, reissue date reformatted by `COBDATFT`, no ZIP), `ACCTDATA.ARRYPS` (FB 110: OCCURS 5 balance/debit array), `ACCTDATA.VBPS` (VB 84: two records per account, a 12-byte ID+status and a 39-byte ID+balance+limit+reissue year) | PSCOMP count = ARRYPS count = account count (50). VBPS count = 2 x 50 = 100. `OUT-ACCT-CURR-BAL` sum = 12269.00. | Hard-coded test values: if `ACCT-CURR-CYC-DEBIT = 0`, PSCOMP gets 2525.00. The array gets constants 1005.00, 1525.00, -1025.00 and -2500.00. These are format demos, not business outputs; compare them exactly as golden values. |
| **READCARD** | CBACT02C reads `CARDDATA.VSAM.KSDS` sequentially and DISPLAYs each record | KSDS -> SYSOUT | SYSOUT record lines = card count (50) | Diagnostic dump |
| **READCUST** | CBCUS01C reads `CUSTDATA.VSAM.KSDS` sequentially and DISPLAYs each record | KSDS -> SYSOUT | SYSOUT lines = 50 | `NOTIFY=&SYUID` is a typo for `&SYSUID` |
| **READXREF** | CBACT03C reads `CARDXREF.VSAM.KSDS` sequentially and DISPLAYs each record | KSDS -> SYSOUT | SYSOUT lines = 50 | Diagnostic dump |
| **PRTCATBL** | DELDEF IEFBR14 deletes `TCATBALF.REPT`. STEP05R REPROC copies `TCATBALF.VSAM.KSDS` -> `TCATBALF.BKUP(+1)` (FB 50). STEP10R SORT by (acct, type, cd) with `OUTREC` acct, type, cd and `TRAN-CAT-BAL` `EDIT=(TTTTTTTTT.TT)`, then 9X. | -> `TCATBALF.BKUP(+1)`, `TCATBALF.REPT` (FB 40) | BKUP count = REPT count = TCATBAL count (50). Sum of printed balances = sum(`TRAN-CAT-BAL`) (seed 0.00). Sorted by key. | The OUTREC builds 41 bytes (11+1+2+1+4+1+12+9) but LRECL is 40, so check that SORT accepts the truncation. The EDIT mask has no sign, so negative balances print unsigned; check this when balances can be negative after POSTTRAN. |
| **REPTFILE** | IDCAMS defines GDG `TRANREPT` with `LIMIT(10)` and no SCRATCH | catalog only | Base exists | Conflicts with DEFGDGB's `TRANREPT LIMIT(5) SCRATCH`: whichever runs first wins. Pin the expected LIMIT in the GDG count checks. |
| **FTPJCL** | z/OS FTP client: `ASCII`, `cd /ftpfolder`, `PUT 'AWS.M2.CARDEMO.FTP.TEST' welcome.txt` | `AWS.M2.CARDEMO.FTP.TEST` -> remote `welcome.txt` | Remote file line count and bytes = source (after ASCII conversion). FTP reply 226. | The host, user and password are plaintext in SYSIN, which is a security finding. Move them to a secured NETRC before any migration test. Note the `CARDEMO` spelling of the HLQ. |
| **INTRDRJ1** | IDCAMS `REPRO IFILE(IN) OFILE(OUT)` copies `FTP.TEST` -> `FTP.TEST.BKUP`. STEP01 IEBGENER copies `CARDDEMO.JCL(INTRDRJ2)` to `SYSOUT=(A,INTRDR)`, which submits INTRDRJ2. | FTP.TEST -> FTP.TEST.BKUP, plus a submitted job | BKUP count = source count. INTRDRJ2 appears in JES and ends with RC 0. | Demonstrates the internal reader |
| **INTRDRJ2** | IDCAMS REPRO `FTP.TEST.BKUP` -> `FTP.TEST.BKUP.INTRDR` | BKUP -> BKUP.INTRDR | Target count = source count | Submitted by INTRDRJ1 |
| **TXT2PDF1** | IKJEFT1B runs the REXX `%TXT2PDF` on `STATEMNT.PS` | `STATEMNT.PS` -> `STATEMNT.PS.PDF` | The PDF exists, and its page and line count matches the STATEMNT.PS line count (50 statements). Extracted text equals the statement lines after trimming. | Runs after CREASTMT. The Java equivalent should render the same text. |
| **WAITSTEP** | COBSWAIT `ACCEPT`s `00003600` from SYSIN and calls `MVSWAIT` | - | Elapsed time is about 36 s (3600 centiseconds) and RC is 0 | Scheduler spacing between CLOSEFIL/OPENFIL steps. There is nothing to reconcile, and Java needs no equivalent. |
| **CBADMCDJ** | DFHCSDUP with `CSD(READWRITE)` defines CICS group `CARDDEMO`: `LIBRARY(COM2DOLL)`, mapsets, programs and transactions | -> `OEM.CICSTS.DFHCSD` | Every `DEFINE PROGRAM` has a source in `app/cbl`, and every `DEFINE MAPSET` exists in `app/bms`. Today this fails: see notes. | Many definitions are stale. `COACT00C`, `COACTDEC`, `COTRNVWC`, `COTRNVDC`, `COTRNATC`, `COADM00C` and `COTSTP1C`-`4C` have no source. The mapset names (`COSGN00M`, `COACT00S`, ...) do not match the BMS members (`COSGN00`, `COACTUP`, ...). Some definitions are duplicated. `TRANSID(CCAD)` disagrees with `TRANSACTION(CCDM)`. Use `app/csd/CARDDEMO.CSD` as the authoritative resource list for online contract tests. |
| **DEFCUST** | STEP05 deletes `AWS.CCDA.CUSTDATA.CLUSTER`. A second step, also named STEP05, defines `AWS.CUSTDATA.CLUSTER` (`KEYS(10 0)`, 500). | catalog only | - | Legacy and inconsistent: the deleted name differs from the defined name, the key length 10 does not match `CUST-ID 9(9)`, and the step names are duplicated. CUSTFILE is the real customer load. Exclude DEFCUST from migration scope. |

---

## 4. Cross-job invariants (run after every chain)

1. **Account balance conservation.** For each account, `ACCT-CURR-BAL(after)`
   = `ACCT-CURR-BAL(before)` + posted POSTTRAN amounts + INTCALC interest.
2. **Category balance conservation.** sum(`TRAN-CAT-BAL`) after POSTTRAN =
   before + sum of posted amounts. INTCALC does not change TCATBAL.
3. **Transaction master.** After COMBTRAN, `count(TRANSACT)` =
   `count(BKUP(0))` + `count(SYSTRAN(0))`, and `TRAN-ID` is unique.
4. **Referential integrity** holds on every master after every job, using the
   seed check set from `run_seed_checks`: xref -> acct and cust; card -> xref
   and acct; transaction -> xref, trantype and trancatg; tcatbal -> acct and
   trancatg; discgrp -> trancatg.
5. **GDG generations.** Each base holds min(runs, LIMIT) generations, and
   `(0)` refers to the generation produced by the expected upstream job.

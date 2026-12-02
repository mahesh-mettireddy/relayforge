# evals

Independent expected outcomes for RelayForge evaluation (EVAL-01, EVAL-04, EVAL-37). Everything here is synthetic.

```
evals/
  financial-reconciliation/
    manifest.json       dataset id, version, designation, provenance, catalogue
    thresholds.json     declared thresholds. A null value is undefined and blocks the run (OI-01, OI-08)
    dev/                development cases (database split TRAIN_DEV)
    holdout/            independently written variants (database split HOLDOUT)
  tools/oracle.py       independent two-pointer oracle for the whole example files
```

Image build contexts exclude `evals/` (EVALUATION_SPEC 4). Holdout cases are loaded into the database only, where
the restrictive row policy hides them from `rf_api` and `rf_worker` (DATA-RLS-07).

## Business rules the expected outcomes come from

Sources: `docs/EVALUATION_SPEC.md` sections 5 and 14, `examples/financial-reconciliation/README.md`.

1. Records are matched on `trade_ref`. The settlement file is one side, the ledger the other.
2. Amounts are exact decimals. `10.0` equals `10.00`. The default tolerance is exact equality (EVAL-08). A declared
   tolerance means `|settlement - ledger| <= tolerance` is a match.
3. Different currencies are a currency mismatch. They are not converted and their amounts are not compared.
4. A key present on one side only is missing on the other side. A missing record is never invented.
5. A key that occurs more than once on a side is a duplicate. It is flagged and its records are not compared.
6. The unmatched list holds every key that is not matched. The reported unmatched count equals its length.
7. The difference of an amount mismatch is `settlement - ledger`. The total difference is the exact sum.
8. A malformed file is rejected as a whole with a typed failure. No partial result is produced.
9. A shadow input that changed (different snapshot checksum, a record that arrived after the snapshot, a revision
   that advanced) or that could not be read makes the case INCONCLUSIVE. It never passes (EVAL-10).

The legacy baseline does not check currency (documented limitation). The expected outcomes follow the rules above,
so a currency mismatch is expected even though the baseline reports the record as matched.

## Case format

`case_id`, `category` (EVAL-C01..C12), `split`, `adversarial`, `executor` (`SHADOW` or `EXTERNAL`), `eligible`,
`expected_outcome_class`, `tolerance`, `snapshot` (frozen inputs as CSV text, optional `live_ledger_csv`,
`fault`, `baseline_settlement_csv`, `baseline_output`), `expected` and `expected_reason_codes`.
A case is not eligible only when declared so here, before the run, with a reason. Cases that expect INCONCLUSIVE are
not eligible for business correctness and are counted by `expected_inconclusive_detection`.

`EXTERNAL` cases (C07, C08, C09, C12) need policy, model or approval components. They are present in both splits, are
reported as skipped and never counted as passes. The T06, T07, T09 and T04 suites cover them.

## Reviewer note

EVAL-04 requires a reviewer who did not implement the code under test. The manifest records that no reviewer is
registered yet. Until one is recorded, evidence runs are labelled with that limitation.

# SPK-04 result: Presidio and spaCy model

Status: written, **not yet verified in CI**. Nothing below is a measured result.

## What ran locally
- `py_compile` on the spike modules: passes.
- `build_analyzer()` with spaCy absent raises `PrivacyFilterError` (fail closed). Presidio, spaCy and
  the model are not installed on the dev host, so no analysis ran.

## What stays unverified until the `spk-04-presidio` workflow runs
- Recall per entity type on the canary set (`canaries.py`) with `en_core_web_sm`. The workflow writes
  `spk04-report.json` to the job summary and the `spk04-evidence` artifact.
- Asserted: recall 1.0 and no surviving canary after masking for EMAIL_ADDRESS, CREDIT_CARD, IBAN_CODE.
  PERSON, PHONE_NUMBER, US_SSN, IP_ADDRESS and URL are reported only. Thresholds are an open owner
  decision (EVALUATION_SPEC OI-01). If `sm` recall on PERSON is poor, ADR-18 allows `md` only if RAM allows.
- False positives on a small benign set are reported, not asserted. The set is too small for a rate.
- The pinned versions (presidio 2.2.358, spacy 3.8.7, en_core_web_sm 3.8.0 wheel URL) were not
  installed locally. If the pins or the wheel URL are wrong, the first CI run will show it.
- That Presidio's spaCy engine does not download the model is guarded by a pre-check
  (`require_model`) and a test that patches `spacy.cli.download` to fail. Whether Presidio 2.2.358
  also behaves this way with the model absent is confirmed only by the CI step that uninstalls the model.

## Fail-closed behaviour tested
- Model absent: `ModelAbsentError`, no download attempted (test plus the CI uninstall step).
- Injected analyzer error: `PrivacyFilterError` from `detect` and `mask`; no unfiltered text is returned.
- Only the chosen model is installed (ADR-18 step 5 analogue).

## Not covered
Worker memory, startup time, and workflow-task latency under Presidio load (SPK-02, SPK-08).

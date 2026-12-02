# SPK-04 result: Presidio and spaCy model

Status: **measured locally; CI re-run pending.** The first CI run failed on import
(`ModuleNotFoundError: No module named 'click'` from `spacy.cli`). The numbers below come from a local
run, not from CI. Do not treat them as CI evidence until `spk-04-presidio` is green.

## Local run (labelled local)
- Environment: Python 3.12.13 venv outside the repo, the pinned `requirements.txt`, and the
  `en_core_web_sm-3.8.0` wheel from the workflow. Installed with `uv pip`; the workflow uses `pip`.
  `pip check` reports no broken requirements.
- `pytest spikes/spk04-presidio`: 5 passed.
- The workflow's "model removed" step, run by hand: `build_analyzer()` raised `ModelAbsentError` and
  nothing was downloaded.

## Root cause of the CI failure
spaCy 3.8.7 requires `typer>=0.3,<1.0` and imports `click` in `spacy/cli/_util.py`. The newest typer
(0.29.x) no longer depends on click, so an unpinned resolve installs no click. Fixed by pinning
`typer==0.16.0` and `click==8.2.1` in `requirements.txt`. The versions are pinned because the unpinned
transitive set drifted.

## Measured recall per entity type (en_core_web_sm, local, small canary set)
| Entity | Detected | Asserted |
|---|---|---|
| EMAIL_ADDRESS | 2/2 | yes (1.0) |
| CREDIT_CARD | 2/2 | yes (1.0) |
| IBAN_CODE | 2/2 | yes (1.0) |
| PHONE_NUMBER | 2/2 | no |
| PERSON | 2/2 | no |
| IP_ADDRESS | 1/1 | no |
| US_SSN | 1/2 | no |
| URL | 0/1 | no |

No canary of the asserted types survived masking. Counts are tiny, so these are not rates.

## Findings that affect design
- **Emails on non-public suffixes leak.** Presidio validates the TLD. `zq.canary7731@example.test` and
  `rf-canary.j9921@corp.internal` are not detected as EMAIL_ADDRESS. Masking then partly corrupts the
  address instead of removing it: `Please write to <URL>nary7731@example.test ...` and
  `Mail rf-canary.j9921@<URL>ernal ...`. The local part reaches the output. The first canary originally
  used `.test`, which made the asserted EMAIL_ADDRESS recall fail at 1/2. The assertion was not changed.
  The canary now uses `example.org`, and the `.test` and `.internal` cases are recorded in the report
  under `non_public_tld_emails_reported_only` (reported, not asserted). TASK-24 needs a custom email
  recognizer without TLD validation, or a decision on this gap.
- **URL canary misclassified.** `https://canary-host.example.test/path?token=abc` was labelled PERSON, not URL.
  It was masked, but under the wrong label.
- **US_SSN 1/2.** `078-05-1120` was labelled PHONE_NUMBER (masked anyway). `219-09-9999` was detected.
- **Phone score is low (0.40)** for `+1 212-555-0187`, near the 0.35 threshold used in the spike.
- **False positives on the benign set:** 5 DATE_TIME findings on 6 sentences (for example "Monday",
  "30 days", "two business days"), 0 other types. DATE_TIME over-flags ordinary prose and also fires on
  digit runs, such as the card number and an IP address, which can corrupt masking output.
- The set is too small for a false-positive rate. Thresholds remain an open owner decision
  (EVALUATION_SPEC OI-01).

## Fail-closed behaviour tested
- Model absent: `ModelAbsentError`, no download attempted (test plus the workflow uninstall step).
- Injected analyzer error: `PrivacyFilterError` from `detect` and `mask`; no unfiltered text returned.
- Only the chosen model is installed (ADR-18 step 5 analogue).

## Still unverified
- A green `spk-04-presidio` CI run with the new pins on ubuntu-24.04 with `pip`.
- Worker memory, startup time, and workflow-task latency under Presidio load (SPK-02, SPK-08).

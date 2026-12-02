"""Ownership, tier and acceptance-test defaults for requirement rows that do not declare them.

Rules apply only when the source row has no value. A value taken from here is shown with the suffix
"(derived)" so a reader can tell it from a value written in the design documents. Rules are matched
in order. `tests` use the T-IDs of H section 14 as defined in docs/TEST_STRATEGY.md.
"""
import re

# (regex on ID, task ids, tier or None, fallback tests or None)
RULES = [
    (r"^INV-01$", "TASK-26", "L1", "T04, T07"),
    (r"^INV-02$", "TASK-33", "L1", "T05"),
    (r"^INV-03$", "TASK-18", "L1", "T05, T06"),
    (r"^INV-04$", "TASK-31", "L1", "T07, T09"),
    (r"^INV-05$", "TASK-24, TASK-25", "L1", "T08"),
    (r"^INV-06$", "TASK-25", "L1", "T10, T14"),
    (r"^INV-07$", "TASK-18, TASK-46", "L1", "T25"),
    (r"^INV-08$", "TASK-18", "L1", "T10, T11"),
    (r"^INV-09$", "TASK-32", "L2", "T09"),
    (r"^INV-10$", "TASK-32", "L2", "T09, T10"),
    (r"^INV-11$", "TASK-22", "L1", "T22"),
    (r"^INV-12$", "TASK-35", "L2", "T12"),
    (r"^INV-13$", "TASK-34", "L2", "T12"),
    (r"^INV-14$", "TASK-27", "L1", "T16"),
    (r"^INV-15$", "TASK-37", "L2", "T17"),
    (r"^INV-16$", "TASK-33", "L1", "T14, T15"),
    (r"^INV-17$", "TASK-33", "L1", "T19"),
    (r"^INV-18$", "TASK-18, TASK-56", "L1", "T06"),
    (r"^INV-19$", "TASK-40", "L2", "T22"),
    (r"^INV-20$", "TASK-14", "L1", "T02"),
    (r"^PRD-NG-", "TASK-51", "L3", "T02, T28"),       # non-goals are checked by release review
    (r"^PRD-", "TASK-51", "L3", "T26"),
    (r"^TRD-", "TASK-13", "L1", "T26"),
    (r"^TS-", "TASK-14", "L1", "T01"),
    (r"^STM-R-", "TASK-33", "L1", "T05, T14"),
    (r"^STM-A-", "TASK-34", "L2", "T12"),
    (r"^STM-P-", "TASK-32", "L2", "T09"),
    (r"^STM-C-|^STM-H-", "TASK-23", "L1", "T21"),
    (r"^STM-V-", "TASK-37", "L2", "T17"),
    (r"^STM-D-", "TASK-21", "L1", "T15"),
    (r"^STM-G-", "TASK-33", "L1", "T05"),
    (r"^STM-X-", "TASK-33", "L1", "T14"),
    (r"^OBX-", "TASK-21", "L1", "T15"),
    (r"^DSP-", "TASK-34", "L2", "T12, T13"),
    (r"^REC-W-", "TASK-33", "L1", "T05"),
    (r"^REC-", "TASK-35", "L2", "T12"),
    (r"^DATA-", "TASK-18", None, "T06"),
    (r"^PORT-", "TASK-17", "L1", "T01"),
    (r"^API-G-", "TASK-26", "L1", "T04, T07"),
    (r"^API-P-", "TASK-25", "L1", "T04"),
    (r"^API-S-", "TASK-20", "L1", "T20"),
    (r"^API-C-", "TASK-20", "L1", "T11, T22"),
    (r"^API-0(0|1|2|3)\d$", "TASK-20", "L1", "T11"),
    (r"^API-\d+$", "TASK-20", None, "T22"),
    (r"^CTX-", "TASK-25", "L1", "T08, T10"),
    (r"^HAR-", "TASK-33", None, "T04"),
    (r"^SEC-", "TASK-19", None, "T22"),
    (r"^EVAL-", "TASK-28", None, "T23"),
    (r"^UI-", "TASK-29", None, "T27"),
    (r"^RF-", "TASK-20", None, "T11"),
    (r"^NFR-|^OBS-|^RET-", "TASK-45", None, "T24"),
    (r"^DEP-", "TASK-50", None, "T26"),
]
# Overrides for rows whose natural owner differs from the prefix default.
OWNER_OVERRIDES = {
    "API-016": ("TASK-23", "L1"),
}


def derive(row_id: str, tier: str, tests: str):
    task, dtier, dtests = "unassigned", None, None
    for pat, tk, tr, ts in RULES:
        if re.search(pat, row_id):
            task, dtier, dtests = tk, tr, ts
            break
    if row_id in OWNER_OVERRIDES:
        task, dtier = OWNER_OVERRIDES[row_id]
    if tier == "unassigned" and dtier:
        tier = dtier + " (derived)"
    if tests == "none declared" and dtests:
        tests = dtests + " (derived)"
    return task, tier, tests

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
    (r"^RF-01", "TASK-22, TASK-23", None, "T21"),
    (r"^RF-02", "TASK-43", None, "T27"),
    (r"^RF-03", "TASK-27", None, "T16"),
    (r"^RF-04", "TASK-37", None, "T17"),
    (r"^RF-05", "TASK-20, TASK-33", None, "T11, T14"),
    (r"^RF-06", "TASK-32", None, "T09"),
    (r"^RF-07", "TASK-34, TASK-35", None, "T12"),
    (r"^RF-08", "TASK-28", None, "T23"),
    (r"^RF-09", "TASK-19", None, "T22"),
    (r"^RF-", "TASK-20", None, "T11"),
    (r"^OBS-", "TASK-45", None, "T22"),
    (r"^RET-", "TASK-46", None, "T25"),
    (r"^NFR-", "TASK-48", None, "T24"),
    (r"^DEP-", "TASK-50", None, "T26"),
]
# Overrides for rows whose natural owner differs from the prefix default.
OWNER_OVERRIDES = {
    "API-016": ("TASK-23", "L1"),
}


SEC_RANGES = [  # (low, high, task, fallback tests). Ranges follow the section order of docs/SECURITY.md
    (1, 10, "TASK-19", "T22"), (90, 90, "TASK-19", "T22"),
    (11, 14, "TASK-18", "T06"), (15, 18, "TASK-31", "T06, T09"),
    (19, 25, "TASK-31", "T07, T09"),
    (26, 32, "TASK-32", "T09"),
    (33, 43, "TASK-24", "T08"),
    (44, 45, "TASK-26", "T21"), (46, 46, "TASK-22", "T22"), (47, 49, "TASK-16", "T26"),
    (89, 89, "TASK-16", "T21"), (91, 91, "TASK-26", "T22"), (92, 92, "TASK-16", "T26"),
    (95, 95, "TASK-18", "T06"), (96, 96, "TASK-21", "T21"), (97, 97, "TASK-16", "T22"),
    (50, 54, "TASK-22", "T22"), (93, 94, "TASK-22", "T22"),
    (55, 60, "TASK-58", "T22"),
    (61, 65, "TASK-40", "T22"),
    (66, 73, "TASK-49", "T28"),
    (74, 78, "TASK-41", "T09"),
    (79, 85, "TASK-22", "T21"),
    (86, 86, "TASK-44", "T22"),
    (87, 87, "TASK-33", "T19"),
    (88, 88, "TASK-28", "T23"),
]
UI_KEYWORDS = [  # (keyword in the requirement text, task). First match wins. Falls back to the app shell
    ("context inspector", "TASK-57"), ("approval", "TASK-38"), ("mission control", "TASK-38"),
    ("run explorer", "TASK-38"), ("evaluation lab", "TASK-43"), ("workflow studio", "TASK-43"),
    ("governance", "TASK-43"), ("agent profile", "TASK-43"), ("operations", "TASK-43"),
    ("settings", "TASK-43"), ("documentation", "TASK-43"), ("forge registry", "TASK-29"),
    ("overview", "TASK-29"),
]
EVAL_KEYWORDS = [
    ("activation", "TASK-37"), ("shadow", "TASK-27"), ("holdout", "TASK-28"), ("grader", "TASK-28"),
    ("feedback", "TASK-28"), ("report", "TASK-28"),
]


def informational(row_id: str) -> str:
    """Kind of entry: executable requirement, architectural constraint or informational statement."""
    if row_id.startswith("PRD-NG") or row_id.startswith("PRD-"):
        return "informational"
    if row_id.startswith(("TRD-", "TS-", "DEP-", "PORT-", "INV-")):
        return "constraint"
    return "executable"


def derive(row_id: str, tier: str, tests: str, text: str = ""):
    task, dtier, dtests = "unassigned", None, None
    m = re.match(r"^SEC-(\d+)$", row_id)
    if m:
        n = int(m.group(1))
        for lo, hi, tk, ts in SEC_RANGES:
            if lo <= n <= hi:
                task, dtests = tk, ts
                break
        return _finish(row_id, tier, tests, task, None, dtests)
    low = text.lower()
    if row_id.startswith("UI-"):
        task = next((tk for kw, tk in UI_KEYWORDS if kw in low), "TASK-29")
        return _finish(row_id, tier, tests, task, None, "T27")
    if row_id.startswith("EVAL-"):
        task = next((tk for kw, tk in EVAL_KEYWORDS if kw in low), "TASK-28")
        return _finish(row_id, tier, tests, task, None, "T23")
    for pat, tk, tr, ts in RULES:
        if re.search(pat, row_id):
            task, dtier, dtests = tk, tr, ts
            break
    return _finish(row_id, tier, tests, task, dtier, dtests)


def _finish(row_id: str, tier: str, tests: str, task: str, dtier, dtests):
    if row_id in OWNER_OVERRIDES:
        task, dtier = OWNER_OVERRIDES[row_id]
    if tier == "unassigned" and dtier:
        tier = dtier + " (derived)"
    if tests == "none declared" and dtests:
        tests = dtests + " (derived)"
    return task, tier, tests

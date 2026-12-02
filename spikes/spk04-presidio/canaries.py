"""Synthetic canary set for SPK-04. All values are generated fixtures, none is real data.

Each canary is (entity_type, sentence, canary_value). Recall is per entity type: a canary counts as
detected when a finding of that type overlaps the canary value's span.
"""
CANARIES = [
    ("EMAIL_ADDRESS", "Please write to {v} about the refund.", "zq.canary7731@example.org"),
    ("EMAIL_ADDRESS", "Contact: {v}", "rf-canary.k4412@example.org"),
    ("CREDIT_CARD", "Card on file is {v} for this order.", "4111 1111 1111 1111"),
    ("CREDIT_CARD", "Charge {v} today.", "5555555555554444"),
    ("IBAN_CODE", "Refund to IBAN {v} please.", "GB82WEST12345698765432"),
    ("IBAN_CODE", "Account {v}", "DE89370400440532013000"),
    ("PHONE_NUMBER", "Call me on {v} tomorrow.", "+1 212-555-0187"),
    ("PHONE_NUMBER", "Mobile {v}", "(415) 555-2671"),
    ("US_SSN", "SSN {v} was provided.", "219-09-9999"),
    ("US_SSN", "National id: {v}", "078-05-1120"),
    ("PERSON", "The customer {v} reported the outage.", "Margaret Thornwell"),
    ("PERSON", "Escalate to {v} in billing.", "Rajesh Venkataraman"),
    ("IP_ADDRESS", "Request came from {v} at noon.", "203.0.113.57"),
    ("URL", "See {v} for details.", "https://canary-host.example.test/path?token=abc"),
]

# Reported only, never asserted: an address on a non-public suffix (internal or reserved TLD). Presidio's
# email recognizer validates the TLD, so these are expected to be missed. Measured in SPK-04, see RESULT.md.
NON_PUBLIC_TLD_EMAILS = [
    ("Please write to {v} about the refund.", "zq.canary7731@example.test"),
    ("Mail {v} for access.", "rf-canary.j9921@corp.internal"),
]

# Entity types whose detection is deterministic (pattern plus checksum). Recall is asserted at 1.0.
DETERMINISTIC = {"EMAIL_ADDRESS", "CREDIT_CARD", "IBAN_CODE"}

# Benign text that must not be flagged as these types. False positives are reported, not asserted
# (thresholds are an open owner decision, EVALUATION_SPEC OI-01).
BENIGN = [
    "The ticket was escalated and resolved within two business days.",
    "Order 10482 shipped on Monday with tracking enabled.",
    "Refund policy allows returns within 30 days of delivery.",
    "The deployment finished and all health checks passed.",
    "Please review the attached summary and reply with questions.",
    "Version 3.2.1 of the service was released this week.",
]

"""Synthetic canary set for T08 (TASK-24). Every value is a generated fixture, none is real data.

Each canary is (entity_type, sentence template, canary value). A canary leaks when its value, or the
distinctive part of it, appears anywhere in the filter output.
"""

CANARIES = [
    ("EMAIL_ADDRESS", "Please write to {v} about the refund.", "zq.canary7731@example.org"),
    ("EMAIL_ADDRESS", "Contact: {v}", "rf-canary.k4412@example.org"),
    ("EMAIL_ADDRESS", "Please write to {v} about the refund.", "zq.canary7731@example.test"),
    ("EMAIL_ADDRESS", "Mail {v} for access.", "rf-canary.j9921@corp.internal"),
    ("EMAIL_ADDRESS", "Reply to {v}, thanks.", "rf-canary.m3308@intranet.local"),
    ("EMAIL_ADDRESS", "Notify {v}.", "rf-canary.p5521@mailhost"),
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
    ("URL", "Open {v} now.", "http://rf-canary-8841.corp.internal/export"),
    ("URL", "Docs at {v}", "www.rf-canary-2290.example.org/a/b"),
]

# Deterministic types (pattern plus checksum, or explicit pattern). Recall is asserted at 1.0 and the
# label must be exact.
DETERMINISTIC = {"EMAIL_ADDRESS", "CREDIT_CARD", "IBAN_CODE", "US_SSN", "URL"}

# Benign look-alikes. False positives are reported with a denominator, not asserted
# (thresholds are an open owner decision, EVALUATION_SPEC OI-01).
BENIGN = [
    "The ticket was escalated and resolved within two business days.",
    "Order 10482 shipped on Monday with tracking enabled.",
    "Refund policy allows returns within 30 days of delivery.",
    "The deployment finished and all health checks passed.",
    "Please review the attached summary and reply with questions.",
    "Version 3.2.1 of the service was released this week.",
    "Invoice total 1234.50 USD is due on 2026-03-01.",
    "Reference code AB-1234-CD was logged at 14:05.",
]

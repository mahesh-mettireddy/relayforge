"""Deployment restrictions layered on top of the existing permission and WRITE gates."""
from enum import StrEnum


class ReleaseProfile(StrEnum):
    STANDARD = "standard"
    L1_SHADOW = "l1-shadow"

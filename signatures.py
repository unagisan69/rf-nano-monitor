"""Conservative device-signature metadata for Scanner Darkly.

This module intentionally contains no active probing or attack logic. A signature
is a hypothesis describing evidence that an observation backend may collect.
Backends must attach the raw evidence and confidence before presenting a match.
"""

from dataclasses import dataclass
from typing import FrozenSet, Tuple


@dataclass(frozen=True)
class Signature:
    key: str
    label: str
    transports: FrozenSet[str]
    evidence: Tuple[str, ...]
    confidence_ceiling: float


SIGNATURES = (
    Signature(
        key="pwnagotchi",
        label="Pwnagotchi (candidate)",
        transports=frozenset({"wifi", "bluetooth"}),
        evidence=("known beacon/advertisement metadata", "repeated observation"),
        confidence_ceiling=0.85,
    ),
    Signature(
        key="flipper-zero",
        label="Flipper Zero (candidate)",
        transports=frozenset({"bluetooth"}),
        evidence=("recognized BLE advertisement UUID", "RSSI and repeated observation"),
        confidence_ceiling=0.95,
    ),
    Signature(
        key="m5stick-s3",
        label="M5StickS3 (candidate)",
        transports=frozenset({"wifi", "bluetooth", "rf"}),
        evidence=("observed device metadata", "repeatable RF timing/profile"),
        confidence_ceiling=0.70,
    ),
    Signature(
        key="flock-camera",
        label="Flock camera (candidate)",
        transports=frozenset({"wifi", "rf"}),
        evidence=("site-authorized reference capture", "repeatable RF profile"),
        confidence_ceiling=0.60,
    ),
)


def get_signature(key: str) -> Signature:
    """Return a registered signature or raise KeyError for unknown keys."""
    for signature in SIGNATURES:
        if signature.key == key:
            return signature
    raise KeyError(key)

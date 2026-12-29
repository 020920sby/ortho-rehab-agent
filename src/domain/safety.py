"""Safety domain types.

Risk level and assessment status are deliberately separate:
- risk level answers "how severe is the patient's condition?"
- assessment status answers "did the evaluation actually complete?"

A missing or failed evaluation must never be represented as ``normal``.
"""

from enum import Enum
from typing import Optional


class RiskLevel(str, Enum):
    NORMAL = "normal"
    ATTENTION = "attention"
    WARNING = "warning"
    EMERGENCY = "emergency"


class AssessmentStatus(str, Enum):
    NOT_EVALUATED = "not_evaluated"
    COMPLETED = "completed"
    FAILED = "failed"


# Explicit, ordered severity scale. Never compare these strings with max().
_SEVERITY_INDEX = {
    RiskLevel.NORMAL: 0,
    RiskLevel.ATTENTION: 1,
    RiskLevel.WARNING: 2,
    RiskLevel.EMERGENCY: 3,
}


def coerce_risk_level(value: object) -> Optional[str]:
    """Return a canonical risk-level string, or None for unknown values."""
    if isinstance(value, RiskLevel):
        return value.value
    if isinstance(value, str):
        try:
            return RiskLevel(value).value
        except ValueError:
            return None
    return None


def severity_rank(value: object) -> int:
    """Return the explicit rank for a risk level; unknown is below normal."""
    level = coerce_risk_level(value)
    if level is None:
        return -1
    return _SEVERITY_INDEX[RiskLevel(level)]


def max_severity(*levels: object) -> Optional[str]:
    """Return the most severe valid level, or None when no valid level exists."""
    valid = [level for level in (coerce_risk_level(v) for v in levels) if level]
    if not valid:
        return None
    return max(valid, key=lambda level: _SEVERITY_INDEX[RiskLevel(level)])

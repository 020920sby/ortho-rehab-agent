"""Deterministic feedback-change detection for plan staleness.

No clinical thresholds are introduced here: a plan becomes stale when the
reported symptoms, pain score, or ROM string actually changes.
"""

from typing import Dict, Iterable, List, Optional, Tuple


def _symptom_set(value: Optional[Iterable[str]]) -> set:
    return {str(item) for item in (value or [])}


def detect_feedback_change(
    previous: Optional[Dict],
    current: Dict,
) -> Tuple[bool, List[str]]:
    """Return (is_important, reasons) for a new check-in versus the previous one."""
    if not previous:
        return True, ["首次打卡"]

    reasons: List[str] = []
    new_symptoms = _symptom_set(current.get("symptoms")) - _symptom_set(
        previous.get("symptoms")
    )
    if new_symptoms:
        reasons.append("新增症状：" + "、".join(sorted(new_symptoms)))

    if _symptom_set(previous.get("symptoms")) - _symptom_set(current.get("symptoms")):
        reasons.append("已选症状变化")
    if (previous.get("walking_ability") or "") != (current.get("walking_ability") or ""):
        reasons.append("行走能力变化")

    if previous.get("pain_score") != current.get("pain_score"):
        reasons.append("疼痛评分变化")

    if (previous.get("rom") or "") != (current.get("rom") or ""):
        reasons.append("关节活动度变化")

    previous_structured = previous.get("structured_symptoms") or {}
    current_structured = current.get("structured_symptoms") or {}
    if previous_structured != current_structured:
        reasons.append("结构化症状答案变化")

    if (previous.get("daily_feedback") or "") != (current.get("daily_feedback") or ""):
        reasons.append("自述反馈变化")

    return bool(reasons), reasons

"""Unified risk-to-execution contract across check-in, graph, and plan refresh.

``plan_status`` describes lifecycle (missing/current/stale). ``execution_status``
describes whether the plan may actually be executed. A warning plan can be
current and still blocked pending review.
"""

from enum import Enum
from typing import Optional

from src.domain.safety import coerce_risk_level


class PlanExecutionStatus(str, Enum):
    ALLOWED = "allowed"
    ALLOWED_WITH_MONITORING = "allowed_with_monitoring"
    BLOCKED_PENDING_REVIEW = "blocked_pending_review"
    BLOCKED_EMERGENCY = "blocked_emergency"
    BLOCKED_FAILED = "blocked_failed"
    BLOCKED_REJECTED = "blocked_rejected"
    STALE = "stale"
    MISSING = "missing"


def derive_execution_status(
    safety_status: Optional[str],
    safety_level: Optional[str],
    requires_doctor_review: bool = False,
) -> str:
    """Map assessment state to an explicit plan execution policy."""
    level = coerce_risk_level(safety_level)

    if safety_status != "completed" or level is None:
        return PlanExecutionStatus.BLOCKED_FAILED.value
    if level == "emergency":
        return PlanExecutionStatus.BLOCKED_EMERGENCY.value
    if level == "warning":
        return PlanExecutionStatus.BLOCKED_PENDING_REVIEW.value
    if requires_doctor_review:
        # A normal/attention result that explicitly requires human review is
        # still not executable until the task is resolved.
        return PlanExecutionStatus.BLOCKED_PENDING_REVIEW.value
    if level == "attention":
        return PlanExecutionStatus.ALLOWED_WITH_MONITORING.value
    if level == "normal":
        return PlanExecutionStatus.ALLOWED.value
    return PlanExecutionStatus.BLOCKED_FAILED.value


def requires_human_review(
    safety_status: Optional[str],
    safety_level: Optional[str],
    requires_doctor_review: bool = False,
) -> bool:
    """Return True whenever a human must resolve a review task."""
    return derive_execution_status(safety_status, safety_level, requires_doctor_review) in {
        PlanExecutionStatus.BLOCKED_PENDING_REVIEW.value,
        PlanExecutionStatus.BLOCKED_FAILED.value,
        PlanExecutionStatus.BLOCKED_EMERGENCY.value,
    }


def execution_reason(execution_status: str, safety_level: Optional[str]) -> str:
    if execution_status == PlanExecutionStatus.ALLOWED.value:
        return "评估完成，可执行当前计划"
    if execution_status == PlanExecutionStatus.ALLOWED_WITH_MONITORING.value:
        return "评估完成，可执行并密切监测"
    if execution_status == PlanExecutionStatus.BLOCKED_PENDING_REVIEW.value:
        return "需医生复核后才能执行训练"
    if execution_status == PlanExecutionStatus.BLOCKED_EMERGENCY.value:
        return "存在紧急风险信号，禁止执行常规训练计划"
    if execution_status == PlanExecutionStatus.BLOCKED_FAILED.value:
        return "安全评估未完成或失败，需人工复核"
    if execution_status == PlanExecutionStatus.BLOCKED_REJECTED.value:
        return "医生审核未通过，禁止执行"
    if execution_status == PlanExecutionStatus.STALE.value:
        return "反馈变化，旧计划已失效"
    return "暂无可用计划"

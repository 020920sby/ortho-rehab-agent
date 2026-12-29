"""Shared patient input, assessment persistence and plan state transitions."""
import logging
from datetime import date
from typing import Optional

from fastapi import HTTPException
from fastapi.responses import JSONResponse

from src.api.contracts import RehabResponse
from src.db.persistence import (
    block_current_plan, cancel_pending_review_tasks, create_review_task, get_confirmed_orders,
    get_latest_safety_assessment,
    get_latest_rejected_review_task, get_plan_record, get_pending_review_task,
    invalidate_current_plan, mark_plan_current, mark_plan_stale,
    record_safety_assessment, save_plan_record, save_report_record, set_plan_review_task,
)
from src.domain.input_version import compute_input_version
from src.domain.orders import with_rehab_orders
from src.domain.risk_contract import (
    PlanExecutionStatus, derive_execution_status, execution_reason, requires_human_review,
)

logger = logging.getLogger(__name__)


def guard_rejection(state: dict):
    """Reject the same inputs across graph and quick-refresh entry points."""
    previous = get_latest_rejected_review_task(state["patient_id"])
    if not previous:
        return
    version = compute_input_version(state)
    same = previous.get("input_version") == version
    if not same and previous.get("plan_record_id"):
        # Stored snapshots can predate normalization of empty fields.
        snapshot = (get_plan_record(previous["plan_record_id"]) or {}).get("input_snapshot")
        same = bool(snapshot) and compute_input_version(snapshot) == version
    if same:
        raise HTTPException(409, detail="相同输入的计划已被拒绝，请先更新反馈。")


def record_assessment_and_plan(
    patient_id: str,
    safety: dict,
    source: str,
    input_data: dict,
    plan_record: Optional[dict] = None,
    *,
    new_plan: Optional[dict] = None,
    input_snapshot: Optional[dict] = None,
    input_version: Optional[str] = None,
):
    """Persist assessment + review task and return the unified contract fields."""
    snapshot = input_snapshot if input_snapshot is not None else input_data
    if new_plan is not None and safety.get("safety_level") != "emergency":
        guard_rejection(snapshot)
    review_required = requires_human_review(
        safety.get("assessment_status"), safety.get("safety_level"),
        safety.get("requires_doctor_review", False),
    )
    assessment = record_safety_assessment(
        patient_id, {**safety, "requires_doctor_review": review_required}, source=source,
        input_version=input_version or compute_input_version(snapshot),
    )
    execution = derive_execution_status(
        assessment.get("safety_status"), assessment.get("safety_level"), review_required,
    )
    if new_plan is not None:
        plan_record = save_plan_record(
            patient_id, new_plan, safety_assessment_id=assessment["id"],
            plan_status="current", execution_status=execution, source=source,
            input_version=assessment["input_version"], input_snapshot=snapshot,
        )
    task = None
    if review_required:
        task = create_review_task(
            patient_id,
            safety_assessment_id=assessment["id"],
            source=source,
            severity=assessment.get("safety_level"),
            input_version=assessment.get("input_version", ""),
            plan_record_id=plan_record["id"] if plan_record else None,
            plan_version=plan_record.get("version") if plan_record else None,
        )
        if plan_record:
            plan_record = set_plan_review_task(plan_record["id"], task["id"])

    response_execution = execution
    if plan_record is None and execution in (
        PlanExecutionStatus.ALLOWED.value,
        PlanExecutionStatus.ALLOWED_WITH_MONITORING.value,
    ):
        response_execution = PlanExecutionStatus.MISSING.value

    return {
        "assessment": assessment,
        "task": task,
        "plan_record": plan_record,
        "execution_status": response_execution,
        "execution_reason": execution_reason(response_execution, assessment.get("safety_level")),
    }


def risk_response(contract: dict) -> dict:
    assessment = contract["assessment"]
    task = contract["task"]
    return {
        "safety_status": assessment.get("safety_status", "not_evaluated"),
        "safety_level": assessment.get("safety_level"),
        "safety_reasoning": assessment.get("reasoning", ""),
        "safety_recommendation": assessment.get("recommendation", ""),
        "requires_doctor_review": bool(assessment.get("requires_doctor_review")),
        "review_task_id": task["id"] if task else None,
        "safety_assessment_id": assessment.get("id"),
        "assessed_at": assessment.get("assessed_at", ""),
        "input_version": assessment.get("input_version", ""),
        "safety_source": assessment.get("source", ""),
        "plan_execution_status": contract["execution_status"],
        "execution_reason": contract["execution_reason"],
    }


def plan_input_is_current(plan: dict, patient_id: str) -> bool:
    latest = get_latest_safety_assessment(patient_id)
    if not plan.get("input_version") or not latest or latest.get("safety_status") != "completed":
        return False
    # Match SQLite's local check-in day. Sleep/reload must never extend a daily plan.
    if (plan.get("created_at") or "")[:10] != date.today().isoformat():
        return False
    return plan["input_version"] == latest.get("input_version")


def prepare_inputs(state: dict) -> dict:
    """Bind confirmed restrictions and preserve an open review for the same candidate."""
    pid = state["patient_id"]
    state = with_rehab_orders(state, get_confirmed_orders(pid))
    task = get_pending_review_task(pid)
    if task and task.get("plan_record_id") and task.get("input_version") == compute_input_version(state):
        latest = get_latest_safety_assessment(pid)
        if (latest and task["safety_assessment_id"] == latest["id"]
                and latest["safety_status"] == "completed"):
            raise HTTPException(409, detail="这份计划正在复核。请等待复核结果，或补充新的反馈。")
    return state


def clinical_input_changed(patient_id: str, reason: str):
    # A review of the old snapshot cannot authorize the changed inputs.
    latest = get_latest_safety_assessment(patient_id)
    if latest and latest.get("safety_level") == "emergency":
        return  # Keep the emergency, its task and the stronger execution block.
    invalidate_current_plan(patient_id, reason)
    mark_plan_stale(patient_id, reason)
    if latest:
        cancel_pending_review_tasks(patient_id, reason)
        record_safety_assessment(
            patient_id, {"assessment_status": "not_evaluated", "reasoning": reason,
                         "recommendation": "请重新提交评估"},
            source="input_changed", input_version="",
        )


def check_pending_emergency(patient_id: str):
    task = get_pending_review_task(patient_id)
    if task and task["severity"] == "emergency":
        raise HTTPException(409, detail="有紧急风险待复核，请立即就医。平台未通知医生。")


def finish_graph(patient_id: str, result: dict, input_data: dict, source: str):
    """Persist the same state transition for initial runs and feedback resumes."""
    safety = {
        "assessment_status": result.get("safety_status", "not_evaluated"),
        "safety_level": result.get("safety_level"),
        "reasoning": result.get("safety_reasoning", ""),
        "recommendation": result.get("safety_recommendation", ""),
        "requires_doctor_review": bool(
            result.get("safety_requires_doctor_review")
        ),
        "rule_matches": result.get("rule_matches", []),
    }

    # 评估失败或 warning 需要医生复核：保存计划为 blocked，并创建可查询任务。
    if result.get("awaiting_review"):
        contract = record_assessment_and_plan(
            patient_id, safety, new_plan=result.get("daily_plan", {}),
            source=source, input_data=input_data,
            input_snapshot=result.get("plan_input_snapshot") or input_data,
            input_version=result.get("plan_input_version") or None,
        )
        mark_plan_current(patient_id)
        risk_fields = risk_response(contract)
        return JSONResponse(
            status_code=202,
            content={
                "status": "awaiting_review",
                "patient_id": patient_id,
                "message": "安全评估未完成或需要医生复核，暂不生成随访报告",
                "review_endpoint": f"/api/v1/rehab/{patient_id}/review",
                "review_task_id": risk_fields["review_task_id"],
                "plan_execution_status": risk_fields["plan_execution_status"],
                "human_review_status": result.get("human_review_status", "pending"),
                "current_step": result.get("current_step", "awaiting_review"),
                **risk_fields,
            },
        )

    if result.get("node_error"):
        logger.warning("Node error for patient %s: %s",
                       patient_id, result["node_error"])

    if result.get("daily_plan") and not result.get("node_error"):
        contract = record_assessment_and_plan(
            patient_id, safety, new_plan=result["daily_plan"],
            source=source, input_data=input_data,
            input_snapshot=result.get("plan_input_snapshot") or input_data,
            input_version=result.get("plan_input_version") or None,
        )
        mark_plan_current(patient_id)
    else:
        # Emergency or degraded failure: no executable plan.
        contract = record_assessment_and_plan(
            patient_id, safety, source=source,
            input_data=input_data,
        )
        blocked_execution = contract["execution_status"]
        if blocked_execution in (
            PlanExecutionStatus.ALLOWED.value,
            PlanExecutionStatus.ALLOWED_WITH_MONITORING.value,
            PlanExecutionStatus.MISSING.value,
        ):
            blocked_execution = PlanExecutionStatus.BLOCKED_FAILED.value
        block_current_plan(
            patient_id, blocked_execution,
            "本轮评估不允许执行旧计划",
        )
        mark_plan_stale(patient_id, "本轮评估不允许执行旧计划")

    if result.get("followup_report"):
        save_report_record(
            patient_id,
            result["followup_report"],
            contract["assessment"]["id"],
        )

    risk_fields = risk_response(contract)
    plan_record = contract.get("plan_record")
    return RehabResponse(
        patient_id=patient_id,
        daily_plan=result.get("daily_plan", {}),
        followup_report=result.get("followup_report", {}),
        current_step=result.get("current_step", "completed"),
        awaiting_feedback=bool(result.get("awaiting_feedback")),
        awaiting_review=bool(result.get("awaiting_review")),
        human_review_status=result.get("human_review_status", "not_required"),
        doctor_notification_status=result.get(
            "doctor_notification_status", "not_requested"
        ),
        doctor_notification_detail=result.get("doctor_notification_detail", ""),
        plan_status=(plan_record or {}).get("plan_status", "missing"),
        **risk_fields,
    )

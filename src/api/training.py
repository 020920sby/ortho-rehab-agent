"""Training reads and writes. Every write must match the executable plan and action."""
import logging
import hashlib

from fastapi import APIRouter, HTTPException

from src.api.contracts import ExerciseCompleteRequest, ExerciseLogRequest
from src.api.plan_state import plan_input_is_current
from src.db.persistence import (
    complete_exercise, get_current_plan_record, get_exercise_details, get_safety_assessment,
    get_today_exercises, save_exercise_log, save_exercises,
)
from src.domain.risk_contract import PlanExecutionStatus, execution_reason

logger = logging.getLogger(__name__)
router = APIRouter()


def _require_executable_plan(patient_id: str) -> dict:
    """Reject training actions when the current plan is stale/blocked."""
    plan = get_current_plan_record(patient_id)
    if not plan:
        raise HTTPException(
            status_code=409,
            detail="当前没有可执行计划，请先完成安全评估并刷新计划。",
        )
    execution = plan.get("execution_status", "missing")
    # A chat emergency also invalidates the plan. Report the block that the
    # exercise list shows. Do not treat a stale plan as executable on retry.
    if execution != PlanExecutionStatus.BLOCKED_EMERGENCY.value and (
        plan.get("plan_status") != "current" or not plan_input_is_current(plan, patient_id)
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "计划输入已变化",
                "execution_status": PlanExecutionStatus.STALE.value,
                "reason": "当前计划不是基于最新输入生成的，请重新刷新",
            },
        )
    if execution not in (
        PlanExecutionStatus.ALLOWED.value,
        PlanExecutionStatus.ALLOWED_WITH_MONITORING.value,
    ):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "当前计划不可执行",
                "execution_status": execution,
                "plan_status": plan.get("plan_status"),
                "reason": execution_reason(execution, None),
            },
        )
    return plan


def _exercise_key(exercise: dict) -> str:
    payload = "|".join(str(exercise.get(k, "")) for k in (
        "name", "duration", "frequency", "instructions", "caution"
    ))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:12]


def _validate_exercise_version(patient_id: str, request) -> dict:
    plan = _require_executable_plan(patient_id)
    request_plan_id = getattr(request, "plan_id", None)
    request_plan_version = getattr(request, "plan_version", None)
    request_key = getattr(request, "exercise_key", "")
    exercise_id = getattr(request, "exercise_id", "")

    if request_plan_id is None or request_plan_version is None or not request_key:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "缺少训练版本信息",
                "reason": "必须提供 plan_id、plan_version 和 exercise_key",
            },
        )
    if request_plan_id != plan["id"] or request_plan_version != plan["version"]:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "训练计划版本冲突",
                "current_plan_id": plan["id"],
                "current_plan_version": plan["version"],
                "reason": "页面使用的是旧计划，请刷新训练列表",
            },
        )

    plan_exercises = (plan.get("plan_json") or {}).get("exercises", [])
    try:
        index = int(exercise_id) - 1
    except (TypeError, ValueError):
        index = -1
    if index < 0 or index >= len(plan_exercises):
        raise HTTPException(
            status_code=409,
            detail={
                "error": "训练动作不存在",
                "reason": "exercise_id 不属于当前计划版本",
            },
        )
    expected_key = _exercise_key(plan_exercises[index])
    if request_key != expected_key:
        raise HTTPException(
            status_code=409,
            detail={
                "error": "训练动作身份不匹配",
                "reason": "exercise_id 与 exercise_key 不是同一项动作，请刷新训练列表",
            },
        )
    return plan


@router.get("/api/v1/patient/{patient_id}/exercises")
async def get_patient_exercises(patient_id: str):
    """训练列表只来自当前计划；stale/待审核/失败/紧急时返回 blocked，不用默认清单兜底。"""
    try:
        plan_record = get_current_plan_record(patient_id)
        if not plan_record:
            return {
                "patient_id": patient_id,
                "blocked": True,
                "execution_status": PlanExecutionStatus.MISSING.value,
                "reason": "暂无计划，请先完成打卡并刷新康复计划",
                "plan_id": None,
                "plan_status": "missing",
                "safety_level": None,
                "review_task_id": None,
                "exercises": [],
            }

        if plan_record.get("plan_status") != "current":
            blocked_execution = plan_record.get(
                "execution_status", PlanExecutionStatus.STALE.value
            )
            return {
                "patient_id": patient_id,
                "blocked": True,
                "execution_status": blocked_execution,
                "reason": execution_reason(blocked_execution, None),
                "plan_id": plan_record["id"],
                "plan_version": plan_record.get("version"),
                "plan_status": plan_record.get("plan_status"),
                "safety_level": None,
                "review_task_id": plan_record.get("review_task_id"),
                "exercises": [],
            }

        execution = plan_record.get("execution_status", "missing")
        assessment = (
            get_safety_assessment(plan_record["safety_assessment_id"])
            if plan_record.get("safety_assessment_id")
            else None
        )
        safety_level = (assessment or {}).get("safety_level")
        if execution not in (
            PlanExecutionStatus.ALLOWED.value,
            PlanExecutionStatus.ALLOWED_WITH_MONITORING.value,
        ):
            return {
                "patient_id": patient_id,
                "blocked": True,
                "execution_status": execution,
                "reason": execution_reason(execution, safety_level),
                "plan_id": plan_record["id"],
                "plan_version": plan_record.get("version"),
                "plan_status": plan_record.get("plan_status", "missing"),
                "safety_level": safety_level,
                "review_task_id": plan_record.get("review_task_id"),
                "exercises": [],
            }

        if not plan_input_is_current(plan_record, patient_id):
            return {
                "patient_id": patient_id,
                "blocked": True,
                "execution_status": PlanExecutionStatus.STALE.value,
                "reason": "计划输入已变化，请重新刷新计划",
                "plan_id": plan_record["id"],
                "plan_version": plan_record.get("version"),
                "plan_status": "stale",
                "safety_level": safety_level,
                "review_task_id": plan_record.get("review_task_id"),
                "exercises": [],
            }

        plan = plan_record.get("plan_json", {})
        plan_exercises = plan.get("exercises") or []
        existing = {e["exercise_id"]: e for e in get_today_exercises(patient_id)}
        exercises = []
        for index, ex in enumerate(plan_exercises):
            exercise_id = str(index + 1)
            exercises.append({
                "id": exercise_id,
                "name": ex.get("name", ""),
                "duration": ex.get("duration", ""),
                "sets": ex.get("frequency", ""),
                "keyPoints": ex.get("instructions", ""),
                "warning": ex.get("caution", ""),
                "exercise_key": _exercise_key(ex),
                "completed": bool(
                    existing.get(exercise_id, {}).get("completed", False)
                    and existing.get(exercise_id, {}).get("plan_id") == plan_record["id"]
                    and existing.get(exercise_id, {}).get("plan_version") == plan_record.get("version")
                ),
            })
        # Re-sync if plan version/content changed; never inherit old completion.
        existing_versions = {
            (e.get("plan_id"), e.get("plan_version")) for e in existing.values()
        }
        current_version = (plan_record["id"], plan_record.get("version"))
        existing_keys = {e.get("exercise_key", "") for e in existing.values()}
        plan_keys = {e["exercise_key"] for e in exercises}
        if not existing or existing_versions != {current_version} or existing_keys != plan_keys:
            save_exercises(patient_id, exercises, plan_record=plan_record)
            for ex in exercises:
                ex["completed"] = False

        return {
            "patient_id": patient_id,
            "blocked": False,
            "execution_status": execution,
            "reason": execution_reason(execution, safety_level),
            "plan_id": plan_record["id"],
            "plan_version": plan_record.get("version"),
            "plan_status": plan_record.get("plan_status", "current"),
            "safety_level": safety_level,
            "review_task_id": plan_record.get("review_task_id"),
            "exercises": exercises,
        }
    except Exception as e:
        logger.exception("Failed to get exercises")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/v1/patient/{patient_id}/exercises/complete")
async def complete_patient_exercise(patient_id: str, request: ExerciseCompleteRequest):
    """标记某个训练项目为已完成（向后兼容）。仅允许可执行计划。"""
    try:
        plan = _validate_exercise_version(patient_id, request)
        result = complete_exercise(
            patient_id,
            request.exercise_id,
            plan_id=plan["id"],
            plan_version=plan.get("version"),
            exercise_key=request.exercise_key,
        )
        if not result or result.get("error"):
            raise HTTPException(
                status_code=409,
                detail={
                    "error": "未找到对应的训练记录",
                    "reason": "请刷新训练列表后重试",
                },
            )
        return {"status": "ok", "exercise": result}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to complete exercise")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/v1/rehab/{patient_id}/exercise-log")
async def log_exercise(patient_id: str, request: ExerciseLogRequest):
    """记录训练状态（完成/跳过），支持跳过原因。仅允许可执行计划。"""
    try:
        plan = _validate_exercise_version(patient_id, request)
        result = save_exercise_log(
            patient_id=patient_id,
            exercise_id=request.exercise_id,
            exercise_name=request.exercise_name,
            completed=request.completed,
            skipped_reason=request.skipped_reason,
            exercise_key=request.exercise_key,
            plan_id=plan["id"],
            plan_version=plan.get("version"),
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to log exercise")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/exercises/log")
async def get_exercise_logs(patient_id: str):
    """获取患者训练详情日志。"""
    try:
        details = get_exercise_details(patient_id)
        return {"patient_id": patient_id, "logs": details}
    except Exception as e:
        logger.exception("Failed to get exercise logs")
        raise HTTPException(status_code=500, detail=str(e))

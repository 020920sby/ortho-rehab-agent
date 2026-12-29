"""Check-in and quick refresh, including safety and check-in queries."""
import logging

from fastapi import APIRouter, HTTPException
from fastapi.responses import JSONResponse

from src.agents.safety_sentinel import OrthoSafetySentinel
from src.api.contracts import (
    CheckInRequest, CheckInResponse, PlanRefreshRequest, PlanRefreshResponse,
)
from src.api.plan_state import (
    check_pending_emergency, guard_rejection, plan_input_is_current, prepare_inputs,
    record_assessment_and_plan, risk_response,
)
from src.db.persistence import (
    block_current_plan, cancel_pending_review_tasks, ensure_patient, get_current_plan_record,
    get_latest_rejected_review_task, get_latest_safety_assessment, get_patient,
    get_pending_review_task, get_plan_state, get_safety_assessment, get_safety_history,
    get_today_checkin, mark_plan_current, mark_plan_stale, record_safety_assessment,
    save_checkin, update_checkin_safety, update_current_plan_risk,
)
from src.domain.feedback import detect_feedback_change
from src.domain.input_version import compute_input_version
from src.domain.observations import from_checkin
from src.domain.risk_contract import PlanExecutionStatus, derive_execution_status, execution_reason

logger = logging.getLogger(__name__)
router = APIRouter()


@router.post("/api/v1/checkin", response_model=CheckInResponse)
async def submit_checkin(request: CheckInRequest):
    """
    打卡时评估反馈并核对当前计划。需要时单独刷新候选计划。
    """
    try:
        ensure_patient(request.patient_id)
        patient = get_patient(request.patient_id) or {}
        previous = get_today_checkin(request.patient_id)

        check_pending_emergency(request.patient_id)
        treatment_state = prepare_inputs(from_checkin(request.patient_id, patient, request.model_dump()))
        structured = treatment_state["structured_symptoms"]
        try:
            safety = OrthoSafetySentinel().assess(treatment_state)
        except Exception as exc:
            logger.exception("Safety assessment failed during check-in")
            safety = {
                "assessment_status": "failed",
                "safety_level": None,
                "reasoning": f"安全判读未完成：{exc}",
                "recommendation": "请医生人工复核",
                "requires_doctor_review": True,
                "rule_matches": [],
            }

        result = save_checkin(
            request.patient_id,
            {
                **request.model_dump(),
                "structured_symptoms": structured,
            },
            safety=safety,
        )

        important, reasons = detect_feedback_change(previous, treatment_state)
        input_data = treatment_state
        current_plan = get_current_plan_record(request.patient_id)
        input_version = compute_input_version(input_data)
        rejected_task = get_latest_rejected_review_task(request.patient_id)
        rejected_replay = bool(
            current_plan
            and current_plan.get("execution_status")
            == PlanExecutionStatus.BLOCKED_REJECTED.value
            and rejected_task
            and rejected_task.get("input_version") == input_version
        )

        if rejected_replay:
            # Identical resubmission of already-rejected input must not create a
            # fresh task or clear the rejection.
            replay_safety = {
                **safety,
                "requires_doctor_review": False,
                "reasoning": (
                    f"{safety.get('reasoning', '')}；"
                    "相同输入已被医生拒绝，沿用拒绝结果"
                ),
            }
            assessment = record_safety_assessment(
                request.patient_id,
                replay_safety,
                source="checkin_rejected_replay",
                input_version=input_version,
            )
            contract = {
                "assessment": assessment,
                "task": rejected_task,
                "plan_record": current_plan,
                "execution_status": PlanExecutionStatus.BLOCKED_REJECTED.value,
                "execution_reason": "相同输入已被医生拒绝，需修改反馈后重新评估",
            }
        else:
            attach_plan = (
                current_plan
                if current_plan
                and not important
                and current_plan.get("plan_status") == "current"
                else None
            )
            contract = record_assessment_and_plan(
                request.patient_id, safety, source="checkin", input_data=input_data,
                plan_record=attach_plan,
            )
        if not rejected_replay and current_plan and not important:
            update_current_plan_risk(
                request.patient_id,
                contract["execution_status"],
                contract["task"]["id"] if contract["task"] else None,
            )
        elif not rejected_replay and current_plan and important:
            # Important feedback invalidates the old plan even if this is the
            # first check-in (previous is None). Keep the risk-derived block.
            block_execution = contract["execution_status"]
            if block_execution in (
                PlanExecutionStatus.ALLOWED.value,
                PlanExecutionStatus.ALLOWED_WITH_MONITORING.value,
                PlanExecutionStatus.MISSING.value,
            ):
                block_execution = PlanExecutionStatus.STALE.value
            block_current_plan(
                request.patient_id, block_execution, "；".join(reasons)
            )
            mark_plan_stale(request.patient_id, "；".join(reasons))
            contract["execution_status"] = block_execution
            contract["execution_reason"] = (
                f"反馈已变化，旧计划失效：{'；'.join(reasons)}"
            )

        plan_state = get_plan_state(request.patient_id)
        risk_fields = risk_response(contract)
        safety_status = risk_fields["safety_status"]
        safety_level = risk_fields["safety_level"]
        has_feedback = bool(request.daily_feedback and request.daily_feedback.strip())
        pain_high = request.pain_score >= 7

        if safety_status == "failed":
            message = "安全评估未完成，已标记为需要人工复核。"
        elif safety_level == "emergency":
            message = "检测到紧急风险信号，请立即就医或拨打 120。"
        elif safety_level == "warning":
            message = "检测到需要关注的风险信号，请尽快联系医生。"
        elif risk_fields["requires_doctor_review"]:
            message = "本次记录需要医生复核，确认前暂停训练。"
        elif pain_high:
            message = "疼痛评分较高，建议联系医生评估。系统已记录本次打卡。"
        elif has_feedback:
            message = "打卡成功。点击「更新计划」可获取最新的个性化康复方案。"
        else:
            message = "打卡成功。"

        return CheckInResponse(
            status="ok",
            checkin_date=result["checkin_date"],
            plan_refresh_needed=bool(
                important or has_feedback or pain_high
                or safety_status == "failed"
            ),
            message=message,
            plan_status=plan_state.get("plan_status", "missing"),
            plan_stale_reason=plan_state.get("plan_stale_reason", ""),
            **risk_fields,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Checkin failed")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/v1/plan/refresh", response_model=PlanRefreshResponse)
async def refresh_plan(request: PlanRefreshRequest):
    """
    轻量级计划刷新 — 基于最新打卡数据重新生成康复计划。

    与 /rehab/generate 不同：不触发完整 LangGraph 流程（无反馈中断点），
    仅做 RAG 检索 + LLM 生成 + 安全判读，适合打卡后快速刷新。
    """
    try:
        # 读取患者信息
        patient_info = get_patient(request.patient_id)
        if not patient_info:
            raise HTTPException(status_code=404, detail=f"患者 {request.patient_id} 不存在")

        # Refresh is idempotent during an active emergency. Do not create a
        # second task or let a quiet check-in overrule an alert from another route.
        pending = get_pending_review_task(request.patient_id)
        if pending and pending["severity"] == "emergency":
            assessment = get_safety_assessment(pending["safety_assessment_id"])
            if not assessment:
                raise HTTPException(409, detail="紧急风险待复核，无法刷新计划。")
            execution = PlanExecutionStatus.BLOCKED_EMERGENCY.value
            return PlanRefreshResponse(
                patient_id=request.patient_id, daily_plan={}, recovery_phase="",
                plan_status=patient_info["plan_status"],
                plan_stale_reason=patient_info["plan_stale_reason"],
                **risk_response({
                    "assessment": assessment, "task": pending, "execution_status": execution,
                    "execution_reason": execution_reason(execution, "emergency"),
                }),
            )
        profile = {**patient_info,
                   "surgery_type": request.surgery_type or patient_info.get("surgery_type"),
                   "surgery_date": request.surgery_date or patient_info.get("surgery_date")}
        today_checkin = get_today_checkin(request.patient_id)
        try:
            patient_state = prepare_inputs(from_checkin(request.patient_id, profile, today_checkin or {}))
        except ValueError as exc:
            raise HTTPException(422, detail=str(exc)) from exc
        guard_rejection(patient_state)
        cancel_pending_review_tasks(request.patient_id, "重新刷新计划，上一轮审核任务失效")
        from src.agents.rehab_planner import RehabPlanner

        sentinel = OrthoSafetySentinel()
        # 确定性危险信号筛查必须先于模型生成。
        triage = sentinel._rule_based_assessment(patient_state)
        if triage.get("safety_level") == "emergency":
            if today_checkin:
                update_checkin_safety(request.patient_id, triage)
            block_current_plan(request.patient_id, PlanExecutionStatus.BLOCKED_EMERGENCY.value, "确定性筛查发现紧急信号")
            mark_plan_stale(request.patient_id, "确定性筛查发现紧急信号")
            contract = record_assessment_and_plan(
                request.patient_id, triage, source="plan_refresh",
                input_data=patient_state,
            )
            risk_fields = risk_response(contract)
            return PlanRefreshResponse(
                patient_id=request.patient_id,
                daily_plan={},
                recovery_phase="",
                plan_status=get_plan_state(request.patient_id).get("plan_status", "missing"),
                plan_stale_reason=get_plan_state(request.patient_id).get("plan_stale_reason", ""),
                **risk_fields,
            )

        planner_input = dict(patient_state)
        planner_snapshot = dict(planner_input)
        try:
            plan = RehabPlanner().generate_plan(planner_input)
        except Exception as exc:
            logger.error("Plan refresh failed at generation for %s: %s",
                         request.patient_id, exc)
            triage_level = triage.get("safety_level")
            failed_safety = {
                "assessment_status": "failed",
                "safety_level": (
                    triage_level if triage_level in ("attention", "warning") else None
                ),
                "reasoning": (
                    f"规划器失败：{exc}；确定性筛查：{triage_level or '未发现明确危险信号'}"
                ),
                "recommendation": "计划生成失败，需医生人工复核；复核前不要执行训练",
                "requires_doctor_review": True,
                "rule_matches": triage.get("rule_matches", []),
            }
            contract = record_assessment_and_plan(
                request.patient_id, failed_safety, source="plan_refresh",
                input_data=patient_state,
            )
            block_current_plan(
                request.patient_id,
                PlanExecutionStatus.BLOCKED_FAILED.value,
                "计划刷新失败，旧计划不可执行",
            )
            mark_plan_stale(request.patient_id, "计划刷新失败")
            return JSONResponse(
                status_code=502,
                content={
                    "error": "康复计划生成失败",
                    "failure_stage": "plan_generation",
                    "message": str(exc),
                    **risk_response(contract),
                },
            )

        patient_state["daily_plan"] = plan
        patient_state["recovery_phase"] = plan.get("recovery_phase", "")

        try:
            safety = sentinel.assess(patient_state)
        except Exception as exc:
            logger.exception("Safety assessment failed during plan refresh")
            safety = {
                "assessment_status": "failed",
                "safety_level": None,
                "reasoning": f"安全判读未完成：{exc}",
                "recommendation": "请医生人工复核",
                "requires_doctor_review": True,
                "rule_matches": [],
            }

        if today_checkin:
            update_checkin_safety(request.patient_id, safety)
        contract = record_assessment_and_plan(
            request.patient_id, safety, new_plan=plan, source="plan_refresh",
            input_data=patient_state,
            input_snapshot=planner_snapshot,
            input_version=compute_input_version(planner_snapshot),
        )
        plan_state = mark_plan_current(request.patient_id)
        risk_fields = risk_response(contract)

        logger.info("Plan refreshed for patient %s, safety_status=%s level=%s execution=%s",
                     request.patient_id,
                     risk_fields["safety_status"],
                     risk_fields["safety_level"],
                     risk_fields["plan_execution_status"])

        return PlanRefreshResponse(
            patient_id=request.patient_id,
            daily_plan=plan,
            recovery_phase=plan.get("recovery_phase", ""),
            plan_status=plan_state.get("plan_status", "current"),
            plan_stale_reason=plan_state.get("plan_stale_reason", ""),
            **risk_fields,
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Plan refresh failed for %s", request.patient_id)
        raise HTTPException(status_code=500, detail=f"计划刷新失败：{str(e)}")


@router.get("/api/v1/patient/{patient_id}/safety/today")
async def get_today_safety(patient_id: str):
    """返回最近一次安全评估；未评估时明确返回 not_evaluated，不默认 normal。"""
    try:
        latest = get_latest_safety_assessment(patient_id)
        if not latest:
            # Legacy fallback only when an old check-in has persisted safety fields.
            checkin = get_today_checkin(patient_id)
            if not checkin or not checkin.get("safety_status"):
                return {
                    "patient_id": patient_id,
                    "safety_status": "not_evaluated",
                    "safety_level": None,
                    "safety_reasoning": "",
                    "safety_recommendation": "",
                    "requires_doctor_review": False,
                    "safety_assessment_id": None,
                    "assessed_at": "",
                    "source": "",
                    "input_version": "",
                    "review_task_id": None,
                    "plan_execution_status": "missing",
                    "execution_reason": "暂无安全评估",
                }
            latest = {
                "id": None,
                "assessed_at": checkin.get("created_at", ""),
                "source": "checkin_legacy",
                "safety_status": checkin.get("safety_status"),
                "safety_level": checkin.get("safety_level"),
                "reasoning": checkin.get("safety_reasoning", ""),
                "recommendation": checkin.get("safety_recommendation", ""),
                "requires_doctor_review": bool(
                    checkin.get("safety_requires_doctor_review")
                ),
                "input_version": "",
            }

        task = get_pending_review_task(patient_id)
        if task and task["safety_assessment_id"] != latest["id"]:
            task = None
        plan = get_current_plan_record(patient_id)
        if plan:
            execution = plan.get("execution_status", "missing")
            if execution in ("allowed", "allowed_with_monitoring") and (
                plan["plan_status"] != "current" or not plan_input_is_current(plan, patient_id)
            ):
                execution = PlanExecutionStatus.STALE.value
        else:
            execution = derive_execution_status(
                latest.get("safety_status"),
                latest.get("safety_level"),
                latest.get("requires_doctor_review", False),
            )
            if execution in (
                PlanExecutionStatus.ALLOWED.value,
                PlanExecutionStatus.ALLOWED_WITH_MONITORING.value,
            ):
                execution = PlanExecutionStatus.MISSING.value

        return {
            "patient_id": patient_id,
            "safety_status": latest.get("safety_status", "not_evaluated"),
            "safety_level": latest.get("safety_level"),
            "safety_reasoning": latest.get("reasoning", ""),
            "safety_recommendation": latest.get("recommendation", ""),
            "requires_doctor_review": bool(latest.get("requires_doctor_review")),
            "safety_assessment_id": latest.get("id"),
            "assessed_at": latest.get("assessed_at", ""),
            "source": latest.get("source", ""),
            "input_version": latest.get("input_version", ""),
            "review_task_id": task["id"] if task else None,
            "plan_execution_status": execution,
            "execution_reason": execution_reason(
                execution, latest.get("safety_level")
            ),
        }
    except Exception as e:
        logger.exception("Failed to get today's safety status")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/safety/history")
async def get_safety_assessment_history(patient_id: str, limit: int = 20):
    """安全评估历史，用于保留新流程重置后的可追溯性。"""
    try:
        return {
            "patient_id": patient_id,
            "assessments": get_safety_history(patient_id, limit=limit),
        }
    except Exception as e:
        logger.exception("Failed to get safety history")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/checkin/today")
async def get_today_checkin_endpoint(patient_id: str):
    """获取患者今日打卡数据。"""
    try:
        checkin = get_today_checkin(patient_id)
        if not checkin:
            return {"patient_id": patient_id, "checkin": None, "has_checkin": False}
        return {"patient_id": patient_id, "checkin": checkin, "has_checkin": True}
    except Exception as e:
        logger.exception("Failed to get today checkin")
        raise HTTPException(status_code=500, detail=str(e))

"""FastAPI entry points for the single-process rehabilitation prototype."""
from contextlib import asynccontextmanager
from datetime import date, datetime
from typing import Optional
import logging
import os

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
import uvicorn

from src.agents.graph_orchestrator import get_orchestrator
from src.api import chat, daily, records, training
from src.api.contracts import (
    FeedbackRequest, HealthResponse, OrderConfirmRequest, RehabRequest, RehabResponse,
    ReviewRequest,
)
from src.api.plan_state import (
    check_pending_emergency, clinical_input_changed, finish_graph, guard_rejection, prepare_inputs,
)
from src.db.persistence import (
    activate_plan_record, block_current_plan, cancel_pending_review_tasks, confirm_order_record,
    create_review_task, ensure_patient, expire_review_task, get_current_plan_record,
    get_latest_safety_assessment, get_order_detail, get_order_records, get_pending_review_task,
    get_plan_record, get_review_task, get_safety_assessment, invalidate_current_plan,
    list_review_tasks, mark_plan_stale, record_safety_assessment, resolve_review_task,
    save_order_record, save_report_record,
)
from src.domain.input_version import compute_input_version
from src.domain.observations import days_after, normalize_observations
from src.domain.orders import rehab_fields
from src.domain.risk_contract import (
    PlanExecutionStatus, derive_execution_status, execution_reason, requires_human_review,
)
from src.ocr.parser import process_uploaded_order

logging.basicConfig(
    level=getattr(logging, os.getenv("LOG_LEVEL", "INFO")),
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)

# ── FastAPI 应用 ────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    await startup_event()
    yield


app = FastAPI(
    lifespan=lifespan,
    title="骨科康复智能体 API",
    description="术后康复记录、候选计划与复核流程。仅用于模拟数据演示。",
    version="1.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_methods=["*"],
    allow_headers=["*"],
)


for router in (chat.router, daily.router, records.router, training.router):
    app.include_router(router)

_KNOWLEDGE_BASE_READY = False


async def startup_event():
    """检查本地知识库，不在启动时提交嵌入请求。"""
    global _KNOWLEDGE_BASE_READY
    try:
        from src.rag.vector_store import OrthoVectorStore
        store = OrthoVectorStore()
        doc_count = store.collection.count()
        if not doc_count:
            logger.warning("Empty knowledge base. Run scripts/init_knowledge_base.py explicitly.")
        else:
            logger.info("Knowledge base already contains %d documents", doc_count)
        _KNOWLEDGE_BASE_READY = doc_count > 0
    except Exception as e:
        logger.error("Failed to initialize knowledge base: %s", e)
        logger.warning("System will operate without RAG — plans will use LLM general knowledge only")


# ── 路由 ────────────────────────────────────────

@app.get("/", response_model=HealthResponse)
async def root():
    return HealthResponse(
        status="running",
        version="1.0.0",
        timestamp=datetime.now().isoformat(),
    )


@app.get("/health")
async def health_check():
    """健康检查端点（含知识库状态）。"""
    return {
        "status": "healthy",
        "knowledge_base_ready": _KNOWLEDGE_BASE_READY,
        "timestamp": datetime.now().isoformat(),
    }


async def _resolve_review_decision(
    patient_id: str,
    request: ReviewRequest,
    task: Optional[dict] = None,
):
    """Resolve a review task, and resume the graph when it is paused for review."""
    orchestrator = get_orchestrator()
    pending = orchestrator.get_pending_interrupt(patient_id)

    if task is None:
        task = get_pending_review_task(patient_id)
    if task is None:
        latest = get_latest_safety_assessment(patient_id)
        if latest and any(t["safety_assessment_id"] == latest["id"]
                          for t in list_review_tasks(patient_id, status=None)):
            raise HTTPException(409, detail="本次评估已有审核记录，不能重复提交。")
        if latest and latest.get("source") != "rehab_generate_start" and requires_human_review(
            latest.get("safety_status"),
            latest.get("safety_level"),
            latest.get("requires_doctor_review", False),
        ):
            task = create_review_task(
                patient_id,
                safety_assessment_id=latest["id"],
                source=latest.get("source", "backfill"),
                severity=latest.get("safety_level"),
                input_version=latest.get("input_version", ""),
            )
    if task is None:
        raise HTTPException(status_code=409, detail="当前没有待处理的审核任务。")
    if task.get("status") != "pending":
        raise HTTPException(status_code=409, detail="审核任务已处理，不能重复提交。")

    latest_assessment = get_latest_safety_assessment(patient_id)
    current_plan = get_current_plan_record(patient_id)
    task_valid = (
        latest_assessment is not None
        and task.get("safety_assessment_id") == latest_assessment.get("id")
        and bool(task.get("input_version"))
        and task.get("input_version") == latest_assessment.get("input_version")
        and (
            task.get("plan_record_id") is None
            or (
                current_plan is not None
                and (task.get("severity") == "emergency" or (
                    current_plan["plan_status"] == "current"
                    and current_plan["created_at"][:10] == date.today().isoformat()
                ))
                and task.get("plan_record_id") == current_plan.get("id")
                and (
                    task.get("plan_version") is None
                    or task.get("plan_version") == current_plan.get("version")
                )
            )
        )
    )
    if not task_valid:
        if (current_plan and current_plan["id"] == task.get("plan_record_id")
                and current_plan["created_at"][:10] != date.today().isoformat()
                and current_plan["execution_status"] != PlanExecutionStatus.BLOCKED_EMERGENCY.value):
            current_plan = invalidate_current_plan(patient_id, "每日计划已跨日，请重新打卡")
            mark_plan_stale(patient_id, "每日计划已跨日，请重新打卡")
        expired = expire_review_task(
            task["id"],
            "审核任务已过期：已有更新的评估/计划/输入",
        )
        execution = (
            current_plan.get("execution_status")
            if current_plan
            else derive_execution_status(
                (latest_assessment or {}).get("safety_status"),
                (latest_assessment or {}).get("safety_level"),
                (latest_assessment or {}).get("requires_doctor_review", False),
            )
        )
        return {
            "task": expired,
            "assessment": latest_assessment or {},
            "plan_record": current_plan,
            "execution_status": execution,
            "result": {},
            "daily_plan": (current_plan or {}).get("plan_json", {}),
            "expired": True,
        }

    if request.approved and latest_assessment["safety_status"] != "completed":
        raise HTTPException(409, detail="安全评估未完成，请重新评估后再批准计划。")
    result = None
    # Only a task created by the graph flow may resume the paused graph.
    if pending == "review" and task.get("source") in ("rehab_generate", "rehab_feedback"):
        result = await orchestrator.aresume_with_review(
            patient_id,
            {
                "approved": request.approved,
                "reviewer": request.reviewer,
                "notes": request.notes,
            },
        )
        if result.get("awaiting_review"):
            raise HTTPException(status_code=409, detail="审核未生效，流程仍处于等待状态。")

    resolved = resolve_review_task(
        task["id"], request.approved, request.reviewer, request.notes
    )
    plan_record = (
        get_plan_record(task["plan_record_id"])
        if task.get("plan_record_id")
        else get_current_plan_record(patient_id)
    )
    if request.approved:
        severity = task.get("severity")
        if severity == "emergency":
            execution = PlanExecutionStatus.BLOCKED_EMERGENCY.value
        else:
            execution = PlanExecutionStatus.ALLOWED_WITH_MONITORING.value
    else:
        execution = PlanExecutionStatus.BLOCKED_REJECTED.value
    if plan_record:
        if plan_record.get("plan_status") == "current":
            plan_record = activate_plan_record(plan_record["id"], execution)
        else:
            # Never activate a stale/superseded plan through review.
            execution = PlanExecutionStatus.STALE.value
            plan_record = block_current_plan(
                patient_id, execution, "审核不能激活已失效计划"
            ) or plan_record

    if result and result.get("followup_report"):
        save_report_record(
            patient_id, result["followup_report"], task.get("safety_assessment_id")
        )

    assessment = (
        get_safety_assessment(task["safety_assessment_id"])
        if task.get("safety_assessment_id")
        else get_latest_safety_assessment(patient_id)
    ) or {}
    plan_json = (plan_record or {}).get("plan_json") or (
        result.get("daily_plan", {}) if result else {}
    )
    return {
        "task": resolved,
        "assessment": assessment,
        "plan_record": plan_record,
        "execution_status": execution if plan_record else PlanExecutionStatus.MISSING.value,
        "result": result or {},
        "daily_plan": plan_json,
    }


def _review_response(patient_id: str, resolved: dict) -> RehabResponse:
    task = resolved["task"]
    assessment = resolved["assessment"]
    plan_record = resolved["plan_record"]
    result = resolved["result"]
    return RehabResponse(
        patient_id=patient_id,
        daily_plan=resolved.get("daily_plan", {}),
        safety_level=assessment.get("safety_level"),
        safety_status=assessment.get("safety_status", "not_evaluated"),
        safety_reasoning=assessment.get("reasoning", ""),
        safety_recommendation=assessment.get("recommendation", ""),
        requires_doctor_review=bool(assessment.get("requires_doctor_review")),
        followup_report=result.get("followup_report", {}),
        current_step=result.get("current_step", "human_review"),
        awaiting_feedback=False,
        awaiting_review=False,
        human_review_status=task.get("status", "unknown"),
        review_task_id=task["id"],
        review_task_status=task.get("status"),
        safety_assessment_id=assessment.get("id"),
        assessed_at=assessment.get("assessed_at", ""),
        input_version=assessment.get("input_version", ""),
        safety_source=assessment.get("source", ""),
        plan_status=(plan_record or {}).get("plan_status", "missing"),
        plan_execution_status=resolved["execution_status"],
        execution_reason=execution_reason(
            resolved["execution_status"], assessment.get("safety_level")
        ),
        doctor_notification_status=result.get("doctor_notification_status", "not_requested"),
        doctor_notification_detail=result.get("doctor_notification_detail", ""),
    )


@app.post("/api/v1/rehab/generate", response_model=RehabResponse)
async def generate_rehab_plan(request: RehabRequest):
    """
    核心 API：生成个性化康复计划 + 安全判读 + 随访报告。

    如果 daily_feedback 未提供，流程会在反馈采集节点暂停，
    返回 202 状态码并要求通过 POST /api/v1/rehab/{patient_id}/feedback
    提交反馈后继续执行。
    """
    try:
        check_pending_emergency(request.patient_id)
        orchestrator = get_orchestrator()
        ensure_patient(request.patient_id, request.model_dump())
        patient_state = prepare_inputs(normalize_observations({
            **request.model_dump(), "days_post_op": days_after(request.surgery_date),
        }))
        if (request.daily_feedback or "").strip():
            guard_rejection(patient_state)

        logger.info("Processing rehab plan for patient %s (type=%s)",
                     request.patient_id, request.surgery_type)

        # A new flow invalidates old pending review tasks but keeps them traceable.
        cancel_pending_review_tasks(
            request.patient_id, "新流程开始，上一轮审核任务失效"
        )
        # Do not let the homepage inherit the previous completed/normal result
        # while the new flow is waiting for feedback.
        record_safety_assessment(
            request.patient_id,
            {
                "assessment_status": "not_evaluated",
                "safety_level": None,
                "reasoning": "新流程开始，尚未完成安全评估",
                "recommendation": "等待本轮评估",
                "requires_doctor_review": False,
                "rule_matches": [],
            },
            source="rehab_generate_start",
            input_version=compute_input_version(patient_state),
        )
        result = orchestrator.run(patient_state)
        input_data = {**patient_state, **result}

        # 流程被中断，等待反馈提交
        if result.get("awaiting_feedback"):
            logger.info("Graph interrupted for patient %s, awaiting feedback",
                        request.patient_id)
            invalidate_current_plan(
                request.patient_id, "新流程等待反馈，旧计划不可执行"
            )
            mark_plan_stale(request.patient_id, "新流程等待反馈")
            return JSONResponse(
                status_code=202,
                content={
                    "status": "awaiting_feedback",
                    "patient_id": request.patient_id,
                    "message": "请提交患者日常反馈以继续康复计划生成",
                    "feedback_endpoint": f"/api/v1/rehab/{request.patient_id}/feedback",
                    "current_step": result.get("current_step", "awaiting_feedback"),
                    "plan_execution_status": PlanExecutionStatus.STALE.value,
                    "safety_status": "not_evaluated",
                    "safety_level": None,
                },
            )

        return finish_graph(request.patient_id, result, input_data, "rehab_generate")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to process patient %s", request.patient_id)
        raise HTTPException(
            status_code=500,
            detail=f"康复计划生成失败：{str(e)}",
        )


@app.get("/api/v1/patient/{patient_id}/history")
async def get_patient_history(patient_id: str):
    """
    读取当前进程中最近一次工作流快照。持久化历史见 plans 和 reports。
    """
    try:
        orchestrator = get_orchestrator()
        config = {"configurable": {"thread_id": patient_id}}
        state = orchestrator.graph.get_state(config)

        if state is None or state.values is None:
            return {"patient_id": patient_id, "history": [], "message": "无历史记录"}

        return {
            "patient_id": patient_id,
            "last_plan": state.values.get("daily_plan", {}),
            "last_safety_level": state.values.get("safety_level"),
            "last_safety_status": state.values.get("safety_status", "not_evaluated"),
            "current_step": state.values.get("current_step", "unknown"),
            "pending_interrupt": orchestrator.get_pending_interrupt(patient_id),
        }
    except Exception as e:
        logger.exception("Failed to get history for %s", patient_id)
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/rehab/{patient_id}/feedback", response_model=RehabResponse)
async def submit_rehab_feedback(patient_id: str, request: FeedbackRequest):
    """
    提交患者日常反馈以恢复被中断的康复流程。

    当 POST /api/v1/rehab/generate 返回 202（awaiting_feedback）时，
    调用此端点提交反馈数据，系统将继续执行安全判读和报告生成。
    """
    try:
        orchestrator = get_orchestrator()

        check_pending_emergency(patient_id)
        # 检查是否处于等待反馈状态（以 checkpoint 的 next 节点为准）
        pending = orchestrator.get_pending_interrupt(patient_id)
        if pending is None:
            raise HTTPException(
                status_code=409,
                detail=f"患者 {patient_id} 当前不在等待反馈状态，无需提交反馈。",
            )
        if pending != "feedback":
            raise HTTPException(
                status_code=409,
                detail=f"患者 {patient_id} 当前等待的是 {pending}，不能提交反馈。",
            )

        latest = get_latest_safety_assessment(patient_id)
        if not latest or latest["source"] != "rehab_generate_start":
            raise HTTPException(409, detail="反馈等待期间资料已更新，请重新开始评估。")

        # 构造恢复数据
        resume_data = {"daily_feedback": request.daily_feedback}
        if request.pain_score is not None:
            resume_data["pain_score"] = request.pain_score
        if request.rom is not None:
            resume_data["rom"] = request.rom

        logger.info("Resuming graph for patient %s with feedback", patient_id)
        result = await orchestrator.aresume_with_feedback(patient_id, resume_data)

        return finish_graph(patient_id, result, {**resume_data, **result}, "rehab_feedback")

    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to resume graph for patient %s", patient_id)
        raise HTTPException(
            status_code=500,
            detail=f"反馈提交失败：{str(e)}",
        )


@app.post("/api/v1/rehab/{patient_id}/review", response_model=RehabResponse)
async def submit_human_review(patient_id: str, request: ReviewRequest):
    """提交医生审核决定；未明确批准不会生成随访报告。"""
    try:
        resolved = await _resolve_review_decision(patient_id, request)
        return _review_response(patient_id, resolved)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to submit review for patient %s", patient_id)
        raise HTTPException(status_code=500, detail=f"审核提交失败：{str(e)}")


@app.get("/api/v1/patient/{patient_id}/review-tasks")
async def get_patient_review_tasks(patient_id: str, status: str = "pending"):
    """查询患者的审核任务；默认 pending，status=all 查询全部。"""
    try:
        tasks = list_review_tasks(
            patient_id, status=None if status == "all" else status
        )
        return {"patient_id": patient_id, "tasks": tasks, "total": len(tasks)}
    except Exception as e:
        logger.exception("Failed to list review tasks")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/patient/{patient_id}/review-tasks/{task_id}")
async def get_patient_review_task(patient_id: str, task_id: int):
    try:
        task = get_review_task(task_id)
        if not task or task.get("patient_id") != patient_id:
            raise HTTPException(status_code=404, detail="审核任务不存在")
        return task
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to get review task")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/patient/{patient_id}/review-tasks/{task_id}/resolve")
async def resolve_patient_review_task(
    patient_id: str, task_id: int, request: ReviewRequest
):
    """按 task_id 处理审核；如果图正暂停在 human_review，会一并恢复。"""
    try:
        task = get_review_task(task_id)
        if not task or task.get("patient_id") != patient_id:
            raise HTTPException(status_code=404, detail="审核任务不存在")
        resolved = await _resolve_review_decision(patient_id, request, task=task)
        return _review_response(patient_id, resolved)
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to resolve review task")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/order/parse")
async def parse_medical_order(file: UploadFile = File(...), patient_id: str = Form("")):
    """
    上传医嘱文档 → 提取文本 → LLM 解析为结构化数据。
    可选传入 patient_id 以自动存储解析记录。

    支持格式：PDF、Word (.docx)、文本 (.txt/.md)、图片 (.jpg/.png)。
    返回原始文本预览 + 结构化医嘱 JSON。
    """
    try:
        content = await file.read()
        result = process_uploaded_order(content, file.filename)
        parsed = result.get("parsed", {})
        raw_text = result.get("raw_text", "")
        error_msg = result.get("error", "")

        # 如果提供了 patient_id，自动存储
        record = None
        if patient_id and not error_msg:
            try:
                ensure_patient(patient_id)
                record = save_order_record(patient_id, file.filename, raw_text, parsed)
            except Exception as e:
                logger.warning("Failed to save order record: %s", e)

        return {
            "filename": file.filename,
            "raw_text_preview": raw_text[:2000],
            "parsed": parsed,
            "error": error_msg,
            "record_id": record["id"] if record else None,
            "confirmation_status": (
                "unconfirmed" if record else "not_stored"
            ),
            "requires_confirmation": True,
            "message": (
                "解析结果尚未确认，不会进入用药执行清单；请人工确认后再使用。"
            ),
        }
    except Exception as e:
        logger.exception("Failed to parse uploaded order")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/patient/{patient_id}/orders")
async def get_patient_orders(patient_id: str):
    """获取患者所有医嘱/病历上传记录列表。"""
    try:
        orders = get_order_records(patient_id)
        return {"patient_id": patient_id, "orders": orders, "total": len(orders)}
    except Exception as e:
        logger.exception("Failed to get order records")
        raise HTTPException(status_code=500, detail=str(e))


@app.get("/api/v1/patient/{patient_id}/orders/{order_id}")
async def get_patient_order_detail(patient_id: str, order_id: int):
    """获取单条医嘱记录完整详情（含解析数据）。"""
    try:
        order = get_order_detail(order_id)
        if not order:
            raise HTTPException(status_code=404, detail="医嘱记录不存在")
        return order
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to get order detail")
        raise HTTPException(status_code=500, detail=str(e))


@app.post("/api/v1/patient/{patient_id}/orders/{order_id}/confirm")
async def confirm_patient_order(
    patient_id: str, order_id: int, request: OrderConfirmRequest
):
    """人工确认解析结果；只有确认后才允许进入用药执行清单。"""
    try:
        order = get_order_detail(order_id)
        if not order:
            raise HTTPException(status_code=404, detail="医嘱记录不存在")
        if order.get("patient_id") != patient_id:
            raise HTTPException(status_code=404, detail="医嘱记录不属于该患者")
        if order["confirmed"]:
            return order
        if rehab_fields(order["parsed_data"]):
            clinical_input_changed(patient_id, "已确认新的康复医嘱，请重新评估")
        confirmed = confirm_order_record(order_id, request.reviewer)
        return confirmed
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to confirm order")
        raise HTTPException(status_code=500, detail=str(e))


# ── 异常处理 ────────────────────────────────────

@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.detail, "status_code": exc.status_code},
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    logger.exception("Unhandled exception")
    return JSONResponse(
        status_code=500,
        content={"error": "Internal server error", "detail": "服务异常，请稍后重试。"},
    )


# ── 启动入口 ─────────────────────────────────────

if __name__ == "__main__":
    host = os.getenv("API_HOST", "127.0.0.1")
    port = int(os.getenv("API_PORT", "8001"))
    logger.info("Starting OrthoRehab API on %s:%d", host, port)
    uvicorn.run(app, host=host, port=port)

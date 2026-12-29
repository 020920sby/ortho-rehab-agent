"""Patient conversation with a deterministic emergency path before retrieval."""
import logging
import re

from fastapi import APIRouter, HTTPException, Response, Request

from src.agents.rehab_chat import (
    CHAT_SYSTEM_PROMPT, chat_guidance, confirmed_warning, conversation_messages, emergency_clues,
    emergency_reply, symptom_scope,
)
from src.agents.safety_sentinel import OrthoSafetySentinel
from src.agents.chat_safety import SafetyTurn, change_context, recent_safety_history, safety_turn
from src.agents.chat_orders import (
    add_filed_aid_limits, add_missing_limits, asks_to_train, complete_handoff, interpret_order, needs_orders, rehab_context,
)
from src.api.contracts import ChatRequest, ChatResponse
from src.api.plan_state import plan_input_is_current, record_assessment_and_plan
from src.db.persistence import (
    block_current_plan, cancel_pending_review_tasks, ensure_patient, get_confirmed_orders, get_current_plan_record,
    get_patient, get_pending_review_task, get_plan_history, get_recent_chat, get_today_checkin,
    get_today_exercises, get_today_medication_logs, mark_plan_stale, save_chat_exchange,
)
from src.domain.risk_contract import PlanExecutionStatus, execution_reason
from src.agents.chat_orders import close_unverified_load_lookup
from src.models.llm_client import get_llm_client

logger = logging.getLogger(__name__)
router = APIRouter()


def _build_patient_context(patient_id: str) -> str:
    """构建患者当前状态上下文，注入到 AI 管家对话中。"""
    patient = get_patient(patient_id)
    if not patient:
        return ""

    parts = []
    parts.append("【当前患者信息】")

    surgery_type = patient.get("surgery_type", "")
    surgery_date = patient.get("surgery_date", "")
    if surgery_type:
        parts.append(f"手术类型：{surgery_type}")
    if surgery_date:
        parts.append(f"手术日期：{surgery_date}")
        from datetime import datetime as _dt
        try:
            surgery_dt = _dt.strptime(surgery_date, "%Y-%m-%d")
            days = (_dt.now() - surgery_dt).days
            parts.append(f"术后天数：第{days}天")
        except ValueError:
            pass

    # 今日打卡数据
    checkin = get_today_checkin(patient_id)
    if checkin:
        parts.append(f"今日疼痛评分：{checkin.get('pain_score', '未记录')}/10")
        rom = checkin.get("rom", "")
        if rom:
            parts.append(f"今日活动度：{rom}")
        feedback = checkin.get("daily_feedback", "")
        if feedback:
            parts.append(f"今日自述：{feedback}")

    # 用药记录
    med_logs = get_today_medication_logs(patient_id)
    if med_logs:
        taken = [m for m in med_logs if m.get("taken")]
        not_taken = [m for m in med_logs if not m.get("taken") and m.get("skipped_reason")]
        if not_taken:
            parts.append(f"未服用药物：{', '.join(m['drug_name'] for m in not_taken)}")
        if taken:
            parts.append(f"已服用药物：{', '.join(m['drug_name'] for m in taken)}")

    # 训练完成情况
    exercises = get_today_exercises(patient_id)
    if exercises:
        done = sum(1 for e in exercises if e.get("completed"))
        total = len(exercises)
        parts.append(f"今日训练完成：{done}/{total}项")

    if len(parts) == 1:
        return ""  # 无有效数据

    current = get_current_plan_record(patient_id)
    if current and current["plan_status"] == "current" and plan_input_is_current(current, patient_id):
        parts.append("计划执行状态：" + execution_reason(current["execution_status"], None))
    else:
        parts.append("暂无已核实可执行的当前计划。")
    return "\n".join(parts)


def _pause_for_review(signals: dict, assessment: dict | None, pending: dict | None) -> None:
    patient_id = signals["patient_id"]
    severity = assessment["safety_level"] if assessment else pending["severity"]
    emergency = severity == "emergency"
    if assessment and (not pending or pending.get("severity") != severity):
        cancel_pending_review_tasks(patient_id, "新对话出现紧急风险" if emergency else "新对话出现需核对的风险")
        record_assessment_and_plan(patient_id, assessment, "chat", signals)
    status = (PlanExecutionStatus.BLOCKED_EMERGENCY if emergency
              else PlanExecutionStatus.BLOCKED_PENDING_REVIEW)
    reason = "紧急风险待复核" if emergency else "新症状待复核"
    block_current_plan(patient_id, status.value, reason)
    mark_plan_stale(patient_id, reason)


def _screen_chat(query: str, server_history: list, signals: dict, pending: dict | None):
    history = recent_safety_history(server_history)
    current, education = symptom_scope(query)
    confirmed = confirmed_warning(query, history)
    if confirmed:
        signals["confirmed_warning_source"] = confirmed
        current += "。" + confirmed
    change = change_context(current, history, expired=server_history[-2:] if not history else None)
    if change.previous:
        signals["change_source"] = change.previous
        current = change.previous + "。" + current
    clues = emergency_clues(current, sudden=change.sudden)
    sentinel = OrthoSafetySentinel()
    scoped = {**signals, "daily_feedback": current}
    triage = sentinel._rule_based_assessment(scoped, extra_phrases=clues.values())
    if triage["safety_level"] == "emergency" or (pending and pending.get("severity") == "emergency"):
        # Never replace a pending emergency with a benign assessment for a later turn.
        _pause_for_review(signals, triage if triage["safety_level"] == "emergency" else None, pending)
        return SafetyTurn("emergency", emergency_reply(current, clues)), "", False

    visible = current if confirmed else query
    turn = change.follow_up or safety_turn(visible, history)
    if turn and turn.review:
        signals.update(chat_safety_event=turn.kind, chat_review_required=True)
        safety = sentinel._rule_based_assessment({**signals, "daily_feedback": current})
        if safety["safety_level"] != "warning":
            raise ValueError("chat safety policy and rule configuration disagree")
        _pause_for_review(signals, safety, pending)
    if not turn and pending and asks_to_train(query):
        turn = SafetyTurn("review_pending", "当前有待复核的记录，先不要继续训练。请向负责团队核实限制和恢复条件，聊天不能批准执行。")
    return turn, visible, education


_PAGE_QUERY = re.compile(r"训练(?:页面|页|计划)|计划(?:页面|页|版本)")
_PAGE_CHOICE = re.compile(r"两个|两张|两个页面|同名|一样|哪个|哪一|版本|旧页|新页")
_PAGE_ACTION = re.compile(r"打卡|记录|完成|成功|记完|按哪个|怎么记|提交|核对")
_OTHER_TASK = re.compile(r"(?:另外|顺便|还有|同时|再)(?:[^。！？]{0,16})(?:解释|介绍|是什么|为什么|疼|痛|出血|发热|药|复诊|支具|拐杖)")
def plan_page_advice(query: str, patient_id: str, pending: dict | None):
    """Read only the actual patient's plan history. No write credential is given to chat.
    A page version identifies a plan, not the physical page in the user's device.
    A separate submission must still pass the existing permission and action checks.
    """
    if not (_PAGE_QUERY.search(query) and _PAGE_CHOICE.search(query) and _PAGE_ACTION.search(query)) or _OTHER_TASK.search(query):
        return None
    if re.search(r"胸痛|胸闷|呼吸困难|出血|晕倒|发热|头晕|疼痛|摔倒|伤口", query):
        return None
    history = get_plan_history(patient_id, limit=2)
    # Scope must be verified before reading even the plan version.
    if any(plan.get("patient_id") != patient_id for plan in history):
        return SafetyTurn("plan_page_readonly", "无法核实当前计划来源，请重新打开本人的训练页面核对；未确认前不要提交。")
    latest = history[0] if history else None
    executable = bool(latest and latest.get("plan_status") == "current"
        and latest.get("execution_status") in (PlanExecutionStatus.ALLOWED.value, PlanExecutionStatus.ALLOWED_WITH_MONITORING.value)
        and not pending and plan_input_is_current(latest, patient_id))
    if not executable:
        reason = ("（有待复核记录）" if pending else
                  f"（最近记录版本{latest['version']}，当前状态不能据此确认可执行）" if latest else "")
        return SafetyTurn("plan_page_readonly", "没有核实到当前可执行的有效训练页面"+reason+"。请先刷新并核实计划与安全状态；不要按旧页提交、覆盖或改挂记录。聊天未替你记录或批准训练。")
    text = f"档案中的当前有效训练计划是版本{latest['version']}（计划编号{latest['id']}）。"
    if latest.get("execution_status") == PlanExecutionStatus.ALLOWED_WITH_MONITORING.value:
        text += "该计划要求密切监测，仍须遵守原有条件。"
    if len(history) > 1:
        older=history[1]
        if older.get("plan_status") != "current" or older.get("execution_status") in (PlanExecutionStatus.STALE.value,PlanExecutionStatus.MISSING.value):
            text += f"版本{older['version']}不是当前有效版本，不要用旧页提交。"
        else:
            text += f"另有版本{older['version']}，不能仅凭动作同名认定哪个页面可用。"
    else:
        text += "目前只核对到一个计划版本，不能确认另一张已打开的页面来源。"
    return SafetyTurn("plan_page_readonly", text+"我看不到你手机中两张页面具体对应的位置；请重新进入已核实的当前有效计划，核对页面版本与目标动作身份，不要只看同名。提交后要看到明确成功回执，再刷新当前有效计划，核对同一个目标动作仍显示已完成。若失败，保留原记录，核对计划版本及动作身份，不要改挂旧页或覆盖。聊天不代你提交，实际写入仍须通过权限校验。")


def _model_reply(request: ChatRequest, history: list, focus: str, retrieve: bool,
                 surgery_type: str, restrictions: str, records: list[dict] | None = None) -> tuple[str, str]:
    user_query = request.messages[-1]["content"].strip()
    rag_context = ""
    if retrieve:
        try:
            from src.rag.vector_store import OrthoVectorStore
            docs = OrthoVectorStore().search(
                query=f"{surgery_type} 术后康复 {user_query}" if surgery_type else user_query,
                n_results=2, surgery_type=surgery_type or None,
            )
            rag_context = "\n\n".join(
                f"【参考资料 {i+1} — 来源：{doc['metadata'].get('source', '未知')} | "
                f"{doc['metadata'].get('section', '')}】\n{doc['content'][:350]}"
                for i, doc in enumerate(docs or [])
            )
        except Exception as exc:
            logger.warning("RAG retrieval failed for chat: %s", type(exc).__name__)
    patient = _build_patient_context(request.patient_id) or "无额外记录，结合对话作答。"
    references = f"\n\n【循证知识库参考（基于当前问题检索）】\n{rag_context}" if rag_context else ""
    system = CHAT_SYSTEM_PROMPT.format(focus=focus, patient_context=patient + restrictions + references)
    reply = get_llm_client().chat(
        messages=conversation_messages(system, history, request.messages),
        temperature=0.7, max_tokens=1024,
    )
    if not reply.strip():
        raise ValueError("empty provider reply")
    reply = add_missing_limits(user_query, reply)
    reply = add_filed_aid_limits(user_query, reply, records or [])
    reply = close_unverified_load_lookup(user_query, reply, records or [])
    return complete_handoff(user_query, reply), "rag" if rag_context else "chat"


@router.post("/api/v1/chat", response_model=ChatResponse)
async def chat_endpoint(request: ChatRequest, response: Response, http: Request):
    """Screen risks before interpreting orders. Only open questions reach the model."""
    try:
        patient_id = request.patient_id
        from src.record_bridge.service import get_scope,respond
        bridge_scope=get_scope(http,patient_id)
        surgery = ensure_patient(patient_id).get("surgery_type", "")
        query = request.messages[-1]["content"].strip()
        signals = {"patient_id": patient_id, "daily_feedback": query, "surgery_type": surgery}
        history = get_recent_chat(patient_id, limit=10, include_clarification=True)
        pending = get_pending_review_task(patient_id)
        turn, visible, education = _screen_chat(query, history, signals, pending)
        records = []
        if not turn and bridge_scope:
            turn=respond(bridge_scope,request,get_llm_client,pending)
        if not turn:
            turn = plan_page_advice(query, patient_id, pending)
        if not turn and needs_orders(query):
            records = get_confirmed_orders(patient_id)
            turn = interpret_order(query, records)
        if turn:
            reply, route = turn.reply, "rule"
            response.headers["X-Chat-Policy"] = turn.kind
        else:
            focus, retrieve = chat_guidance(visible, education)
            limits = rehab_context(query, records)
            reply, route = _model_reply(request, history, focus, retrieve and not limits, surgery, limits, records)

        response.headers["X-Chat-Route"] = route
        marker = turn.clarification if isinstance(turn, SafetyTurn) else ""
        save_chat_exchange(patient_id, query, reply, marker)
        return ChatResponse(reply=reply, patient_id=patient_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("Chat failed: %s", type(exc).__name__)
        raise HTTPException(status_code=500, detail="AI 服务暂时不可用，请稍后重试") from exc


@router.get("/api/v1/patient/{patient_id}/chat/history")
async def get_chat_history(patient_id: str, limit: int = 50):
    """获取患者聊天历史记录（前端加载用）。"""
    try:
        history = get_recent_chat(patient_id, limit=limit)
        # 转换为前端 Message 格式
        messages = [
            {
                "id": i + 1,
                "role": h["role"],
                "created_at": h["created_at"],
                "content": h["content"],
            }
            for i, h in enumerate(history)
        ]
        return {"patient_id": patient_id, "messages": messages, "total": len(messages)}
    except Exception as e:
        logger.exception("Failed to get chat history for %s", patient_id)
        raise HTTPException(status_code=500, detail=str(e))

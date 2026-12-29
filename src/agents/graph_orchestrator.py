"""Rehab orchestration with explicit feedback and review interrupts."""
import os
import logging
from typing import TypedDict, List, Dict, Any, Literal, Optional
from datetime import datetime, timedelta

from dotenv import load_dotenv
load_dotenv()

from langgraph.graph import END, StateGraph
from langgraph.types import interrupt, Command
from langgraph.checkpoint.memory import InMemorySaver

from src.domain.observations import days_after, normalize_observations
from src.agents.rehab_planner import RehabPlanner
from src.agents.safety_sentinel import OrthoSafetySentinel
from src.agents.followup_reporter import FollowupReporter
from src.domain.input_version import compute_input_version
from src.domain.safety import AssessmentStatus, coerce_risk_level

logger = logging.getLogger(__name__)


# ── 共享状态定义 ──────────────────────────────────

class OrthoRehabState(TypedDict, total=False):
    """骨科康复智能体的共享状态。total=False 表示所有字段可选。"""

    # 患者基础信息
    patient_id: str
    surgery_type: str
    surgery_date: str
    days_post_op: int

    # 当日康复数据
    pain_score: int
    rom: str
    symptoms: List[str]
    structured_symptoms: Dict[str, Any]
    walking_ability: str
    daily_feedback: str
    doctor_orders: str
    pain_trend: str
    rom_trend: str
    completion_rate: float
    vital_signs: str

    # 扩展字段（安全规则匹配用）
    knee_flexion: Optional[int]
    extension_deficit: Optional[int]
    calf_swelling: Optional[bool]
    calf_pain: Optional[bool]
    wound_redness: Optional[bool]
    fever: Optional[bool]
    acute_onset: Optional[bool]
    unable_to_bear_weight: Optional[bool]
    sudden_pop: Optional[bool]
    rapid_swelling: Optional[bool]

    # 系统生成内容
    recovery_phase: str
    daily_plan: Dict[str, Any]

    # 确定性预筛查（在模型生成之前）
    triage_status: str  # not_run | completed | failed
    triage_level: Optional[str]
    triage_rule_matches: List[Dict[str, Any]]

    # 安全判读：风险等级与评估完成状态必须分开
    safety_level: Optional[str]  # normal | attention | warning | emergency | None
    safety_status: str  # not_evaluated | completed | failed
    safety_reasoning: str
    safety_recommendation: str
    safety_requires_doctor_review: bool
    safety_sources: List[str]
    rule_matches: List[Dict[str, Any]]

    # 规划器实际输入（不能回填恢复后的最新状态）
    plan_input_snapshot: Dict[str, Any]
    plan_input_version: str

    # 随访报告
    followup_report: Dict[str, Any]

    # 流程控制
    current_step: str
    human_review_approved: bool
    human_review_status: str  # not_required | pending | approved | rejected
    human_review_notes: str
    human_review_reviewer: str
    awaiting_feedback: bool
    awaiting_review: bool
    doctor_notification_status: str  # not_requested | not_implemented
    doctor_notification_detail: str
    node_error: Optional[str]
    error: str


# ── 编排器 ───────────────────────────────────────

class OrthoRehabOrchestrator:
    """
    骨科康复多智能体编排器。

    工作流：
    init → triage → [collect_feedback → triage] → generate_plan → safety_assessment
       ├─ normal/attention → generate_report → END
       ├─ warning → human_review → generate_report → END
       └─ emergency → alert_doctor → END

    异常路径：
    任一关键节点（generate_plan / safety_assessment / generate_report）
    异常 → handle_error → END
    """

    def __init__(self, *, checkpointer=None):
        self.planner = RehabPlanner()
        self.sentinel = OrthoSafetySentinel()
        self.reporter = FollowupReporter(mode=os.getenv("REPORT_MODE", "template"))
        # Saver lifetime belongs to its caller. Never switch storage on import.
        self.checkpointer = checkpointer if checkpointer is not None else InMemorySaver()
        self.graph = self._build_graph()

    def _build_graph(self):
        """构建 LangGraph 状态图。"""
        workflow = StateGraph(OrthoRehabState)

        # 注册节点
        workflow.add_node("init", self._init_state)
        workflow.add_node("triage_initial", self._triage_node)
        workflow.add_node("triage_final", self._triage_node)
        workflow.add_node("generate_plan", self._generate_plan_node)
        workflow.add_node("collect_feedback", self._collect_feedback_node)
        workflow.add_node("safety_assessment", self._safety_assessment_node)
        workflow.add_node("generate_report", self._generate_report_node)
        workflow.add_node("alert_doctor", self._alert_doctor_node)
        workflow.add_node("human_review", self._human_review_node)
        workflow.add_node("handle_error", self._handle_error_node)

        # 入口
        workflow.set_entry_point("init")

        # 初始 triage：只做确定性筛查，不生成计划。
        workflow.add_edge("init", "triage_initial")
        workflow.add_conditional_edges(
            "triage_initial",
            self._initial_route,
            {
                "continue": "collect_feedback",
                "ready": "generate_plan",
                "emergency": "alert_doctor",
                "handle_error": "handle_error",
            },
        )

        # 反馈采集后再 triage，确保使用最新疼痛/ROM 输入。
        workflow.add_edge("collect_feedback", "triage_final")
        workflow.add_conditional_edges(
            "triage_final",
            self._route_after_triage,
            {
                "continue": "generate_plan",
                "emergency": "alert_doctor",
                "handle_error": "handle_error",
            },
        )

        # generate_plan → 检查错误，正常则 safety_assessment，异常则 handle_error
        workflow.add_conditional_edges(
            "generate_plan",
            self._route_after_plan,
            {
                "continue": "safety_assessment",
                "handle_error": "handle_error",
            },
        )

        # safety_assessment → 条件分支（安全检查 + 错误检查）
        workflow.add_conditional_edges(
            "safety_assessment",
            self._route_after_safety,
            {
                "normal": "generate_report",
                "attention": "generate_report",
                "warning": "human_review",
                "emergency": "alert_doctor",
                "human_review": "human_review",
                "handle_error": "handle_error",
            },
        )

        # human_review → 医生决定：批准才生成报告，拒绝进入降级流程
        workflow.add_conditional_edges(
            "human_review",
            self._route_after_review,
            {
                "approved": "generate_report",
                "rejected": "handle_error",
                "handle_error": "handle_error",
            },
        )

        # generate_report → 检查错误，正常则结束
        workflow.add_conditional_edges(
            "generate_report",
            self._route_after_report,
            {
                "continue": END,
                "handle_error": "handle_error",
            },
        )

        # 终点边
        workflow.add_edge("alert_doctor", END)
        workflow.add_edge("handle_error", END)

        return workflow.compile(checkpointer=self.checkpointer)

    # ── 节点实现 ──────────────────────────────────

    _VOLATILE_FIELDS = (
        "daily_plan", "recovery_phase", "followup_report",
        "plan_input_snapshot", "plan_input_version",
        "safety_status", "safety_level", "safety_reasoning",
        "safety_recommendation", "safety_requires_doctor_review",
        "safety_sources", "rule_matches",
        "triage_status", "triage_level", "triage_rule_matches",
        "human_review_approved", "human_review_status",
        "human_review_notes", "human_review_reviewer",
        "awaiting_feedback", "awaiting_review",
        "doctor_notification_status", "doctor_notification_detail",
        "node_error", "error",
    )

    def _reset_volatile_state(self, state: Dict[str, Any]) -> Dict[str, Any]:
        """Start a new flow without inheriting the previous run's result state."""
        for field in self._VOLATILE_FIELDS:
            state.pop(field, None)
        state["daily_plan"] = {}
        state["recovery_phase"] = ""
        state["followup_report"] = {}
        state["plan_input_snapshot"] = {}
        state["plan_input_version"] = ""
        state["safety_status"] = AssessmentStatus.NOT_EVALUATED.value
        state["safety_level"] = None
        state["safety_reasoning"] = ""
        state["safety_recommendation"] = ""
        state["safety_requires_doctor_review"] = False
        state["safety_sources"] = []
        state["rule_matches"] = []
        state["triage_status"] = "not_run"
        state["triage_level"] = None
        state["triage_rule_matches"] = []
        state["human_review_approved"] = False
        state["human_review_status"] = "not_required"
        state["human_review_notes"] = ""
        state["human_review_reviewer"] = ""
        state["awaiting_feedback"] = False
        state["awaiting_review"] = False
        state["doctor_notification_status"] = "not_requested"
        state["doctor_notification_detail"] = ""
        state["node_error"] = None
        return state

    def _init_state(self, state: OrthoRehabState) -> OrthoRehabState:
        """初始化状态：计算术后天数，填充默认值。"""
        state.update(normalize_observations(state))
        if state.get("days_post_op") is None:
            state["days_post_op"] = days_after(state.get("surgery_date"))
        state["current_step"] = "init"
        logger.info("Initialized state for patient %s, days_post_op=%d",
                     state.get("patient_id"), state.get("days_post_op"))
        return state

    def _triage_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """Deterministic danger screening before any model generation."""
        state["current_step"] = "triage"
        try:
            result = self.sentinel._rule_based_assessment(dict(state))
            level = coerce_risk_level(result.get("safety_level"))
            state["triage_status"] = "completed"
            state["triage_level"] = level
            state["triage_rule_matches"] = result.get("rule_matches", [])
            state["rule_matches"] = result.get("rule_matches", [])
            state["safety_sources"] = ["triage_rule_engine"]
            state["node_error"] = None

            # Triage is not the full assessment. Only an emergency is terminal
            # before model generation; otherwise safety stays not_evaluated.
            if level == "emergency":
                state["safety_status"] = AssessmentStatus.COMPLETED.value
                state["safety_level"] = "emergency"
                state["safety_reasoning"] = result.get("reasoning", "")
                state["safety_recommendation"] = result.get("recommendation", "")
                state["safety_requires_doctor_review"] = True
            else:
                state["safety_status"] = AssessmentStatus.NOT_EVALUATED.value
                state["safety_level"] = None
                state["safety_reasoning"] = (
                    f"确定性筛查：{result.get('reasoning', '')}"
                )
                state["safety_recommendation"] = (
                    "确定性筛查未发现紧急信号；完整安全评估将在生成计划后执行"
                )
                state["safety_requires_doctor_review"] = False
        except Exception as exc:
            logger.exception("Deterministic triage failed for patient %s",
                             state.get("patient_id"))
            state["triage_status"] = "failed"
            state["triage_level"] = None
            state["triage_rule_matches"] = []
            state["safety_status"] = AssessmentStatus.FAILED.value
            state["safety_level"] = None
            state["safety_reasoning"] = f"确定性危险信号筛查失败：{exc}"
            state["safety_recommendation"] = "筛查未完成，必须人工复核"
            state["safety_requires_doctor_review"] = True
            state["safety_sources"] = []
            state["rule_matches"] = []
            state["node_error"] = f"Triage failed: {exc}"
        return state

    def _generate_plan_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """生成康复计划。异常时设 node_error，由条件边路由到 handle_error。"""
        try:
            # Capture the actual planner input before the plan is generated.
            planner_input = {
                key: value for key, value in dict(state).items()
                if key not in ("plan_input_snapshot", "plan_input_version")
            }
            state["plan_input_snapshot"] = planner_input
            state["plan_input_version"] = compute_input_version(planner_input)
            plan = self.planner.generate_plan(dict(planner_input))
            state["daily_plan"] = plan
            state["recovery_phase"] = plan.get("recovery_phase", state.get("recovery_phase", "急性期"))
            state["current_step"] = "generate_plan"
            state["node_error"] = None
            logger.info("Plan generated for patient %s", state.get("patient_id"))
        except Exception as e:
            logger.exception("Plan generation failed for patient %s", state.get("patient_id"))
            state["node_error"] = f"Plan generation failed: {str(e)}"
            state["current_step"] = "generate_plan_failed"
        return state

    def _collect_feedback_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """
        反馈采集节点 — 人机协同暂停点。

        如果 daily_feedback 已包含在初始请求中，直接跳过。
        否则调用 interrupt() 暂停图执行，等待外部通过
        POST /api/v1/rehab/{patient_id}/feedback 提交反馈后恢复。
        """
        state["current_step"] = "collect_feedback"

        # 已有反馈则跳过中断
        existing = state.get("daily_feedback", "")
        if existing and existing.strip():
            logger.debug("Feedback already present for patient %s, skipping interrupt",
                         state.get("patient_id"))
            state["awaiting_feedback"] = False
            return state

        # 暂停等待外部反馈
        state["awaiting_feedback"] = True
        logger.info("Awaiting feedback for patient %s — graph interrupted", state.get("patient_id"))

        submitted = interrupt({
            "type": "feedback_required",
            "patient_id": state.get("patient_id"),
            "message": "请提交患者日常反馈以继续康复计划生成",
        })

        # 恢复执行后更新状态
        if isinstance(submitted, dict):
            new_feedback = submitted.get("daily_feedback", "")
            if new_feedback:
                state["daily_feedback"] = new_feedback
            if submitted.get("pain_score") is not None:
                state["pain_score"] = int(submitted["pain_score"])
            if submitted.get("rom") is not None:
                # An updated measurement replaces the previously parsed pair.
                state["rom"] = str(submitted["rom"])
                state["structured_symptoms"] = {
                    k: v for k, v in state.get("structured_symptoms", {}).items()
                    if k not in ("knee_flexion", "extension_deficit")
                }
                state["knee_flexion"] = state["extension_deficit"] = None
                state.update(normalize_observations(state))
        elif isinstance(submitted, str) and submitted.strip():
            state["daily_feedback"] = submitted

        state["awaiting_feedback"] = False
        logger.info("Feedback received for patient %s", state.get("patient_id"))
        return state

    def _safety_assessment_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """安全判读节点——双路判读。异常时设 node_error，路由到 handle_error。"""
        try:
            result = self.sentinel.assess(dict(state))
            status = result.get("assessment_status", AssessmentStatus.FAILED.value)
            if status not in {s.value for s in AssessmentStatus}:
                status = AssessmentStatus.FAILED.value
            level = coerce_risk_level(result.get("safety_level"))
            if status == AssessmentStatus.COMPLETED.value and level is None:
                status = AssessmentStatus.FAILED.value

            state["safety_status"] = status
            state["safety_level"] = level
            state["safety_reasoning"] = result.get("reasoning", "")
            state["safety_recommendation"] = result.get("recommendation", "")
            state["safety_requires_doctor_review"] = bool(
                result.get("requires_doctor_review")
            )
            state["safety_sources"] = result.get("sources", [result.get("source", "")])
            state["rule_matches"] = result.get("rule_matches", [])
            state["current_step"] = "safety_assessment"
            state["node_error"] = None

            logger.info(
                "Safety assessment: status=%s level=%s for patient %s",
                status, level, state.get("patient_id"),
            )
            if level in ("warning", "emergency") or status == "failed":
                logger.warning(
                    "Patient %s: status=%s level=%s, reason=%s",
                    state.get("patient_id"), status, level,
                    state.get("safety_reasoning"),
                )
        except Exception as e:
            logger.exception("Safety assessment failed for patient %s", state.get("patient_id"))
            state["node_error"] = f"Safety assessment failed: {str(e)}"
            state["current_step"] = "safety_assessment_failed"
            # 评估失败必须显式标记；保留确定性筛查的风险等级，绝不默认 normal。
            triage_level = coerce_risk_level(state.get("triage_level"))
            state["safety_status"] = AssessmentStatus.FAILED.value
            state["safety_level"] = (
                triage_level if triage_level in ("attention", "warning", "emergency")
                else None
            )
            state["safety_reasoning"] = f"安全判读异常：{e}"
            state["safety_recommendation"] = "安全判读未完成，必须人工复核"
            state["safety_requires_doctor_review"] = True
            state["safety_sources"] = ["triage_rule_engine"]
            state["rule_matches"] = state.get("triage_rule_matches", [])
        return state

    def _generate_report_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """生成随访报告。异常时设 node_error，路由到 handle_error。"""
        try:
            report = self.reporter.generate_report(dict(state))
            state["followup_report"] = report
            state["current_step"] = "generate_report"
            state["node_error"] = None
            logger.info("Report generated for patient %s: %s",
                         state.get("patient_id"), report.get("report_id"))
        except Exception as e:
            logger.exception("Report generation failed for patient %s", state.get("patient_id"))
            state["node_error"] = f"Report generation failed: {str(e)}"
            state["current_step"] = "generate_report_failed"
        return state

    def _handle_error_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """
        错误处理节点 — 遵守“风险等级与评估状态分离”的降级兜底。

        规划器失败时，完整 AI 安全判读尚未执行，只能使用确定性 triage 结果；
        绝不能把 triage normal 当作“安全”而返回 normal。
        """
        error_msg = state.get("node_error", "Unknown error")
        failed_step = state.get("current_step", "unknown")
        patient_id = state.get("patient_id", "unknown")
        triage_level = coerce_risk_level(state.get("triage_level"))

        logger.error("Error handled for patient %s at step %s: %s",
                     patient_id, failed_step, error_msg)

        state["current_step"] = "error_handled"

        if failed_step == "generate_plan_failed":
            # 模型规划失败：完整安全评估未执行；只有确定性 triage 可用。
            if triage_level == "emergency":
                state["safety_status"] = AssessmentStatus.COMPLETED.value
                state["safety_level"] = "emergency"
            else:
                state["safety_status"] = AssessmentStatus.FAILED.value
                state["safety_level"] = (
                    triage_level if triage_level in ("attention", "warning") else None
                )
            state["safety_reasoning"] = (
                f"规划器在「{failed_step}」失败：{error_msg}；"
                f"确定性筛查结果：{triage_level or '未发现明确危险信号'}"
            )
            state["safety_recommendation"] = (
                "规划器未完成，训练计划不可执行；请医生人工复核"
            )
            state["safety_sources"] = ["triage_rule_engine"]
            state["rule_matches"] = state.get("triage_rule_matches", [])
        elif failed_step == "human_review":
            # 医生拒绝：保留已有风险等级，明确标记需要后续处理。
            if not state.get("safety_level"):
                state["safety_level"] = triage_level
            state["safety_reasoning"] = (
                f"医生审核未通过：{error_msg}；原判读：{state.get('safety_reasoning', '')}"
            )
            state["safety_recommendation"] = "医生未批准当前方案，请按审核意见处理"
            state["safety_status"] = (
                state.get("safety_status") or AssessmentStatus.FAILED.value
            )
        else:
            # 报告生成失败或安全评估异常：保留已完成的风险结果；没有则 fail-closed。
            if state.get("safety_status") not in ("completed", "failed"):
                state["safety_status"] = AssessmentStatus.FAILED.value
            if not state.get("safety_level"):
                state["safety_level"] = (
                    triage_level if triage_level in ("attention", "warning", "emergency")
                    else None
                )
            state["safety_reasoning"] = (
                f"系统在「{failed_step}」步骤处理异常：{error_msg}；"
                f"原判读：{state.get('safety_reasoning', '')}"
            )
            state["safety_recommendation"] = (
                "系统异常，需医生人工复核；复核前不要执行训练计划"
            )
            state["safety_sources"] = list(dict.fromkeys(
                [*(state.get("safety_sources") or []), "triage_rule_engine"]
            ))
            state["rule_matches"] = state.get(
                "rule_matches", state.get("triage_rule_matches", [])
            )

        state["safety_requires_doctor_review"] = True

        # 降级报告：明确携带风险契约字段，避免下游把异常当作 normal。
        state["followup_report"] = {
            "report_id": f"ERR-{datetime.now().strftime('%Y%m%d%H%M%S')}",
            "patient_id": patient_id,
            "generated_at": datetime.now().isoformat(),
            "safety_status": state.get("safety_status"),
            "safety_level": state.get("safety_level"),
            "triage_level": triage_level,
            "requires_doctor_review": True,
            "summary": f"系统在「{failed_step}」步骤遇到异常，请人工审核患者状态。",
            "progress_assessment": {
                "pain_control": "unknown",
                "rom_progress": "unknown",
                "functional_status": "unknown",
                "compliance": "unknown",
            },
            "key_findings": [f"系统处理异常，部分数据缺失 — {failed_step}"],
            "risk_alerts": [
                f"系统异常 - 建议人工全面评估患者状态；triage={triage_level or 'unknown'}"
            ],
            "recommendations": [
                "请医生手动审核患者数据",
                "检查系统日志排查异常原因",
                "在医生复核前不要执行训练计划",
            ],
            "next_review": "立即",
            "export_format_markdown": (
                f"# 系统异常报告\n\n"
                f"- **患者ID**：{patient_id}\n"
                f"- **异常步骤**：{failed_step}\n"
                f"- **异常信息**：{error_msg}\n"
                f"- **确定性筛查**：{triage_level or '未发现明确危险信号'}\n"
                f"- **评估状态**：{state.get('safety_status')}\n\n"
                f"## 说明\n\n"
                f"处理患者数据时发生异常，系统已降级处理。"
                f"在医生复核前不要执行训练计划。\n"
            ),
        }

        return state

    def _alert_doctor_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """
        紧急预警节点。
        当前实现只记录日志；通知通道尚未接入，必须如实标记。
        """
        state["current_step"] = "alert_doctor"
        state["safety_requires_doctor_review"] = True
        state["doctor_notification_status"] = "not_implemented"
        state["doctor_notification_detail"] = (
            "当前仅记录日志，未接入短信、App 推送或护士站通知"
        )
        logger.critical(
            "EMERGENCY ALERT for patient %s: %s",
            state.get("patient_id"), state.get("safety_reasoning"),
        )
        print(f"\n{'='*60}")
        print(f"🚨 紧急预警！患者 {state.get('patient_id')} 触发紧急预警！")
        print(f"   原因：{state.get('safety_reasoning')}")
        print(f"   建议：{state.get('safety_recommendation')}")
        print("   通知状态：未实现（仅日志）")
        print(f"{'='*60}\n")
        return state

    def _human_review_node(self, state: OrthoRehabState) -> OrthoRehabState:
        """
        人工审核节点：必须暂停并等待医生决定，不得自动通过。
        """
        state["current_step"] = "human_review"
        state["human_review_status"] = "pending"
        state["human_review_approved"] = False
        logger.info("Human review required for patient %s", state.get("patient_id"))

        decision = interrupt({
            "type": "human_review_required",
            "patient_id": state.get("patient_id"),
            "safety_level": state.get("safety_level"),
            "safety_status": state.get("safety_status"),
            "reasoning": state.get("safety_reasoning"),
            "recommendation": state.get("safety_recommendation"),
            "message": "该患者需要医生复核后才能生成随访报告",
        })

        if not isinstance(decision, dict):
            decision = {"approved": False, "notes": "审核输入格式非法"}
        approved = decision.get("approved") is True
        state["human_review_approved"] = approved
        state["human_review_status"] = "approved" if approved else "rejected"
        state["human_review_notes"] = str(decision.get("notes", ""))
        state["human_review_reviewer"] = str(decision.get("reviewer", ""))
        if not approved:
            state["node_error"] = (
                f"医生拒绝或未批准该患者方案：{state['human_review_notes'] or '无备注'}"
            )
        logger.info(
            "Human review for patient %s: %s by %s",
            state.get("patient_id"), state["human_review_status"],
            state["human_review_reviewer"] or "unknown",
        )
        return state

    # ── 路由逻辑 ──────────────────────────────────

    @staticmethod
    def _route_after_triage(state: OrthoRehabState) -> str:
        if state.get("node_error"):
            return "handle_error"
        if coerce_risk_level(state.get("triage_level")) == "emergency":
            return "emergency"
        return "continue"

    def _initial_route(self, state: OrthoRehabState) -> str:
        route = self._route_after_triage(state)
        if route == "continue" and (state.get("daily_feedback") or "").strip():
            return "ready"
        return route

    @staticmethod
    def _route_after_plan(state: OrthoRehabState) -> str:
        """generate_plan 之后的路由：检查错误。"""
        if state.get("node_error"):
            return "handle_error"
        return "continue"

    @staticmethod
    def _route_after_safety(state: OrthoRehabState) -> str:
        """根据评估完成状态和风险等级决定下一步。"""
        if state.get("node_error"):
            return "handle_error"

        status = state.get("safety_status", AssessmentStatus.NOT_EVALUATED.value)
        level = coerce_risk_level(state.get("safety_level"))

        # 未评估、评估失败、等级非法：都必须人工复核，不得继续当作正常。
        if status != AssessmentStatus.COMPLETED.value or level is None:
            logger.warning(
                "Safety assessment incomplete for patient %s (status=%s, level=%s); "
                "routing to human review",
                state.get("patient_id"), status, level,
            )
            return "human_review"

        if level in ("normal", "attention"):
            return "human_review" if state.get("safety_requires_doctor_review") else level
        if level == "warning":
            return "warning"
        if level == "emergency":
            return "emergency"
        return "human_review"

    @staticmethod
    def _route_after_review(state: OrthoRehabState) -> str:
        """人工审核后：只有明确批准才继续生成报告。"""
        if state.get("node_error"):
            return "handle_error"
        if state.get("human_review_approved") is True:
            return "approved"
        return "rejected"

    @staticmethod
    def _route_after_report(state: OrthoRehabState) -> str:
        """generate_report 之后的路由：检查错误。"""
        if state.get("node_error"):
            return "handle_error"
        return "continue"

    # ── 对外接口 ──────────────────────────────────

    @staticmethod
    def _config_for(patient_id: str) -> Dict[str, Any]:
        return {"configurable": {"thread_id": patient_id}}

    def _after_graph_call(
        self,
        result: Dict[str, Any],
        config: Dict[str, Any],
        fallback: Dict[str, Any],
    ) -> Dict[str, Any]:
        """Normalize a graph result and surface pending interruptions explicitly."""
        snapshot = self.graph.get_state(config)
        pending = tuple(snapshot.next or ())

        if result.get("__interrupt__") or pending:
            values = dict(snapshot.values or fallback)
            values.pop("__interrupt__", None)
            if "collect_feedback" in pending:
                values["awaiting_feedback"] = True
                values["awaiting_review"] = False
                values["current_step"] = "awaiting_feedback"
            elif "human_review" in pending:
                values["awaiting_feedback"] = False
                values["awaiting_review"] = True
                values["human_review_status"] = "pending"
                values["human_review_approved"] = False
                values["current_step"] = "awaiting_review"
            else:
                values["awaiting_feedback"] = False
                values["awaiting_review"] = True
                values["current_step"] = "interrupted"
            logger.info(
                "Graph pending for patient %s at nodes %s",
                values.get("patient_id"), pending,
            )
            return values

        normalized = dict(result)
        normalized.pop("__interrupt__", None)
        normalized.setdefault("awaiting_feedback", False)
        normalized.setdefault("awaiting_review", False)
        return normalized

    def get_pending_interrupt(self, patient_id: str) -> Optional[str]:
        """Return 'feedback', 'review', or None for the patient's thread."""
        snapshot = self.graph.get_state(self._config_for(patient_id))
        pending = tuple(snapshot.next or ())
        if "collect_feedback" in pending:
            return "feedback"
        if "human_review" in pending:
            return "review"
        return None

    def _new_flow(self, initial_state: Dict[str, Any]) -> Dict[str, Any]:
        # LangGraph merges keys into existing threads. Reset omitted inputs too.
        clean = dict.fromkeys(OrthoRehabState.__annotations__)
        clean.update(initial_state)
        return self._reset_volatile_state(clean)

    def run(self, initial_state: Dict[str, Any]) -> Dict[str, Any]:
        initial = self._new_flow(initial_state)
        config = self._config_for(initial.get("patient_id") or "default")
        return self._after_graph_call(self.graph.invoke(initial, config), config, initial)

    def _resume(self, patient_id: str, payload: dict) -> dict:
        config = self._config_for(patient_id)
        result = self.graph.invoke(Command(resume=payload), config)
        return self._after_graph_call(result, config, {"patient_id": patient_id})

    def resume_with_feedback(self, patient_id: str, feedback: dict) -> dict:
        return self._resume(patient_id, feedback)

    def resume_with_review(self, patient_id: str, decision: dict) -> dict:
        return self._resume(patient_id, decision)

    async def arun(self, initial_state: Dict[str, Any]) -> Dict[str, Any]:
        initial = self._new_flow(initial_state)
        config = self._config_for(initial.get("patient_id") or "default")
        result = await self.graph.ainvoke(initial, config)
        return self._after_graph_call(result, config, initial)

    async def _aresume(self, patient_id: str, payload: dict) -> dict:
        config = self._config_for(patient_id)
        result = await self.graph.ainvoke(Command(resume=payload), config)
        return self._after_graph_call(result, config, {"patient_id": patient_id})

    async def aresume_with_feedback(self, patient_id: str, feedback: dict) -> dict:
        return await self._aresume(patient_id, feedback)

    async def aresume_with_review(self, patient_id: str, decision: dict) -> dict:
        return await self._aresume(patient_id, decision)


# ── 便捷：获取编排器单例 ─────────────────────────

_orchestrator_instance: Optional[OrthoRehabOrchestrator] = None


def get_orchestrator() -> OrthoRehabOrchestrator:
    global _orchestrator_instance
    if _orchestrator_instance is None:
        _orchestrator_instance = OrthoRehabOrchestrator()
    return _orchestrator_instance


# ── 直接运行测试 ─────────────────────────────────

if __name__ == "__main__":
    import json

    orchestrator = OrthoRehabOrchestrator()

    test_patient = {
        "patient_id": "P001",
        "surgery_type": "TKA",
        "surgery_date": "2026-04-01",
        "days_post_op": 19,
        "pain_score": 4,
        "rom": "膝关节屈曲95度，伸展0度",
        "daily_feedback": "今天走路时膝盖有点酸，但冰敷后好转。没有发热，伤口愈合良好。",
        "doctor_orders": "术后4周门诊复查，继续口服塞来昔布每日一次。",
        "pain_trend": "stable",
        "rom_trend": "稳步改善",
        "completion_rate": 85,
    }

    result = orchestrator.run(test_patient)

    print("\n📅 康复计划：")
    print(json.dumps(result.get("daily_plan", {}), indent=2, ensure_ascii=False))

    print("\n🛡️ 安全判读：")
    print(f"  等级: {result.get('safety_level')}")
    print(f"  依据: {result.get('safety_reasoning')}")

    print("\n📊 随访报告：")
    print(json.dumps(result.get("followup_report", {}), indent=2, ensure_ascii=False))

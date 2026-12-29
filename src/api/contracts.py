"""Validated wire formats. No model calls or database initialization."""
from datetime import datetime
from typing import Any, Dict, Optional

from pydantic import BaseModel, Field, StrictBool, field_validator, model_validator

from src.domain.observations import normalize_observations
from src.domain.symptoms import parse_rom_measurements

VALID_SURGERY_TYPES = {"TKA", "THA", "ACL", "其他"}


class RehabRequest(BaseModel):
    patient_id: str = Field(..., min_length=1, max_length=50, description="患者唯一标识")
    surgery_type: str = Field(..., description="手术类型：TKA/THA/ACL/其他")
    surgery_date: str = Field(..., description="手术日期，格式 YYYY-MM-DD")
    pain_score: int = Field(..., ge=0, le=10, description="VAS疼痛评分 0-10")
    rom: Optional[str] = Field("", description="关节活动度描述")
    daily_feedback: Optional[str] = Field("", description="患者今日自我反馈")
    doctor_orders: Optional[str] = Field("", description="医嘱摘要")
    pain_trend: Optional[str] = Field(None, description="疼痛趋势：improving/stable/worsening")
    rom_trend: Optional[str] = Field(None, description="活动度变化趋势")
    completion_rate: Optional[float] = Field(None, ge=0, le=100, description="计划完成率(%)")

    symptoms: list[str] = Field(default_factory=list)
    symptom_answers: dict[str, StrictBool] = Field(default_factory=dict)
    walking_ability: str = ""

    @model_validator(mode="after")
    def consistent_measurements(self):
        normalize_observations(self.model_dump())
        return self

    # 扩展字段（安全规则匹配用）
    knee_flexion: Optional[int] = Field(None, description="膝关节屈曲角度(度)")
    extension_deficit: Optional[int] = Field(None, description="伸展缺失角度(度)")
    calf_swelling: Optional[bool] = Field(None, description="小腿肿胀")
    calf_pain: Optional[bool] = Field(None, description="小腿疼痛")
    wound_redness: Optional[bool] = Field(None, description="切口发红")
    fever: Optional[bool] = Field(None, description="发热")
    acute_onset: Optional[bool] = Field(None, description="急性发作")
    unable_to_bear_weight: Optional[bool] = Field(None, description="无法承重")
    sudden_pop: Optional[bool] = Field(None, description="突然弹响")
    rapid_swelling: Optional[bool] = Field(None, description="快速肿胀")

    @field_validator("surgery_date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        try:
            datetime.strptime(v, "%Y-%m-%d")
        except ValueError:
            raise ValueError("surgery_date 必须为 YYYY-MM-DD 格式")
        return v

    @field_validator("surgery_type")
    @classmethod
    def validate_surgery_type(cls, v: str) -> str:
        if v not in VALID_SURGERY_TYPES:
            raise ValueError(f"surgery_type 必须为 {VALID_SURGERY_TYPES} 之一")
        return v


class RiskFields(BaseModel):
    """Same wire contract after generation, feedback, check-in or refresh."""

    safety_status: str = "not_evaluated"
    safety_level: Optional[str] = None
    safety_reasoning: str = ""
    safety_recommendation: str = ""
    requires_doctor_review: bool = False
    plan_execution_status: str = "missing"
    execution_reason: str = ""
    review_task_id: Optional[int] = None
    safety_assessment_id: Optional[int] = None
    assessed_at: str = ""
    input_version: str = ""
    safety_source: str = ""


class RehabResponse(RiskFields):
    patient_id: str
    daily_plan: Dict[str, Any] = Field(default_factory=dict)
    followup_report: Dict[str, Any] = Field(default_factory=dict)
    current_step: str = "completed"
    awaiting_feedback: bool = False
    awaiting_review: bool = False
    human_review_status: str = "not_required"
    review_task_status: Optional[str] = None
    plan_status: str = "missing"
    doctor_notification_status: str = "not_requested"
    doctor_notification_detail: str = ""


class ReviewRequest(BaseModel):
    approved: StrictBool
    reviewer: str = Field("", max_length=100)
    notes: str = Field("", max_length=2000)


class FeedbackRequest(BaseModel):
    daily_feedback: str = Field(..., min_length=1, max_length=2000, pattern=r"\S", description="患者日常反馈")
    pain_score: Optional[int] = Field(None, ge=0, le=10, description="更新疼痛评分（可选）")
    rom: Optional[str] = Field(None, description="更新关节活动度（可选）")

    @field_validator("rom")
    @classmethod
    def check_rom(cls, value):
        parse_rom_measurements(value)
        return value


class HealthResponse(BaseModel):
    status: str
    version: str
    timestamp: str


# ── AI Chat ───────────────────────────

class ChatRequest(BaseModel):
    messages: list = Field(..., description="对话历史 [{role, content}]")
    patient_id: str = Field("default", min_length=1, max_length=50)

    @field_validator("messages")
    @classmethod
    def check_messages(cls, messages):
        if not messages or not all(
            isinstance(m, dict) and m.get("role") in ("user", "assistant")
            and isinstance(m.get("content"), str) and m["content"].strip() for m in messages
        ) or messages[-1]["role"] != "user":
            raise ValueError("请提交以用户提问结束的对话")
        return messages


class ChatResponse(BaseModel):
    reply: str
    patient_id: str


# ── 打卡 ─────────────────────────────

class CheckInRequest(BaseModel):
    patient_id: str = Field(..., min_length=1, max_length=50)
    pain_score: int = Field(..., ge=0, le=10)
    rom: str = Field("")
    walking_ability: str = Field("")
    symptoms: list[str] = Field(default_factory=list)
    symptom_answers: dict[str, StrictBool] = Field(default_factory=dict)
    daily_feedback: str = Field("")

    @model_validator(mode="after")
    def consistent_measurements(self):
        normalize_observations(self.model_dump())
        return self


class CheckInResponse(RiskFields):
    status: str
    checkin_date: str
    plan_refresh_needed: bool = True
    message: str = ""
    plan_status: str = "missing"
    plan_stale_reason: str = ""


class PlanRefreshRequest(BaseModel):
    patient_id: str = Field(..., min_length=1, max_length=50)
    surgery_type: Optional[str] = Field(None, description="手术类型，不传则从数据库读取")
    surgery_date: Optional[str] = Field(None, description="手术日期，不传则从数据库读取")


class PlanRefreshResponse(RiskFields):
    safety_status: str
    patient_id: str
    daily_plan: Dict[str, Any]
    recovery_phase: str
    plan_status: str = "current"
    plan_stale_reason: str = ""


# ── 训练 ─────────────────────────────

class ExerciseCompleteRequest(BaseModel):
    exercise_id: str = Field(..., min_length=1)
    plan_id: int
    plan_version: int
    exercise_key: str = Field(..., min_length=1)


# ── 用药日志 ─────────────────────────

class MedicationLogRequest(BaseModel):
    drug_name: str = Field(..., description="药品名称")
    taken: bool = Field(..., description="是否已服用")
    dosage: str = Field("", description="剂量")
    skipped_reason: str = Field("", description="未服用原因")


# ── 训练日志（含跳过） ─────────────

class ExerciseLogRequest(BaseModel):
    exercise_id: str = Field(..., min_length=1, description="训练项目ID")
    exercise_name: str = Field("", description="训练项目名称")
    completed: bool = Field(False, description="是否完成")
    skipped_reason: str = Field("", description="跳过原因（疼痛/疲劳/其他）")
    plan_id: int
    plan_version: int
    exercise_key: str = Field(..., min_length=1)


# ── 患者 Profile ─────────────────────

class PatientProfileUpdate(BaseModel):
    name: str | None = None
    age: int | None = None
    gender: str | None = None
    surgery_type: str | None = None
    surgery_date: str | None = None
    doctor_name: str | None = None
    contact: str | None = None


# ── 复诊计划 ──────────────────────────

class FollowupCreate(BaseModel):
    followup_date: str = Field(..., description="复诊日期 YYYY-MM-DD")
    hospital: str = Field("", description="医院名称")
    department: str = Field("", description="科室")
    doctor_name: str = Field("", description="医生姓名")
    content: str = Field("", description="复诊内容")
    precautions: str = Field("", description="注意事项")
    materials_to_bring: str = Field("", description="需携带材料")
    reminder_enabled: bool = Field(False, description="是否开启提醒")
    reminder_before_days: int = Field(1, ge=0, le=7, description="提前几天提醒")
    source: str = Field("manual", description="数据来源")
    notes: str = Field("", description="备注")

    @field_validator("followup_date")
    @classmethod
    def validate_date(cls, v: str) -> str:
        try:
            datetime.strptime(v, "%Y-%m-%d")
        except ValueError:
            raise ValueError("followup_date 必须为 YYYY-MM-DD 格式")
        return v


class FollowupUpdate(BaseModel):
    followup_date: str | None = None
    hospital: str | None = None
    department: str | None = None
    doctor_name: str | None = None
    content: str | None = None
    precautions: str | None = None
    materials_to_bring: str | None = None
    reminder_enabled: bool | None = None
    reminder_before_days: int | None = None
    notes: str | None = None
    completed: bool | None = None


class FollowupGenerateRequest(BaseModel):
    surgery_type: str = Field("", description="手术类型，不传则从数据库读取")
    surgery_date: str = Field("", description="手术日期，不传则从数据库读取")


class OrderConfirmRequest(BaseModel):
    reviewer: str = Field("", max_length=100, description="确认人")


class EmergencyContact(BaseModel):
    name: str = Field("", max_length=50)
    relationship: str = Field("", max_length=50)
    phone: str = Field("", max_length=30)


class EmergencyContactsUpdate(BaseModel):
    contacts: list[EmergencyContact] = Field(..., max_length=3)


# ── Emergency Contacts ──────────────────────────────

"""Patient profiles, progress, contacts, medication logs and follow-ups."""
import logging
from datetime import datetime

from fastapi import APIRouter, HTTPException

from src.api.contracts import (
    EmergencyContactsUpdate, FollowupCreate, FollowupGenerateRequest, FollowupUpdate,
    MedicationLogRequest, PatientProfileUpdate,
)
from src.api.plan_state import clinical_input_changed
from src.db.persistence import (
    delete_followup, ensure_patient, get_confirmed_medications, get_emergency_contacts,
    get_followups, get_next_followup, get_patient, get_plan_history, get_progress,
    get_report_history, get_today_medication_logs, list_all_patients, save_emergency_contacts,
    save_followup, save_medication_log, seed_default_followups, update_followup, update_patient,
)
from src.domain.observations import days_after, phase_for

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/api/v1/patient/{patient_id}")
async def get_patient_basic(patient_id: str):
    """获取患者基本信息（前端 Profile 页用）。"""
    try:
        patient = get_patient(patient_id)
        if not patient:
            return {
                "patient_id": patient_id,
                "name": "",
                "age": None,
                "gender": "",
                "surgery_type": "",
                "surgery_date": "",
                "days_post_op": 0,
                "recovery_phase": "",
                "doctor_name": "",
                "contact": "",
            }
        surgery_date = patient.get("surgery_date")
        days_post_op = days_after(surgery_date)
        surgery = patient.get("surgery_type")
        recovery_phase = phase_for(days_post_op, surgery) if surgery_date and days_post_op >= 0 and surgery in {"TKA", "THA", "ACL"} else ""
        return {
            **patient,
            "days_post_op": days_post_op,
            "recovery_phase": recovery_phase,
        }
    except Exception as e:
        logger.exception("Failed to get patient %s", patient_id)
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/reports")
async def get_patient_reports(patient_id: str, limit: int = 20):
    """随访报告历史；新流程重置 checkpoint 后仍可追溯。"""
    try:
        reports = get_report_history(patient_id, limit=limit)
        return {
            "patient_id": patient_id,
            "reports": reports,
            "total": len(reports),
        }
    except Exception as e:
        logger.exception("Failed to get report history")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/plans")
async def get_patient_plan_history(patient_id: str, limit: int = 20):
    """计划版本历史，用于追溯失效/审核前后的计划内容。"""
    try:
        plans = get_plan_history(patient_id, limit=limit)
        return {"patient_id": patient_id, "plans": plans, "total": len(plans)}
    except Exception as e:
        logger.exception("Failed to get plan history")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patients")
async def list_patients():
    """列出所有已创建的患者（供前端患者选择器使用）。"""
    try:
        patients = list_all_patients()
        # 只返回前端需要的字段
        result = []
        for p in patients:
            days_post_op = days_after(p.get("surgery_date"))
            result.append({
                "patient_id": p["patient_id"],
                "name": p["name"] or "",
                "surgery_type": p["surgery_type"] or "",
                "surgery_date": p["surgery_date"] or "",
                "days_post_op": max(0, days_post_op),
                "created_at": p.get("created_at", ""),
            })
        return {"patients": result, "total": len(result)}
    except Exception as e:
        logger.exception("Failed to list patients")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/medications")
async def get_patient_medications(patient_id: str):
    """用药执行清单：只来自已确认医嘱，不生成任何默认药物。"""
    try:
        medications = get_confirmed_medications(patient_id)
        logs = get_today_medication_logs(patient_id)
        if not medications:
            return {
                "patient_id": patient_id,
                "source": "none",
                "confirmed": False,
                "medications": [],
                "logs": logs,
                "message": "暂无可执行用药清单。请上传医嘱并完成人工确认。",
            }
        return {
            "patient_id": patient_id,
            "source": "confirmed_order",
            "confirmed": True,
            "medications": medications,
            "logs": logs,
            "message": "以下药物来自已确认医嘱，请遵医嘱执行。",
        }
    except Exception as e:
        logger.exception("Failed to get medications")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/v1/rehab/{patient_id}/medication-log")
async def log_medication(patient_id: str, request: MedicationLogRequest):
    """记录用药状态（已服用/未服用）。"""
    try:
        meds = get_confirmed_medications(patient_id)
        if not any(m.get("drug_name") == request.drug_name and
                   (not request.dosage or request.dosage == m.get("dosage")) for m in meds):
            raise HTTPException(409, detail="用药记录必须与已确认医嘱一致")
        result = save_medication_log(
            patient_id=patient_id,
            drug_name=request.drug_name,
            taken=request.taken,
            dosage=request.dosage,
            skipped_reason=request.skipped_reason,
        )
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to log medication")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/rehab/{patient_id}/medication-log")
async def get_medication_logs(patient_id: str):
    """获取今日用药记录。"""
    try:
        logs = get_today_medication_logs(patient_id)
        return {"patient_id": patient_id, "medications": logs}
    except Exception as e:
        logger.exception("Failed to get medication logs")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/progress")
async def get_patient_progress(patient_id: str):
    """获取患者康复进度数据（含趋势图、ROM、里程碑）。"""
    try:
        progress = get_progress(patient_id)
        return {"patient_id": patient_id, **progress,
                "milestones": _compute_milestones(patient_id, progress["rom_trend"])}
    except Exception as e:
        logger.exception("Failed to get progress")
        raise HTTPException(status_code=500, detail=str(e))


def _get_surgery_milestones(surgery_type: str) -> list:
    """根据手术类型返回对应的里程碑列表。"""
    milestones_map = {
        "TKA": [
            {"id": 1, "title": "术后第1周：完成首次直腿抬高", "completed": False},
            {"id": 2, "title": "术后第2周：膝关节屈曲达到90°", "completed": False},
            {"id": 3, "title": "术后第3周：脱离双拐，使用单拐", "completed": False},
            {"id": 4, "title": "术后第4周：膝关节屈曲达到110°", "completed": False},
            {"id": 5, "title": "术后第6周：脱拐自主行走", "completed": False},
            {"id": 6, "title": "术后第8周：恢复日常活动", "completed": False},
        ],
        "THA": [
            {"id": 1, "title": "术后第1周：完成踝泵+臀肌等长收缩", "completed": False},
            {"id": 2, "title": "术后第2周：助行器下独立行走", "completed": False},
            {"id": 3, "title": "术后第4周：过渡至手杖完全负重", "completed": False},
            {"id": 4, "title": "术后第6周：解除活动限制，正常步态", "completed": False},
            {"id": 5, "title": "术后第3月：上下楼梯自如", "completed": False},
            {"id": 6, "title": "术后第6月：恢复低冲击运动", "completed": False},
        ],
        "ACL": [
            {"id": 1, "title": "术后第1周：实现膝关节完全伸展", "completed": False},
            {"id": 2, "title": "术后第2周：屈曲达到90°", "completed": False},
            {"id": 3, "title": "术后第6周：屈曲达到120°，脱拐行走", "completed": False},
            {"id": 4, "title": "术后第3月：开始慢跑训练", "completed": False},
            {"id": 5, "title": "术后第6月：通过回归运动测试", "completed": False},
            {"id": 6, "title": "术后第9月：恢复竞技运动", "completed": False},
        ],
    }
    return milestones_map.get(surgery_type, [])


def _compute_milestones(patient_id: str, rom_trend: list) -> list:
    """Only mark single-measure milestones evidenced by the latest 30 check-ins."""
    surgery = (get_patient(patient_id) or {}).get("surgery_type")
    milestones = _get_surgery_milestones(surgery)
    targets = {"TKA": {2: 90, 4: 110}, "ACL": {2: 90}}.get(surgery, {})
    peak = max((r["value"] for r in rom_trend if r["value"] is not None), default=None)
    for item in milestones:
        threshold = targets.get(item["id"])
        if threshold is not None and peak is not None and peak >= threshold:
            item["completed"] = True
    return milestones


@router.get("/api/v1/patient/{patient_id}/profile")
async def get_patient_profile(patient_id: str):
    """获取患者个人信息。"""
    try:
        patient = get_patient(patient_id)
        if not patient:
            # 返回默认患者信息
            return {
                "patient_id": patient_id,
                "name": "张先生",
                "age": None,
                "gender": "",
                "surgery_type": "TKA",
                "surgery_date": "",
                "doctor_name": "",
                "contact": "",
            }
        return patient
    except Exception as e:
        logger.exception("Failed to get profile")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/v1/patient/{patient_id}/profile")
async def update_patient_profile(patient_id: str, request: PatientProfileUpdate):
    """更新患者个人信息。"""
    try:
        updates = {k: v for k, v in request.model_dump().items() if v is not None}
        before = get_patient(patient_id)
        result = update_patient(patient_id, updates)
        if before and any(before[k] != result[k] for k in ("surgery_type", "surgery_date")):
            clinical_input_changed(patient_id, "手术信息已变更")
            result = get_patient(patient_id)
        return result
    except Exception as e:
        logger.exception("Failed to update profile")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/contacts")
async def get_patient_contacts(patient_id: str):
    """获取患者紧急联系人列表。"""
    try:
        ensure_patient(patient_id)
        contacts = get_emergency_contacts(patient_id)
        return {"patient_id": patient_id, "contacts": contacts, "total": len(contacts)}
    except Exception as e:
        logger.exception("Failed to get contacts")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/v1/patient/{patient_id}/contacts")
async def update_patient_contacts(patient_id: str, request: EmergencyContactsUpdate):
    """保存紧急联系人（覆盖写入，最多3个）。"""
    try:
        contacts_data = [c.model_dump() for c in request.contacts]
        saved = save_emergency_contacts(patient_id, contacts_data)
        return {"patient_id": patient_id, "contacts": saved, "total": len(saved)}
    except Exception as e:
        logger.exception("Failed to save contacts")
        raise HTTPException(status_code=500, detail=str(e))


@router.get("/api/v1/patient/{patient_id}/followups")
async def get_patient_followups(patient_id: str, upcoming_only: bool = False):
    """获取患者复诊计划列表。upcoming_only=true 只返回未来未完成的。"""
    try:
        followups = get_followups(patient_id, upcoming_only=upcoming_only)
        next_followup = get_next_followup(patient_id)
        return {
            "patient_id": patient_id,
            "followups": followups,
            "total": len(followups),
            "next_followup": next_followup,
        }
    except Exception as e:
        logger.exception("Failed to get followups")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/v1/patient/{patient_id}/followups")
async def create_patient_followup(patient_id: str, request: FollowupCreate):
    """创建复诊计划记录。"""
    try:
        ensure_patient(patient_id)
        data = request.model_dump()
        data["source"] = data.get("source", "manual")
        result = save_followup(patient_id, data)
        return result
    except Exception as e:
        logger.exception("Failed to create followup")
        raise HTTPException(status_code=500, detail=str(e))


@router.put("/api/v1/patient/{patient_id}/followups/{followup_id}")
async def update_patient_followup(patient_id: str, followup_id: int, request: FollowupUpdate):
    """更新复诊计划记录。"""
    try:
        updates = {k: v for k, v in request.model_dump().items() if v is not None}
        if "completed" in updates:
            updates["completed"] = 1 if updates.pop("completed") else 0
        result = update_followup(patient_id, followup_id, updates)
        if not result:
            raise HTTPException(status_code=404, detail="复诊计划不存在")
        return result
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to update followup")
        raise HTTPException(status_code=500, detail=str(e))


@router.delete("/api/v1/patient/{patient_id}/followups/{followup_id}")
async def delete_patient_followup(patient_id: str, followup_id: int):
    """删除复诊计划记录。"""
    try:
        if not delete_followup(patient_id, followup_id):
            raise HTTPException(404, detail="复诊计划不存在")
        return {"status": "ok", "message": "复诊计划已删除"}
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to delete followup")
        raise HTTPException(status_code=500, detail=str(e))


@router.post("/api/v1/patient/{patient_id}/followups/generate")
async def generate_patient_followups(patient_id: str, request: FollowupGenerateRequest = None):
    """按术式和手术日期生成示例日程。"""
    try:
        patient_info = get_patient(patient_id)
        if not patient_info:
            raise HTTPException(status_code=404, detail=f"患者 {patient_id} 不存在")

        surgery_type = (request.surgery_type if request and request.surgery_type
                        else patient_info.get("surgery_type", ""))
        surgery_date = (request.surgery_date if request and request.surgery_date
                        else patient_info.get("surgery_date", ""))

        if surgery_type not in ("TKA", "THA", "ACL"):
            raise HTTPException(400, detail="请先核对手术类型")
        try:
            datetime.strptime(surgery_date, "%Y-%m-%d")
        except (TypeError, ValueError):
            raise HTTPException(400, detail="请先核对手术日期")

        plans = seed_default_followups(patient_id, surgery_type, surgery_date)
        return {
            "status": "ok",
            "message": f"已生成 {len(plans)} 条复诊计划（{surgery_type} 示例日程）",
            "followups": plans,
            "source": "template",
        }
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Failed to generate followups")
        raise HTTPException(status_code=500, detail=str(e))

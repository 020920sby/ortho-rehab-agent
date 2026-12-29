"""Build the same clinical observations for intake, refresh and graph routes."""
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

from src.domain.symptoms import SYMPTOM_FIELD_MAP, build_symptom_fields, parse_rom_measurements

RULES_PATH = Path(__file__).resolve().parents[1] / "rules/ortho_rules.yaml"


@lru_cache(maxsize=1)
def recovery_phases():
    return yaml.safe_load(RULES_PATH.read_text(encoding="utf-8"))["recovery_phases"]


def stage_for(days: int, surgery: str) -> dict:
    phases = recovery_phases()
    stages = phases.get(surgery, phases["TKA"])
    return next((stage for stage in stages if days <= stage["range"][1]), stages[-1])


def phase_for(days: int, surgery: str) -> str:
    return stage_for(days, surgery)["name"]


def days_after(surgery_date: str) -> int:
    try:
        return (date.today() - date.fromisoformat(surgery_date)).days
    except (TypeError, ValueError):
        return 0


def normalize_observations(data: dict) -> dict:
    """No inferred negatives. Keep omitted answers distinct from explicit False."""
    reported = build_symptom_fields(data.get("symptoms"), data.get("symptom_answers"))
    fields = {**reported, **parse_rom_measurements(data.get("rom"))}
    stored = data.get("structured_symptoms") or {}
    for key in (*SYMPTOM_FIELD_MAP.values(), "knee_flexion", "extension_deficit"):
        for value in (stored.get(key), data.get(key)):
            if value is None:
                continue
            if key in fields and fields[key] != value:
                raise ValueError(f"{key} 与症状或活动度描述冲突，请核对")
            fields[key] = value
    return {**data, "structured_symptoms": fields, **fields}


def from_checkin(patient_id: str, profile: dict, checkin: dict) -> dict:
    """Allow-list fields so prior scores, timestamps and decisions cannot become input."""
    surgery_date = profile.get("surgery_date") or ""
    return normalize_observations({
        "patient_id": patient_id, "surgery_type": profile.get("surgery_type") or "",
        "surgery_date": surgery_date, "days_post_op": days_after(surgery_date),
        "pain_score": checkin.get("pain_score"), "rom": checkin.get("rom") or "",
        "walking_ability": checkin.get("walking_ability") or "",
        "daily_feedback": checkin.get("daily_feedback") or "",
        "symptoms": checkin.get("symptoms") or [],
        "symptom_answers": checkin.get("symptom_answers") or {},
        "structured_symptoms": checkin.get("structured_symptoms") or {},
    })


def observed(value):
    return "未记录" if value is None or value == "" else value

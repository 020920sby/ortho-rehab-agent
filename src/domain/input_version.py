"""Deterministic fingerprint of the inputs that produced an assessment/plan."""

import hashlib
import json
from typing import Any, Dict, Iterable


DEFAULT_INPUT_FIELDS: Iterable[str] = (
    "patient_id",
    "surgery_type",
    "surgery_date",
    "days_post_op",
    "pain_score",
    "rom",
    "walking_ability",
    "daily_feedback",
    "symptoms",
    "structured_symptoms",
    "pain_trend",
    "rom_trend",
    "completion_rate",
    "doctor_orders",
    "vital_signs",
    "knee_flexion",
    "extension_deficit",
    "calf_swelling",
    "calf_pain",
    "wound_redness",
    "fever",
    "acute_onset",
    "unable_to_bear_weight",
    "sudden_pop",
    "rapid_swelling",
)


def build_input_snapshot(
    data: Dict[str, Any],
    fields: Iterable[str] = DEFAULT_INPUT_FIELDS,
) -> Dict[str, Any]:
    """Keep only the fields that actually participate in rules/planning."""
    # A partial API request and the graph's padded state must compare equally.
    # False and zero are observed facts, unlike omitted fields and blank text.
    snapshot = {}
    for key in fields:
        value = data.get(key)
        if value is None or value == "" or value == [] or value == {}:
            continue
        if key == "symptoms":
            value = sorted(set(value))
        snapshot[key] = value
    return snapshot


def compute_input_version(
    data: Dict[str, Any],
    fields: Iterable[str] = DEFAULT_INPUT_FIELDS,
) -> str:
    relevant = build_input_snapshot(data, fields)
    payload = json.dumps(relevant, sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]

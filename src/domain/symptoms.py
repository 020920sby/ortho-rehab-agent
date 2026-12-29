"""Structured symptom mapping.

The UI sends human-readable symptom labels. Rules need explicit boolean fields.
Only values the patient actually confirmed or denied are emitted; everything
else stays absent and is therefore treated as unknown by the rule engine.
"""

import re
from typing import Dict, Iterable, Optional


SYMPTOM_FIELD_MAP: Dict[str, str] = {
    "小腿肿胀": "calf_swelling",
    "小腿疼痛": "calf_pain",
    "切口发红": "wound_redness",
    "发热": "fever",
    "关节弹响": "sudden_pop",
    "无法承重": "unable_to_bear_weight",
    "突然发作": "acute_onset",
    "快速肿胀": "rapid_swelling",
    "其他": "other",
}


def build_symptom_fields(
    symptoms: Optional[Iterable[str]] = None,
    symptom_answers: Optional[Dict[str, bool]] = None,
) -> Dict[str, bool]:
    """Map selected symptoms and explicit yes/no answers to rule fields.

    ``symptoms`` is the legacy list of selected labels (treated as True).
    ``symptom_answers`` can carry explicit False values for denied symptoms.
    Unknown symptoms are omitted, not silently converted to False.
    """
    fields: Dict[str, bool] = {}

    for symptom in symptoms or []:
        field = SYMPTOM_FIELD_MAP.get(str(symptom))
        if field:
            fields[field] = True

    for symptom, value in (symptom_answers or {}).items():
        field = SYMPTOM_FIELD_MAP.get(str(symptom))
        if field and isinstance(value, bool):
            if fields.get(field) and not value:
                raise ValueError(f"{symptom} 同时选择了有和无，请核对")
            fields[field] = value

    return fields


def parse_rom_measurements(rom: Optional[str]) -> Dict[str, int]:
    """Extract knee flexion and extension deficit from a free-text ROM string."""
    if not rom:
        return {}

    result: Dict[str, int] = {}
    # Keep the number local to its label. Do not borrow an angle across clauses.
    for key, label in (("knee_flexion", "屈曲"), ("extension_deficit", "伸展|伸直")):
        pattern = rf"(?:{label})(?:角度|缺失|受限|差|约|为|达|到|[:：\s])*([−-]?\d+)(?![\d.])"
        for match in re.finditer(pattern, str(rom)):
            value = int(match[1].replace("−", "-"))
            if key == "extension_deficit":
                value = abs(value)
            if key in result and result[key] != value:
                raise ValueError("同一活动度有多个不同角度，请填写本次测量值")
            result[key] = value
    return result


def affirmed_keyword(text: str, keyword: str) -> bool:
    """Only suppress a narrow, direct denial. Repeated mentions are independent."""
    for hit in re.finditer(re.escape(keyword), text):
        prefix = text[:hit.start()].rstrip()
        # Do not discard double negatives, uncertainty or a later positive mention.
        if re.search(r"(?:并非|不是|不能说|不确定|不知道|不敢说|无法确认|是否|有没)\s*(?:没有|无|有)?$", prefix):
            return True
        if not re.search(r"(?:^|[，。；、,;!！?？\s]|我|也|目前|现在|今天|并|一直|暂时|起初)(?:没有|未出现|无|否认)\s*$", prefix):
            return True
    return False

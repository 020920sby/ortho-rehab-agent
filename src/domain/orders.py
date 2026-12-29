"""Order data admitted to the confirmation screen and to rehabilitation prompts."""
import json

from pydantic import BaseModel, ConfigDict, Field, model_validator

REHAB_FIELDS = ("rehabilitation_plan", "precautions", "weight_bearing", "rom_target", "special_instructions")


class OrderField(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)


class ParsedMedication(OrderField):
    drug_name: str = Field(min_length=1)
    dosage: str | None = None
    frequency: str | None = None
    duration: str | None = None
    notes: str | None = None


class ParsedOrder(OrderField):
    patient_name: str | None = None
    surgery_type: str | None = None
    surgery_date: str | None = None
    diagnosis: str | None = None
    surgical_procedure: str | None = None
    medications: list[ParsedMedication] | None = None
    rehabilitation_plan: str | None = None
    precautions: list[str] | None = None
    weight_bearing: str | None = None
    rom_target: str | None = None
    follow_up: str | None = None
    special_instructions: str | None = None

    @model_validator(mode="after")
    def meaningful_result(self):
        if not any(self.model_dump().values()):
            raise ValueError("医嘱未识别到有效字段")
        return self


def rehab_fields(parsed: dict) -> dict:
    return {key: parsed[key] for key in REHAB_FIELDS if parsed.get(key)}


def with_rehab_orders(state: dict, confirmed: list[dict]) -> dict:
    """Preserve provenance. Never select a winning instruction among multiple orders."""
    items = [{"record_id": record["id"], **fields} for record in confirmed
             if (fields := rehab_fields(record["parsed_data"]))]
    if not items:
        return state
    notes = {"档案内已核对的康复字段": items}
    if state.get("doctor_orders"):
        notes["本次补充摘要"] = state["doctor_orders"]
    return {**state, "doctor_orders": json.dumps(notes, ensure_ascii=False, sort_keys=True)}

"""
SQLite 持久化层 — 存储打卡记录、训练完成状态等患者日常数据。

仅保存业务数据。LangGraph 中断恢复由编排器独立管理。
"""

import sqlite3
import os
import json
import logging
from contextlib import closing
from typing import Dict, Any, List, Optional
from datetime import datetime, date

from src.domain.symptoms import parse_rom_measurements

logger = logging.getLogger(__name__)

DB_PATH = os.getenv("ORTHO_DB_PATH") or os.path.join(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
    "data", "patient_records.db",
)


def _get_conn() -> sqlite3.Connection:
    os.makedirs(os.path.dirname(DB_PATH) or ".", exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    """初始化数据库表结构。幂等操作，可多次调用。"""
    conn = _get_conn()
    conn.executescript("""
        CREATE TABLE IF NOT EXISTS patients (
            patient_id TEXT PRIMARY KEY,
            name TEXT NOT NULL DEFAULT '',
            age INTEGER,
            gender TEXT DEFAULT '',
            surgery_type TEXT NOT NULL DEFAULT '',
            surgery_date TEXT NOT NULL DEFAULT '',
            doctor_name TEXT DEFAULT '',
            contact TEXT DEFAULT '',
            plan_status TEXT NOT NULL DEFAULT 'missing',
            plan_stale_reason TEXT NOT NULL DEFAULT '',
            plan_updated_at TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS checkins (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            checkin_date TEXT NOT NULL,
            pain_score INTEGER NOT NULL DEFAULT 0,
            rom TEXT NOT NULL DEFAULT '',
            walking_ability TEXT NOT NULL DEFAULT '',
            symptoms TEXT NOT NULL DEFAULT '[]',
            structured_symptoms TEXT NOT NULL DEFAULT '{}',
            daily_feedback TEXT NOT NULL DEFAULT '',
            safety_level TEXT,
            safety_status TEXT NOT NULL DEFAULT 'not_evaluated',
            safety_reasoning TEXT NOT NULL DEFAULT '',
            safety_recommendation TEXT NOT NULL DEFAULT '',
            safety_requires_doctor_review INTEGER NOT NULL DEFAULT 0,
            safety_rule_matches TEXT NOT NULL DEFAULT '[]',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );

        CREATE TABLE IF NOT EXISTS exercise_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            record_date TEXT NOT NULL,
            exercise_id TEXT NOT NULL,
            exercise_name TEXT NOT NULL DEFAULT '',
            exercise_key TEXT NOT NULL DEFAULT '',
            plan_id INTEGER,
            plan_version INTEGER,
            completed INTEGER NOT NULL DEFAULT 0,
            completed_at TEXT,
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );

        CREATE TABLE IF NOT EXISTS chat_history (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            clarification TEXT,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );

        CREATE TABLE IF NOT EXISTS medication_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            log_date TEXT NOT NULL,
            drug_name TEXT NOT NULL,
            dosage TEXT NOT NULL DEFAULT '',
            taken INTEGER NOT NULL DEFAULT 0,
            taken_at TEXT,
            skipped_reason TEXT DEFAULT '',
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );

        CREATE TABLE IF NOT EXISTS followup_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            followup_date TEXT NOT NULL,
            hospital TEXT NOT NULL DEFAULT '',
            department TEXT NOT NULL DEFAULT '',
            doctor_name TEXT NOT NULL DEFAULT '',
            content TEXT NOT NULL DEFAULT '',
            precautions TEXT NOT NULL DEFAULT '',
            materials_to_bring TEXT NOT NULL DEFAULT '',
            reminder_enabled INTEGER NOT NULL DEFAULT 0,
            reminder_before_days INTEGER NOT NULL DEFAULT 1,
            source TEXT NOT NULL DEFAULT 'manual',
            notes TEXT NOT NULL DEFAULT '',
            completed INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            updated_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );

        CREATE INDEX IF NOT EXISTS idx_checkins_patient_date
            ON checkins(patient_id, checkin_date);
        CREATE INDEX IF NOT EXISTS idx_exercise_patient_date
            ON exercise_records(patient_id, record_date);
        CREATE INDEX IF NOT EXISTS idx_chat_patient
            ON chat_history(patient_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_medication_patient_date
            ON medication_logs(patient_id, log_date);
        CREATE INDEX IF NOT EXISTS idx_followup_patient_date
            ON followup_plans(patient_id, followup_date);

        CREATE TABLE IF NOT EXISTS order_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            filename TEXT NOT NULL DEFAULT '',
            raw_text_preview TEXT NOT NULL DEFAULT '',
            parsed_data TEXT NOT NULL DEFAULT '{}',
            source_type TEXT NOT NULL DEFAULT 'upload',
            confirmed INTEGER NOT NULL DEFAULT 0,
            confirmed_at TEXT,
            confirmed_by TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL DEFAULT (datetime('now')),
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );

        CREATE INDEX IF NOT EXISTS idx_order_patient
            ON order_records(patient_id, created_at);

        CREATE TABLE IF NOT EXISTS safety_assessments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            assessed_at TEXT NOT NULL,
            source TEXT NOT NULL DEFAULT '',
            safety_status TEXT NOT NULL DEFAULT 'not_evaluated',
            safety_level TEXT,
            reasoning TEXT NOT NULL DEFAULT '',
            recommendation TEXT NOT NULL DEFAULT '',
            requires_doctor_review INTEGER NOT NULL DEFAULT 0,
            input_version TEXT NOT NULL DEFAULT '',
            rule_matches TEXT NOT NULL DEFAULT '[]',
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );
        CREATE INDEX IF NOT EXISTS idx_safety_patient_time
            ON safety_assessments(patient_id, assessed_at);

        CREATE TABLE IF NOT EXISTS review_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            safety_assessment_id INTEGER,
            plan_record_id INTEGER,
            plan_version INTEGER,
            source TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'pending',
            severity TEXT,
            input_version TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            resolved_at TEXT,
            reviewer TEXT NOT NULL DEFAULT '',
            notes TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );
        CREATE INDEX IF NOT EXISTS idx_review_patient_status
            ON review_tasks(patient_id, status, created_at);

        CREATE TABLE IF NOT EXISTS plan_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            version INTEGER NOT NULL,
            plan_json TEXT NOT NULL DEFAULT '{}',
            plan_status TEXT NOT NULL DEFAULT 'current',
            execution_status TEXT NOT NULL DEFAULT 'blocked_failed',
            safety_assessment_id INTEGER,
            review_task_id INTEGER,
            source TEXT NOT NULL DEFAULT '',
            input_version TEXT NOT NULL DEFAULT '',
            input_snapshot TEXT NOT NULL DEFAULT '{}',
            invalidated_reason TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );
        CREATE INDEX IF NOT EXISTS idx_plan_patient_version
            ON plan_records(patient_id, version);

        CREATE TABLE IF NOT EXISTS report_records (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            patient_id TEXT NOT NULL,
            report_id TEXT NOT NULL DEFAULT '',
            report_json TEXT NOT NULL DEFAULT '{}',
            safety_assessment_id INTEGER,
            created_at TEXT NOT NULL,
            FOREIGN KEY (patient_id) REFERENCES patients(patient_id)
        );
        CREATE INDEX IF NOT EXISTS idx_report_patient_time
            ON report_records(patient_id, created_at);
    """)
    # Migration: add skipped_reason to exercise_records if not already present
    try:
        conn.execute("ALTER TABLE exercise_records ADD COLUMN skipped_reason TEXT DEFAULT ''")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already exists
    # Migration: add emergency_contacts to patients
    try:
        conn.execute("ALTER TABLE patients ADD COLUMN emergency_contacts TEXT DEFAULT '[]'")
        conn.commit()
    except sqlite3.OperationalError:
        pass  # column already exists

    # Migrations for plan state and safety assessment persistence.
    for statement in (
        "ALTER TABLE patients ADD COLUMN plan_status TEXT NOT NULL DEFAULT 'missing'",
        "ALTER TABLE patients ADD COLUMN plan_stale_reason TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE patients ADD COLUMN plan_updated_at TEXT",
        "ALTER TABLE checkins ADD COLUMN structured_symptoms TEXT NOT NULL DEFAULT '{}'",
        "ALTER TABLE checkins ADD COLUMN safety_level TEXT",
        "ALTER TABLE checkins ADD COLUMN safety_status TEXT NOT NULL DEFAULT 'not_evaluated'",
        "ALTER TABLE checkins ADD COLUMN safety_reasoning TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE checkins ADD COLUMN safety_recommendation TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE checkins ADD COLUMN safety_requires_doctor_review INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE checkins ADD COLUMN safety_rule_matches TEXT NOT NULL DEFAULT '[]'",
        "ALTER TABLE order_records ADD COLUMN confirmed INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE order_records ADD COLUMN confirmed_at TEXT",
        "ALTER TABLE order_records ADD COLUMN confirmed_by TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE plan_records ADD COLUMN input_version TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE plan_records ADD COLUMN input_snapshot TEXT NOT NULL DEFAULT '{}'",
        "ALTER TABLE review_tasks ADD COLUMN plan_version INTEGER",
        "ALTER TABLE exercise_records ADD COLUMN exercise_key TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE exercise_records ADD COLUMN plan_id INTEGER",
        "ALTER TABLE exercise_records ADD COLUMN plan_version INTEGER",
    ):
        try:
            conn.execute(statement)
            conn.commit()
        except sqlite3.OperationalError:
            pass  # column already exists

    # Legacy messages have no marker. New non-question turns store an empty
    # marker, so their generated text cannot activate the legacy parser.
    with closing(conn), conn:
        conn.execute("BEGIN IMMEDIATE")
        if "clarification" not in {r["name"] for r in conn.execute("PRAGMA table_info(chat_history)")}:
            conn.execute("ALTER TABLE chat_history ADD COLUMN clarification TEXT")
    logger.info("Database initialized at %s", DB_PATH)


# ── Patient ────────────────────────────────────────────

def ensure_patient(patient_id: str, defaults: Optional[Dict] = None) -> Dict:
    """确保患者存在，不存在则创建。返回患者记录。"""
    defaults = defaults or {}
    conn = _get_conn()
    existing = conn.execute(
        "SELECT * FROM patients WHERE patient_id = ?", (patient_id,)
    ).fetchone()
    if existing:
        conn.close()
        return dict(existing)
    conn.execute(
        """INSERT INTO patients (patient_id, name, age, gender, surgery_type,
           surgery_date, doctor_name, contact)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            patient_id,
            defaults.get("name", ""),
            defaults.get("age"),
            defaults.get("gender", ""),
            defaults.get("surgery_type", ""),
            defaults.get("surgery_date", ""),
            defaults.get("doctor_name", ""),
            defaults.get("contact", ""),
        ),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM patients WHERE patient_id = ?", (patient_id,)
    ).fetchone()
    conn.close()
    return dict(row)


def update_patient(patient_id: str, updates: Dict) -> Dict:
    """更新患者信息。"""
    ensure_patient(patient_id)
    allowed = ["name", "age", "gender", "surgery_type", "surgery_date",
               "doctor_name", "contact"]
    fields = {k: v for k, v in updates.items() if k in allowed}
    if not fields:
        return get_patient(patient_id)
    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [patient_id]
    conn = _get_conn()
    conn.execute(f"UPDATE patients SET {set_clause} WHERE patient_id = ?", values)
    conn.commit()
    row = conn.execute(
        "SELECT * FROM patients WHERE patient_id = ?", (patient_id,)
    ).fetchone()
    conn.close()
    return dict(row)


def get_patient(patient_id: str) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute(
        "SELECT * FROM patients WHERE patient_id = ?", (patient_id,)
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def list_all_patients() -> List[Dict]:
    """列出数据库中所有患者（按创建时间倒序）。"""
    conn = _get_conn()
    rows = conn.execute(
        "SELECT * FROM patients ORDER BY created_at DESC"
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── Check-In ───────────────────────────────────────────

def save_checkin(patient_id: str, data: Dict, safety: Optional[Dict] = None) -> Dict:
    today = date.today().isoformat()
    conn = _get_conn()
    # upsert: 同一天已有打卡则更新
    existing = conn.execute(
        "SELECT id FROM checkins WHERE patient_id = ? AND checkin_date = ?",
        (patient_id, today),
    ).fetchone()
    symptoms_json = json.dumps(data.get("symptoms", []), ensure_ascii=False)
    structured_json = json.dumps(
        data.get("structured_symptoms", {}), ensure_ascii=False
    )
    safety = safety or {}
    safety_level = safety.get("safety_level")
    safety_status = safety.get("assessment_status", "not_evaluated")
    safety_reasoning = safety.get("reasoning", "")
    safety_recommendation = safety.get("recommendation", "")
    safety_review = 1 if safety.get("requires_doctor_review") else 0
    rule_matches_json = json.dumps(
        safety.get("rule_matches", []), ensure_ascii=False
    )
    values = (
        data["pain_score"], data.get("rom", ""),
        data.get("walking_ability", ""), symptoms_json, structured_json,
        data.get("daily_feedback", ""), safety_level, safety_status,
        safety_reasoning, safety_recommendation, safety_review,
        rule_matches_json,
    )
    if existing:
        conn.execute(
            """UPDATE checkins SET pain_score=?, rom=?, walking_ability=?,
               symptoms=?, structured_symptoms=?, daily_feedback=?,
               safety_level=?, safety_status=?, safety_reasoning=?,
               safety_recommendation=?, safety_requires_doctor_review=?,
               safety_rule_matches=? WHERE id=?""",
            (*values, existing["id"]),
        )
    else:
        conn.execute(
            """INSERT INTO checkins (patient_id, checkin_date, pain_score, rom,
               walking_ability, symptoms, structured_symptoms, daily_feedback,
               safety_level, safety_status, safety_reasoning,
               safety_recommendation, safety_requires_doctor_review,
               safety_rule_matches)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (patient_id, today, *values),
        )
    conn.commit()
    conn.close()
    return {"status": "ok", "checkin_date": today}


def _parse_checkin_row(row: sqlite3.Row) -> Dict:
    result = dict(row)
    for field, default in (
        ("symptoms", []),
        ("structured_symptoms", {}),
        ("safety_rule_matches", []),
    ):
        try:
            result[field] = json.loads(result.get(field) or json.dumps(default))
        except (json.JSONDecodeError, TypeError):
            result[field] = default
    result["safety_requires_doctor_review"] = bool(
        result.get("safety_requires_doctor_review")
    )
    return result


def get_today_checkin(patient_id: str) -> Optional[Dict]:
    today = date.today().isoformat()
    conn = _get_conn()
    row = conn.execute(
        "SELECT * FROM checkins WHERE patient_id = ? AND checkin_date = ?",
        (patient_id, today),
    ).fetchone()
    conn.close()
    if not row:
        return None
    return _parse_checkin_row(row)


def update_checkin_safety(patient_id: str, safety: Dict) -> None:
    """Persist the latest safety assessment onto today's check-in."""
    today = date.today().isoformat()
    conn = _get_conn()
    conn.execute(
        """UPDATE checkins SET safety_level=?, safety_status=?, safety_reasoning=?,
           safety_recommendation=?, safety_requires_doctor_review=?,
           safety_rule_matches=? WHERE patient_id=? AND checkin_date=?""",
        (
            safety.get("safety_level"),
            safety.get("assessment_status", "not_evaluated"),
            safety.get("reasoning", ""),
            safety.get("recommendation", ""),
            1 if safety.get("requires_doctor_review") else 0,
            json.dumps(safety.get("rule_matches", []), ensure_ascii=False),
            patient_id, today,
        ),
    )
    conn.commit()
    conn.close()


# ── Plan state ─────────────────────────────────────────

def get_plan_state(patient_id: str) -> Dict:
    conn = _get_conn()
    row = conn.execute(
        """SELECT plan_status, plan_stale_reason, plan_updated_at
           FROM patients WHERE patient_id = ?""",
        (patient_id,),
    ).fetchone()
    conn.close()
    if not row:
        return {
            "plan_status": "missing",
            "plan_stale_reason": "",
            "plan_updated_at": None,
        }
    return dict(row)


def mark_plan_stale(patient_id: str, reason: str) -> Dict:
    """Mark an existing plan stale; never invent a plan that never existed."""
    state = get_plan_state(patient_id)
    if state.get("plan_status") == "missing":
        return state
    conn = _get_conn()
    conn.execute(
        """UPDATE patients SET plan_status='stale', plan_stale_reason=?
           WHERE patient_id=?""",
        (reason, patient_id),
    )
    conn.commit()
    conn.close()
    return get_plan_state(patient_id)


def mark_plan_current(patient_id: str) -> Dict:
    conn = _get_conn()
    conn.execute(
        """UPDATE patients SET plan_status='current', plan_stale_reason='',
           plan_updated_at=? WHERE patient_id=?""",
        (datetime.now().isoformat(), patient_id),
    )
    conn.commit()
    conn.close()
    return get_plan_state(patient_id)


# ── Exercises ──────────────────────────────────────────

def get_today_exercises(patient_id: str) -> List[Dict]:
    today = date.today().isoformat()
    conn = _get_conn()
    rows = conn.execute(
        """SELECT * FROM exercise_records
           WHERE patient_id = ? AND record_date = ?""",
        (patient_id, today),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def save_exercises(
    patient_id: str,
    exercises: List[Dict],
    plan_record: Optional[Dict] = None,
):
    """批量保存今日训练项目（先删后插），并绑定计划版本。"""
    today = date.today().isoformat()
    conn = _get_conn()
    conn.execute(
        "DELETE FROM exercise_records WHERE patient_id = ? AND record_date = ?",
        (patient_id, today),
    )
    plan_id = (plan_record or {}).get("id")
    plan_version = (plan_record or {}).get("version")
    for ex in exercises:
        conn.execute(
            """INSERT INTO exercise_records
               (patient_id, record_date, exercise_id, exercise_name,
                exercise_key, plan_id, plan_version, completed)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
            (patient_id, today, ex.get("id", ""), ex.get("name", ""),
             ex.get("exercise_key", ""), plan_id, plan_version,
             1 if ex.get("completed") else 0),
        )
    conn.commit()
    conn.close()


def complete_exercise(
    patient_id: str,
    exercise_id: str,
    plan_id: Optional[int] = None,
    plan_version: Optional[int] = None,
    exercise_key: str = "",
) -> Dict:
    today = date.today().isoformat()
    conn = _get_conn()
    where = "patient_id = ? AND record_date = ? AND exercise_id = ?"
    values = [patient_id, today, exercise_id]
    if plan_id is not None:
        where += " AND plan_id = ?"
        values.append(plan_id)
    if plan_version is not None:
        where += " AND plan_version = ?"
        values.append(plan_version)
    if exercise_key:
        where += " AND exercise_key = ?"
        values.append(exercise_key)
    conn.execute(
        f"""UPDATE exercise_records SET completed = 1, completed_at = ?, skipped_reason = ''
            WHERE {where} AND COALESCE(completed, 0) != 1""",
        [datetime.now().isoformat(), *values],
    )
    conn.commit()
    updated = conn.execute(
        f"SELECT * FROM exercise_records WHERE {where}", values
    ).fetchone()
    conn.close()
    return dict(updated) if updated else {"error": "not found"}


# ── Progress ───────────────────────────────────────────

def _flexion(rom: str) -> Optional[int]:
    try:
        return parse_rom_measurements(rom).get("knee_flexion")
    except ValueError:
        return None  # Legacy text with conflicting measurements.


def get_progress(patient_id: str) -> Dict:
    """Newest observations only. A synced exercise row does not prove an attempt."""
    conn = _get_conn()
    try:
        rows = conn.execute(
            """SELECT checkin_date, pain_score, rom FROM checkins WHERE patient_id = ?
               ORDER BY checkin_date DESC LIMIT 30""", (patient_id,)
        ).fetchall()
        training = conn.execute(
            """SELECT record_date, COUNT(*) AS total, SUM(completed) AS done
               FROM exercise_records WHERE patient_id = ?
               GROUP BY record_date HAVING SUM(completed) > 0 OR MAX(length(skipped_reason)) > 0
               ORDER BY record_date DESC LIMIT 30""", (patient_id,)
        ).fetchall()
    finally:
        conn.close()
    readings = {r["checkin_date"]: (r["pain_score"], _flexion(r["rom"])) for r in rows}
    finished = {r["record_date"]: r["total"] == r["done"] for r in training}
    return {
        "pain_trend": [{"day": day, "value": readings[day][0]} for day in reversed(readings)],
        "rom_trend": [
            {"week": r["checkin_date"], "value": readings[r["checkin_date"]][1], "raw_rom": r["rom"]}
            for r in reversed(rows)
        ],
        "milestones": [],
        "daily_records": [
            {"date": day, "pain": readings.get(day, (None, None))[0],
             "rom": readings.get(day, (None, None))[1], "training_complete": finished.get(day)}
            for day in sorted(readings.keys() | finished.keys(), reverse=True)[:30]
        ],
    }


# ── Chat History ───────────────────────────────────────

def save_chat_message(patient_id: str, role: str, content: str):
    conn = _get_conn()
    conn.execute(
        "INSERT INTO chat_history (patient_id, role, content) VALUES (?, ?, ?)",
        (patient_id, role, content),
    )
    conn.commit()
    conn.close()


def save_chat_exchange(patient_id: str, query: str, reply: str, clarification: str = "") -> None:
    """Commit both messages and the server's question kind in one SQLite transaction."""
    with closing(_get_conn()) as conn, conn:
        conn.executemany(
            "INSERT INTO chat_history (patient_id, role, content, clarification) VALUES (?, ?, ?, ?)",
            [(patient_id, "user", query, ""), (patient_id, "assistant", reply, clarification)],
        )


def get_recent_chat(patient_id: str, limit: int = 20, *, include_clarification: bool = False) -> List[Dict]:
    conn = _get_conn()
    rows = conn.execute(
        """SELECT role, content, clarification, strftime('%Y-%m-%dT%H:%M:%SZ', created_at) AS created_at
           FROM chat_history WHERE patient_id = ? ORDER BY id DESC LIMIT ?""",
        (patient_id, limit),
    ).fetchall()
    conn.close()
    return [{k: r[k] for k in r.keys() if include_clarification or k != "clarification"}
            for r in reversed(rows)]


# ── Medication Log ──────────────────────────────────────

def save_medication_log(patient_id: str, drug_name: str, taken: bool,
                        dosage: str = "", skipped_reason: str = "") -> Dict:
    """记录用药状态（已服用/未服用）。"""
    today = date.today().isoformat()
    now = datetime.now().isoformat()
    conn = _get_conn()
    existing = conn.execute(
        """SELECT id FROM medication_logs
           WHERE patient_id = ? AND log_date = ? AND drug_name = ?""",
        (patient_id, today, drug_name),
    ).fetchone()
    if existing:
        conn.execute(
            """UPDATE medication_logs SET taken=?, taken_at=?,
               skipped_reason=?, dosage=?
               WHERE id=?""",
            (1 if taken else 0, now if taken else None, skipped_reason, dosage, existing["id"]),
        )
    else:
        conn.execute(
            """INSERT INTO medication_logs (patient_id, log_date, drug_name, dosage, taken, taken_at, skipped_reason)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (patient_id, today, drug_name, dosage, 1 if taken else 0,
             now if taken else None, skipped_reason),
        )
    conn.commit()
    conn.close()
    return {"status": "ok", "drug_name": drug_name, "taken": taken}


def get_today_medication_logs(patient_id: str) -> List[Dict]:
    """获取今日用药记录。"""
    today = date.today().isoformat()
    conn = _get_conn()
    rows = conn.execute(
        """SELECT * FROM medication_logs
           WHERE patient_id = ? AND log_date = ?
           ORDER BY id ASC""",
        (patient_id, today),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def seed_today_medications(patient_id: str, medications: List[Dict]):
    """为今日初始化用药记录（从康复计划中提取）。"""
    today = date.today().isoformat()
    conn = _get_conn()
    for med in medications:
        drug_name = med.get("drug_name", "")
        if not drug_name:
            continue
        existing = conn.execute(
            """SELECT id FROM medication_logs
               WHERE patient_id = ? AND log_date = ? AND drug_name = ?""",
            (patient_id, today, drug_name),
        ).fetchone()
        if not existing:
            conn.execute(
                """INSERT INTO medication_logs (patient_id, log_date, drug_name, dosage)
                   VALUES (?, ?, ?, ?)""",
                (patient_id, today, drug_name, med.get("dosage", "")),
            )
    conn.commit()
    conn.close()


# ── Exercise Log (enhanced) ─────────────────────────────

def save_exercise_log(
    patient_id: str,
    exercise_id: str,
    exercise_name: str = "",
    completed: bool = False,
    skipped_reason: str = "",
    exercise_key: str = "",
    plan_id: Optional[int] = None,
    plan_version: Optional[int] = None,
) -> Dict:
    """记录训练状态（完成/跳过），绑定计划版本与动作身份。"""
    today = date.today().isoformat()
    now = datetime.now().isoformat()
    conn = _get_conn()
    where = "patient_id = ? AND record_date = ? AND exercise_id = ?"
    values = [patient_id, today, exercise_id]
    if plan_id is not None:
        where += " AND plan_id = ?"
        values.append(plan_id)
    if plan_version is not None:
        where += " AND plan_version = ?"
        values.append(plan_version)
    if exercise_key:
        where += " AND exercise_key = ?"
        values.append(exercise_key)
    existing = conn.execute(
        f"SELECT id FROM exercise_records WHERE {where}", values
    ).fetchone()
    if existing:
        # Only a transition to completed gets a new completion time. Exact
        # repeats are a no-op. An explicit skip still clears the timestamp.
        value = int(completed)
        conn.execute(
            """UPDATE exercise_records
               SET completed = :value,
                   completed_at = CASE WHEN :value = 0 THEN NULL
                                       WHEN completed = 1 THEN completed_at
                                       ELSE :stamp END,
                   skipped_reason = :reason, exercise_name = :name
               WHERE id = :id AND (completed IS NOT :value
                   OR skipped_reason IS NOT :reason OR exercise_name IS NOT :name)""",
            {"value": value, "stamp": now, "reason": skipped_reason,
             "name": exercise_name, "id": existing["id"]},
        )
    else:
        conn.execute(
            """INSERT INTO exercise_records
               (patient_id, record_date, exercise_id, exercise_name,
                exercise_key, plan_id, plan_version, completed,
                completed_at, skipped_reason)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (patient_id, today, exercise_id, exercise_name,
             exercise_key, plan_id, plan_version,
             1 if completed else 0, now if completed else None, skipped_reason),
        )
    conn.commit()
    conn.close()
    return {"status": "ok", "exercise_id": exercise_id, "completed": completed}


def get_exercise_details(patient_id: str) -> List[Dict]:
    """获取患者最近训练详情（用于进度展示）。"""
    conn = _get_conn()
    rows = conn.execute(
        """SELECT record_date, exercise_name, completed, skipped_reason
           FROM exercise_records WHERE patient_id = ?
           ORDER BY record_date DESC, id ASC LIMIT 100""",
        (patient_id,),
    ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


# ── ROM Trend ───────────────────────────────────────────

def get_rom_trend(patient_id: str) -> List[Dict]:
    return get_progress(patient_id)["rom_trend"]


# ── Followup Plans ───────────────────────────────────────

def save_followup(patient_id: str, data: Dict) -> Dict:
    """创建复诊计划记录。"""
    conn = _get_conn()
    now = datetime.now().isoformat()
    conn.execute(
        """INSERT INTO followup_plans (patient_id, followup_date, hospital, department,
           doctor_name, content, precautions, materials_to_bring, reminder_enabled,
           reminder_before_days, source, notes, created_at, updated_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (patient_id, data.get("followup_date", ""), data.get("hospital", ""),
         data.get("department", ""), data.get("doctor_name", ""),
         data.get("content", ""), data.get("precautions", ""),
         data.get("materials_to_bring", ""), 1 if data.get("reminder_enabled") else 0,
         data.get("reminder_before_days", 1), data.get("source", "manual"),
         data.get("notes", ""), now, now),
    )
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute("SELECT * FROM followup_plans WHERE id = ?", (row_id,)).fetchone()
    conn.close()
    return dict(row)


def get_followups(patient_id: str, upcoming_only: bool = False) -> List[Dict]:
    """获取患者复诊计划列表（按日期升序）。"""
    conn = _get_conn()
    if upcoming_only:
        today = date.today().isoformat()
        rows = conn.execute(
            """SELECT * FROM followup_plans
               WHERE patient_id = ? AND followup_date >= ? AND completed = 0
               ORDER BY followup_date ASC""",
            (patient_id, today),
        ).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM followup_plans
               WHERE patient_id = ?
               ORDER BY followup_date ASC""",
            (patient_id,),
        ).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def update_followup(patient_id: str, followup_id: int, data: Dict) -> Optional[Dict]:
    """更新复诊计划记录。"""
    allowed = ["followup_date", "hospital", "department", "doctor_name", "content",
               "precautions", "materials_to_bring", "reminder_enabled",
               "reminder_before_days", "notes", "completed"]
    fields = {k: v for k, v in data.items() if k in allowed}
    if not fields:
        return None
    fields["updated_at"] = datetime.now().isoformat()
    set_clause = ", ".join(f"{k} = ?" for k in fields)
    values = list(fields.values()) + [followup_id, patient_id]
    conn = _get_conn()
    conn.execute(f"UPDATE followup_plans SET {set_clause} WHERE id = ? AND patient_id = ?", values)
    conn.commit()
    row = conn.execute("SELECT * FROM followup_plans WHERE id = ? AND patient_id = ?", (followup_id, patient_id)).fetchone()
    conn.close()
    return dict(row) if row else None


def delete_followup(patient_id: str, followup_id: int) -> bool:
    """删除复诊计划记录。"""
    conn = _get_conn()
    removed = conn.execute("DELETE FROM followup_plans WHERE id = ? AND patient_id = ?",
                           (followup_id, patient_id)).rowcount
    conn.commit()
    conn.close()
    return removed == 1


def get_next_followup(patient_id: str) -> Optional[Dict]:
    """获取最近一次未完成的复诊计划。"""
    today = date.today().isoformat()
    conn = _get_conn()
    row = conn.execute(
        """SELECT * FROM followup_plans
           WHERE patient_id = ? AND followup_date >= ? AND completed = 0
           ORDER BY followup_date ASC LIMIT 1""",
        (patient_id, today),
    ).fetchone()
    conn.close()
    return dict(row) if row else None


def seed_default_followups(patient_id: str, surgery_type: str, surgery_date: str):
    """根据手术类型生成示例日程。"""
    from datetime import datetime as _dt
    existing = get_followups(patient_id)
    if existing:
        return existing  # 已有计划，不重复生成

    try:
        base_date = _dt.strptime(surgery_date, "%Y-%m-%d") if surgery_date else _dt.now()
    except ValueError:
        base_date = _dt.now()

    def _add_days(days: int) -> str:
        from datetime import timedelta
        return (base_date + timedelta(days=days)).strftime("%Y-%m-%d")

    defaults = {
        "TKA": [
            {"followup_date": _add_days(14), "content": "拆线 + 伤口评估", "department": "骨科",
             "precautions": "保持伤口干燥，如红肿渗液提前就医",
             "materials_to_bring": "出院小结、医保卡"},
            {"followup_date": _add_days(42), "content": "膝关节X光复查 + ROM评估", "department": "骨科",
             "precautions": "复查前正常服药",
             "materials_to_bring": "既往影像资料、医保卡"},
            {"followup_date": _add_days(90), "content": "功能恢复评估 + 步态分析", "department": "康复科",
             "precautions": "穿便于活动的衣物",
             "materials_to_bring": "近期康复打卡记录"},
        ],
        "THA": [
            {"followup_date": _add_days(14), "content": "拆线 + 髋关节评估", "department": "骨科",
             "precautions": "保持伤口干燥，注意防脱位姿势",
             "materials_to_bring": "出院小结、医保卡"},
            {"followup_date": _add_days(42), "content": "髋关节X光复查 + 步态评估", "department": "骨科",
             "precautions": "复查前正常服药",
             "materials_to_bring": "既往影像资料、医保卡"},
            {"followup_date": _add_days(90), "content": "功能恢复评估 + 肌力测试", "department": "康复科",
             "precautions": "穿便于活动的衣物",
             "materials_to_bring": "近期康复打卡记录"},
        ],
        "ACL": [
            {"followup_date": _add_days(14), "content": "拆线 + 关节活动度评估", "department": "骨科",
             "precautions": "支具锁定0度前往",
             "materials_to_bring": "出院小结、医保卡"},
            {"followup_date": _add_days(42), "content": "MRI复查 + Lachman测试", "department": "骨科",
             "precautions": "复查前正常服药",
             "materials_to_bring": "既往影像资料、医保卡"},
            {"followup_date": _add_days(90), "content": "功能恢复评估 + 等速肌力测试", "department": "康复科",
             "precautions": "穿运动装备",
             "materials_to_bring": "近期康复打卡记录"},
        ],
    }

    plans = defaults.get(surgery_type, defaults["TKA"])
    results = []
    for plan in plans:
        plan["source"] = "template"
        plan["reminder_enabled"] = True
        plan["reminder_before_days"] = 1
        r = save_followup(patient_id, plan)
        results.append(r)
    return results


# ── Emergency Contacts ────────────────────────────────────

def get_emergency_contacts(patient_id: str) -> List[Dict]:
    """获取患者紧急联系人列表（最多3个）。"""
    conn = _get_conn()
    row = conn.execute(
        "SELECT emergency_contacts FROM patients WHERE patient_id = ?",
        (patient_id,),
    ).fetchone()
    conn.close()
    if not row or not row["emergency_contacts"]:
        return []
    try:
        contacts = json.loads(row["emergency_contacts"])
        return contacts if isinstance(contacts, list) else []
    except (json.JSONDecodeError, TypeError):
        return []


def save_emergency_contacts(patient_id: str, contacts: List[Dict]) -> List[Dict]:
    """保存紧急联系人（最多3个，覆盖写入）。"""
    ensure_patient(patient_id)
    # 验证字段
    cleaned = []
    for c in contacts[:3]:
        cleaned.append({
            "name": str(c.get("name", "")).strip(),
            "relationship": str(c.get("relationship", "")).strip(),
            "phone": str(c.get("phone", "")).strip(),
        })
    conn = _get_conn()
    conn.execute(
        "UPDATE patients SET emergency_contacts = ?, updated_at = ? WHERE patient_id = ?",
        (json.dumps(cleaned, ensure_ascii=False), datetime.now().isoformat(), patient_id),
    )
    conn.commit()
    conn.close()
    return cleaned


# ── Order Records ────────────────────────────────────────

def _parse_order_row(row: sqlite3.Row) -> Dict:
    result = dict(row)
    try:
        result["parsed_data"] = json.loads(result.get("parsed_data") or "{}")
    except (json.JSONDecodeError, TypeError):
        result["parsed_data"] = {}
    result["confirmed"] = bool(result.get("confirmed"))
    result["confirmation_status"] = (
        "confirmed" if result["confirmed"] else "unconfirmed"
    )
    return result


def save_order_record(patient_id: str, filename: str, raw_text: str, parsed: Dict, source: str = "upload") -> Dict:
    """保存一份已解析但尚未确认的医嘱记录。"""
    conn = _get_conn()
    conn.execute(
        """INSERT INTO order_records (patient_id, filename, raw_text_preview,
           parsed_data, source_type, confirmed)
           VALUES (?, ?, ?, ?, ?, 0)""",
        (patient_id, filename, raw_text[:2000], json.dumps(parsed, ensure_ascii=False), source),
    )
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute("SELECT * FROM order_records WHERE id = ?", (row_id,)).fetchone()
    conn.close()
    return _parse_order_row(row)


def get_order_records(patient_id: str) -> List[Dict]:
    """获取患者所有医嘱记录列表（含确认状态）。"""
    conn = _get_conn()
    rows = conn.execute(
        """SELECT id, patient_id, filename, raw_text_preview, source_type,
                  confirmed, confirmed_at, confirmed_by, created_at
           FROM order_records WHERE patient_id = ?
           ORDER BY created_at DESC LIMIT 50""",
        (patient_id,),
    ).fetchall()
    conn.close()
    results = []
    for row in rows:
        item = dict(row)
        item["confirmed"] = bool(item.get("confirmed"))
        item["confirmation_status"] = (
            "confirmed" if item["confirmed"] else "unconfirmed"
        )
        results.append(item)
    return results


def get_order_detail(order_id: int) -> Optional[Dict]:
    """获取单条医嘱记录的完整信息（含解析数据）。"""
    conn = _get_conn()
    row = conn.execute("SELECT * FROM order_records WHERE id = ?", (order_id,)).fetchone()
    conn.close()
    if not row:
        return None
    return _parse_order_row(row)


def confirm_order_record(order_id: int, reviewer: str = "") -> Optional[Dict]:
    """Mark a parsed order as reviewed/confirmed by a human."""
    conn = _get_conn()
    conn.execute(
        """UPDATE order_records SET confirmed=1, confirmed_at=?, confirmed_by=?
           WHERE id=?""",
        (datetime.now().isoformat(), reviewer, order_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM order_records WHERE id = ?", (order_id,)).fetchone()
    conn.close()
    return _parse_order_row(row) if row else None


def get_confirmed_orders(patient_id: str) -> List[Dict]:
    """Only confirmed structured records, excluding raw document text."""
    conn = _get_conn()
    rows = conn.execute(
        """SELECT id, parsed_data, confirmed FROM order_records
           WHERE patient_id = ? AND confirmed = 1
           ORDER BY id ASC""",
        (patient_id,),
    ).fetchall()
    conn.close()

    return [_parse_order_row(row) for row in rows]


def get_confirmed_medications(patient_id: str) -> List[Dict]:
    """Return medications only from human-confirmed order records."""
    medications: List[Dict] = []
    for row in get_confirmed_orders(patient_id):
        for med in row["parsed_data"].get("medications") or []:
            if not isinstance(med, dict) or not med.get("drug_name"):
                continue
            medications.append({
                **med,
                "source_order_id": row["id"],
                "confirmed": True,
            })
    return medications


# ── Safety assessments ─────────────────────────────────

def _parse_safety_row(row: sqlite3.Row) -> Dict:
    result = dict(row)
    try:
        result["rule_matches"] = json.loads(result.get("rule_matches") or "[]")
    except (json.JSONDecodeError, TypeError):
        result["rule_matches"] = []
    result["requires_doctor_review"] = bool(
        result.get("requires_doctor_review")
    )
    return result


def record_safety_assessment(
    patient_id: str,
    safety: Dict,
    source: str,
    input_version: str = "",
) -> Dict:
    """Persist a safety result with time, source, and input fingerprint."""
    now = datetime.now().isoformat()
    conn = _get_conn()
    conn.execute(
        """INSERT INTO safety_assessments
           (patient_id, assessed_at, source, safety_status, safety_level,
            reasoning, recommendation, requires_doctor_review,
            input_version, rule_matches)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            patient_id, now, source,
            safety.get("assessment_status", "not_evaluated"),
            safety.get("safety_level"),
            safety.get("reasoning", ""),
            safety.get("recommendation", ""),
            1 if safety.get("requires_doctor_review") else 0,
            input_version,
            json.dumps(safety.get("rule_matches", []), ensure_ascii=False),
        ),
    )
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute(
        "SELECT * FROM safety_assessments WHERE id = ?", (row_id,)
    ).fetchone()
    conn.close()
    return _parse_safety_row(row)


def get_safety_assessment(assessment_id: int) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute(
        "SELECT * FROM safety_assessments WHERE id = ?", (assessment_id,)
    ).fetchone()
    conn.close()
    return _parse_safety_row(row) if row else None


def get_latest_safety_assessment(patient_id: str) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute(
        """SELECT * FROM safety_assessments WHERE patient_id = ?
           ORDER BY assessed_at DESC, id DESC LIMIT 1""",
        (patient_id,),
    ).fetchone()
    conn.close()
    return _parse_safety_row(row) if row else None


def get_safety_history(patient_id: str, limit: int = 20) -> List[Dict]:
    conn = _get_conn()
    rows = conn.execute(
        """SELECT * FROM safety_assessments WHERE patient_id = ?
           ORDER BY assessed_at DESC, id DESC LIMIT ?""",
        (patient_id, limit),
    ).fetchall()
    conn.close()
    return [_parse_safety_row(row) for row in rows]


# ── Review tasks ───────────────────────────────────────

def _parse_review_row(row: sqlite3.Row) -> Dict:
    return dict(row)


def create_review_task(
    patient_id: str,
    safety_assessment_id: Optional[int],
    source: str,
    severity: Optional[str],
    input_version: str = "",
    plan_record_id: Optional[int] = None,
    plan_version: Optional[int] = None,
) -> Dict:
    """Create a pending review task; reuse an existing one for the same assessment."""
    conn = _get_conn()
    if safety_assessment_id is not None:
        existing = conn.execute(
            """SELECT * FROM review_tasks
               WHERE patient_id = ? AND safety_assessment_id = ? AND status = 'pending'
               ORDER BY id DESC LIMIT 1""",
            (patient_id, safety_assessment_id),
        ).fetchone()
        if existing:
            conn.close()
            return _parse_review_row(existing)

    conn.execute(
        """INSERT INTO review_tasks
           (patient_id, safety_assessment_id, plan_record_id, plan_version,
            source, status, severity, input_version, created_at)
           VALUES (?, ?, ?, ?, ?, 'pending', ?, ?, ?)""",
        (
            patient_id, safety_assessment_id, plan_record_id, plan_version,
            source, severity, input_version, datetime.now().isoformat(),
        ),
    )
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (row_id,)).fetchone()
    conn.close()
    return _parse_review_row(row)


def get_review_task(task_id: int) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    return _parse_review_row(row) if row else None


def get_pending_review_task(patient_id: str) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute(
        """SELECT * FROM review_tasks
           WHERE patient_id = ? AND status = 'pending'
           ORDER BY id DESC LIMIT 1""",
        (patient_id,),
    ).fetchone()
    conn.close()
    return _parse_review_row(row) if row else None


def list_review_tasks(patient_id: str, status: Optional[str] = None) -> List[Dict]:
    conn = _get_conn()
    if status:
        rows = conn.execute(
            """SELECT * FROM review_tasks WHERE patient_id = ? AND status = ?
               ORDER BY id DESC""",
            (patient_id, status),
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM review_tasks WHERE patient_id = ? ORDER BY id DESC",
            (patient_id,),
        ).fetchall()
    conn.close()
    return [_parse_review_row(row) for row in rows]


def cancel_pending_review_tasks(patient_id: str, reason: str = "") -> int:
    """Cancel stale pending tasks when a new flow starts; keep them traceable."""
    conn = _get_conn()
    cursor = conn.execute(
        """UPDATE review_tasks SET status='cancelled', resolved_at=?, notes=?
           WHERE patient_id=? AND status='pending'""",
        (datetime.now().isoformat(), reason, patient_id),
    )
    conn.commit()
    count = cursor.rowcount
    conn.close()
    return count


def get_latest_rejected_review_task(patient_id: str) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute(
        """SELECT * FROM review_tasks
           WHERE patient_id = ? AND status = 'rejected'
           ORDER BY id DESC LIMIT 1""",
        (patient_id,),
    ).fetchone()
    conn.close()
    return _parse_review_row(row) if row else None


def expire_review_task(task_id: int, reason: str = "") -> Optional[Dict]:
    """Keep expired approvals/rejections for audit without changing execution."""
    conn = _get_conn()
    conn.execute(
        """UPDATE review_tasks SET status='expired', resolved_at=?, notes=?
           WHERE id=? AND status='pending'""",
        (datetime.now().isoformat(), reason, task_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    return _parse_review_row(row) if row else None


def resolve_review_task(
    task_id: int, approved: bool, reviewer: str = "", notes: str = ""
) -> Optional[Dict]:
    conn = _get_conn()
    conn.execute(
        """UPDATE review_tasks SET status=?, resolved_at=?, reviewer=?, notes=?
           WHERE id=? AND status='pending'""",
        (
            "approved" if approved else "rejected",
            datetime.now().isoformat(), reviewer, notes, task_id,
        ),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    return _parse_review_row(row) if row else None


# ── Plan records ───────────────────────────────────────

def _parse_plan_row(row: sqlite3.Row) -> Dict:
    result = dict(row)
    for field in ("plan_json", "input_snapshot"):
        try:
            result[field] = json.loads(result.get(field) or "{}")
        except (json.JSONDecodeError, TypeError):
            result[field] = {}
    return result


def save_plan_record(
    patient_id: str,
    plan: Dict,
    safety_assessment_id: Optional[int],
    plan_status: str,
    execution_status: str,
    source: str,
    review_task_id: Optional[int] = None,
    input_version: str = "",
    input_snapshot: Optional[Dict] = None,
) -> Dict:
    """Save a new plan version and supersede the previous current plan."""
    conn = _get_conn()
    version = conn.execute(
        "SELECT COALESCE(MAX(version), 0) + 1 FROM plan_records WHERE patient_id = ?",
        (patient_id,),
    ).fetchone()[0]
    conn.execute(
        """UPDATE plan_records SET plan_status='superseded', execution_status='stale'
           WHERE patient_id = ? AND plan_status='current'""",
        (patient_id,),
    )
    conn.execute(
        """INSERT INTO plan_records
           (patient_id, version, plan_json, plan_status, execution_status,
            safety_assessment_id, review_task_id, source, input_version,
            input_snapshot, created_at)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (
            patient_id, version, json.dumps(plan, ensure_ascii=False),
            plan_status, execution_status, safety_assessment_id,
            review_task_id, source, input_version,
            json.dumps(input_snapshot or {}, ensure_ascii=False),
            datetime.now().isoformat(),
        ),
    )
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute("SELECT * FROM plan_records WHERE id = ?", (row_id,)).fetchone()
    conn.close()
    return _parse_plan_row(row)


def get_current_plan_record(patient_id: str) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute(
        """SELECT * FROM plan_records WHERE patient_id = ?
           ORDER BY version DESC LIMIT 1""",
        (patient_id,),
    ).fetchone()
    conn.close()
    return _parse_plan_row(row) if row else None


def get_plan_record(plan_id: int) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute("SELECT * FROM plan_records WHERE id = ?", (plan_id,)).fetchone()
    conn.close()
    return _parse_plan_row(row) if row else None


def get_plan_history(patient_id: str, limit: int = 20) -> List[Dict]:
    conn = _get_conn()
    rows = conn.execute(
        """SELECT * FROM plan_records WHERE patient_id = ?
           ORDER BY version DESC LIMIT ?""",
        (patient_id, limit),
    ).fetchall()
    conn.close()
    return [_parse_plan_row(row) for row in rows]


def invalidate_current_plan(patient_id: str, reason: str) -> Optional[Dict]:
    conn = _get_conn()
    row = conn.execute(
        """SELECT * FROM plan_records WHERE patient_id = ?
           ORDER BY version DESC LIMIT 1""",
        (patient_id,),
    ).fetchone()
    if not row:
        conn.close()
        return None
    conn.execute(
        """UPDATE plan_records SET plan_status='stale', execution_status='stale',
           invalidated_reason=? WHERE id=?""",
        (reason, row["id"]),
    )
    conn.commit()
    updated = conn.execute(
        "SELECT * FROM plan_records WHERE id = ?", (row["id"],)
    ).fetchone()
    conn.close()
    return _parse_plan_row(updated)


def block_current_plan(
    patient_id: str, execution_status: str, reason: str
) -> Optional[Dict]:
    """Block the latest plan and freeze it as stale without deleting history."""
    current = get_current_plan_record(patient_id)
    if not current:
        return None
    conn = _get_conn()
    conn.execute(
        """UPDATE plan_records SET plan_status='stale', execution_status=?,
           invalidated_reason=? WHERE id=?""",
        (execution_status, reason, current["id"]),
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM plan_records WHERE id = ?", (current["id"],)
    ).fetchone()
    conn.close()
    return _parse_plan_row(row) if row else None


def activate_plan_record(plan_id: int, execution_status: str) -> Optional[Dict]:
    conn = _get_conn()
    conn.execute(
        "UPDATE plan_records SET execution_status=? WHERE id=?",
        (execution_status, plan_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM plan_records WHERE id = ?", (plan_id,)).fetchone()
    conn.close()
    return _parse_plan_row(row) if row else None


def set_plan_review_task(plan_id: int, review_task_id: int) -> Optional[Dict]:
    conn = _get_conn()
    conn.execute(
        "UPDATE plan_records SET review_task_id=? WHERE id=?",
        (review_task_id, plan_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM plan_records WHERE id = ?", (plan_id,)).fetchone()
    conn.close()
    return _parse_plan_row(row) if row else None


def update_current_plan_risk(
    patient_id: str,
    execution_status: str,
    review_task_id: Optional[int] = None,
    plan_status: Optional[str] = None,
) -> Optional[Dict]:
    """Update the latest plan's execution state without creating a new version."""
    current = get_current_plan_record(patient_id)
    if not current:
        return None
    conn = _get_conn()
    fields = ["execution_status=?"]
    values = [execution_status]
    if review_task_id is not None:
        fields.append("review_task_id=?")
        values.append(review_task_id)
    if plan_status is not None:
        fields.append("plan_status=?")
        values.append(plan_status)
    values.append(current["id"])
    conn.execute(
        f"UPDATE plan_records SET {', '.join(fields)} WHERE id=?", values
    )
    conn.commit()
    row = conn.execute(
        "SELECT * FROM plan_records WHERE id = ?", (current["id"],)
    ).fetchone()
    conn.close()
    return _parse_plan_row(row) if row else None


def attach_plan_to_review_task(task_id: int, plan_record_id: int) -> Optional[Dict]:
    conn = _get_conn()
    conn.execute(
        "UPDATE review_tasks SET plan_record_id=? WHERE id=?",
        (plan_record_id, task_id),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM review_tasks WHERE id = ?", (task_id,)).fetchone()
    conn.close()
    return _parse_review_row(row) if row else None


# ── Report records ─────────────────────────────────────

def _parse_report_row(row: sqlite3.Row) -> Dict:
    result = dict(row)
    try:
        result["report_json"] = json.loads(result.get("report_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        result["report_json"] = {}
    return result


def save_report_record(
    patient_id: str,
    report: Dict,
    safety_assessment_id: Optional[int] = None,
) -> Dict:
    conn = _get_conn()
    conn.execute(
        """INSERT INTO report_records
           (patient_id, report_id, report_json, safety_assessment_id, created_at)
           VALUES (?, ?, ?, ?, ?)""",
        (
            patient_id, report.get("report_id", ""),
            json.dumps(report, ensure_ascii=False),
            safety_assessment_id, datetime.now().isoformat(),
        ),
    )
    conn.commit()
    row_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    row = conn.execute("SELECT * FROM report_records WHERE id = ?", (row_id,)).fetchone()
    conn.close()
    return _parse_report_row(row)


def get_report_history(patient_id: str, limit: int = 20) -> List[Dict]:
    conn = _get_conn()
    rows = conn.execute(
        """SELECT * FROM report_records WHERE patient_id = ?
           ORDER BY created_at DESC, id DESC LIMIT ?""",
        (patient_id, limit),
    ).fetchall()
    conn.close()
    return [_parse_report_row(row) for row in rows]


# ── 初始化 ─────────────────────────────────────────────

init_db()

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from .db import Database, now

OBJECTIVES = {"engagement", "retention", "attendance", "loyalty"}
EVENT_TYPES = {"attendance_confirmed", "shift_completed", "reservation_confirmed"}
AUDIENCE_PRESETS = {
    "engagement": {
        "new_without_shift": {"period_days": 30, "min_shifts": 0, "max_shifts": 0, "min_attendance_rate": 0, "max_attendance_rate": 100},
        "inactive": {"period_days": 60, "min_shifts": 0, "max_shifts": 0, "min_attendance_rate": 0, "max_attendance_rate": 100},
    },
    "retention": {
        "declining": {"period_days": 60, "min_shifts": 1, "max_shifts": 3, "min_attendance_rate": 0, "max_attendance_rate": 75},
        "at_risk": {"period_days": 30, "min_shifts": 2, "max_shifts": 1000, "min_attendance_rate": 0, "max_attendance_rate": 70},
    },
    "attendance": {
        "low_attendance": {"period_days": 60, "min_shifts": 3, "max_shifts": 1000, "min_attendance_rate": 0, "max_attendance_rate": 70},
        "absence_history": {"period_days": 90, "min_shifts": 3, "max_shifts": 1000, "min_attendance_rate": 0, "max_attendance_rate": 80},
    },
    "loyalty": {
        "regular": {"period_days": 90, "min_shifts": 5, "max_shifts": 1000, "min_attendance_rate": 85, "max_attendance_rate": 100},
        "top_performer": {"period_days": 90, "min_shifts": 10, "max_shifts": 1000, "min_attendance_rate": 90, "max_attendance_rate": 100},
    },
}
QUEST_PRESETS = {
    ("engagement", "new_without_shift"): {"event_type": "reservation_confirmed", "target_count": 1, "reward_tomans": 100000},
    ("engagement", "inactive"): {"event_type": "reservation_confirmed", "target_count": 1, "reward_tomans": 150000},
    ("retention", "declining"): {"event_type": "shift_completed", "target_count": 2, "reward_tomans": 200000},
    ("retention", "at_risk"): {"event_type": "shift_completed", "target_count": 3, "reward_tomans": 300000},
    ("attendance", "low_attendance"): {"event_type": "attendance_confirmed", "target_count": 3, "reward_tomans": 250000},
    ("attendance", "absence_history"): {"event_type": "attendance_confirmed", "target_count": 5, "reward_tomans": 400000},
    ("loyalty", "regular"): {"event_type": "attendance_confirmed", "target_count": 5, "reward_tomans": 500000},
    ("loyalty", "top_performer"): {"event_type": "attendance_confirmed", "target_count": 10, "reward_tomans": 1000000},
}
DEFAULT_SMS = {
    "start": "سلام {name}، Quest «{quest_name}» برای شما شروع شد. هدف شما {target} مرحله است و مبلغ نهایی {reward_tomans} تومان خواهد بود.",
    "progress": "{name} عزیز، پیشرفت Quest «{quest_name}» شما {progress} از {target} است. مبلغ قابل دریافت فعلی {earned_tomans} تومان است.",
    "completion": "تبریک {name}، Quest «{quest_name}» را کامل کردید و {reward_tomans} تومان پاداش برای شما ثبت شد.",
}


def normalize_audience(objective: str, variant: str, definition: dict | None = None) -> dict:
    variants = AUDIENCE_PRESETS.get(objective, AUDIENCE_PRESETS["attendance"])
    preset = dict(variants.get(variant) or next(iter(variants.values())))
    for key, value in (definition or {}).items():
        if value not in (None, ""):
            preset[key] = value
    preset["active_only"] = str(preset.get("active_only", True)).lower() not in {"0", "false", "no"}
    for key in ("period_days", "min_shifts", "max_shifts", "min_attendance_rate", "max_attendance_rate"):
        preset[key] = int(float(preset.get(key, 0)))
    if preset["period_days"] < 1 or preset["min_shifts"] < 0 or preset["max_shifts"] < preset["min_shifts"]:
        raise ValueError("Audience period and shift limits are invalid.")
    if not 0 <= preset["min_attendance_rate"] <= preset["max_attendance_rate"] <= 100:
        raise ValueError("Attendance rates must be between 0 and 100.")
    return preset


def _json(value: dict) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def create(db: Database, fields: dict) -> int:
    objective = str(fields.get("objective", "")).strip().lower()
    variant = str(fields.get("variant", "")).strip()
    suggested = QUEST_PRESETS.get((objective, variant), {"event_type": "attendance_confirmed", "target_count": 1, "reward_tomans": 100000})
    event_type = str(fields.get("event_type") or suggested["event_type"]).strip().lower()
    if objective not in OBJECTIVES:
        raise ValueError("Choose a valid quest objective.")
    if event_type not in EVENT_TYPES:
        raise ValueError("Choose a valid quest event type.")
    name = str(fields.get("name", "")).strip()
    if not name or not variant:
        raise ValueError("Quest name and variant are required.")
    try:
        target = int(fields.get("target_count") or suggested["target_count"])
        reward = int(fields.get("reward_tomans") or suggested["reward_tomans"])
    except (TypeError, ValueError):
        raise ValueError("Target and reward must be positive whole numbers.") from None
    starts_at = str(fields.get("starts_at", "")).strip()
    ends_at = str(fields.get("ends_at", "")).strip()
    if target < 1 or reward < 1 or not starts_at or not ends_at or starts_at > ends_at:
        raise ValueError("Enter a valid date range, target, and reward.")
    audience = fields.get("audience") if isinstance(fields.get("audience"), dict) else {
        key: fields[key] for key in ("group_id", "active_only", "period_days", "min_attendance_rate", "max_attendance_rate", "min_shifts", "max_shifts")
        if fields.get(key) not in (None, "")
    }
    if not audience and variant not in AUDIENCE_PRESETS.get(objective, {}):
        audience = {"period_days": 30, "min_shifts": 0, "max_shifts": 1000, "min_attendance_rate": 0, "max_attendance_rate": 100, "active_only": True}
    else:
        audience = normalize_audience(objective, variant, audience)
    progress_mode = str(fields.get("progress_mode") or ("consecutive" if objective == "attendance" else "count"))
    if progress_mode not in {"count", "consecutive"}:
        raise ValueError("Progress mode is invalid.")
    with db.transaction() as conn:
        cursor = conn.execute(
            """INSERT INTO quests
            (name,objective,variant,audience_definition,event_type,target_count,reward_tomans,
             starts_at,ends_at,status,sms_start_template,sms_progress_template,sms_completion_template,progress_mode,created_at)
            VALUES (?,?,?,?,?,?,?,?,?,'draft',?,?,?,?,?)""",
            (name, objective, variant, _json(audience), event_type, target, reward,
             starts_at, ends_at, fields.get("sms_start_template"), fields.get("sms_progress_template"),
            fields.get("sms_completion_template"), progress_mode, now()),
        )
        return int(cursor.lastrowid)


def snapshot_audience(db: Database, quest_id: int, *, group_id: str | None = None, active_only: bool = True) -> int:
    quest_row = db.rows("SELECT objective,variant,audience_definition FROM quests WHERE id=?", (quest_id,))
    if not quest_row:
        raise ValueError("Quest not found.")
    definition = json.loads(quest_row[0]["audience_definition"] or "{}")
    definition = normalize_audience(quest_row[0]["objective"], quest_row[0]["variant"], definition)
    definition["group_id"] = group_id or definition.get("group_id")
    definition["active_only"] = active_only
    users = audience_preview(db, definition)
    with db.transaction() as conn:
        quest = conn.execute("SELECT status FROM quests WHERE id=?", (quest_id,)).fetchone()
        if quest is None:
            raise ValueError("Quest not found.")
        stamp = now()
        conn.executemany(
            "INSERT OR IGNORE INTO quest_members(quest_id,source_user_id,snapshot_at) VALUES(?,?,?)",
            [(quest_id, row["source_user_id"], stamp) for row in users],
        )
        for row in users:
            _dispatch_sms(conn, quest_id, row["source_user_id"], "start", 0, quest_row[0]["objective"])
        conn.execute("UPDATE quests SET status='scheduled' WHERE id=? AND status='draft'", (quest_id,))
        return len(users)


def audience_preview(db: Database, definition: dict) -> list[dict]:
    definition = normalize_audience(str(definition.get("objective", "engagement")), str(definition.get("variant", "new_without_shift")), definition)
    conditions = ["1=1"]
    args: list[object] = []
    if definition.get("active_only", True):
        conditions.append("u.is_active=1")
    if definition.get("group_id"):
        conditions.append("EXISTS (SELECT 1 FROM user_group_memberships m WHERE m.source_user_id=u.source_user_id AND m.source_group_id=? AND m.is_current=1)")
        args.append(definition["group_id"])
    rows = db.rows(f"SELECT u.source_user_id,u.name,u.mobile,u.employee_code FROM users u WHERE {' AND '.join(conditions)} ORDER BY u.name", args)
    period = int(definition.get("period_days") or 30)
    since = (date.today() - timedelta(days=period)).isoformat()
    for row in rows:
        stats = db.rows("""SELECT COUNT(DISTINCT r.source_shift_id) booked,
            COUNT(DISTINCT CASE WHEN a.status IN ('present','present_full','present_partial') THEN a.source_shift_id END) present
            FROM shift_reservations r LEFT JOIN attendance_events a
              ON a.source_user_id=r.source_user_id AND a.source_shift_id=r.source_shift_id
            WHERE r.source_user_id=? AND COALESCE(r.canceled_at,'')='' AND date(COALESCE(r.reserved_at,r.observed_at))>=date(?)""",
            (row["source_user_id"], since))[0]
        row["booked"] = stats["booked"] or 0
        row["present"] = stats["present"] or 0
        row["attendance_rate"] = row["present"] / row["booked"] if row["booked"] else 0
    min_rate = float(definition.get("min_attendance_rate") or 0) / 100
    max_rate = float(definition.get("max_attendance_rate") or 100) / 100
    min_shifts = int(definition.get("min_shifts") or 0)
    max_shifts = int(definition.get("max_shifts") or 10**9)
    return [row for row in rows if min_rate <= row["attendance_rate"] <= max_rate and min_shifts <= row["booked"] <= max_shifts]


def activate(db: Database, quest_id: int) -> None:
    with db.transaction() as conn:
        changed = conn.execute("UPDATE quests SET status='active' WHERE id=? AND status IN ('scheduled','draft')", (quest_id,))
        if not changed.rowcount:
            raise ValueError("Quest must be scheduled before activation.")


def apply_event(db: Database, *, source_event_id: str, source_user_id: str, event_type: str,
                event_at: str, status: str | None = None) -> list[dict]:
    with db.transaction(immediate=True) as conn:
        return _apply_event_connection(conn, source_event_id=source_event_id, source_user_id=source_user_id,
                                       event_type=event_type, event_at=event_at, status=status)


def _apply_event_connection(conn, *, source_event_id: str, source_user_id: str, event_type: str,
                            event_at: str, status: str | None = None) -> list[dict]:
    if event_type == "attendance_confirmed" and status not in {"present", "present_full", "present_partial"}:
        conn.execute("""UPDATE quest_members SET current_progress=0
            WHERE source_user_id=? AND status='active' AND quest_id IN
            (SELECT id FROM quests WHERE status='active' AND progress_mode='consecutive' AND event_type='attendance_confirmed')""", (source_user_id,))
        return []
    stamp = now()
    results = []

    active_quests = conn.execute("""SELECT q.*,m.current_progress,m.status member_status
        FROM quests q JOIN quest_members m ON m.quest_id=q.id
        WHERE m.source_user_id=? AND m.status='active' AND q.status='active'
          AND q.event_type=? AND q.starts_at<=? AND q.ends_at>=?""",
        (source_user_id, event_type, event_at, event_at)).fetchall()
    for quest in active_quests:
        try:
            progress = quest["current_progress"] + 1
            conn.execute("INSERT INTO quest_progress(quest_id,source_user_id,source_event_id,progress_number,created_at) VALUES(?,?,?,?,?)",
                         (quest["id"], source_user_id, source_event_id, progress, stamp))
        except Exception as exc:
            if "UNIQUE constraint failed" in str(exc):
                continue
            raise
        completed = progress >= quest["target_count"]
        conn.execute("""UPDATE quest_members SET current_progress=?,status=?,reward_status=?,reward_tomans=?,completed_at=?
            WHERE quest_id=? AND source_user_id=?""",
            (progress, "completed" if completed else "active", "earned" if completed else "not_earned",
             quest["reward_tomans"] if completed else 0, stamp if completed else None, quest["id"], source_user_id))
        results.append({"quest_id": quest["id"], "progress": progress, "target": quest["target_count"], "completed": completed,
                        "reward_tomans": quest["reward_tomans"] if completed else 0})
        _dispatch_sms(conn, quest["id"], source_user_id, "completion" if completed else "progress", progress, quest["objective"], quest=quest)
    return results


def _dispatch_sms(conn, quest_id: int, source_user_id: str, stage: str, progress: int, objective: str, quest=None) -> None:
    quest = quest or conn.execute("SELECT * FROM quests WHERE id=?", (quest_id,)).fetchone()
    user = conn.execute("SELECT name FROM users WHERE source_user_id=?", (source_user_id,)).fetchone()
    template = quest[f"sms_{stage}_template"] or DEFAULT_SMS[stage]
    values = {"name": (user["name"] if user and user["name"] else "نیروی محترم"), "quest_name": quest["name"],
              "progress": progress, "target": quest["target_count"], "reward_tomans": quest["reward_tomans"],
              "earned_tomans": quest["reward_tomans"] if stage == "completion" else 0, "objective": objective}
    try:
        message = template.format(**values)
    except KeyError as exc:
        raise ValueError(f"Unknown SMS parameter: {exc.args[0]}") from None
    conn.execute("INSERT OR IGNORE INTO quest_sms_dispatches(quest_id,source_user_id,stage,message,created_at) VALUES(?,?,?,?,?)",
                 (quest_id, source_user_id, stage, message, now()))


def list_quests(db: Database) -> list[dict]:
    return [dict(row) for row in db.rows("""SELECT q.*,COUNT(m.source_user_id) audience_size,
        SUM(m.status='completed') completed_members,COALESCE(SUM(m.reward_tomans),0) earned_tomans
        FROM quests q LEFT JOIN quest_members m ON m.quest_id=q.id
        GROUP BY q.id ORDER BY q.created_at DESC""")]


def members(db: Database, quest_id: int) -> list[dict]:
    return [dict(row) for row in db.rows("""SELECT m.*,u.name,u.mobile,u.employee_code
        FROM quest_members m LEFT JOIN users u ON u.source_user_id=m.source_user_id
        WHERE m.quest_id=? ORDER BY u.name,m.source_user_id""", (quest_id,))]


def sms_rows(db: Database, quest_id: int) -> list[dict]:
    return [dict(row) for row in db.rows("""SELECT d.*,u.name,u.mobile
        FROM quest_sms_dispatches d LEFT JOIN users u ON u.source_user_id=d.source_user_id
        WHERE d.quest_id=? ORDER BY d.created_at DESC""", (quest_id,))]

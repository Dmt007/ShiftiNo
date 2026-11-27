"""Audit a deterministic sample of users for identity and attendance consistency."""

from __future__ import annotations

import argparse
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo


PRESENT = {"present_full", "present_partial", "in_progress", "partial", "full", "حضور جزئی", "درحال حضور", "در حال حضور", "حضور کامل"}


def audit(path: Path, sample_size: int) -> dict[str, int]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    users = list(conn.execute("SELECT source_user_id,employee_code,mobile FROM users ORDER BY source_user_id LIMIT ?", (sample_size,)))
    now = datetime.now(ZoneInfo("Asia/Tehran")).replace(tzinfo=None)
    result = {"users_checked": len(users), "identity_duplicates": 0, "attendance_duplicate_groups": 0, "orphan_reservations": 0, "orphan_attendance": 0, "future_absent": 0, "past_pending": 0, "reservation_attendance_mismatch": 0}
    for user in users:
        uid = user["source_user_id"]
        for field in ("employee_code", "mobile"):
            if user[field] and conn.execute(f"SELECT COUNT(*) FROM users WHERE {field}=?", (user[field],)).fetchone()[0] > 1:
                result["identity_duplicates"] += 1
        result["attendance_duplicate_groups"] += conn.execute("SELECT COUNT(*) FROM (SELECT source_shift_id FROM attendance_events WHERE source_user_id=? GROUP BY source_shift_id HAVING COUNT(*)>1)", (uid,)).fetchone()[0]
        result["orphan_reservations"] += conn.execute("SELECT COUNT(*) FROM shift_reservations r LEFT JOIN users u ON u.source_user_id=r.source_user_id WHERE r.source_user_id=? AND u.source_user_id IS NULL", (uid,)).fetchone()[0]
        result["orphan_attendance"] += conn.execute("SELECT COUNT(*) FROM attendance_events a LEFT JOIN users u ON u.source_user_id=a.source_user_id WHERE a.source_user_id=? AND u.source_user_id IS NULL", (uid,)).fetchone()[0]
        for row in conn.execute("SELECT a.status,s.start_at FROM attendance_events a JOIN shifts s ON s.source_shift_id=a.source_shift_id WHERE a.source_user_id=?", (uid,)):
            start = datetime.fromisoformat(str(row["start_at"]).replace("Z", "+00:00")).replace(tzinfo=None)
            result["future_absent"] += int(start > now and row["status"] == "absent")
            result["past_pending"] += int(start <= now and row["status"] == "pending")
        for row in conn.execute("SELECT source_shift_id FROM shift_reservations WHERE source_user_id=? AND status NOT IN ('canceled','cancelled')", (uid,)):
            result["reservation_attendance_mismatch"] += int(conn.execute("SELECT COUNT(*) FROM attendance_events WHERE source_user_id=? AND source_shift_id=?", (uid, row["source_shift_id"])).fetchone()[0] == 0)
    conn.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("data/shiftino.db"))
    parser.add_argument("--sample-size", type=int, default=100)
    args = parser.parse_args()
    print(json.dumps(audit(args.db, args.sample_size), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

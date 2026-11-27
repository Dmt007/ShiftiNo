"""Keep one authoritative attendance status per user and shift."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


PRIORITY = {"present_full": 5, "present_partial": 4, "in_progress": 3, "absent": 2, "pending": 1, "completed": 2, "confirmed": 3}


def dedupe(path: Path) -> int:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    groups = list(conn.execute("SELECT source_user_id,source_shift_id FROM attendance_events WHERE source_shift_id IS NOT NULL GROUP BY source_user_id,source_shift_id HAVING COUNT(*)>1"))
    removed = 0
    for group in groups:
        rows = list(conn.execute("SELECT id,status,source_payload,observed_at FROM attendance_events WHERE source_user_id=? AND source_shift_id=? ORDER BY observed_at DESC,id DESC", (group["source_user_id"], group["source_shift_id"])))
        excel_rows = [row for row in rows if json.loads(row["source_payload"] or "{}").get("attendance_status_raw") is not None]
        keep = max(excel_rows or rows, key=lambda row: (PRIORITY.get(row["status"], 0), row["observed_at"] or "", row["id"]))
        for row in rows:
            if row["id"] != keep["id"]:
                conn.execute("DELETE FROM attendance_events WHERE id=?", (row["id"],))
                removed += 1
    conn.commit()
    conn.close()
    return removed


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("data/shiftino.db"))
    args = parser.parse_args()
    print(json.dumps({"rows_removed": dedupe(args.db)}, ensure_ascii=False))


if __name__ == "__main__":
    main()

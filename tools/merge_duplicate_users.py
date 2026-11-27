"""Merge duplicate users created by Excel imports into the canonical panel user."""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path


def merge(db_path: Path) -> dict[str, int]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    users = [dict(row) for row in conn.execute("SELECT * FROM users")]
    parent = {user["source_user_id"]: user["source_user_id"] for user in users}

    def find(value: str) -> str:
        while parent[value] != value:
            parent[value] = parent[parent[value]]
            value = parent[value]
        return value

    def union(left: str, right: str) -> None:
        left, right = find(left), find(right)
        if left != right:
            parent[right] = left

    seen: dict[tuple[str, str], str] = {}
    for user in users:
        for field in ("employee_code", "mobile"):
            value = str(user.get(field) or "").strip()
            if not value:
                continue
            key = (field, value)
            if key in seen:
                union(user["source_user_id"], seen[key])
            else:
                seen[key] = user["source_user_id"]

    components: dict[str, list[dict]] = {}
    for user in users:
        components.setdefault(find(user["source_user_id"]), []).append(user)
    duplicate_components = [group for group in components.values() if len(group) > 1]
    merged = 0

    for group in duplicate_components:
        def score(user: dict) -> tuple[int, int, int]:
            has_panel_fields = int(user.get("is_active") is not None or user.get("gender") or user.get("sync_run_id"))
            references = conn.execute(
                "SELECT (SELECT COUNT(*) FROM shift_reservations WHERE source_user_id=?) + "
                "(SELECT COUNT(*) FROM attendance_events WHERE source_user_id=?) + "
                "(SELECT COUNT(*) FROM user_group_memberships WHERE source_user_id=?)",
                (user["source_user_id"], user["source_user_id"], user["source_user_id"]),
            ).fetchone()[0]
            return has_panel_fields, references, -int(user["id"])

        canonical = max(group, key=score)["source_user_id"]
        for user in group:
            old = user["source_user_id"]
            if old == canonical:
                continue
            for row in list(conn.execute("SELECT id,source_shift_id FROM shift_reservations WHERE source_user_id=?", (old,))):
                existing = conn.execute("SELECT id FROM shift_reservations WHERE source_shift_id=? AND source_user_id=?", (row["source_shift_id"], canonical)).fetchone()
                if existing:
                    conn.execute("DELETE FROM shift_reservations WHERE id=?", (row["id"],))
                else:
                    conn.execute("UPDATE shift_reservations SET source_user_id=? WHERE id=?", (canonical, row["id"]))
            conn.execute("UPDATE attendance_events SET source_user_id=? WHERE source_user_id=?", (canonical, old))
            for row in list(conn.execute("SELECT id,source_group_id FROM user_group_memberships WHERE source_user_id=?", (old,))):
                existing = conn.execute("SELECT id FROM user_group_memberships WHERE source_group_id=? AND source_user_id=?", (row["source_group_id"], canonical)).fetchone()
                if existing:
                    conn.execute("DELETE FROM user_group_memberships WHERE id=?", (row["id"],))
                else:
                    conn.execute("UPDATE user_group_memberships SET source_user_id=? WHERE id=?", (canonical, row["id"]))
            conn.execute("DELETE FROM users WHERE source_user_id=?", (old,))
            merged += 1

    conn.commit()
    result = {"duplicate_components": len(duplicate_components), "users_merged": merged, "users_remaining": conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]}
    conn.close()
    return result


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("data/shiftino.db"))
    args = parser.parse_args()
    print(json.dumps(merge(args.db), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

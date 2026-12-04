from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .admin import serve
from .db import DEFAULT_DB, Database
from .jobs import sync_all, sync_attendance, sync_reservations, sync_shifts, sync_user_directory, sync_user_groups
from .plans import load_plan_file
from .scheduler import run_once, run_scheduler
from .sources import CdpClient, FixtureClient, RetryPolicy


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="shiftino", description="Shiftino data platform")
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("init-db")

    sync = sub.add_parser("sync")
    sync.add_argument("source", choices=["shifts", "attendance", "shift_reservations", "user_groups", "user_directory", "all"])
    sync.add_argument("--fixture-dir", type=Path)
    sync.add_argument("--date-from")
    sync.add_argument("--date-to")
    sync.add_argument("--plan-file", type=Path)
    sync.add_argument("--dry-run", action="store_true")
    sync.add_argument("--batch-id")
    sync.add_argument("--retry-attempts", type=int, default=4)
    sync.add_argument("--retry-base-delay", type=float, default=0.8)

    plan = sub.add_parser("load-plan")
    plan.add_argument("file", type=Path)
    plan.add_argument("--source", default="user")

    bulk = sub.add_parser("bulk-sms", help="Create a bulk SMS recipient template or filled workbook")
    bulk.add_argument("--dictionary", type=Path, default=Path("outputs/active-user-group-members.json"))
    bulk.add_argument("--template", type=Path, default=Path("bulk-message-black_friday_bonus-template.xlsx"))
    bulk.add_argument("--output", type=Path, required=True)
    bulk.add_argument("--bonus", type=float, default=3.6)
    bulk.add_argument("--period-start", default="۸")
    bulk.add_argument("--period-end", default="۱۴")
    bulk.add_argument("--min-shifts", type=int, default=4)
    bulk.add_argument("--template-only", action="store_true")

    purge = sub.add_parser("purge")
    purge.add_argument("--snapshots-days", type=int, default=90)
    purge.add_argument("--history-days", type=int, default=365)
    purge.add_argument("--audit-days", type=int, default=365)

    schedule = sub.add_parser("schedule")
    schedule.add_argument("--fixture-dir", type=Path)
    schedule.add_argument("--once", action="store_true")
    schedule.add_argument("--max-cycles", type=int)
    schedule.add_argument("--sleep", type=int, default=30)
    schedule.add_argument("--date-from")
    schedule.add_argument("--date-to")
    schedule.add_argument("--dry-run", action="store_true")

    panel = sub.add_parser("serve")
    panel.add_argument("--host", default="127.0.0.1")
    panel.add_argument("--port", type=int, default=8790)
    return parser


def build_client(fixture_dir: Path | None, attempts: int = 4, base_delay: float = 0.8) -> Any:
    if fixture_dir:
        return FixtureClient(fixture_dir)
    return CdpClient(retry_policy=RetryPolicy(attempts=max(1, attempts), base_delay=max(0.0, base_delay)))


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()
    if args.command == "bulk-sms":
        bundled_node = Path.home() / ".cache/codex-runtimes/codex-primary-runtime/dependencies/node/bin/node.exe"
        node = shutil.which("node") or (str(bundled_node) if bundled_node.is_file() else None)
        if node is None:
            parser.error("Node.js is required to build a bulk SMS workbook.")
        builder = Path(__file__).resolve().parents[1] / "tools" / "fill_bulk_sms_from_active_groups.mjs"
        mode = "template" if args.template_only else "filled"
        command = [node, str(builder), str(args.dictionary), str(args.output), str(args.template), str(args.bonus),
                   args.period_start, args.period_end, str(args.min_shifts), mode]
        subprocess.run(command, check=True)
        print(json.dumps({"ok": True, "output": str(args.output), "mode": mode}, ensure_ascii=False))
        return
    if args.command == "purge" and min(args.snapshots_days, args.history_days, args.audit_days) < 0:
        parser.error("Retention days must be nonnegative.")
    db = Database(args.db)
    try:
        db.init()
        if args.command == "init-db":
            print(json.dumps({"ok": True, "db": str(args.db)}, ensure_ascii=False))
            return
        if args.command == "serve":
            serve(db, args.host, args.port)
            return
        if args.command == "load-plan":
            count = load_plan_file(db, args.file, args.source)
            print(json.dumps({"ok": True, "rows_written": count, "file": str(args.file)}, ensure_ascii=False))
            return
        if args.command == "purge":
            current = datetime.now(timezone.utc)
            removed = {
                "snapshots": db.purge_before("raw_source_snapshots", "captured_at", (current - timedelta(days=args.snapshots_days)).isoformat()),
                "history": db.purge_before("entity_history", "valid_from", (current - timedelta(days=args.history_days)).isoformat()),
                "audit": db.purge_before("audit_log", "created_at", (current - timedelta(days=args.audit_days)).isoformat()),
            }
            print(json.dumps({"ok": True, "removed": removed}, ensure_ascii=False))
            return

        if args.command == "sync":
            client = build_client(args.fixture_dir, args.retry_attempts, args.retry_base_delay)
            params = {key: value for key, value in {"date_from": args.date_from, "date_to": args.date_to}.items() if value}
            params["dry_run"] = args.dry_run
            if args.plan_file:
                load_plan_file(db, args.plan_file, dry_run=args.dry_run)
            if args.source == "all":
                result = sync_all(db, client, params, args.batch_id)
            else:
                function = {"shifts": sync_shifts, "attendance": sync_attendance, "shift_reservations": sync_reservations,
                            "user_groups": sync_user_groups, "user_directory": sync_user_directory}[args.source]
                result = function(db, client, params, args.batch_id)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return

        if args.command == "schedule":
            client = build_client(args.fixture_dir)
            params = {key: value for key, value in {"date_from": args.date_from, "date_to": args.date_to}.items() if value}
            params["dry_run"] = args.dry_run
            if args.once:
                print(json.dumps(run_once(db, client, params), ensure_ascii=False, indent=2))
            else:
                run_scheduler(db, client, max_cycles=args.max_cycles, sleep_seconds=args.sleep, params=params)
            return
    finally:
        db.close()


if __name__ == "__main__":
    main()

from collections import Counter, defaultdict
from io import BytesIO
from uuid import uuid4

from openpyxl import load_workbook

from .db import Database, dumps, now
from .keys import mobile_for_sms, normalize_key_value


def account_status(value: object) -> int:
    status = normalize_key_value(value).replace("\u200c", "").replace(" ", "")
    if status in {"بله", "فعال", "yes", "true", "1"}:
        return 1
    if status in {"خیر", "غیرفعال", "no", "false", "0"}:
        return 0
    raise ValueError("Shiftino returned an unrecognized account status.")


def read_directory(workbook: bytes) -> list[dict]:
    book = load_workbook(BytesIO(workbook), read_only=True, data_only=True)
    try:
        rows = book.active.values
        header = next(rows, ())
        columns = ["کد پرسنلی", "نام", "نام خانوادگی", "موبایل", "فعال"]
        if any(header.count(label) != 1 for label in columns):
            raise ValueError("Missing or repeated column in the Shiftino user directory.")
        indexes = [header.index(label) for label in columns]
        result = []
        for row in rows:
            if not any(row):
                continue
            code, first, last, mobile, active = (row[i] for i in indexes)
            result.append({
                "employee_code": str(code).strip() if code is not None else None,
                "name": " ".join(str(part).strip() for part in (first, last) if part) or None,
                "mobile": mobile_for_sms(str(mobile or "")),
                "is_active": account_status(active),
            })
        if not result:
            raise ValueError("The Shiftino user directory contains no accounts.")
        return result
    finally:
        book.close()


def import_directory(db: Database, run_id: int, rows: list[dict], complete: bool, dry_run: bool) -> int:
    # Each export covers the directory, independent of the selected shift dates.
    code_counts = Counter(normalize_key_value(row["employee_code"]) for row in rows)
    mobile_counts = Counter(row["mobile"] for row in rows)
    current_phones = {}
    for row in rows:
        code = normalize_key_value(row["employee_code"])
        phone = row["mobile"]
        if code and code_counts[code] == 1 and phone and mobile_counts[phone] == 1:
            current_phones[code] = phone
    stamp = now()
    written = 0
    with db.transaction(immediate=True) as conn:
        codes, mobiles = defaultdict(set), defaultdict(set)
        existing = {}
        for user in conn.execute("SELECT source_user_id,employee_code,mobile FROM users"):
            uid = user["source_user_id"]
            code = normalize_key_value(user["employee_code"])
            mobile = mobile_for_sms(user["mobile"])
            existing[uid] = (code, mobile)
            if code:
                codes[code].add(uid)
            if mobile:
                mobiles[mobile].add(uid)
        # The Excel export omits the Shiftino ID. Group sync also reads the
        # paginated directory, including accounts that belong to no group.
        known_ids = defaultdict(set)
        for uid, code, mobile in conn.execute("""
                SELECT json_extract(u.value,'$.id'),json_extract(u.value,'$.employee_code'),
                       json_extract(u.value,'$.mobile')
                FROM raw_source_snapshots s, json_each(s.payload_json,'$.users.data') u
                WHERE s.sync_run_id=(SELECT MAX(id) FROM sync_runs
                    WHERE source_key='user_groups' AND status='succeeded')
                  AND s.request_url LIKE '%/admin/users?%'"""):
            if uid is not None and mobile:
                known_ids[normalize_key_value(code), mobile_for_sms(str(mobile))].add(str(uid))
        assigned = {}
        for number, row in enumerate(rows, start=2):
            code = normalize_key_value(row["employee_code"])
            mobile = row["mobile"]
            # A full export can move an employee to a new phone and assign the
            # old phone to someone else in the same file, in either row order.
            phone_matches = {uid for uid in mobiles[mobile]
                             if current_phones.get(existing[uid][0], mobile) == mobile}
            matches = codes[code] | phone_matches
            # Old shift imports can have two IDs with the same code and phone.
            # Preserve both IDs and their reservation and attendance references.
            ambiguous = False
            if len(matches) > 1:
                # Aliases must agree with each other on both stored identifiers.
                # A unique employee code can still identify them after a phone change.
                identities = {existing[uid] for uid in matches}
                ambiguous = len(identities) != 1 or not all(next(iter(identities)))
            if code and not codes[code] and any(existing[uid][0] not in ("", code) for uid in matches):
                ambiguous = True
            if (not (code or mobile) or (code and code_counts[code] > 1)
                    or (mobile and mobile_counts[mobile] > 1) or ambiguous):
                db.issue(run_id, "blocking", "DIRECTORY_IDENTITY_CONFLICT", "user", None, {"excel_row": number})
                continue
            if not matches:
                known = known_ids[code, mobile]
                if len(known) == 1 and known.isdisjoint(existing):
                    matches = known
                else:
                    # This phone or code may previously have belonged to a different
                    # person whose directory ID still embeds the old identifier.
                    matches = {f"directory:{uuid4().hex}"}
            for uid in matches:
                if uid in assigned:
                    raise ValueError(f"Directory rows {assigned[uid]} and {number} resolve to the same user.")
                assigned[uid] = number
                if dry_run:
                    continue
                conn.execute("""INSERT INTO users(source_user_id,name,employee_code,mobile,is_active,
                        first_seen_at,last_seen_at,sync_run_id,source_payload) VALUES(?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(source_user_id) DO UPDATE SET name=COALESCE(excluded.name,users.name),
                        employee_code=COALESCE(excluded.employee_code,users.employee_code),
                        mobile=COALESCE(excluded.mobile,users.mobile),is_active=excluded.is_active,
                        last_seen_at=excluded.last_seen_at,sync_run_id=excluded.sync_run_id""",
                    (uid, row["name"], row["employee_code"] or None, mobile, row["is_active"],
                     stamp, stamp, run_id, dumps(row)))
            written += 1
    return written

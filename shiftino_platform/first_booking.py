from collections import Counter, defaultdict
from datetime import datetime, timedelta
from string import Formatter

from openpyxl import Workbook

from .keys import mobile_for_sms, normalize_key_value
from .report_dimensions import (
    ATTENDANCE_JOIN_SQL, ATTENDANCE_RAW_SQL, BOOKING_KIND_SQL, REPORT_BOOKING_SQL, TEHRAN, attendance_outcome_sql, tehran_wall_time,
)
from .sms_recipients import SMS_TEST_CONTACT, with_test_recipient
from .warnings import warning_identity_keys, warning_sms_values, warning_test_contact, warning_test_contacts
from .xlsx_export import write_sheet


PATH = "/first-booking-warnings"
MESSAGE = """همکار شیفتینو،
سلام {Name}،
با توجه به عدم رزرو شیفت در {WeeksWithoutBooking} هفته گذشته، لطفاً حداکثر تا پایان مهلت {DeadlineWeeks} هفته‌ای از تاریخ دریافت این پیام، حداقل یک شیفت رزرو فرمایید و در آن شیفت حضور یابید. در صورت عدم رزرو شیفت در مهلت تعیین‌شده، حساب کاربری شما غیرفعال خواهد شد.
باتشکر
منابع انسانی اسنپ‌شاپ"""
COLUMNS = {"mobile": "mobile", "name": "Name", "weeks_without_booking": "WeeksWithoutBooking",
           "deadline_weeks": "DeadlineWeeks"}
VALID_BOOKING = f"""NULLIF(trim(r.canceled_at),'') IS NULL AND {BOOKING_KIND_SQL}='booked'
    AND {REPORT_BOOKING_SQL}"""


def local_now():
    return datetime.now(TEHRAN).replace(tzinfo=None, microsecond=0)


def local_date(value):
    normalized = normalize_key_value(value).replace("z", "+00:00")
    wall = tehran_wall_time(normalized)
    if wall:
        return datetime.fromisoformat(wall)


def settings(fields):
    try:
        weeks, deadline = (int(fields.get(key, "")) for key in ("minimum_weeks", "deadline_weeks"))
        if not (1 <= weeks <= 5200 and 1 <= deadline <= 5200):
            raise ValueError
    except ValueError:
        raise ValueError("Enter a positive number of whole weeks (up to 5200).") from None
    message = fields.get("message_template", MESSAGE).strip().replace("\r\n", "\n")
    try:
        if not 1 <= len(message) <= 4000 or any(
            field is not None and (field not in ("Name", "WeeksWithoutBooking", "DeadlineWeeks") or spec or conv)
            for _, field, spec, conv in Formatter().parse(message)
        ):
            raise ValueError
    except ValueError:
        raise ValueError("Enter a message using only {Name}, {WeeksWithoutBooking} and {DeadlineWeeks}.") from None
    return weeks, deadline, message


def directory(db):
    # The complete /admin/users pages include ungrouped accounts and lifetime shift statistics.
    # The user Excel and group-membership dates do not establish when someone registered.
    return db.rows("""SELECT CAST(json_extract(j.value,'$.id') AS TEXT) source_user_id,
        CAST(json_extract(j.value,'$.employee_code') AS TEXT) employee_code,json_extract(j.value,'$.name') name,
        report_mobile_for_sms(CAST(json_extract(j.value,'$.mobile') AS TEXT)) mobile,
        json_extract(j.value,'$.gender') gender,json_extract(j.value,'$.created_at') joined_at,
        json_extract(j.value,'$.stats.total_shifts') source_shifts,
        json_extract(j.value,'$.is_active') is_active,s.captured_at
        FROM raw_source_snapshots s,json_each(s.payload_json,'$.users.data') j
        WHERE s.sync_run_id=(SELECT MAX(id) FROM sync_runs WHERE source_key='user_groups' AND status='succeeded')
          AND s.request_url LIKE '%/admin/users?%'""")


def eligible(db, weeks, as_of, *, require_directory=True):
    members = directory(db)
    if not members and require_directory:
        raise ValueError("Sync User groups to load membership dates and lifetime shift counts.")
    users = db.rows("SELECT source_user_id,employee_code,mobile,is_active,last_seen_at FROM users")
    identities = {u["source_user_id"]: warning_identity_keys(u) for u in users}
    unavailable = set()
    for row in db.rows(f"""SELECT r.source_user_id FROM reportable_shifts s
            JOIN shift_reservations r ON r.source_shift_id=s.source_shift_id WHERE {VALID_BOOKING}
            UNION SELECT a.source_user_id FROM reportable_shifts s JOIN attendance_events a
              ON a.source_shift_id=s.source_shift_id
            WHERE report_attendance_outcome(a.status,{ATTENDANCE_RAW_SQL},NULL,NULL,NULL)='present'"""):
        uid = row["source_user_id"]
        unavailable.update(identities.get(uid, {("source_user_id", uid)}))
    unavailable.update(("mobile", mobile_for_sms(c["mobile"])) for c in warning_test_contacts(warning_test_contact(db)))
    keys_count = Counter(key for m in members if m["source_user_id"] for key in warning_identity_keys(m))
    inactive = {}
    for u in users:
        if u["is_active"] == 0:
            for key in identities[u["source_user_id"]]:
                inactive[key] = max(inactive.get(key, ""), u["last_seen_at"])
    result = {}
    for m in members:
        if not m["source_user_id"] or not m["name"] or not m["mobile"] or m["is_active"] not in (True, "1"):
            continue
        keys = warning_identity_keys(m)
        if (m["source_shifts"] != 0 or keys & unavailable or any(keys_count[k] > 1 for k in keys)
                or any(inactive.get(k, "") > m["captured_at"] for k in keys)):
            continue
        joined = local_date(m["joined_at"])
        if joined and (age := (as_of - joined).days // 7) >= weeks:
            result[m["source_user_id"]] = {**m, "weeks_without_booking": age, "joined_at": str(joined)}
    return result


def sent_identities(db):
    return {key for row in db.rows("""SELECT source_user_id,employee_code,mobile
        FROM first_booking_recipients WHERE sent_at IS NOT NULL""") for key in warning_identity_keys(row)}


def prepare(db, fields, as_of):
    weeks, deadline, message = settings(fields)
    with db.transaction(immediate=True) as conn:
        already_sent = sent_identities(db)
        rows = [r for r in eligible(db, weeks, as_of).values() if not warning_identity_keys(r) & already_sent]
        if not rows:
            raise ValueError("No active members match this threshold with zero bookings and no prior first-booking warning.")
        previous = conn.execute("""SELECT id FROM first_booking_batches WHERE deleted_at IS NULL AND date(created_at)=?
            AND minimum_weeks=? AND deadline_weeks=? AND message_template=? ORDER BY id DESC LIMIT 1""",
            (as_of.date().isoformat(), weeks, deadline, message)).fetchone()
        if previous:
            columns = ("source_user_id", "employee_code", "mobile", "name", "gender", "joined_at", "weeks_without_booking")
            saved = conn.execute("SELECT " + ",".join(columns) + " FROM first_booking_recipients WHERE batch_id=?", (previous["id"],))
            if {tuple(r) for r in saved} == {tuple(r[k] for k in columns) for r in rows}:
                return previous["id"]
        batch = conn.execute("""INSERT INTO first_booking_batches(created_at,minimum_weeks,deadline_weeks,message_template)
            VALUES (?,?,?,?)""", (str(as_of), weeks, deadline, message)).lastrowid
        conn.executemany("""INSERT INTO first_booking_recipients(batch_id,source_user_id,employee_code,mobile,name,gender,
            joined_at,weeks_without_booking) VALUES (:batch,:source_user_id,:employee_code,:mobile,:name,:gender,
            :joined_at,:weeks_without_booking)""", ({**row, "batch": batch} for row in rows))
    return batch


def batch_info(db, batch_id):
    batches = db.rows("SELECT * FROM first_booking_batches WHERE id=? AND deleted_at IS NULL", (batch_id,))
    if not batches:
        raise ValueError("This first-booking warning list was not found.")
    return batches[0]


def delete_batch(db, batch_id, as_of):
    with db.transaction(immediate=True) as conn:
        changed = conn.execute("UPDATE first_booking_batches SET deleted_at=? WHERE id=? AND deleted_at IS NULL",
                               (str(as_of), batch_id))
        if not changed.rowcount:
            raise ValueError("This first-booking warning list was not found.")
        conn.execute("DELETE FROM first_booking_recipients WHERE batch_id=? AND sent_at IS NULL", (batch_id,))


def send_list(db, batch, as_of):
    current = eligible(db, batch["minimum_weeks"], as_of, require_directory=False)
    already_sent = sent_identities(db)
    rows = db.rows("SELECT * FROM first_booking_recipients WHERE batch_id=? ORDER BY joined_at,name,id", (batch["id"],))
    for row in rows:
        member = current.get(row["source_user_id"])
        sendable = member and member["mobile"] == row["mobile"] and member["employee_code"] == row["employee_code"]
        if row["sent_at"]:
            status = "Sent"
        elif warning_identity_keys(row) & already_sent:
            status = "Previously warned"
        elif sendable:
            status = "To send"
        elif row["exported_at"]:
            status = "Previously exported"
        else:
            status = "No longer eligible"
        row.update(status=status, deadline_weeks=batch["deadline_weeks"])
        if status in ("To send", "Previously exported"):
            row["recipient"] = row["id"]
    return rows


def sms_rows(rows, batch):
    recipients = [warning_sms_values(row) for row in rows if row["status"] == "To send"]
    return with_test_recipient(recipients, {**SMS_TEST_CONTACT, "status": "Test SMS",
        "weeks_without_booking": batch["minimum_weeks"], "deadline_weeks": batch["deadline_weeks"]})


def workbook(rows, batch):
    book = Workbook()
    book.active.title = "Worksheet"
    write_sheet(book.active, COLUMNS, sms_rows(rows, batch))
    return book


def export_list(db, batch, as_of):
    with db.transaction(immediate=True) as conn:
        rows = send_list(db, batch, as_of)
        queued = [r for r in rows if r["status"] == "To send"]
        if not queued:
            raise ValueError("No eligible recipients remain in this list.")
        book = workbook(queued, batch)
        conn.executemany("UPDATE first_booking_recipients SET exported_at=COALESCE(exported_at,?) WHERE id=?",
                         ((str(as_of), r["id"]) for r in queued))
        return book


def update_gender(db, batch, mobile, gender, as_of):
    if gender not in {"male", "female", "unknown"}:
        raise ValueError("Choose Male, Female, or Unknown.")
    with db.transaction(immediate=True) as conn:
        if not any(r["mobile"] == mobile and r["status"] == "To send" for r in send_list(db, batch, as_of)):
            raise ValueError("This recipient is no longer available for editing.")
        conn.execute("UPDATE first_booking_recipients SET gender=? WHERE batch_id=? AND mobile=?",
                     (gender, batch["id"], mobile))


def receipt_deadline(value, sent, as_of, weeks):
    try:
        received = datetime.fromisoformat(value)
        if received.tzinfo or "T" not in value or not sent <= received <= as_of:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Enter a receipt time between the SMS send time and now.") from None
    return str(received), str(received + timedelta(weeks=weeks))


def confirm_receipt(db, batch_id, person, value, as_of):
    with db.transaction(immediate=True) as conn:
        row = conn.execute("""SELECT r.sent_at,r.received_at,b.deadline_weeks FROM first_booking_recipients r
            JOIN first_booking_batches b ON b.id=r.batch_id WHERE b.id=? AND r.id=?""", (batch_id, person)).fetchone()
        if not row or not row["sent_at"]:
            raise ValueError("Choose a recipient with a recorded send.")
        received, due = receipt_deadline(value, datetime.fromisoformat(row["sent_at"]), as_of, row["deadline_weeks"])
        if row["received_at"] and row["received_at"] != received:
            raise ValueError("A different receipt time is already recorded for this recipient.")
        conn.execute("UPDATE first_booking_recipients SET received_at=?,deadline_at=? WHERE id=?", (received, due, person))


def record(db, batch_id, ids, value, as_of, received_value=""):
    try:
        sent = datetime.fromisoformat(value)
        if sent.tzinfo or sent > as_of or "T" not in value:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("Enter the actual SMS send time in Tehran, up to the current time.") from None
    with db.transaction(immediate=True) as conn:
        batch = batch_info(db, batch_id)
        rows = {str(r["id"]): r for r in send_list(db, batch, as_of)}
        if not ids or not set(ids) <= rows.keys():
            raise ValueError("Select recipients from this warning list.")
        received, due = receipt_deadline(received_value, sent, as_of, batch["deadline_weeks"]) if received_value else (None, None)
        for key in set(ids):
            row = rows[key]
            if row["sent_at"]:
                continue
            if sent < datetime.fromisoformat(row["joined_at"]) + timedelta(weeks=batch["minimum_weeks"]):
                raise ValueError("A selected member had not reached the membership threshold at that send time.")
            exported = local_date(row["exported_at"])
            if row["status"] != "To send" and not (row["status"] == "Previously exported" and exported
                    and sent >= exported.replace(second=0, microsecond=0)):
                raise ValueError("Eligibility changed. Refresh the list before recording the send.")
            conn.execute("UPDATE first_booking_recipients SET sent_at=?,received_at=?,deadline_at=? WHERE id=?",
                         (str(sent), received, due, row["id"]))


def monitoring(db, as_of):
    rows = db.rows("""SELECT * FROM first_booking_recipients WHERE sent_at IS NOT NULL ORDER BY deadline_at,name""")
    if not rows:
        return []
    members = {m["source_user_id"]: m for m in directory(db)}
    # Use the actual reservation time. Excel stores it in the Jalali calendar.
    facts = db.rows(f"""WITH monitored_users AS (
        SELECT w.id recipient_id,w.source_user_id uid FROM first_booking_recipients w WHERE w.sent_at IS NOT NULL
        UNION SELECT w.id,u.source_user_id FROM first_booking_recipients w JOIN users u
          ON w.employee_code=u.employee_code AND w.employee_code<>'' AND w.mobile=report_mobile_for_sms(u.mobile)
          WHERE w.sent_at IS NOT NULL)
        SELECT p.recipient_id,r.reserved_at,s.start_at,s.title,s.source_shift_id,{attendance_outcome_sql('?')} outcome
        FROM monitored_users p JOIN shift_reservations r ON r.source_user_id=p.uid
        JOIN reportable_shifts s ON s.source_shift_id=r.source_shift_id {ATTENDANCE_JOIN_SQL}
        WHERE {VALID_BOOKING}
        UNION ALL
        SELECT p.recipient_id,NULL,s.start_at,s.title,s.source_shift_id,'present'
        FROM monitored_users p JOIN attendance_events a ON a.source_user_id=p.uid
        JOIN reportable_shifts s ON s.source_shift_id=a.source_shift_id
        WHERE report_attendance_outcome(a.status,{ATTENDANCE_RAW_SQL},NULL,NULL,NULL)='present'
          AND NOT EXISTS (SELECT 1 FROM shift_reservations r WHERE r.source_shift_id=s.source_shift_id
                          AND r.source_user_id=p.uid)""", (str(as_of),))
    by_person = defaultdict(list)
    for fact in facts:
        by_person[fact["recipient_id"]].append(fact)
    for row in rows:
        sent = datetime.fromisoformat(row["sent_at"])
        # Older lists could store an estimated deadline without a delivery receipt.
        due = local_date(row["deadline_at"]) if row["received_at"] else None
        if not due:
            row["deadline_at"] = None
        member = members.get(row["source_user_id"]) or {}
        evidence = []
        unknown = False
        earlier = False
        for fact in by_person[row["id"]]:
            booked = local_date(fact["reserved_at"])
            start = local_date(fact["start_at"])
            if not booked:
                unknown |= start is None or start >= sent
                earlier |= bool(start and start < sent)
            elif sent <= booked <= as_of:
                evidence.append((booked, fact["outcome"] if start and start <= as_of else None, fact["title"], fact["source_shift_id"]))
            elif booked < sent:
                earlier = True
        timely = [e for e in evidence if due and e[0] <= due]
        if not due:
            status = "Awaiting receipt confirmation"
        elif timely:
            if any(e[1] == "present" for e in timely):
                status = "Booked and attended"
            elif all(e[1] == "absent" for e in timely):
                status = "Booked · absent"
            else:
                status = "Booked · awaiting attendance"
        elif unknown:
            status = "Check booking time"
        elif earlier:
            status = "Booking predates SMS"
        elif evidence:
            status = "Booked after deadline"
        elif member.get("source_shifts") not in (0, None):
            status = "Sync booking details"
        elif as_of <= due:
            status = "Awaiting booking"
        elif member.get("source_shifts") != 0 or (local_date(member["captured_at"]) or sent) <= due:
            status = "Refresh directory"
        else:
            status = "Deadline passed · no booking"
        first = min(evidence, key=lambda e: e[0]) if evidence else None
        # A late reservation alone cannot rule out a missing, earlier one.
        late_verified = (status == "Booked after deadline" and (local_date(member.get("captured_at")) or sent) > due
                         and member.get("source_shifts") == len({e[3] for e in evidence}))
        row.update(status=status, first_booking=str(first[0]) if first else None, shift=first[2] if first else None,
                   deadline_missed=status == "Deadline passed · no booking" or late_verified,
                   attended=any(e[1] == "present" for e in evidence),
                   identity_current=bool(member and member["employee_code"] == row["employee_code"]
                                         and member["mobile"] == row["mobile"]))
    return rows

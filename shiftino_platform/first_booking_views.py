from html import escape

from . import first_booking as fb
from .panel_ui import layout, link, table, with_query
from .warning_views import SCRIPT, STYLE, warning_gender_cell
from .warnings import warning_sms_values


def page(db, fields, *, error=""):
    as_of = fb.local_now()
    monitor = fields.get("view") == "monitor"
    batches = db.rows("SELECT * FROM first_booking_batches WHERE deleted_at IS NULL ORDER BY id DESC")
    batch = next((b for b in batches if str(b["id"]) == fields.get("batch")), None) if fields.get("batch") else next(iter(batches), None)
    if not monitor and fields.get("batch") and not batch:
        error = error or "This saved warning list was not found."
    current = ' aria-current="page"'
    notice = f'<p class="overview-notes" role="alert">{escape(error)}</p>' if error else ""
    if fields.get("deleted") == "1" and not error:
        notice = '<p class="overview-notes" role="status">Warning list deleted.</p>'
    content = f'''<nav class="warning-tabs" aria-label="First booking warnings">
        <a href="{fb.PATH}"{"" if monitor else current}>Send list</a>
        <a href="{fb.PATH}?view=monitor"{current if monitor else ""}>Monitoring</a>
        <a href="/bulk-sms?campaign=deactivation-notice">Deactivation Pool</a></nav>{notice}'''
    if monitor:
        rows = fb.monitoring(db, as_of)
        statuses = sorted({r["status"] for r in rows})
        selected = fields.get("status", "")
        options = "".join(f'<option{" selected" if s == selected else ""}>{escape(s)}</option>' for s in statuses)
        filters = f'''<form class="filters" method="get"><input type="hidden" name="view" value="monitor">
            <label>Follow-up status<select name="status"><option value="">All</option>{options}</select></label>
            <button class="button">Apply</button></form>''' if rows else ""

        def account(row):
            state = row["account_status"]
            actions = []
            if row["identity_current"] and row["deadline_missed"] and state not in ("manual_inactive", "verified_inactive"):
                actions.append('<button class="button" name="action" value="mark_inactive">Mark as already deactivated</button>')
                if row["employee_code"]:
                    actions.append('<button class="button" name="action" value="deactivate">Deactivate</button>')
            if row["identity_current"] and state in ("manual_inactive", "verified_inactive") and row["employee_code"]:
                actions.append('<button class="button" name="action" value="activate">Activate</button>')
            label = {"manual_inactive": "Marked inactive", "verified_inactive": "Verified inactive",
                     "verified_active": "Verified active"}.get(state, "—")
            return f'''<form class="warning-account" method="post" action="{fb.PATH}" data-person="{escape(row['name'])}">
                <input type="hidden" name="batch" value="{row['batch_id']}">
                <input type="hidden" name="person" value="{row['id']}"><output>{label}</output>{''.join(actions)}</form>'''

        def receipt(row):
            if row["received_at"]:
                return escape(row["received_at"])
            return f'''<form method="post" action="{fb.PATH}">
                <input type="hidden" name="action" value="confirm_receipt">
                <input type="hidden" name="batch" value="{row['batch_id']}"><input type="hidden" name="person" value="{row['id']}">
                <label>Receipt time (Tehran)<input type="datetime-local" step="1" name="received_at" required></label>
                <button class="button">Confirm receipt</button></form>'''

        content += table("Monitored recipients", [r for r in rows if not selected or r["status"] == selected],
            {"name": "Name", "mobile": "Mobile", "sent_at": "SMS sent (Tehran)", "received_at": "Confirmed receipt", "deadline_at": "Booking deadline",
             "first_booking": "First booking after SMS", "shift": "First booked shift", "attended": "Attended any booked shift after SMS",
             "status": "Follow-up", "account": "Account"},
            actions=filters, render_cells={"account": account, "received_at": receipt, "attended": lambda r: "Yes" if r["attended"] else "—"},
            empty="No recorded sends match this view.")
    else:
        weeks = escape(fields.get("minimum_weeks", str(batch["minimum_weeks"]) if batch else "2"))
        deadline = escape(fields.get("deadline_weeks", str(batch["deadline_weeks"]) if batch else "1"))
        message = escape(fields.get("message_template", batch["message_template"] if batch else fb.MESSAGE))
        updated = fb.local_date(db.scalar("SELECT MAX(finished_at) FROM sync_runs WHERE source_key='user_groups' AND status='succeeded'"))
        content += f'''<form class="panel" method="post" action="{fb.PATH}">
            <input type="hidden" name="action" value="prepare">
            <div class="warning-builder-body"><div class="warning-builder-section">
            <h2>First booking criteria</h2><div class="filters">
            <label>Full weeks since registration<input type="number" min="1" max="5200" required name="minimum_weeks" value="{weeks}"></label>
            <label>Weeks to book after receipt<input type="number" min="1" max="5200" required name="deadline_weeks" value="{deadline}"></label></div>
            <p class="overview-notes">Active members with zero lifetime shifts in the synced user directory and no valid reservation on record.</p>
            <p>Directory sync (Tehran) · {updated.strftime('%Y-%m-%d %H:%M') if updated else 'No completed sync'}</p>
            <a href="/sync">Update user groups and reservations</a></div>
            <div class="warning-builder-section warning-editor"><label>SMS template
            <textarea name="message_template" dir="rtl" lang="fa" rows="7" maxlength="4000" required>{message}</textarea></label></div></div>
            <div class="warning-builder-actions"><button class="button primary">Build warning list</button></div></form>'''
        if batches:
            options = "".join(f'<option value="{b["id"]}"{" selected" if b == batch else ""}>#{b["id"]} · {b["created_at"]} · {b["minimum_weeks"]} weeks</option>' for b in batches)
            content += f'''<form class="filters" method="get" action="{fb.PATH}">
                <label>Saved lists<select name="batch">{options}</select></label>
                <button class="button">Open list</button>
                <span class="warning-delete"><button class="button" type="submit" formmethod="post" name="action" value="delete"
                    onclick="return confirm('Delete list #' + this.form.elements.batch.value + '? Recorded sends stay in Monitoring.')">Delete list</button></span>
                </form>'''
        if batch:
            rows = fb.send_list(db, batch, as_of)
            sendable = [r for r in rows if r["status"] == "To send"]
            selectable = any(r.get("recipient") for r in rows)
            exports = link(with_query(fb.PATH, {"batch": batch["id"], "download": "text"}), "Download SMS text")
            if sendable:
                exports = link(with_query(fb.PATH, {"batch": batch["id"], "download": "xlsx"}), "Download SMS Excel", primary=True) + exports
            rows.append(fb.sms_rows([], batch)[-1])
            if selectable:
                content += f'''<form class="panel filters warning-submit" id="first-booking-send" method="post">
                    <input type="hidden" name="action" value="record"><input type="hidden" name="batch" value="{batch['id']}">
                    <label>Actual send time (Tehran)<input type="datetime-local" step="1" name="sent_at" required></label>
                    <button class="button" type="button" data-warning-current-time hidden>Use current time</button>
                    <label>Confirmed receipt time (optional, can be added in Monitoring)<input type="datetime-local" step="1" name="received_at"></label>
                    <button class="button">Record selected as sent</button></form>'''
            sample = fb.sms_rows(sendable[:1], batch)[0]
            preview = batch["message_template"].format_map({col: sample[key] for key, col in fb.COLUMNS.items()})
            content += f'<details class="panel warning-editor"><summary>Example SMS for this list</summary><pre class="warning-sample" dir="rtl">{escape(preview)}</pre></details>'
            content += '<div id="warning-recipients">' + table(f'List #{batch["id"]} · {len(sendable)} to send', rows,
                {"name": "SMS name", "gender": "Gender", "mobile": "Mobile", "joined_at": "Registered (Tehran)",
                 "weeks_without_booking": "Weeks without booking", "deadline_weeks": "Weeks to book",
                 "status": "SMS status", "sent_at": "Recorded sent"},
                actions=exports, selection="recipient" if selectable else "", selection_form="first-booking-send",
                render_cells={"name": lambda r: escape(warning_sms_values(r)["name"]),
                              "gender": lambda r: warning_gender_cell(r, batch["id"], fb.PATH)}) + '</div>'
    return layout(fb.PATH, "First booking warnings", "Track new members from registration through their first booking and attendance.",
                  content, style=STYLE, script=SCRIPT)

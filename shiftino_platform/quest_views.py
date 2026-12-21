from html import escape

from .panel_ui import layout, table


def page(items: list[dict], error: str = "", groups: list[dict] | None = None, selected: dict | None = None,
         member_rows: list[dict] | None = None, sms_rows: list[dict] | None = None) -> str:
    rows = [{"id": q["id"], "name": q["name"], "objective": q["objective"], "variant": q["variant"],
             "status": q["status"], "audience_size": q["audience_size"] or 0,
             "completed_members": q["completed_members"] or 0,
             "earned_tomans": q["earned_tomans"] or 0} for q in items]
    options = "".join(f'<option value="{key}"{" selected" if key == "attendance" else ""}>{key.title()}</option>' for key in ("engagement", "retention", "attendance", "loyalty"))
    message = f'<p class="quest-error">{escape(error)}</p>' if error else ""
    group_options = '<option value="">All workers</option>' + ''.join(f'<option value="{escape(str(g["source_group_id"]))}">{escape(g["name"])}</option>' for g in (groups or []))
    form = f'''<section class="panel quest-create"><h2>New Quest</h2>{message}
    <form method="post" action="/quests" class="filters quest-form">
    <label>Name<input name="name" required></label>
    <label>Objective<select name="objective">{options}</select></label>
    <label>Variant<select name="variant"><option value="low_attendance">Low attendance</option><option value="absence_history">Absence history</option></select></label>
    <label>Audience group<select name="group_id">{group_options}</select></label>
    <label>Event<select name="event_type"><option value="attendance_confirmed">Attendance confirmed</option><option value="shift_completed">Shift completed</option><option value="reservation_confirmed">Reservation confirmed</option></select></label>
    <label>Target<input name="target_count" type="number" min="1" required></label>
    <label>Reward (tomans)<input name="reward_tomans" type="number" min="1" required></label>
    <label>Starts<input name="starts_at" type="date" required></label>
    <label>Ends<input name="ends_at" type="date" required></label>
    <label>Period (days)<input name="period_days" type="number" min="1" value="30"></label>
    <label>Min attendance %<input name="min_attendance_rate" type="number" min="0" max="100" value="0"></label>
    <label>Max attendance %<input name="max_attendance_rate" type="number" min="0" max="100" value="100"></label>
    <label>Min shifts<input name="min_shifts" type="number" min="0" value="0"></label>
    <label>Max shifts<input name="max_shifts" type="number" min="0" value="1000"></label>
    <label>Progress mode<select name="progress_mode"><option value="consecutive">Consecutive</option><option value="count">Total count</option></select></label>
    <label class="sms-template">Start SMS<textarea name="sms_start_template" rows="2">سلام {{name}}، Quest «{{quest_name}}» برای شما شروع شد. هدف شما {{target}} مرحله است و مبلغ نهایی {{reward_tomans}} تومان خواهد بود.</textarea></label>
    <label class="sms-template">Progress SMS<textarea name="sms_progress_template" rows="2">{{name}} عزیز، پیشرفت Quest «{{quest_name}}» شما {{progress}} از {{target}} است. مبلغ قابل دریافت فعلی {{earned_tomans}} تومان است.</textarea></label>
    <label class="sms-template">Completion SMS<textarea name="sms_completion_template" rows="2">تبریک {{name}}، Quest «{{quest_name}}» را کامل کردید و {{reward_tomans}} تومان پاداش برای شما ثبت شد.</textarea></label>
    <output id="audience-count">Audience will be calculated on save.</output>
    <button class="primary">Create Quest</button></form></section>'''
    columns = {"name": "Name", "objective": "Objective", "variant": "Variant", "status": "Status",
               "audience_size": "Audience", "completed_members": "Completed", "earned_tomans": "Earned (tomans)"}
    script = """(function(){const f=document.querySelector('.quest-form'),o=document.getElementById('audience-count');if(!f)return;const presets={engagement:{new_without_shift:[30,0,0,0,100,'reservation_confirmed',1,100000],inactive:[60,0,0,0,100,'reservation_confirmed',1,150000]},retention:{declining:[60,1,3,0,75,'shift_completed',2,200000],at_risk:[30,2,1000,0,70,'shift_completed',3,300000]},attendance:{low_attendance:[60,3,1000,0,70,'attendance_confirmed',3,250000],absence_history:[90,3,1000,0,80,'attendance_confirmed',5,400000]},loyalty:{regular:[90,5,1000,85,100,'attendance_confirmed',5,500000],top_performer:[90,10,1000,90,100,'attendance_confirmed',10,1000000]}};const objective=f.elements.objective,variant=f.elements.variant,fields=['period_days','min_shifts','max_shifts','min_attendance_rate','max_attendance_rate'];let initializing=true;const apply=()=>{const values=presets[objective.value]||presets.attendance;const previous=variant.value;variant.innerHTML=Object.keys(values).map(v=>'<option value="'+v+'">'+v.replaceAll('_',' ')+'</option>').join('');variant.value=values[previous]?previous:Object.keys(values)[0];const row=values[variant.value];fields.forEach((name,i)=>f.elements[name].value=row[i]);f.elements.event_type.value=row[5];f.elements.target_count.value=row[6];f.elements.reward_tomans.value=row[7];};const update=()=>{const p=new URLSearchParams(new FormData(f));fetch('/api/quests/audience-preview?'+p).then(r=>r.json()).then(x=>{o.textContent=(x.count ?? 0)+' workers match this audience';}).catch(()=>{o.textContent='Audience preview unavailable';});};objective.addEventListener('change',()=>{apply();update();});variant.addEventListener('change',()=>{apply();update();});f.querySelectorAll('input').forEach(e=>e.addEventListener('change',update));apply();update();})();"""
    detail = ""
    if selected:
        detail = f'''<section class="panel quest-detail"><h2>Quest details · {escape(selected["name"])}</h2>
        <p>Objective {escape(selected["objective"])} · Variant {escape(selected["variant"])} · Status {escape(selected["status"])}</p>
        <p><a class="button primary" href="/api/quests/export-sms?quest={selected["id"]}">Export SMS queue</a></p>
        {table("Members", member_rows or [], {"name":"Name","mobile":"Mobile","current_progress":"Progress","status":"Status","reward_status":"Reward","reward_tomans":"Reward (tomans)"}, empty="No members in this audience.")}
        {table("SMS queue", sms_rows or [], {"name":"Name","mobile":"Mobile","stage":"Stage","message":"Message","created_at":"Created"}, empty="No SMS messages generated yet.")}</section>'''
    return layout("/quests", "Quests", "Create and monitor worker engagement quests.", form + table("Quests", rows, columns,
        render_cells={"name": lambda row: f'<a href="/quests?quest={row["id"]}">{escape(str(row["name"]))}</a>'},
        empty="No quests created yet.") + detail, script=script)


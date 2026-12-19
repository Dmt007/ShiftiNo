from __future__ import annotations

from html import escape

from .panel_ui import layout, link


REPORTS_PATH = "/reports"

REPORT_GROUPS = (
    ("Performance", "Understand attendance, engagement and shift outcomes.", (
        ("Attendance analytics", "/attendance-analytics", "Attendance ratio, engagement, people distribution and weekly trend."),
        ("Shift performance", "/shift-performance", "Compare fulfillment, attendance and absence by shift group."),
        ("People performance", "/performance", "Review bookings, attendance and absence for every person."),
    )),
    ("Operations", "Find staffing gaps and validate the attendance source data.", (
        ("HR analytics", "/hr-analytics", "Staffing gaps, attendance patterns and booking cancellations."),
        ("Attendance audit", "/attendance-audit", "Trace each attendance result back to its source record."),
    )),
    ("Actions", "Turn report findings into follow-up work.", (
        ("Attendance warnings", "/attendance-warnings", "Create and monitor warning lists for repeated absence."),
        ("First booking warnings", "/first-booking-warnings", "Follow up with people who have not completed a first booking."),
    )),
)


def reports_page() -> str:
    sections = []
    for title, description, reports in REPORT_GROUPS:
        cards = []
        for name, path, detail in reports:
            cards.append(
                f'<a class="report-card" href="{escape(path)}"><span class="report-card-arrow">↗</span>'
                f'<strong>{escape(name)}</strong><span>{escape(detail)}</span><small>Open report</small></a>'
            )
        sections.append(f'<section class="reports-section"><div class="reports-section-head"><div><span class="eyebrow">REPORT SET</span><h2>{escape(title)}</h2></div><p>{escape(description)}</p></div><div class="reports-grid">{"".join(cards)}</div></section>')
    story = '<section class="reports-story"><div class="story-step"><b>01</b><strong>See the signal</strong><span>Attendance analytics shows participation and attendance patterns.</span></div><div class="story-line"></div><div class="story-step"><b>02</b><strong>Find the cause</strong><span>Use shift, people or audit reports to locate the issue.</span></div><div class="story-line"></div><div class="story-step"><b>03</b><strong>Take action</strong><span>Open warnings or staffing reports and follow up.</span></div></section>'
    return layout(REPORTS_PATH, "Reports", "Choose the view that matches the decision you need to make.",
                  '<div class="reports-hero"><div><span class="eyebrow">SHIFTINO REPORTS</span><h2>From signal to action</h2><p>Start with the operating signal, investigate the driver, then move to the action that changes the outcome.</p></div>'
                  f'<div class="reports-hero-action">{link("/attendance-analytics", "Open attendance overview", primary=True)}</div></div>'
                  + story + ''.join(sections), style=REPORTS_STYLE)


REPORTS_STYLE = """
.reports-hero{display:flex;align-items:end;justify-content:space-between;gap:24px;padding:28px 30px;margin:0 0 14px;border:1px solid var(--accent-border);border-radius:16px;background:linear-gradient(135deg,var(--accent-tint),var(--surface))}.reports-hero h2{margin:5px 0 8px;font-size:25px;letter-spacing:-.03em}.reports-hero p{max-width:62ch;margin:0;color:var(--muted);font-size:14px;line-height:1.55}.reports-story{display:flex;align-items:stretch;gap:10px;margin:0 0 28px;padding:14px 16px;border:1px solid var(--line);border-radius:12px;background:var(--table-stripe)}.story-step{display:grid;gap:4px;flex:1}.story-step b{font-size:10px;color:var(--accent-text);letter-spacing:.1em}.story-step strong{font-size:13px}.story-step span{font-size:11px;color:var(--muted);line-height:1.45}.story-line{width:32px;align-self:center;height:1px;background:var(--accent-border)}.reports-section{margin:0 0 26px}.reports-section-head{display:flex;align-items:end;justify-content:space-between;gap:20px;margin:0 2px 10px}.reports-section-head h2{margin:4px 0 0;font-size:18px}.reports-section-head p{margin:0;color:var(--muted);font-size:12px}.reports-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:12px}.report-card{position:relative;display:grid;gap:8px;min-height:145px;padding:18px 18px 16px;border:1px solid var(--line);border-radius:12px;background:var(--surface);color:var(--ink);text-decoration:none;transition:transform .15s ease,border-color .15s ease,background .15s ease}.report-card:hover{transform:translateY(-2px);border-color:var(--accent-border);background:var(--accent-tint)}.report-card strong{font-size:15px}.report-card span:not(.report-card-arrow){color:var(--muted);font-size:12px;line-height:1.5}.report-card small{margin-top:auto;color:var(--accent-text);font-size:11px;font-weight:700}.report-card-arrow{position:absolute;right:16px;top:14px;color:var(--accent-text);font-size:16px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.12em;color:var(--accent-text)}
@media(max-width:900px){.reports-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:600px){.reports-hero,.reports-section-head{align-items:flex-start;flex-direction:column}.reports-grid{grid-template-columns:1fr}.reports-hero{padding:22px}}
"""

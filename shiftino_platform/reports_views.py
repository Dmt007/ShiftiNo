from __future__ import annotations

from html import escape

from .panel_ui import layout, link


REPORTS_PATH = "/reports"

REPORT_GROUPS = (
    ("Performance", "Understand attendance, engagement and shift outcomes.", (
        ("Operator KPI snapshot", "/", "WAU, MAU, reservations per agent, hours, activity and churn."),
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
                f'<a class="report-card" href="{escape(path)}"><span class="report-card-arrow" aria-hidden="true">&#8594;</span>'
                f'<span class="report-card-kicker">REPORT</span><strong>{escape(name)}</strong>'
                f'<span>{escape(detail)}</span><small>Open report <b aria-hidden="true">&#8599;</b></small></a>'
            )
        sections.append(f'<section class="reports-section"><div class="reports-section-head"><div><span class="eyebrow">REPORT SET</span><h2>{escape(title)}</h2></div><p>{escape(description)}</p></div><div class="reports-grid">{"".join(cards)}</div></section>')
    story = '<section class="reports-story"><div class="story-step"><b>01</b><strong>See the signal</strong><span>Attendance analytics shows participation and attendance patterns.</span></div><div class="story-line"></div><div class="story-step"><b>02</b><strong>Find the cause</strong><span>Use shift, people or audit reports to locate the issue.</span></div><div class="story-line"></div><div class="story-step"><b>03</b><strong>Take action</strong><span>Open warnings or staffing reports and follow up.</span></div></section>'
    return layout(REPORTS_PATH, "Reports", "Choose the view that matches the decision you need to make.",
                  '<div class="reports-hero"><div><span class="eyebrow">SHIFTINO REPORTS</span><h2>From signal to action</h2><p>Start with the operating signal, investigate the driver, then move to the action that changes the outcome.</p></div>'
                  f'<div class="reports-hero-action">{link("/attendance-analytics", "Open attendance overview", primary=True)}</div></div>'
                  + story + ''.join(sections), style=REPORTS_STYLE)


REPORTS_STYLE = """
.reports-hero{display:flex;align-items:end;justify-content:space-between;gap:24px;padding:30px 32px;margin:0 0 16px;border:1px solid var(--accent-border);border-radius:18px;background:radial-gradient(circle at 100% 0%,var(--accent-tint),transparent 48%),var(--surface);box-shadow:0 0 0 1px color-mix(in srgb,var(--accent) 10%,transparent)}.reports-hero h2{margin:7px 0 8px;font-size:28px;letter-spacing:-.04em}.reports-hero p{max-width:62ch;margin:0;color:var(--muted);font-size:14px;line-height:1.6}.reports-story{display:flex;align-items:stretch;gap:12px;margin:0 0 30px;padding:16px 18px;border:1px solid var(--line);border-radius:14px;background:var(--table-stripe)}.story-step{display:grid;gap:5px;flex:1;padding:2px}.story-step b{font-size:10px;color:var(--accent-text);letter-spacing:.12em}.story-step strong{font-size:14px}.story-step span{font-size:11px;color:var(--muted);line-height:1.5}.story-line{width:38px;align-self:center;height:1px;background:var(--accent-border)}.reports-section{margin:0 0 30px}.reports-section-head{display:flex;align-items:end;justify-content:space-between;gap:20px;margin:0 2px 12px}.reports-section-head h2{margin:4px 0 0;font-size:19px;letter-spacing:-.02em}.reports-section-head p{margin:0;color:var(--muted);font-size:12px}.reports-grid{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:14px}.report-card{position:relative;display:grid;gap:8px;min-height:158px;padding:18px 19px 16px;border:1px solid var(--line);border-radius:14px;background:var(--surface);color:var(--ink);text-decoration:none;transition:transform .15s ease,border-color .15s ease,background .15s ease,box-shadow .15s ease}.report-card:hover{transform:translateY(-2px);border-color:var(--accent-border);background:var(--accent-tint);box-shadow:0 8px 20px color-mix(in srgb,var(--accent) 8%,transparent)}.report-card:focus-visible{outline:2px solid var(--accent);outline-offset:3px}.report-card strong{font-size:16px;letter-spacing:-.01em}.report-card-kicker{color:var(--accent-text);font-size:10px;font-weight:800;letter-spacing:.12em}.report-card span:not(.report-card-arrow):not(.report-card-kicker){color:var(--muted);font-size:12px;line-height:1.55}.report-card small{margin-top:auto;color:var(--accent-text);font-size:11px;font-weight:700}.report-card small b{font-size:14px}.report-card-arrow{position:absolute;right:17px;top:14px;color:var(--accent-text);font-size:18px}.eyebrow{font-size:10px;font-weight:800;letter-spacing:.12em;color:var(--accent-text)}
@media(max-width:900px){.reports-grid{grid-template-columns:repeat(2,minmax(0,1fr))}}@media(max-width:600px){.reports-hero,.reports-section-head{align-items:flex-start;flex-direction:column}.reports-grid{grid-template-columns:1fr}.reports-hero{padding:22px}.reports-story{gap:8px;flex-direction:column}.story-line{width:100%;height:1px}}
"""

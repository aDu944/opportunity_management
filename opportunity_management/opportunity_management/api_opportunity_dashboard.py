"""The app's Opportunities dashboard.

Phones and hooks call these by their `api.<name>` path; see api.py.
"""

import frappe
from frappe.utils import nowdate, getdate

from opportunity_management.opportunity_management.api_opportunity_lists import (
    get_personal_opportunities,
)
from opportunity_management.opportunity_management.api_opportunity_team import (
    get_team_opportunities,
)


@frappe.whitelist()
def get_opportunities_dashboard(scope="mine"):
    """Aggregated dashboard payload for the opportunities hub.

    Returns hero-metric counts, a status breakdown for a donut chart, an
    urgency-bucket breakdown for a segmented bar, and top customers /
    engineers for leaderboard lists. `scope` is `mine` (opportunities the
    caller is on the hook for) or `team` (aggregate across the team — falls
    back to `mine` when the caller isn't a Sales/System Manager).

    Reuses `get_personal_opportunities` / `get_team_opportunities` under the
    hood so the numbers agree with the list views.
    """
    scope = (scope or "mine").strip().lower()
    if scope not in ("mine", "team"):
        scope = "mine"

    if scope == "team":
        user_roles = set(frappe.get_roles(frappe.session.user))
        if not ({"System Manager", "Sales Manager"} & user_roles):
            scope = "mine"

    if scope == "mine":
        rows = get_personal_opportunities(
            frappe.session.user, include_completed=True
        ) or []
    else:
        payload = get_team_opportunities(include_completed=True) or {}
        rows = payload.get("opportunities", []) if isinstance(payload, dict) else payload

    today = getdate(nowdate())

    open_count = 0
    today_count = 0
    overdue_count = 0
    won_month = 0

    status_counts = {}
    urgency = {
        "overdue": 0, "today": 0, "week": 0, "later": 0, "no_date": 0,
    }
    customers = {}
    engineers = {}

    # Funnel — linear conversion stages. Open counts everything still
    # active (Open | Draft | anything not-final); Quotation groups any
    # doc that reached the quote stage; Ordered = Converted/Ordered;
    # Lost = explicitly lost. Closed (abandoned without win/loss) is
    # excluded so the funnel reads as a real conversion path.
    funnel = {"open": 0, "quotation": 0, "ordered": 0, "lost": 0}

    # Weekly-created series — last 8 weeks (Monday-anchored). Keyed by
    # ISO week-start date so the mobile can bin without knowing the
    # server timezone. Missing weeks are filled with 0 at the end.
    from datetime import timedelta
    weekly = {}
    week_span = 8
    week_end_anchor = today - timedelta(days=today.weekday())  # this Monday
    week_start_bound = week_end_anchor - timedelta(weeks=week_span - 1)

    # Avg days-to-close (Ordered only) — creation → closing_date.
    ordered_days = []

    # Earliest opportunity creation date across the queried rows.
    # Used as the "Since {date}" label on the mobile Overview header
    # so users know what time-window every metric on the page covers.
    earliest_created = None

    completed_statuses = ("Closed", "Lost", "Converted", "Quotation", "Ordered")

    for r in rows:
        status = (r.get("opportunity_status")
                  or r.get("status")
                  or "").strip()

        status_counts[status] = status_counts.get(status, 0) + 1

        party = (r.get("customer") or r.get("party_name") or "").strip() or "—"
        customers[party] = customers.get(party, 0) + 1

        for a in (r.get("assignees") or []):
            key = (a.get("employee") or a.get("user") or "").strip()
            if key:
                engineers[key] = engineers.get(key, 0) + 1

        # Weekly-created bin (uses assigned_date which is the doc's
        # `creation` timestamp — always present on rows).
        created_raw = r.get("assigned_date") or r.get("creation")
        if created_raw:
            try:
                cdate = getdate(created_raw)
                if earliest_created is None or cdate < earliest_created:
                    earliest_created = cdate
                if cdate >= week_start_bound and cdate <= today:
                    monday = cdate - timedelta(days=cdate.weekday())
                    key = monday.isoformat()
                    weekly[key] = weekly.get(key, 0) + 1
            except Exception:
                pass

        is_ordered = status in ("Converted", "Ordered")

        # Funnel bucketing (all rows, not just open).
        if is_ordered:
            funnel["ordered"] += 1
        elif status == "Lost":
            funnel["lost"] += 1
        elif status == "Quotation" or (r.get("has_quotation") is True):
            funnel["quotation"] += 1
        elif status not in ("Closed",):
            funnel["open"] += 1

        if status in completed_statuses:
            if is_ordered:
                cd = r.get("closing_date") or r.get("expected_closing")
                if cd:
                    try:
                        cdate = getdate(cd)
                        if cdate.year == today.year and cdate.month == today.month:
                            won_month += 1
                        # Days-to-close (creation → closing).
                        if created_raw:
                            try:
                                created = getdate(created_raw)
                                days_to_close = (cdate - created).days
                                if 0 <= days_to_close <= 365 * 3:
                                    ordered_days.append(days_to_close)
                            except Exception:
                                pass
                    except Exception:
                        pass
            continue

        open_count += 1
        days = r.get("days_remaining")
        if days is None:
            urgency["no_date"] += 1
        elif days < 0:
            urgency["overdue"] += 1
            overdue_count += 1
        elif days == 0:
            urgency["today"] += 1
            today_count += 1
        elif days <= 7:
            urgency["week"] += 1
        else:
            urgency["later"] += 1

    def _top(m, n=5):
        return sorted(
            [{"label": k, "count": v} for k, v in m.items()],
            key=lambda x: -x["count"],
        )[:n]

    # Fill missing weeks with zeros so the mobile trend chart draws a
    # continuous baseline.
    weekly_series = []
    for i in range(week_span):
        wk = week_start_bound + timedelta(weeks=i)
        weekly_series.append({
            "week_start": wk.isoformat(),
            "count": int(weekly.get(wk.isoformat(), 0)),
        })

    avg_days_to_close = (
        round(sum(ordered_days) / len(ordered_days), 1)
        if ordered_days else 0.0
    )

    return {
        "scope": scope,
        "metrics": {
            "open": open_count,
            "today": today_count,
            "overdue": overdue_count,
            "won_month": won_month,
            "avg_days_to_close": avg_days_to_close,
            "ordered_sample_size": len(ordered_days),
        },
        "urgency": urgency,
        "status_breakdown": _top(status_counts, n=6),
        "top_customers": _top(customers, n=5),
        "top_engineers": _top(engineers, n=5),
        "funnel": funnel,
        "weekly_created": weekly_series,
        # ISO date of the oldest opportunity in the queried scope. The
        # mobile Overview header renders this as "Since Feb 2023" so
        # users know exactly what time-window all the metrics on the
        # page cover. `null` when no rows exist (empty scope).
        "since_date": earliest_created.isoformat() if earliest_created else None,
    }

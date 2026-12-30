"""
The address book of the app's server calls.

Installed phones, hooks.py, email links and queued jobs call these functions as
`opportunity_management.opportunity_management.api.<name>`, so every name here must keep
working; tests/test_api_facade_pure.py holds the list. The code itself lives in
the api_* modules, one per area. Add new endpoints there and import them here only
if something calls them by the `api.` path.
"""

from opportunity_management.opportunity_management.api_opportunity_base import (  # noqa: F401
    _STATUS_DISPLAY_ALIASES,
    _display_status,
    _apply_status_display,
    _get_party_display_name,
    _get_assigned_user_ids,
    _get_assignment_map,
    _is_user_assigned,
)
from opportunity_management.opportunity_management.api_opportunity_lists import (  # noqa: F401
    get_my_opportunities,
    get_personal_opportunities,
    get_team_opportunities_for_user,
    get_opportunity_details,
)
from opportunity_management.opportunity_management.api_opportunity_team import (  # noqa: F401
    get_team_opportunities,
    _company_team_opportunities,
    get_employee_opportunity_stats,
    get_available_teams,
)
from opportunity_management.opportunity_management.api_opportunity_kpi import (  # noqa: F401
    get_opportunity_kpi,
    get_kpi_by_employee,
    get_kpi_by_team,
    get_kpi_breakdown,
    calculate_user_metrics,
)
from opportunity_management.opportunity_management.api_opportunity_dashboard import (  # noqa: F401
    get_opportunities_dashboard,
)
from opportunity_management.opportunity_management.api_opportunity_status import (  # noqa: F401
    close_opportunity_todo,
    set_opportunity_status,
    get_opportunity_lost_reasons,
)
from opportunity_management.opportunity_management.api_leave import (  # noqa: F401
    _decide_leave,
    approve_leave_via_email,
    act_on_leave,
    get_todays_leave_status,
    delete_leave_application,
)
from opportunity_management.opportunity_management.api_checkin import (  # noqa: F401
    get_my_punch_locations,
    submit_missed_checkin_leave,
    _record_missed_checkin_punch,
    create_offline_checkin,
    _create_offline_checkin,
    submit_late_checkin_leave,
    notify_outside_zone_checkin,
)
from opportunity_management.opportunity_management.api_mobile_config import (  # noqa: F401
    _is_system_manager,
    _resolve_bottom_nav_layout,
    get_mobile_config,
    _apply_shift_rules,
    _messenger_inbox_enabled,
    _default_mobile_config,
    get_my_roles,
)
from opportunity_management.opportunity_management.api_broadcast import (  # noqa: F401
    _resolve_recipient_employees,
    get_notification_picker_meta,
    send_admin_notification,
    _execute_broadcast,
    process_scheduled_broadcasts,
)
from opportunity_management.opportunity_management.api_attendance_jobs import (  # noqa: F401
    send_daily_checkin_reminders,
    auto_checkout_pending_employees,
)
from opportunity_management.opportunity_management.api_people import (  # noqa: F401
    get_my_fcm_token,
    register_fcm_token,
    mark_notifications_as_read,
    delete_notification,
    update_my_profile,
    set_my_photo,
    get_employee_directory,
)
from opportunity_management.opportunity_management.notification_badge import (  # noqa: F401
    get_notification_badge,
    mark_notifications_seen,
)
from opportunity_management.opportunity_management.api_finance import (  # noqa: F401
    get_account_ledger,
    get_bank_balances,
    get_expense_categories,
)

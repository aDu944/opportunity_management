"""
What makes a Leave Application a late check-in. `api_checkin` files these by
itself and has them approved on the spot, so the half day really leaves the
employee's balance. Until 29 Dec 2026 submitting them failed every time (ERPNext
refuses to submit one that is still "Open") and all 105 stayed drafts.

They are not requests: nobody has to act on them, and the employee is at work.
"""

PREFIX = "Auto-submitted: late check-in"


def is_late_checkin_leave(doc) -> bool:
    return (doc.get("description") or "").startswith(PREFIX)


def may_file_for(owner_user, session_user, roles) -> bool:
    """Your own late check-in, or anyone's for HR. It costs leave balance."""
    if owner_user and owner_user == session_user:
        return True
    return bool({"Administrator", "System Manager", "HR Manager", "HR User"} & set(roles or ()))

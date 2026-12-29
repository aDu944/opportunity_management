"""
FCM notification templates.

Every builder returns a `(title, body, data)` tuple ready to hand straight
to `send_fcm`. All follow the same shape so the notification tray reads
consistently:

    title:  [emoji] [Arabic action] • [English action]        (≤ 40 chars)
    body:   Arabic sentence with key numbers/names.
            English sentence with same info.
            — بواسطة {name} • by {name}

The trailing "by X" line always names the doc's creator (Frappe .owner
→ User.full_name). Bodies are trimmed to iOS-friendly lengths. The
`data` payload always carries {doctype, name} so tapping the push can
deep-link straight to the doc.
"""

import frappe


# ── Common helpers ────────────────────────────────────────────────────────────

def _creator_display(doc) -> str:
    """Full name of the User who created `doc`, falling back to their
    user_id (email) if no full_name is set."""
    owner = getattr(doc, "owner", None) or (doc.get("owner") if hasattr(doc, "get") else None)
    if not owner:
        return ""
    full = frappe.db.get_value("User", owner, "full_name")
    return full or owner


TIME_OFF_LEAVE = "Time-Off Leave - زمنية"


def _hm(value):
    """(hour, minute) from a Time value however it arrives: "14:00:00", a timedelta
    ("14:00:00"), or at insert from the mobile app a full datetime string."""
    import re

    m = re.search(r"(\d{1,2}):(\d{2})(?::\d{2})?(?:\.\d+)?\s*$", str(value or "").strip()) \
        or re.search(r"(\d{1,2}):(\d{2})", str(value or ""))
    return (int(m.group(1)) % 24, int(m.group(2))) if m else None


def _clock(hm) -> str:
    return f"{hm[0] % 12 or 12}:{hm[1]:02d} {'AM' if hm[0] < 12 else 'PM'}"


def time_off_span(doc):
    """'2:00 PM – 4:00 PM · 2 h' for a Time-Off leave with both times, else None.

    The day count ERPNext stores on these (1 or 0.5) says nothing about how long the
    employee is out; the times do (Ahmed, 2026-12-17)."""
    if doc.get("leave_type") != TIME_OFF_LEAVE:
        return None
    start, end = _hm(doc.get("custom_from_time")), _hm(doc.get("custom_to_time"))
    if not start or not end:
        return None
    span = f"{_clock(start)} – {_clock(end)}"
    minutes = (end[0] * 60 + end[1]) - (start[0] * 60 + start[1])
    if minutes > 0:
        h, m = divmod(minutes, 60)
        span += " · " + (f"{h} h" if h else "") + (" " if h and m else "") + (f"{m} min" if m else "")
    return span


def _by_line(doc) -> str:
    creator = _creator_display(doc)
    return f"\n— بواسطة {creator} • by {creator}" if creator else ""


def _action_by_line(doc, ar_verb: str, en_verb: str, use_modified: bool = True) -> str:
    """Return the trailer line naming who took the action (submitted/approved/rejected).

    Uses doc.modified_by by default — for transition events (approve/reject/submit)
    the last modifier IS the actor. Set use_modified=False to name the original owner."""
    user_id = None
    if use_modified:
        user_id = getattr(doc, "modified_by", None) or (doc.get("modified_by") if hasattr(doc, "get") else None)
    if not user_id:
        user_id = getattr(doc, "owner", None) or (doc.get("owner") if hasattr(doc, "get") else None)
    if not user_id:
        return ""
    full = frappe.db.get_value("User", user_id, "full_name") or user_id
    return f"\n— {ar_verb} {full} • {en_verb} by {full}"


def _money(amount, currency) -> str:
    try:
        amt = float(amount or 0)
    except (TypeError, ValueError):
        return f"{amount} {currency or ''}".strip()
    ccy = (currency or "").strip()
    # Thousand-separated integer, no decimals — cleaner in a push.
    if ccy:
        return f"{amt:,.0f} {ccy}"
    return f"{amt:,.0f}"


def _customer_of(doc) -> str:
    return doc.get("customer_name") or doc.get("customer") or doc.get("party_name") or ""


def _supplier_of(doc) -> str:
    return doc.get("supplier_name") or doc.get("supplier") or doc.get("party_name") or ""


# ── SALES ─────────────────────────────────────────────────────────────────────

def quotation_created(doc):
    total = _money(doc.get("grand_total"), doc.get("currency"))
    customer = _customer_of(doc)
    return (
        "📄 عرض سعر جديد • New Quotation",
        (
            f"عرض السعر {doc.name} — {customer} — {total}\n"
            f"Quotation {doc.name} — {customer} — {total}"
        ) + _by_line(doc),
        {"doctype": "Quotation", "name": doc.name},
    )


def quotation_submitted(doc):
    total = _money(doc.get("grand_total"), doc.get("currency"))
    customer = _customer_of(doc)
    return (
        "✅ اعتماد عرض السعر • Quotation Submitted",
        (
            f"اعتُمد عرض السعر {doc.name} — {customer} — {total}\n"
            f"Quotation {doc.name} submitted — {customer} — {total}"
        ) + _by_line(doc),
        {"doctype": "Quotation", "name": doc.name},
    )


def quotation_lost(doc):
    customer = _customer_of(doc)
    return (
        "❌ خسارة عرض السعر • Quotation Lost",
        (
            f"عرض السعر {doc.name} فُقد — {customer}\n"
            f"Quotation {doc.name} lost — {customer}"
        ) + _by_line(doc),
        {"doctype": "Quotation", "name": doc.name},
    )


def sales_order_submitted(doc):
    total = _money(doc.get("grand_total"), doc.get("currency"))
    customer = _customer_of(doc)
    return (
        "🎯 طلب مبيعات جديد • New Sales Order",
        (
            f"طلب المبيعات {doc.name} — {customer} — {total}\n"
            f"Sales Order {doc.name} — {customer} — {total}"
        ) + _by_line(doc),
        {"doctype": "Sales Order", "name": doc.name},
    )


def sales_invoice_submitted(doc):
    total = _money(doc.get("grand_total"), doc.get("currency"))
    customer = _customer_of(doc)
    return (
        "🧾 فاتورة جديدة • New Invoice",
        (
            f"فاتورة {doc.name} — {customer} — {total}\n"
            f"Invoice {doc.name} — {customer} — {total}"
        ) + _by_line(doc),
        {"doctype": "Sales Invoice", "name": doc.name},
    )


# ── FINANCE ───────────────────────────────────────────────────────────────────

def journal_entry_submitted(doc):
    total = _money(doc.get("total_debit"), "")
    ref = (doc.get("cheque_no") or "").strip()
    ref_bit = f" — {ref}" if ref else ""
    return (
        "📒 قيد يومي معتمد • JE Submitted",
        (
            f"القيد {doc.name}{ref_bit} — {total}\n"
            f"Journal Entry {doc.name}{ref_bit} — {total} submitted"
        ) + _action_by_line(doc, "اعتمده", "Submitted"),
        {"doctype": "Journal Entry", "name": doc.name},
    )


def payment_received(doc):
    currency = doc.get("paid_to_account_currency") or doc.get("paid_from_account_currency")
    amt = _money(doc.get("paid_amount"), currency)
    party = _customer_of(doc)
    return (
        "💵 دفعة من عميل • Customer Payment",
        (
            f"استلمت {amt} من {party}\n"
            f"Received {amt} from {party}"
        ) + _by_line(doc),
        {"doctype": "Payment Entry", "name": doc.name},
    )


def payment_made(doc):
    currency = doc.get("paid_from_account_currency") or doc.get("paid_to_account_currency")
    amt = _money(doc.get("paid_amount"), currency)
    party = _supplier_of(doc)
    return (
        "💸 دفعة لمورد • Supplier Payment",
        (
            f"دُفع {amt} إلى {party}\n"
            f"Paid {amt} to {party}"
        ) + _by_line(doc),
        {"doctype": "Payment Entry", "name": doc.name},
    )


# ── HR ────────────────────────────────────────────────────────────────────────

def leave_request_created(doc):
    emp_name = frappe.db.get_value("Employee", doc.employee, "employee_name") or doc.employee
    span = time_off_span(doc)
    if span:
        ar = f"{emp_name} طلب إجازة زمنية يوم {doc.from_date} — {span}"
        en = f"{emp_name} requested time off on {doc.from_date}, {span}"
    else:
        ar = f"{emp_name} طلب إجازة من {doc.from_date} إلى {doc.to_date} — {doc.leave_type}"
        en = f"{emp_name} requested leave {doc.from_date} → {doc.to_date} — {doc.leave_type}"
    return (
        "🗓 طلب إجازة جديد • New Leave Request",
        f"{ar}\n{en}" + _by_line(doc),
        # To the approver: the list with Approve / Reject, not their own leave.
        {"doctype": "Leave Application", "name": doc.name, "screen": "approvals",
         "kind": "request"},
    )


def leave_approved(doc):
    span = time_off_span(doc)
    if span:
        body = f"إجازة زمنية يوم {doc.from_date} — {span}\nTime off on {doc.from_date}, {span}"
    else:
        days = doc.get("total_leave_days") or ""
        days_bit = f" — {days} يوم / days" if days else ""
        body = f"من {doc.from_date} إلى {doc.to_date}{days_bit}\n{doc.from_date} → {doc.to_date}{days_bit}"
    return (
        "✅ تم القبول على إجازتك",
        body + _by_line(doc),
        {"doctype": "Leave Application", "name": doc.name, "screen": "leave"},
    )


def late_checkin_deducted(doc):
    days = doc.get("total_leave_days") or 0.5
    return (
        "⏰ تأخير في الحضور • Late check-in",
        (
            f"تم خصم {days:g} يوم من رصيد الإجازة الزمنية ليوم {doc.from_date}.\n"
            f"{days:g} day of time off was deducted for {doc.from_date}."
        ),
        {"doctype": "Leave Application", "name": doc.name, "screen": "leave"},
    )


def leave_rejected(doc):
    span = time_off_span(doc)
    when_ar = f"يوم {doc.from_date} ({span})" if span else f"من {doc.from_date} إلى {doc.to_date}"
    when_en = f"on {doc.from_date} ({span})" if span else f"{doc.from_date} → {doc.to_date}"
    return (
        "❌ إجازتك مرفوضة • Leave Rejected",
        (
            f"طلب الإجازة {when_ar} لم يُعتمد.\n"
            f"Leave request {when_en} was rejected."
        ) + _by_line(doc),
        {"doctype": "Leave Application", "name": doc.name, "screen": "leave"},
    )


def expense_claim_created(doc):
    emp_name = frappe.db.get_value("Employee", doc.employee, "employee_name") or doc.employee
    amt = _money(doc.get("total_claimed_amount"), doc.get("currency"))
    return (
        "🧾 مطالبة مصروف جديدة • New Expense Claim",
        (
            f"{emp_name} — {amt}\n"
            f"{emp_name} submitted an expense of {amt}"
        ) + _by_line(doc),
        {"doctype": "Expense Claim", "name": doc.name, "screen": "expenses", "kind": "request"},
    )


def expense_approved(doc):
    amt = _money(doc.get("total_claimed_amount"), doc.get("currency"))
    return (
        "✅ تم القبول على مصروفك",
        f"{amt}" + _by_line(doc),
        {"doctype": "Expense Claim", "name": doc.name, "screen": "expenses"},
    )


def expense_rejected(doc):
    amt = _money(doc.get("total_claimed_amount"), doc.get("currency"))
    return (
        "❌ مصروفك مرفوض • Expense Rejected",
        f"{amt}" + _by_line(doc),
        {"doctype": "Expense Claim", "name": doc.name, "screen": "expenses"},
    )


def salary_slip_ready(doc):
    period = doc.get("month_name") or str(doc.get("start_date") or "")
    net = _money(doc.get("net_pay"), doc.get("currency"))
    return (
        "💰 قسيمة راتبك جاهزة • Payslip Ready",
        f"شهر {period} — {net}" + _by_line(doc),
        {"doctype": "Salary Slip", "name": doc.name, "screen": "payslips"},
    )


# ── OPERATIONS ────────────────────────────────────────────────────────────────

def task_assigned(doc):
    subject = (doc.get("description") or doc.get("subject") or "New task")
    # ToDo.description is often HTML — strip crudely to keep the push clean.
    import re
    subject = re.sub(r"<[^>]+>", "", subject).strip()[:140]
    return (
        "📌 مهمة جديدة • New Task",
        subject + _by_line(doc),
        # The app opens what the task is about.
        {"doctype": "ToDo", "name": doc.name,
         "reference_doctype": doc.get("reference_type") or "",
         "reference_name": doc.get("reference_name") or ""},
    )


def material_request_submitted(doc):
    n_items = len(doc.get("items") or [])
    purpose = doc.get("material_request_type") or ""
    purpose_bit = f" — {purpose}" if purpose else ""
    return (
        "📦 طلب مواد جديد • Material Request",
        (
            f"{doc.name}{purpose_bit} — {n_items} صنف/items\n"
            f"Material Request {doc.name}{purpose_bit} — {n_items} items"
        ) + _by_line(doc),
        {"doctype": "Material Request", "name": doc.name},
    )


def delivery_note_submitted(doc):
    customer = _customer_of(doc)
    return (
        "🚚 وصل تسليم • Delivery Issued",
        (
            f"وصل {doc.name} — {customer}\n"
            f"Delivery {doc.name} — {customer}"
        ) + _by_line(doc),
        {"doctype": "Delivery Note", "name": doc.name},
    )


def purchase_order_submitted(doc):
    total = _money(doc.get("grand_total"), doc.get("currency"))
    supplier = _supplier_of(doc)
    return (
        "📦 طلب شراء جديد • New Purchase Order",
        (
            f"طلب الشراء {doc.name} — {supplier} — {total}\n"
            f"Purchase Order {doc.name} — {supplier} — {total}"
        ) + _by_line(doc),
        {"doctype": "Purchase Order", "name": doc.name},
    )


def purchase_receipt_submitted(doc):
    supplier = _supplier_of(doc)
    total = _money(doc.get("grand_total"), doc.get("currency"))
    return (
        "📥 استلام شراء • Purchase Received",
        (
            f"استلام {doc.name} — {supplier}"
            + (f" — {total}" if total else "") + "\n"
            f"Receipt {doc.name} — {supplier}"
            + (f" — {total}" if total else "")
        ) + _by_line(doc),
        {"doctype": "Purchase Receipt", "name": doc.name},
    )


def comment_added(comment_doc, ref_doctype: str, ref_name: str):
    """A user commented on a business doc. Push the full comment text so
    the recipient doesn't have to open the app to read it.

    comment_doc — the Comment row (has `content` HTML, `owner`,
                  `comment_by`). Distinct signature vs the other
                  templates because Comment isn't itself a business doc.
    """
    import re
    from html import unescape
    raw_html = (comment_doc.get("content") or "").strip()
    # Strip HTML tags but preserve whitespace between words so a
    # <p>Hello</p><p>world</p> becomes "Hello world" rather than
    # "Helloworld".
    text = re.sub(r"<br\s*/?>", "\n", raw_html, flags=re.IGNORECASE)
    text = re.sub(r"</p\s*>", "\n", text, flags=re.IGNORECASE)
    text = re.sub(r"<[^>]+>", "", text)
    text = unescape(text)
    text = re.sub(r"\n{2,}", "\n", text).strip()
    if len(text) > 240:
        text = text[:237].rstrip() + "…"

    author = (comment_doc.get("comment_by")
              or comment_doc.get("owner") or "").strip()
    author_name = ""
    if author:
        author_name = frappe.db.get_value("User", author, "full_name") or author

    header = f"{ref_doctype} {ref_name}"
    body_lines = []
    if text:
        body_lines.append(text)
    else:
        body_lines.append("(no comment text)")
    body_lines.append(f"— {author_name} • on {header}" if author_name
                      else f"— on {header}")

    return (
        f"💬 تعليق جديد • Comment on {ref_name}",
        "\n".join(body_lines),
        {
            "doctype": ref_doctype,
            "name": ref_name,
            "kind": "comment",
        },
    )


def project_created(doc):
    proj_name = (doc.get("project_name") or doc.name).strip()
    customer = _customer_of(doc)
    ar = f"مشروع {doc.name} — {proj_name}" + (f" — {customer}" if customer else "")
    en = f"Project {doc.name} — {proj_name}" + (f" — {customer}" if customer else "")
    return (
        "🚀 مشروع جديد • New Project",
        f"{ar}\n{en}" + _by_line(doc),
        {"doctype": "Project", "name": doc.name},
    )


def journal_entry_approved(doc):
    total = _money(doc.get("total_debit"), "")
    ref = (doc.get("cheque_no") or "").strip()
    ref_bit = f" — {ref}" if ref else ""
    return (
        "✅ قيد يومي مقبول • JE Approved",
        (
            f"القيد {doc.name}{ref_bit} — {total} تم القبول\n"
            f"Journal Entry {doc.name}{ref_bit} — {total} approved"
        ) + _action_by_line(doc, "قبله", "Approved"),
        {"doctype": "Journal Entry", "name": doc.name},
    )


def journal_entry_rejected(doc):
    total = _money(doc.get("total_debit"), "")
    ref = (doc.get("cheque_no") or "").strip()
    ref_bit = f" — {ref}" if ref else ""
    return (
        "❌ قيد يومي مرفوض • JE Rejected",
        (
            f"القيد {doc.name}{ref_bit} — {total} تم رفضه\n"
            f"Journal Entry {doc.name}{ref_bit} — {total} rejected"
        ) + _action_by_line(doc, "رفضه", "Rejected"),
        {"doctype": "Journal Entry", "name": doc.name},
    )


# ── WHATSAPP TEAM INBOX ───────────────────────────────────────────────────────
# Extra-arg signatures like comment_added: a WhatsApp Conversation is not a
# business doc, so the message / actor is passed alongside it.

def whatsapp_inbound(conv, msg):
    """A customer wrote in. Push the message text so the agent can triage
    from the lock screen.

    conv — WhatsApp Conversation doc/dict
    msg  — the inbound WhatsApp Message doc/dict (its `custom_body_text` is
           already the normalized display string: media labels, button
           titles and rendered templates resolved at insert time).
    """
    who = _wa_who(conv)
    text = (msg.get("custom_body_text") or "").strip()
    if not text:
        from opportunity_management.opportunity_management.whatsapp_utils import (
            normalize_body,
        )
        text = normalize_body(msg)
    if len(text) > 240:
        text = text[:237].rstrip() + "…"
    if not text:
        text = "(رسالة بدون نص • no text)"

    from opportunity_management.opportunity_management.whatsapp_message_extras import add_reply_action, add_wa_sound

    # `reply`/`WA_REPLY` category only when enable_notification_reply is on;
    # the WhatsApp sound/channel always.
    return (
        "💬 رسالة واتساب • WhatsApp",
        f"{who}\n{text}",
        add_wa_sound(add_reply_action({
            "type": "whatsapp_message",
            "screen": "whatsapp",
            "doctype": "WhatsApp Conversation",
            "name": conv.get("name"),
            "kind": "whatsapp",
        })),
    )


def _wa_who(conv):
    """Name for a push body — never a hidden-number customer's raw BSUID."""
    from opportunity_management.opportunity_management.whatsapp_identity import display_label

    return display_label(
        conv.get("display_name"), conv.get("phone"), conv.get("wa_username"), "WhatsApp user"
    ).strip()


def whatsapp_assigned(conv, by, transfer=False):
    """A manager assigned this thread, or (`transfer`) its owner handed it on. `by` is that User id."""
    who = _wa_who(conv)
    by_name = ""
    if by:
        by_name = frappe.db.get_value("User", by, "full_name") or by

    from opportunity_management.opportunity_management.whatsapp_message_extras import add_wa_sound

    ar, en = ("تحويل", "transferred") if transfer else ("إسناد", "assigned")
    body = f"تم {ar} محادثة واتساب مع {who} إليك\nWhatsApp conversation with {who} {en} to you"
    if by_name:
        body += f"\n— بواسطة {by_name} • by {by_name}"

    return (
        "🔁 محادثة محوّلة • WhatsApp Transferred" if transfer else "📥 محادثة مُسندة • WhatsApp Assigned",
        body,
        add_wa_sound({
            "type": "whatsapp_assigned",
            "screen": "whatsapp",
            "doctype": "WhatsApp Conversation",
            "name": conv.get("name"),
            "kind": "whatsapp",
        }),
    )

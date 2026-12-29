app_name = "opportunity_management"
app_title = "Opportunity Management"
app_publisher = "Your Company"
app_description = "Custom Opportunity Assignment and Notification Management"
app_email = "your@email.com"
app_license = "MIT"

# ============================================================================
# Document Events
# ============================================================================
# Hook into Opportunity save/update events
# DISABLED: Using client script for assignment instead to avoid duplicates
doc_events = {
    "Opportunity": {
        # Keep assignment hooks disabled to avoid duplicates.
        "validate": "opportunity_management.opportunity_management.notification_utils.set_opportunity_notification_recipients",
        "on_update": "opportunity_management.opportunity_management.notification_utils.send_closing_date_extended_notification",
        "on_trash":  "opportunity_management.opportunity_management.notification_utils.delete_related_notification_logs",
        "on_cancel": "opportunity_management.opportunity_management.notification_utils.delete_related_notification_logs",
    },
    "Email Queue": {
        # Reply-To is baked into the MIME blob before it reaches us, and Frappe's
        # Notification sender never passes reply_to - so it is rewritten here rather
        # than left pointing at the unattended ERP mailbox.
        "before_insert": "opportunity_management.opportunity_management.notification_utils.redirect_reply_to",
        "after_insert": "opportunity_management.opportunity_management.notification_utils.log_opportunity_notification_from_email_queue",
        "on_update": "opportunity_management.opportunity_management.notification_utils.update_opportunity_notification_log_status",
    },
    "Quotation": {
        "after_insert": [
            "opportunity_management.quotation_handler.on_quotation_save",
            "opportunity_management.quotation_handler.recalc_opportunity_amount",
            "opportunity_management.opportunity_management.business_hooks.on_quotation_after_insert",
        ],
        "on_update_after_submit": [
            "opportunity_management.quotation_handler.recalc_opportunity_amount",
            "opportunity_management.opportunity_management.business_hooks.on_quotation_update_after_submit",
        ],
        "on_submit": [
            "opportunity_management.quotation_handler.recalc_opportunity_amount",
            "opportunity_management.opportunity_management.business_hooks.on_quotation_submit",
        ],
        "on_cancel": "opportunity_management.quotation_handler.recalc_opportunity_amount",
        "on_trash": "opportunity_management.quotation_handler.recalc_opportunity_amount",
    },
    "Purchase Order": {
        "after_insert": "opportunity_management.po_status.on_po_after_insert",
        "on_submit": [
            "opportunity_management.opportunity_management.business_hooks.on_purchase_order_submit",
            "opportunity_management.po_status.on_po_submit",
        ],
        "on_update_after_submit": "opportunity_management.po_status.on_po_update_after_submit",
        "on_cancel": "opportunity_management.po_status.on_po_cancel",
    },
    "Purchase Receipt": {
        "after_insert": "opportunity_management.po_status.on_purchase_receipt_change",
        "on_submit": [
            "opportunity_management.opportunity_management.business_hooks.on_purchase_receipt_submit",
            "opportunity_management.po_status.on_purchase_receipt_change",
        ],
        "on_cancel": "opportunity_management.po_status.on_purchase_receipt_change",
        "on_trash": "opportunity_management.po_status.on_purchase_receipt_change",
    },
    "Comment": {
        "after_insert": "opportunity_management.opportunity_management.business_hooks.on_comment_after_insert",
    },
    "Project": {
        "after_insert": "opportunity_management.opportunity_management.business_hooks.on_project_after_insert",
        "validate": "opportunity_management.rp_enforce.enforce_project_responsible_party",
    },
    "Sales Order": {
        "after_insert": "opportunity_management.quotation_handler.on_sales_order_save",
        "on_submit": [
            "opportunity_management.quotation_handler.on_sales_order_save",
            "opportunity_management.opportunity_management.business_hooks.on_sales_order_submit",
        ],
    },
    "Sales Invoice": {
        "on_submit": "opportunity_management.opportunity_management.business_hooks.on_sales_invoice_submit",
    },
    "Shipping": {
        "on_submit": "opportunity_management.po_status.on_shipping_change",
        "on_cancel": "opportunity_management.po_status.on_shipping_change",
        "on_update_after_submit": "opportunity_management.po_status.on_shipping_change",
    },
    "Purchase Invoice": {
        "on_submit": "opportunity_management.po_status.on_purchase_invoice_change",
        "on_cancel": "opportunity_management.po_status.on_purchase_invoice_change",
        "on_update_after_submit": "opportunity_management.po_status.on_purchase_invoice_change",
    },
    "Delivery Note": {
        "on_submit": "opportunity_management.opportunity_management.business_hooks.on_delivery_note_submit",
    },
    "Material Request": {
        "on_submit": "opportunity_management.opportunity_management.business_hooks.on_material_request_submit",
    },
    "ToDo": {
        "after_insert": "opportunity_management.opportunity_management.business_hooks.on_todo_after_insert",
    },
    "Employee Checkin": {
        "before_insert": "opportunity_management.opportunity_management.ess_hooks.before_checkin_insert",
        "after_insert": "opportunity_management.opportunity_management.ess_hooks.on_checkin_insert",
    },
    "Leave Application": {
        "after_insert": [
            "opportunity_management.opportunity_management.ess_hooks.on_leave_application_insert",
            "opportunity_management.opportunity_management.business_hooks.on_leave_application_insert_notify_approver",
        ],
        "on_update": "opportunity_management.opportunity_management.ess_hooks.on_leave_application_update",
    },
    "Salary Slip": {
        "on_submit": "opportunity_management.opportunity_management.ess_hooks.on_salary_slip_submit",
    },
    "Expense Claim": {
        "after_insert": "opportunity_management.opportunity_management.business_hooks.on_expense_claim_after_insert",
        "on_update": "opportunity_management.opportunity_management.ess_hooks.on_expense_claim_update",
    },
    "Announcement": {
        "after_insert": "opportunity_management.opportunity_management.ess_hooks.on_announcement_insert",
    },
    "Notification Log": {
        "after_insert": "opportunity_management.opportunity_management.ess_hooks.on_notification_log_insert",
    },
    "Journal Entry": {
        "on_update": "opportunity_management.opportunity_management.business_hooks.on_journal_entry_workflow_change",
        "on_submit": "opportunity_management.opportunity_management.ess_hooks.on_journal_entry_submit",
    },
    "Payment Entry": {
        "on_submit": [
            "opportunity_management.opportunity_management.ess_hooks.on_payment_entry_submit",
            "opportunity_management.opportunity_management.business_hooks.on_payment_entry_submit_broadcast",
            "opportunity_management.po_status.on_payment_entry_change",
        ],
        "on_cancel": "opportunity_management.po_status.on_payment_entry_change",
    },
    # WhatsApp team inbox. `after_insert` threads the message onto a
    # WhatsApp Conversation; `on_update` republishes Meta's status ticks
    # (frappe_whatsapp's status callback does doc.save(), so on_update fires).
    # Both handlers swallow every exception internally — they run inside
    # Meta's webhook request and must never roll back the message insert.
    "WhatsApp Message": {
        "after_insert": "opportunity_management.opportunity_management.whatsapp_hooks.on_message_after_insert",
        "on_update": "opportunity_management.opportunity_management.whatsapp_hooks.on_message_on_update",
    },
}


# ============================================================================
# Overridden Whitelisted Methods
# ============================================================================
# Meta already points at frappe_whatsapp's webhook URL. Overriding the method
# lets us verify X-Hub-Signature-256, dedupe on message_id and coerce the
# inbound types frappe_whatsapp KeyErrors on, without forking that app.
override_whitelisted_methods = {
    "frappe_whatsapp.utils.webhook.webhook": "opportunity_management.opportunity_management.whatsapp_webhook.webhook",
}

# Upstream cannot send location / contact cards or flag a voice note. The
# subclass overrides ONLY `send_outgoing`, and only for rows the inbox built
# with a `custom_payload` marker; everything else is `super()` untouched.
override_doctype_class = {
    "WhatsApp Message": "opportunity_management.opportunity_management.whatsapp_message_override.WhatsAppMessage",
    # Time-Off is charged by the hour (3 h = 1); other leave types unchanged.
    "Leave Application": "opportunity_management.opportunity_management.leave_application_override.LeaveApplication",
}
# ============================================================================
# Permission Hooks
# ============================================================================
# "Sync from Meta" imports the web shop's OTP (AUTHENTICATION) templates and
# Meta's hello_world sample. Hide them from every list / search / Link field
# and refuse them on direct access — deleting one in Desk would DELETE it
# from Meta (frappe_whatsapp on_trash). See whatsapp_templates.py.
permission_query_conditions = {
    "WhatsApp Templates": "opportunity_management.opportunity_management.whatsapp_templates.template_query_conditions",
    # Channel scoping: a Messenger-only agent never lists WhatsApp rows (and
    # vice versa) through Desk or /api/resource — the inbox API already does.
    "WhatsApp Conversation": "opportunity_management.opportunity_management.inbox_permissions.conversation_query_conditions",
    "WhatsApp Message": "opportunity_management.opportunity_management.inbox_permissions.message_query_conditions",
}
has_permission = {
    "WhatsApp Templates": "opportunity_management.opportunity_management.whatsapp_templates.template_has_permission",
    "WhatsApp Conversation": "opportunity_management.opportunity_management.inbox_permissions.conversation_has_permission",
    "WhatsApp Message": "opportunity_management.opportunity_management.inbox_permissions.message_has_permission",
}

# ============================================================================
# Scheduled Tasks (Option B: Fancy color-coded reminder emails)
# ============================================================================
# Daily scheduler for reminder emails at 7, 3, 1, 0 days before closing
scheduler_events = {
    # Run daily at 8:00 AM
    "cron": {
        "0 8 * * *": [
            "opportunity_management.opportunity_management.tasks.send_opportunity_reminders"
        ],
        # Daily closings summary for Management role (7:30 AM)
        "30 7 * * *": [
            "opportunity_management.opportunity_management.tasks.send_management_daily_closing_summary"
        ],
        # Weekly manager digest (Mondays at 9:00 AM)
        "0 9 * * 1": [
            "opportunity_management.opportunity_management.tasks.send_manager_weekly_digest"
        ],
        # Every 5 minutes — process scheduled FCM broadcasts, send the
        # configured daily check-in reminder, force auto-checkout any
        # employees still checked in past the configured hour, and fire the
        # attendance-window reminders (each of which self-gates on
        # time-of-day + a per-day global flag so this cron can safely list
        # them all — they no-op outside their window).
        "*/5 * * * *": [
            "opportunity_management.opportunity_management.api.process_scheduled_broadcasts",
            "opportunity_management.opportunity_management.api.send_daily_checkin_reminders",
            "opportunity_management.opportunity_management.api.auto_checkout_pending_employees",
            # 15 min / 5 min before, and at, the hour regular check-in closes
            # (ESS Mobile Settings checkin_reminder_deadline_hour, default 10).
            "opportunity_management.opportunity_management.attendance_reminders.send_checkin_closing_15min_warning",
            "opportunity_management.opportunity_management.attendance_reminders.send_checkin_closing_5min_warning",
            "opportunity_management.opportunity_management.attendance_reminders.send_checkin_closed_notice",
            # Hourly 4/5/6/7 PM — remind checked-in-but-not-out employees.
            "opportunity_management.opportunity_management.attendance_reminders.send_checkout_reminder_hourly",
            # 5 min before auto-checkout — final warning before we clock people out.
            "opportunity_management.opportunity_management.attendance_reminders.send_pre_auto_checkout_warning",
            # WhatsApp inbox housekeeping — both self-gate on WhatsApp Inbox
            # Settings (privatize_outbound_after_sent / auto_resolve_after_days)
            # and no-op when those are off.
            "opportunity_management.opportunity_management.whatsapp_jobs.privatize_sent_outbound_media",
            "opportunity_management.opportunity_management.whatsapp_jobs.auto_resolve_stale_conversations",
            # Inbound media the on_update hook missed (and the pre-fix
            # backlog) → private; THEN Ogg voice notes → playable M4A copy
            # (no-op until ffmpeg is installed). One job, sequential: as two
            # entries they raced and the transcode lost the moved file.
            "opportunity_management.opportunity_management.whatsapp_jobs.process_inbound_media",
        ],
    }
}

# WhatsApp agent groups: email the group's Notify User (and push its members once
# more) when a ringing chat waits past the first-response timeout. Self-gates on
# the doctype existing; never reassigns.
scheduler_events.setdefault("cron", {}).setdefault("*/5 * * * *", []).append(
    "opportunity_management.opportunity_management.agent_groups.notify_overdue"
)
# WhatsApp auto menu: resolve chats whose Auto-resolve option's wait has passed.
scheduler_events.setdefault("cron", {}).setdefault("*/5 * * * *", []).append(
    "opportunity_management.opportunity_management.auto_menu.resolve_due"
)

# ============================================================================
# Website/Portal Configuration
# ============================================================================
# Add pages to the website module
website_route_rules = [
    {"from_route": "/my-opportunities", "to_route": "My Opportunities"},
    {"from_route": "/opportunity-kpi", "to_route": "Opportunity KPI"},
]

# Team Inbox web app (Flutter web build committed to public/inbox/, served
# from the app's public symlink). Flutter uses the hash URL strategy, so deep
# links like /inbox#/chats/WAC-00012 keep their fragment through the redirect.

# `/inbox` is served by www/inbox.py (per-request redirect to the current web
# Team Inbox build), so a new build needs no restart.

# ============================================================================
# Fixtures (Optional - for exporting custom fields, etc.)
# ============================================================================
fixtures = [
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Employee Checkin"]],
            ["fieldname", "in", ["custom_outside_zone"]]
        ]
    },
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Opportunity"]],
            ["fieldname", "in", [
                "custom_reminder_7_sent",
                "custom_reminder_3_sent",
                "custom_reminder_1_sent",
                "custom_reminder_0_sent",
                "custom_notification_recipients",
                "custom_last_notification_sent",
                "custom_last_notification_recipients",
                "custom_last_notification_subject",
                "custom_last_notification_status"
            ]]
        ]
    },
    {
        "doctype": "Email Template",
        "filters": [["name", "in", ["Opportunity Assignment", "Opportunity Reminder", "Opportunity Closing Date Extended"]]]
    },
    {
        "doctype": "Workspace",
        "filters": [["name", "in", ["Opportunity Management"]]]
    },
    # Shareholder app: ownership share + linked user. Also created by the
    # seed_shareholder_settings patch (fixtures sync after post_model_sync).
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Shareholder"]],
            ["fieldname", "in", ["custom_share_pct", "custom_user"]]
        ]
    },
    # Check-in exemption flag. Also created by the seed_checkin_exempt patch
    # (fixtures sync after post_model_sync).
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Employee"]],
            ["fieldname", "in", ["custom_checkin_exempt"]]
        ]
    },
    # App-store review account flag. Also created by the seed_review_accounts
    # patch (fixtures sync after post_model_sync).
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Employee"]],
            ["fieldname", "in", ["custom_review_account"]]
        ]
    },
    # Lead abbreviation (Opportunity names fetch it). Also created by the
    # add_lead_abr_field patch (fixtures sync after post_model_sync).
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Lead"]],
            ["fieldname", "in", ["custom_abr"]]
        ]
    },
    # ── WhatsApp team inbox ──────────────────────────────────────────────
    # NOTE: fixtures are synced AFTER post-model-sync patches, so the same
    # objects are also created idempotently in
    # whatsapp_setup.create_whatsapp_message_custom_fields() /
    # ensure_whatsapp_roles_and_perms(), which the backfill patch and
    # after_install call. These blocks exist so a site export carries them.
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["WhatsApp Message"]],
            ["fieldname", "in", [
                "custom_conversation",
                "custom_read",
                "custom_sent_by",
                "custom_is_auto",
                "custom_media_private",
                "custom_body_text",
                "custom_is_sticker",
                "custom_audio_url",
                "custom_audio_duration",
                "custom_payload",
                "custom_is_voice",
                "custom_sent_at",
                "custom_delivered_at",
                "custom_read_at",
                "custom_error",
                "custom_channel",
                "custom_referral"
            ]]
        ]
    },
    # Outlook add-in: thread ID on linked emails. Also created by the
    # setup_outlook_addin_phase1 patch (fixtures sync after post_model_sync).
    {
        "doctype": "Custom Field",
        "filters": [
            ["dt", "in", ["Communication"]],
            ["fieldname", "in", ["custom_outlook_conversation_id"]]
        ]
    },
    {
        "doctype": "Role",
        "filters": [["name", "in", ["WhatsApp Agent", "Messenger Agent", "Messenger Manager"]]]
    },
    {
        "doctype": "Custom DocPerm",
        "filters": [
            ["parent", "in", ["WhatsApp Message", "WhatsApp Templates", "WhatsApp Account"]],
            ["role", "in", ["WhatsApp Agent", "WhatsApp Manager", "Messenger Agent", "Messenger Manager"]]
        ]
    }
]

# ============================================================================
# Jinja Environment
# ============================================================================
# The six Notification records build their body through this, so the design lives in
# email_design.py next to every other email instead of as HTML slabs in the database
# (Ahmed, 2026-10-25). Each record's message is one line:
#     {{ notification_email(doc, "new_quotation") }}
jinja = {
    "methods": [
        "opportunity_management.opportunity_management.email_jinja.notification_email",
    ]
}

# ============================================================================
# App Includes
# ============================================================================
# Override the default HRMS list-view indicator for Employee Checkin so HR
# sees Late / On Time / Outside Zone / Check Out instead of just Off-Shift.
doctype_list_js = {
    "Employee Checkin": "public/js/employee_checkin_list.js",
    # Custom delivery/payment status as Frappe's own indicator (2026-11-25).
    "Purchase Order": "public/js/purchase_order_list.js",
}

# ── WhatsApp Desk inbox assets (M3) ──────────────────────────────────────────
# The files these point at landed with the M3 workstream, so the block is live.
doctype_js = {
    "Contact": "public/js/whatsapp_crm_form.js",
    "Lead": "public/js/whatsapp_crm_form.js",
    "Customer": "public/js/whatsapp_crm_form.js",
}
# The three-pane Desk inbox was retired for the /inbox web app; only the CRM
# form section and the `whatsapp-inbox` page's forwarding card need styles.
app_include_css = [
    "/assets/opportunity_management/css/whatsapp_crm_form.css",
]

# ============================================================================
# Installation/Setup Hooks
# ============================================================================
after_install = "opportunity_management.opportunity_management.setup.install.after_install"


# --- Bundled Client Scripts (migrated from DB for perf) ---
app_include_js = [
    'je_project_and_opportunity.bundle.js',
    'opportunity_list_year_first_sort.bundle.js',
    'opportunity_status.bundle.js',
    'opportunity_customer_abr.bundle.js',
    'quotation_general_customer_name.bundle.js',
    'quotation_subtotals_by_section.bundle.js',
    'quotation_title_row.bundle.js',
    'opportunity_title_row.bundle.js',
    # purchase_order_list_extend.bundle.js retired 2026-11-25 -> doctype_list_js above
]

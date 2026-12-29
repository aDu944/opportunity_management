"""
No customer message may be lost between Meta and the inbox.

The webhook always answers Meta 200, so a message the upstream handler fails
to store is never sent again. Between 14 Nov and 29 Dec 2026 that lost 14 of
5,255 messages, in three ways:

* two first messages of a new customer arrive together and both create the
  `WhatsApp Profiles` row (fixed in `whatsapp_message_override`);
* a "forwarded many times" message has a `context` without an `id`, which
  upstream reads anyway (`drop_idless_context`);
* Meta refuses the media download and upstream skips the message silently.

`rescue(data)` runs after every delivery and stores whatever is still
missing, through the normal insert so the inbox, push and menu see it.

`recover(days, dry_run)` puts back the ones already lost. It writes the rows
directly: no push, no auto-reply, no auto menu.
"""

import json

import frappe

MSG = "WhatsApp Message"
MEDIA_TYPES = ("image", "audio", "video", "document")
MAX_MEDIA_BYTES = 25 * 1024 * 1024
MEDIA_LOST = "[{0} could not be downloaded. Ask the customer to send it again.]"


# ── pure ─────────────────────────────────────────────────────────────────────

def _values(data):
    entries = data.get("entry") or []
    for entry in [entries] if isinstance(entries, dict) else entries:
        for change in (entry.get("changes") if isinstance(entry, dict) else None) or []:
            if isinstance(change, dict) and isinstance(change.get("value"), dict):
                yield change["value"]


def _messages(value):
    return [m for m in value.get("messages") or [] if isinstance(m, dict)]


def drop_idless_context(data) -> int:
    """Remove a `context` that names no message; upstream takes any context
    without `forwarded` for a reply and reads its `id`."""
    dropped = 0
    for value in _values(data):
        for message in _messages(value):
            context = message.get("context")
            if context is not None and not (isinstance(context, dict) and context.get("id")):
                message.pop("context")
                dropped += 1
    return dropped


def message_ids(data) -> list:
    return [m["id"] for value in _values(data) for m in _messages(value) if m.get("id")]


def message_text(message, has_media) -> str:
    """What the row says. Media that could not be fetched says so."""
    kind = message.get("type") or ""
    part = message.get(kind)
    part = part if isinstance(part, dict) else {}
    if kind in MEDIA_TYPES:
        caption = (part.get("caption") or "").strip()
        if has_media:
            return caption
        return "\n".join(t for t in (caption, MEDIA_LOST.format(kind.capitalize())) if t)
    if kind == "interactive":
        reply = part.get("button_reply") or part.get("list_reply") or {}
        return reply.get("id") or reply.get("title") or "[interactive]"
    if kind == "reaction":
        return part.get("emoji") or ""  # empty = the customer took it back
    return part.get("body") or part.get("text") or "[{0}]".format(kind or "message")


def row_fields(value, message, account, has_media) -> dict:
    """`WhatsApp Message` values for one entry, as upstream would store it."""
    kind = message.get("type") or "text"
    sender = message.get("from") or message.get("from_user_id")
    contacts = [c for c in value.get("contacts") or [] if isinstance(c, dict)]
    profile = (contacts[0].get("profile") or {}) if contacts else {}
    context = message.get("context") or {}
    reply_to = context.get("id") or None
    if kind == "reaction":
        reply_to = (message.get("reaction") or {}).get("message_id")
    return {
        "doctype": MSG, "type": "Incoming", "from": sender,
        "message": message_text(message, has_media), "message_id": message.get("id"),
        "reply_to_message_id": reply_to,
        "is_reply": 1 if reply_to and kind != "reaction" else 0,
        "content_type": {"interactive": "button"}.get(kind, kind),
        "profile_name": profile.get("name"), "whatsapp_account": account,
    }


# ── store ────────────────────────────────────────────────────────────────────

def _stored(ids) -> set:
    found = set()
    for start in range(0, len(ids), 500):
        found.update(frappe.get_all(
            MSG, filters={"message_id": ["in", ids[start:start + 500]]}, pluck="message_id", limit=0))
    return found


def _unsaved(data, stored=None):
    stored = _stored(message_ids(data)) if stored is None else stored
    return [(v, m) for v in _values(data) for m in _messages(v) if m.get("id") and m["id"] not in stored]


def _account(value):
    from frappe_whatsapp.utils import get_whatsapp_account

    phone_id = (value.get("metadata") or {}).get("phone_number_id")
    return get_whatsapp_account(phone_id) if phone_id else None


def _download(account, message):
    """(content, extension), or (None, None). Never raises."""
    import requests

    part = message.get(message.get("type")) or {}
    try:
        headers = {"Authorization": "Bearer " + account.get_password("token")}
        info = requests.get("{0}/{1}/{2}/".format(account.url, account.version, part["id"]),
                            headers=headers, timeout=10)
        if info.status_code != 200:
            return None, None
        media = requests.get(info.json()["url"], headers=headers, timeout=30)
        if media.status_code != 200 or len(media.content) > MAX_MEDIA_BYTES:
            return None, None
        mime = (info.json().get("mime_type") or part.get("mime_type") or "").split(";")[0]
        return media.content, (mime.split("/")[-1] or "bin")
    except Exception:
        return None, None


def _save_file(name, content, extension):
    return frappe.get_doc({
        "doctype": "File", "file_name": "{0}.{1}".format(frappe.generate_hash(length=10), extension),
        "attached_to_doctype": MSG, "attached_to_name": name, "attached_to_field": "attach",
        "content": content, "is_private": 1,
    }).save(ignore_permissions=True)


def rescue(data) -> int:
    """Store every message of this delivery that has no row yet. Never raises."""
    saved = 0
    try:
        for value, message in _unsaved(data):
            account = _account(value)
            if not account:  # another number's delivery: upstream skips it on purpose
                continue
            content, extension = (None, None)
            if message.get("type") in MEDIA_TYPES:
                content, extension = _download(account, message)
            doc = frappe.get_doc(row_fields(value, message, account.name, bool(content)))
            doc.insert(ignore_permissions=True)
            if content:
                doc.attach = _save_file(doc.name, content, extension).file_url
                doc.custom_media_private = 1
                doc.save(ignore_permissions=True)
            saved += 1
    except Exception:
        frappe.log_error(frappe.get_traceback(), "WhatsApp webhook: message rescue failed")
    return saved


def recover(days=60, dry_run=1):
    """Put back messages lost before `rescue` existed (bench execute).

    Returns one line per message. With `dry_run=0` each is stored at its
    original time, marked read, in the customer's existing chat."""
    from opportunity_management.opportunity_management.whatsapp_webhook import _coerce_unsupported

    out, deliveries = [], []
    logs = frappe.db.sql(
        """SELECT creation, meta_data FROM `tabWhatsApp Notification Log`
           WHERE creation > NOW() - INTERVAL %(days)s DAY AND meta_data LIKE '%%"messages"%%'
           ORDER BY creation""", {"days": int(days)}, as_dict=True)
    for log in logs:
        try:
            deliveries.append((log.creation, json.loads(log.meta_data or "{}")))
        except ValueError:
            continue
    seen = _stored([mid for _when, data in deliveries for mid in message_ids(data)])
    for when, data in deliveries:
        missing = _unsaved(data, seen)
        if not missing:
            continue
        drop_idless_context(data)
        _coerce_unsupported(data)
        for value, message in missing:
            seen.add(message["id"])
            out.append(_recover_one(value, message, when, int(dry_run)))
    if not int(dry_run):
        frappe.db.commit()
    return out


def _recover_one(value, message, when, dry_run):
    from opportunity_management.opportunity_management import external_replies as E
    from opportunity_management.opportunity_management.whatsapp_utils import normalize_body

    sender = message.get("from") or message.get("from_user_id")
    line = {"time": str(when)[:16], "from": sender, "type": message.get("type")}
    account = _account(value)
    conv = E.find_conversation(message.get("from"), message.get("from_user_id"),
                               (value.get("metadata") or {}).get("phone_number_id"))
    line["conversation"] = conv.name if conv else None
    if not account or not conv:
        line["result"] = "skipped: no chat for this customer"
        return line
    if dry_run:
        line["result"] = "would be restored"
        return line
    content, extension = (None, None)
    if message.get("type") in MEDIA_TYPES:
        content, extension = _download(account, message)
    fields = row_fields(value, message, account.name, bool(content))
    fields.update({"creation": when, "modified": when, "custom_conversation": conv.name, "custom_read": 1})
    doc = E._db_insert(fields)
    update = {}
    if content:
        update = {"attach": _save_file(doc.name, content, extension).file_url, "custom_media_private": 1}
        doc.update(update)
    update["custom_body_text"] = normalize_body(doc)
    frappe.db.set_value(MSG, doc.name, update, update_modified=False)
    line["result"] = "restored" if content or message.get("type") not in MEDIA_TYPES else "restored without its file"
    return line

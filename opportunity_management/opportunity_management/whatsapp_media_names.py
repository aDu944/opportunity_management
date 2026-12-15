"""
Real names for inbound WhatsApp media Files.

frappe_whatsapp saves an inbound document as `<media id>.<mime subtype>`,
e.g. `377b4c67ff.vnd.openxmlformats-officedocument.spreadsheetml.sheet`,
although Meta's webhook carries the sender's name
(`document.filename`, e.g. "EP-155 Consumables needed for engines.xlsx").
The inbox then showed and downloaded a file nothing opens.

Only `File.file_name` changes here; the file on disk and its `file_url` stay
as they are (messages and the privatisation code reference the URL).

    apply_original_name(message)    on attach landing (whatsapp_media._land) and the sweep
    backfill_names(limit, dry_run)  old rows (bench execute, System Manager)
    display_name(...)               what the serializer shows as `media_name`

Pure part: everything above the Frappe section
(tests/test_whatsapp_media_names_pure.py).
"""

import json
import mimetypes
import os
import re
from datetime import timedelta

import frappe

MSG = "WhatsApp Message"
LOG = "WhatsApp Notification Log"
MAX_NAME = 140
MEDIA_TYPES = ("document", "image", "video", "audio")

_OOXML = "application/vnd.openxmlformats-officedocument."
_EXT_BY_MIME = {
    _OOXML + "spreadsheetml.sheet": ".xlsx",
    _OOXML + "wordprocessingml.document": ".docx",
    _OOXML + "presentationml.presentation": ".pptx",
    "application/vnd.ms-excel": ".xls",
    "application/msword": ".doc",
    "application/vnd.ms-powerpoint": ".ppt",
    "application/pdf": ".pdf",
    "text/csv": ".csv",
    "text/plain": ".txt",
    "application/zip": ".zip",
    "application/x-zip-compressed": ".zip",
    "application/vnd.rar": ".rar",
    "application/x-rar-compressed": ".rar",
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "video/mp4": ".mp4",
    "audio/ogg": ".ogg",
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/aac": ".aac",
}

# The upstream's odd "extensions" (the tail of a MIME subtype) → MIME.
_MIME_BY_LONG_SUFFIX = {
    ".sheet": _OOXML + "spreadsheetml.sheet",
    ".document": _OOXML + "wordprocessingml.document",
    ".presentation": _OOXML + "presentationml.presentation",
    ".msword": "application/msword",
    ".ms-excel": "application/vnd.ms-excel",
    ".ms-powerpoint": "application/vnd.ms-powerpoint",
    ".octet-stream": "application/octet-stream",
}

# What the server's mime table may lack. `.ogg` is a WhatsApp voice note;
# upstream can also build a name like `x.ogg; codecs=opus` from the mime.
_MIME_FALLBACK = {".webp": "image/webp", ".ogg": "audio/ogg", ".oga": "audio/ogg",
                  ".opus": "audio/ogg", ".m4a": "audio/mp4"}

_BAD_CHARS = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
_MIME_PARAM = re.compile(r"\s*;\s*(codecs|charset)=.*$", re.IGNORECASE)
_USABLE_EXT = re.compile(r"^\.[A-Za-z0-9]{1,6}$")
_VAGUE = ("", "application/octet-stream")


# ── pure ─────────────────────────────────────────────────────────────────────

def extension_for_mime(mime) -> str:
    """".xlsx" for the spreadsheet MIME and so on; "" when unknown."""
    key = str(mime or "").split(";")[0].strip().lower()
    return _EXT_BY_MIME.get(key, "")


def mime_for_long_suffix(basename) -> str:
    """MIME for a name ending in one of upstream's subtype suffixes
    (`.sheet`, `.msword`, …); "" otherwise."""
    base = _MIME_PARAM.sub("", str(basename or "")).strip()
    return _MIME_BY_LONG_SUFFIX.get(os.path.splitext(base)[1].lower(), "")


def url_basename(file_url) -> str:
    return os.path.basename(str(file_url or "").split("?")[0])


def guess_mime(file_url) -> str:
    """MIME from a URL or file name; knows upstream's odd suffixes."""
    if not file_url:
        return ""
    base = os.path.basename(str(file_url).split("?")[0].split(";")[0].strip())
    guessed = mimetypes.guess_type(base)[0] or _MIME_FALLBACK.get(os.path.splitext(base)[1].lower(), "")
    if guessed in _VAGUE:
        return mime_for_long_suffix(base) or guessed
    return guessed


def _odd_subtype(name, mime=""):
    """The MIME-subtype tail upstream appended to `name` ("" if none)."""
    lower = name.lower()
    subs = []
    sub = str(mime or "").split(";")[0].strip().lower().partition("/")[2]
    if sub and not _USABLE_EXT.match("." + sub):
        subs.append(sub)
    long_mime = mime_for_long_suffix(name)
    if long_mime:
        subs += [long_mime.partition("/")[2], os.path.splitext(name)[1].lower()[1:]]
    for s in subs:
        if lower.endswith("." + s) and len(name) > len(s) + 1:
            return s
    return ""


def has_odd_suffix(name) -> bool:
    """True when `name` ends in an upstream MIME-subtype tail or MIME params."""
    name = str(name or "")
    return bool(mime_for_long_suffix(name) or _MIME_PARAM.search(name))


def safe_file_name(name, mime="") -> str:
    """A clean, displayable file name with a usable extension."""
    s = re.split(r"[\\/]", str(name or ""))[-1]
    s = _MIME_PARAM.sub("", s)
    s = _BAD_CHARS.sub("", s)
    s = re.sub(r"\s+", " ", s).strip().rstrip(". ")
    mime = mime if str(mime or "").strip() not in _VAGUE else (mime_for_long_suffix(s) or mime)
    odd = _odd_subtype(s, mime)
    if odd:
        s = s[: -(len(odd) + 1)].rstrip(". ")
    stem, ext = os.path.splitext(s)
    if not _USABLE_EXT.match(ext):
        stem, ext = s, extension_for_mime(mime)
    stem = stem[: max(1, MAX_NAME - len(ext))].rstrip(". ") or "file"
    return stem + ext


def _load_json(payload_text):
    data = payload_text
    for _ in range(3):  # the log may hold a JSON string of a JSON string
        if not isinstance(data, (str, bytes)):
            break
        try:
            data = json.loads(data)
        except (TypeError, ValueError):
            return None
    return data


def _documents(node, out):
    """Every Meta message dict carrying a `document` dict, depth first."""
    if isinstance(node, dict):
        if isinstance(node.get("document"), dict) and "id" in node:
            out.append(node)
        for value in node.values():
            _documents(value, out)
    elif isinstance(node, list):
        for value in node:
            _documents(value, out)
    return out


def document_filename(payload_text, message_id):
    """`document.filename` of the message `message_id` in a webhook body;
    the only document in it when no id matches; None otherwise."""
    docs = _documents(_load_json(payload_text), [])
    match = [d for d in docs if message_id and d.get("id") == message_id]
    pick = match[0] if match else (docs[0] if len(docs) == 1 else None)
    name = str(pick["document"].get("filename") or "").strip() if pick else ""
    return name or None


def needs_name(file_name, file_url) -> bool:
    """The File still carries upstream's name: none, the URL's basename, or
    an odd MIME-subtype suffix."""
    fn = str(file_name or "")
    return not fn or fn == url_basename(file_url) or has_odd_suffix(fn)


def display_name(file_name, file_url, mime="") -> str:
    """What the inbox shows / downloads as: the File's own name when it is a
    real one, else a clean name built from the URL's basename."""
    if file_name and not needs_name(file_name, file_url):
        return str(file_name)
    base = str(file_name or "") or url_basename(file_url)
    if not base:
        return ""
    return safe_file_name(base, mime or guess_mime(base))


# ── Frappe side ──────────────────────────────────────────────────────────────

def _like_escape(value):
    return str(value).replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def original_name_for(message):
    """The sender's file name from the webhook log, or None."""
    from frappe.utils import get_datetime, now_datetime

    message_id = str(message.get("message_id") or "").strip()
    if not message_id:
        return None
    creation = message.get("creation")
    if not creation and message.get("name"):
        creation = frappe.db.get_value(MSG, message.get("name"), "creation")
    at = get_datetime(creation or now_datetime())
    rows = frappe.db.sql(
        f"""SELECT meta_data FROM `tab{LOG}`
            WHERE creation BETWEEN %(lo)s AND %(hi)s AND meta_data LIKE %(pat)s
            ORDER BY creation DESC LIMIT 1""",
        {"lo": at - timedelta(days=2), "hi": at + timedelta(days=2),
         "pat": "%" + _like_escape(message_id) + "%"},
    )
    return document_filename(rows[0][0], message_id) if rows else None


def plan_name(message, current, file_url):
    """The new `file_name` for this message's File, or None to leave it."""
    original = None
    if (message.get("content_type") or "") == "document":
        original = original_name_for(message)
    mime = guess_mime(file_url)
    if original:
        new = safe_file_name(original, mime)
    elif needs_name(current, file_url):
        new = safe_file_name(current or url_basename(file_url), mime)
    else:
        return None
    return new if new and new != current else None


def apply_original_name(message):
    """Give the message's File its real name. Returns the new name, or None
    when nothing changed. Never raises."""
    try:
        from opportunity_management.opportunity_management.whatsapp_media import _attached_file

        name, attach = message.get("name"), message.get("attach")
        if not name or not attach:
            return None
        file_name = _attached_file(name, attach)
        if not file_name:
            return None
        current, url = frappe.db.get_value("File", file_name, ["file_name", "file_url"])
        new = plan_name(message, current, url or attach)
        if new:
            frappe.db.set_value("File", file_name, "file_name", new, update_modified=False)
        return new
    except Exception:
        frappe.log_error(frappe.get_traceback(), "WhatsApp inbox: media file name failed")
        return None


@frappe.whitelist()
def backfill_names(limit=500, dry_run=1):
    """Rename the Files of old inbound media (System Manager only;
    `bench execute` runs as Administrator). Returns [(message, old, new)]."""
    if frappe.session.user != "Administrator" and "System Manager" not in frappe.get_roles():
        frappe.throw("System Manager only", frappe.PermissionError)
    dry_run = int(dry_run or 0)
    rows = frappe.db.sql(
        """SELECT m.name, m.message_id, m.attach, m.content_type, m.creation,
                  f.name AS file, f.file_name, f.file_url
           FROM `tabWhatsApp Message` m
           JOIN `tabFile` f ON f.attached_to_doctype = %(dt)s AND f.attached_to_name = m.name
           WHERE m.type = 'Incoming' AND m.content_type IN %(types)s
             AND COALESCE(m.attach, '') != ''
           ORDER BY m.creation DESC LIMIT %(limit)s""",
        {"dt": MSG, "types": MEDIA_TYPES, "limit": int(limit)},
        as_dict=True,
    )
    out, seen = [], set()
    for row in rows:
        if row.name in seen or not needs_name(row.file_name, row.file_url):
            continue
        seen.add(row.name)
        try:
            new = plan_name(row, row.file_name, row.file_url)
        except Exception:
            frappe.log_error(frappe.get_traceback(), f"WhatsApp inbox: name backfill failed for {row.name}")
            continue
        if not new:
            continue
        out.append((row.name, row.file_name, new))
        if not dry_run:
            frappe.db.set_value("File", row.file, "file_name", new, update_modified=False)
    if not dry_run:
        frappe.db.commit()
    return out

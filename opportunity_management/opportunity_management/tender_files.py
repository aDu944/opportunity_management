"""Tender Hub -> ERPNext: put a tender's documents on its Opportunity.

Tender Hub downloads every RFx attachment and every Questions and Answers file, but
until 2026-12-17 none of them reached the Opportunity, so they never reached its
Nextcloud folder either: INQ-667 had the spec PDF and nothing else, while the buyer
had posted datasheets and photos for six of its items (Ahmed, 2026-12-17).

Files attached here are picked up by alkhora_erp.nextcloud_mirror's hourly sweep.
"""
import base64
import hashlib
import os
import re

import frappe

# Frappe's own ceiling (System Settings max_file_size, 25 MB when unset) still applies;
# this only stops an absurd payload before it is decoded.
_MAX_BYTES = 60 * 1024 * 1024


def clean_filename(name: str) -> str:
	"""'ITEM#13 Stud Bolt & 2 Nuts;.gif' -> 'ITEM No. 13 Stud Bolt & 2 Nuts.gif'.

	'#' ends a URL and ';' upsets WebDAV, so neither survives into ERPNext or Nextcloud.
	"""
	name = os.path.basename(str(name or "").replace("\\", "/")).strip() or "attachment"
	name = re.sub(r"\s*#\s*", " No. ", name)
	name = re.sub(r"[;:*?\"<>|]", "", name)
	name = re.sub(r"\s+", " ", name).strip()
	return name[:140]


def _stored_hashes(data: bytes, filename: str) -> list:
	"""Every content_hash this file can have once Frappe stores it.

	Frappe strips EXIF from JPEGs before hashing (System Settings
	strip_exif_metadata_from_uploaded_images), so the raw bytes' md5 alone never
	matches a JPEG already on the document - that duplicated two INQ-667 photos.
	"""
	import mimetypes

	hashes = [hashlib.md5(data).hexdigest()]
	if mimetypes.guess_type(filename)[0] == "image/jpeg" and frappe.get_system_settings(
		"strip_exif_metadata_from_uploaded_images"
	):
		try:
			from frappe.utils.image import strip_exif_data

			hashes.append(hashlib.md5(strip_exif_data(data, "image/jpeg")).hexdigest())
		except Exception:
			pass
	return hashes


@frappe.whitelist(methods=["POST"])
def attach_tender_file(opportunity, filename, content_base64=None):
	"""Attach one file to an Opportunity unless the same content is already on it.

	The file comes as a multipart part named "file" (preferred: base64 inflates a
	19.7 MB .rar past Frappe's 25 MB request limit) or as content_base64.
	Returns {"ok": True, "state": "attached" | "exists", "file_name": ...} or
	{"ok": False, "reason": ...}. Idempotent by content, so a re-run, or a file someone
	already attached by hand, never makes a duplicate.
	"""
	if not frappe.db.exists("Opportunity", opportunity):
		return {"ok": False, "reason": "no such opportunity"}
	if not frappe.has_permission("Opportunity", "write", opportunity):
		# write, not read: every desk user carries Guest, which reads more than it looks.
		frappe.throw(frappe._("Not permitted"), frappe.PermissionError)
	upload = frappe.request and frappe.request.files.get("file")
	if upload:
		data = upload.stream.read(_MAX_BYTES + 1)
	else:
		if len(content_base64 or "") > _MAX_BYTES * 4 // 3 + 4:
			return {"ok": False, "reason": "too big"}
		try:
			data = base64.b64decode(content_base64 or "", validate=True)
		except Exception:
			return {"ok": False, "reason": "bad base64"}
	if not data:
		return {"ok": False, "reason": "empty"}
	if len(data) > _MAX_BYTES:
		return {"ok": False, "reason": "too big"}

	same = frappe.db.get_value(
		"File",
		{"attached_to_doctype": "Opportunity", "attached_to_name": opportunity,
		 "content_hash": ["in", _stored_hashes(data, clean_filename(filename))]},
		"file_name",
	)
	if same:
		return {"ok": True, "state": "exists", "file_name": same}

	name = clean_filename(filename)
	taken = set(
		frappe.get_all(
			"File",
			filters={"attached_to_doctype": "Opportunity", "attached_to_name": opportunity},
			pluck="file_name",
		)
	)
	if name in taken:
		# Same name, different content (two "Photo.jpg"s from two messages): keep both.
		stem, ext = os.path.splitext(name)
		n = 2
		while f"{stem} ({n}){ext}" in taken:
			n += 1
		name = f"{stem} ({n}){ext}"

	f = frappe.get_doc(
		{
			"doctype": "File",
			"file_name": name,
			"attached_to_doctype": "Opportunity",
			"attached_to_name": opportunity,
			"is_private": 1,
			"content": data,
		}
	)
	f.insert(ignore_permissions=True)
	return {"ok": True, "state": "attached", "file_name": f.file_name}

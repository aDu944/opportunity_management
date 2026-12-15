"""Bench-free tests for whatsapp_media_names (python3 tests/test_whatsapp_media_names_pure.py)."""

import importlib.util
import json
import os
import sys
import types
import unittest

_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _load():
    fake = types.ModuleType("frappe")
    fake.whitelist = lambda *a, **kw: (lambda f: f)
    sys.modules.setdefault("frappe", fake)
    spec = importlib.util.spec_from_file_location("media_names_under_test", os.path.join(_HERE, "whatsapp_media_names.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


N = _load()

XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
EP155 = "EP-155 Consumables needed for engines.xlsx"
ODD = "377b4c67ff.vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def _payload(*messages):
    return json.dumps({"object": "whatsapp_business_account", "entry": [{"changes": [
        {"field": "messages", "value": {"messages": list(messages)}}]}]})


def _doc_msg(wamid, filename):
    return {"id": wamid, "type": "document",
            "document": {"filename": filename, "mime_type": XLSX, "id": "1"}}


class TestExtensionForMime(unittest.TestCase):
    def test_known(self):
        cases = {
            XLSX: ".xlsx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document": ".docx",
            "application/vnd.openxmlformats-officedocument.presentationml.presentation": ".pptx",
            "application/vnd.ms-excel": ".xls", "application/msword": ".doc",
            "application/vnd.ms-powerpoint": ".ppt", "application/pdf": ".pdf",
            "text/csv": ".csv", "text/plain": ".txt", "application/zip": ".zip",
            "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp",
            "video/mp4": ".mp4", "audio/ogg": ".ogg", "audio/mpeg": ".mp3",
            "audio/mp4": ".m4a", "audio/aac": ".aac",
        }
        for mime, ext in cases.items():
            self.assertEqual(N.extension_for_mime(mime), ext, mime)

    def test_params_and_case(self):
        self.assertEqual(N.extension_for_mime("audio/ogg; codecs=opus"), ".ogg")
        self.assertEqual(N.extension_for_mime("Application/PDF"), ".pdf")

    def test_unknown(self):
        self.assertEqual(N.extension_for_mime("application/x-whatever"), "")
        self.assertEqual(N.extension_for_mime(""), "")
        self.assertEqual(N.extension_for_mime(None), "")


class TestMimeForLongSuffix(unittest.TestCase):
    def test_odd_suffixes(self):
        self.assertEqual(N.mime_for_long_suffix(ODD), XLSX)
        self.assertEqual(N.mime_for_long_suffix("a.vnd.ms-excel"), "application/vnd.ms-excel")
        self.assertEqual(N.mime_for_long_suffix("a.msword"), "application/msword")
        self.assertEqual(N.mime_for_long_suffix("a.vnd.ms-powerpoint"), "application/vnd.ms-powerpoint")
        self.assertEqual(N.mime_for_long_suffix("a.octet-stream"), "application/octet-stream")
        self.assertTrue(N.mime_for_long_suffix("a.vnd.openxmlformats-officedocument.wordprocessingml.document")
                        .endswith("wordprocessingml.document"))

    def test_ordinary_names(self):
        self.assertEqual(N.mime_for_long_suffix(EP155), "")
        self.assertEqual(N.mime_for_long_suffix("photo.jpeg"), "")
        self.assertEqual(N.mime_for_long_suffix(""), "")

    def test_guess_mime_uses_it(self):
        self.assertEqual(N.guess_mime("/private/files/" + ODD), XLSX)
        self.assertEqual(N.guess_mime("/files/x.ogg; codecs=opus"), "audio/ogg")
        self.assertEqual(N.guess_mime(""), "")


class TestSafeFileName(unittest.TestCase):
    def test_real_name_unchanged(self):
        self.assertEqual(N.safe_file_name(EP155, XLSX), EP155)

    def test_slashes_and_quotes_cleaned(self):
        self.assertEqual(N.safe_file_name('C:\\Users\\a/b/Quote "Q1" <draft>|v2?.pdf'), "Quote Q1 draftv2.pdf")
        self.assertEqual(N.safe_file_name("bad\x00name\x1f  with   spaces.pdf"), "badname with spaces.pdf")

    def test_long_suffix_basename_becomes_xlsx(self):
        self.assertEqual(N.safe_file_name(ODD, XLSX), "377b4c67ff.xlsx")
        self.assertEqual(N.safe_file_name(ODD), "377b4c67ff.xlsx")  # MIME from the suffix
        self.assertEqual(N.safe_file_name("abc.msword"), "abc.doc")
        self.assertEqual(N.safe_file_name("abc.vnd.ms-excel"), "abc.xls")

    def test_capped_keeping_extension(self):
        out = N.safe_file_name("a" * 200 + ".xlsx", XLSX)
        self.assertEqual(len(out), 140)
        self.assertTrue(out.endswith(".xlsx"))

    def test_empty_gets_file_and_extension(self):
        self.assertEqual(N.safe_file_name("", "application/pdf"), "file.pdf")
        self.assertEqual(N.safe_file_name(None, XLSX), "file.xlsx")
        self.assertEqual(N.safe_file_name(""), "file")

    def test_missing_or_unusable_extension_appended(self):
        self.assertEqual(N.safe_file_name("Invoice March", "application/pdf"), "Invoice March.pdf")
        self.assertEqual(N.safe_file_name("x.ogg; codecs=opus", "audio/ogg"), "x.ogg")
        self.assertEqual(N.safe_file_name("photo.jpeg", "image/jpeg"), "photo.jpeg")


class TestDocumentFilename(unittest.TestCase):
    def test_two_entries_pick_by_id(self):
        body = _payload(_doc_msg("wamid.A", "first.pdf"), _doc_msg("wamid.B", EP155))
        self.assertEqual(N.document_filename(body, "wamid.B"), EP155)
        self.assertEqual(N.document_filename(body, "wamid.A"), "first.pdf")

    def test_fallback_to_single_document(self):
        body = _payload(_doc_msg("wamid.X", EP155), {"id": "wamid.T", "type": "text", "text": {"body": "hi"}})
        self.assertEqual(N.document_filename(body, "wamid.other"), EP155)

    def test_ambiguous_without_match_is_none(self):
        body = _payload(_doc_msg("wamid.A", "a.pdf"), _doc_msg("wamid.B", "b.pdf"))
        self.assertIsNone(N.document_filename(body, "wamid.C"))

    def test_no_document_is_none(self):
        body = _payload({"id": "wamid.T", "type": "image", "image": {"id": "9"}})
        self.assertIsNone(N.document_filename(body, "wamid.T"))
        self.assertIsNone(N.document_filename("not json", "wamid.T"))
        self.assertIsNone(N.document_filename(None, "wamid.T"))

    def test_double_encoded_and_unicode(self):
        body = json.dumps(_payload(_doc_msg("wamid.U", "عرض سعر.pdf")))
        self.assertEqual(N.document_filename(body, "wamid.U"), "عرض سعر.pdf")


class TestDisplayName(unittest.TestCase):
    def test_upstream_basename_cleaned(self):
        url = "/private/files/" + ODD
        self.assertEqual(N.display_name(ODD, url, XLSX), "377b4c67ff.xlsx")
        self.assertEqual(N.display_name(None, url, ""), "377b4c67ff.xlsx")

    def test_real_name_kept(self):
        self.assertEqual(N.display_name(EP155, "/private/files/" + ODD, XLSX), EP155)

    def test_odd_file_name_with_other_url_cleaned(self):
        self.assertEqual(N.display_name(ODD, "/private/files/377b4c67ffa1b2.sheet", XLSX), "377b4c67ff.xlsx")

    def test_plain_image(self):
        self.assertEqual(N.display_name("c5.jpeg", "/private/files/c5.jpeg", "image/jpeg"), "c5.jpeg")
        self.assertEqual(N.display_name(None, None), "")

    def test_needs_name(self):
        self.assertTrue(N.needs_name(ODD, "/files/" + ODD))
        self.assertTrue(N.needs_name("", "/files/x.pdf"))
        self.assertTrue(N.needs_name("x.pdf", "/files/x.pdf"))
        self.assertFalse(N.needs_name(EP155, "/files/" + ODD))


if __name__ == "__main__":
    unittest.main()

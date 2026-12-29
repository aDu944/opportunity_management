"""
No customer message is lost between Meta and the inbox.

    python3 opportunity_management/opportunity_management/tests/test_whatsapp_rescue_pure.py
"""

import importlib
import os
import sys
import types
import unittest

_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
sys.path.insert(0, _ROOT)

STORED, INSERTED, ERRORS = set(), [], []


class Doc(dict):
    __getattr__ = dict.get

    def __setattr__(self, key, value):
        self[key] = value

    def insert(self, ignore_permissions=False):
        self["name"] = "row-{0}".format(len(INSERTED) + 1)
        INSERTED.append(self)
        return self

    def save(self, ignore_permissions=False):
        if self.get("doctype") == "File":
            self["file_url"] = "/private/files/" + self["file_name"]
        return self


frappe = types.ModuleType("frappe")
frappe.get_all = lambda *a, **k: [i for i in k["filters"]["message_id"][1] if i in STORED]
frappe.get_doc = lambda fields: Doc(fields)
frappe.generate_hash = lambda length: "x" * length
frappe.get_traceback = lambda: "trace"
frappe.log_error = lambda *a, **k: ERRORS.append(a)
sys.modules["frappe"] = frappe
R = importlib.import_module("opportunity_management.opportunity_management.whatsapp_rescue")


def payload(*messages):
    return {"entry": [{"changes": [{"value": {
        "metadata": {"phone_number_id": "1"},
        "contacts": [{"profile": {"name": "Ali"}}], "messages": list(messages)}}]}]}


def text(mid, body="hello", **more):
    return dict({"id": mid, "from": "9647", "type": "text", "text": {"body": body}}, **more)


def image(mid, **part):
    return {"id": mid, "from": "9647", "type": "image", "image": dict({"id": "m1"}, **part)}


class TestContext(unittest.TestCase):
    def test_forwarded_many_times_loses_the_context_upstream_cannot_read(self):
        data = payload(text("a", context={"frequently_forwarded": True}))
        self.assertEqual(R.drop_idless_context(data), 1)
        self.assertNotIn("context", R._messages(next(R._values(data)))[0])

    def test_a_real_reply_keeps_its_context(self):
        data = payload(text("a", context={"id": "wamid.1", "from": "1"}))
        self.assertEqual(R.drop_idless_context(data), 0)

    def test_a_status_delivery_is_left_alone(self):
        data = {"entry": {"changes": [{"value": {"statuses": [{"id": "s"}]}}]}}
        self.assertEqual(R.drop_idless_context(data), 0)
        self.assertEqual(R.message_ids(data), [])


class TestRescue(unittest.TestCase):
    def setUp(self):
        for box in (STORED, INSERTED, ERRORS):
            box.clear()
        R._account = lambda value: types.SimpleNamespace(name="Main")
        R._download = lambda account, message: (None, None)

    def test_a_stored_message_is_not_saved_twice(self):
        STORED.add("a")
        self.assertEqual(R.rescue(payload(text("a"))), 0)
        self.assertEqual(INSERTED, [])

    def test_only_the_missing_one_is_saved(self):
        STORED.add("a")
        self.assertEqual(R.rescue(payload(text("a"), text("b", "second"))), 1)
        row = INSERTED[0]
        self.assertEqual((row["message_id"], row["message"], row["type"], row["from"], row["profile_name"]),
                         ("b", "second", "Incoming", "9647", "Ali"))

    def test_media_that_downloads_on_the_second_try_is_attached_privately(self):
        R._download = lambda account, message: (b"jpg", "jpeg")
        R.rescue(payload(image("a", caption="the pump")))
        self.assertEqual(INSERTED[0]["message"], "the pump")
        self.assertTrue(INSERTED[0]["attach"].startswith("/private/files/"))

    def test_media_that_cannot_be_fetched_still_tells_staff(self):
        R.rescue(payload(image("a", caption="the pump")))
        self.assertEqual(INSERTED[0]["content_type"], "image")
        self.assertIn("the pump", INSERTED[0]["message"])
        self.assertIn("could not be downloaded", INSERTED[0]["message"])

    def test_another_numbers_delivery_is_ignored(self):
        R._account = lambda value: None
        self.assertEqual(R.rescue(payload(text("a"))), 0)

    def test_a_failure_never_reaches_meta(self):
        def boom(value):
            raise RuntimeError("db")
        R._account = boom
        self.assertEqual(R.rescue(payload(text("a"))), 0)
        self.assertEqual(len(ERRORS), 1)

    def test_a_reply_keeps_what_it_answers(self):
        R.rescue(payload(text("a", context={"id": "wamid.1"})))
        self.assertEqual((INSERTED[0]["is_reply"], INSERTED[0]["reply_to_message_id"]), (1, "wamid.1"))

    def test_a_removed_reaction_has_no_text(self):
        message = {"id": "a", "from": "9647", "type": "reaction", "reaction": {"message_id": "w1"}}
        self.assertEqual(R.message_text(message, False), "")


if __name__ == "__main__":
    unittest.main()

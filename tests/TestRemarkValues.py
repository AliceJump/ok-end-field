import unittest
from unittest.mock import Mock

from src.tasks.onetime.BatchRemarkFriendsTask import BatchRemarkFriendsTask
from src.tasks.onetime.VisitorExchangeRemarkTask import VisitorExchangeRemarkTask


class TestRemarkValues(unittest.TestCase):
    def test_no_click_for_existing(self):
        t = object.__new__(VisitorExchangeRemarkTask)
        t._remark_targets = {"add": "a08,a09", "update": "b08"}
        t._detail = Mock(side_effect=AssertionError("unexpected expansion"))
        t._audit = Mock()
        t._profile_and_remark = Mock()
        for label in ("a08(名字#1234)", "A09（名字#1234）", "b08(名字#1234)✨"):
            result = t._process_visitor({}, {"keys": ["名字#1234"], "has_remark": True, "label": label}, "today", set())
            self.assertTrue(result["already_target"])
            self.assertNotEqual(result["validity"], "valid")
        t._detail.assert_not_called()
        t._profile_and_remark.assert_not_called()
        for label in ("a090(名字#1234)", "名字#1234", "b14(名字#1234)"):
            self.assertFalse(t._skip_label({"label": label}))

    def test_values(self):
        pick = BatchRemarkFriendsTask.remark_target
        for add in ("a08,a09", "a08， a09"):
            for current in ("a08", "a09", "A09", "A08", "b08", "b09"):
                self.assertEqual(pick({"remark": True, "remark_text": current}, add, "b08,b09"), "")
                task = object.__new__(VisitorExchangeRemarkTask)
                task._remark_targets = {"add": add, "update": "b08,b09"}
                task._read_editor = Mock(return_value=current)
                task._check_owner = Mock()
                result = {}
                task._write_remark(result, True)
                self.assertEqual(result["remark_status"], "already_target")
                task._check_owner.assert_not_called()
            self.assertEqual(pick({"remark": False}, add, "b08,b09"), "a08")
            self.assertEqual(pick({"remark": True, "remark_text": "a090"}, add, "b08,b09"), "b08")

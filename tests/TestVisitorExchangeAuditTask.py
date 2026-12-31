"""Check visitor activity decisions and the read-only contract."""

import unittest
from unittest.mock import MagicMock, patch

from ok import Box

from src.tasks.onetime.ExchangeRemarkFriendsTask import ExchangeRemarkFriendsTask
from src.tasks.onetime.VisitorExchangeAuditTask import (
    VisitorExchangeAuditTask,
    VisitorTraversalError,
    account_observation,
    classify_activity,
    safe_remark_menu_item,
)


class TestVisitorActivity(unittest.TestCase):
    def test_purple_exchange_icon_is_valid(self):
        self.assertEqual(classify_activity(0.98, ["在会客室参与情报交流"])[0], "valid")
        self.assertEqual(classify_activity(0.98, ["在會客室參與情報交流"])[0], "valid")
        self.assertEqual(classify_activity(0.865, ["在会客室参与情报交流"], True)[0], "valid")
        self.assertEqual(classify_activity(0.865, ["在会客室参与情报交流"], False)[0], "unknown")
        self.assertEqual(classify_activity(0.865, ["参观飞船留下了足迹"], True)[0], "unknown")

    def test_footprint_without_exchange_is_invalid(self):
        self.assertEqual(classify_activity(0.18, ["参观飞船留下了足迹"])[0], "invalid")

    def test_ambiguous_or_conflicting_evidence_is_unknown(self):
        self.assertEqual(classify_activity(None, ["参观飞船留下了足迹"])[0], "unknown")
        self.assertEqual(classify_activity(0.2, ["在会客室参与情报交流"])[0], "unknown")
        self.assertEqual(classify_activity(0.2, [])[0], "unknown")
        self.assertEqual(classify_activity(0.8, ["参观飞船留下了足迹"])[0], "unknown")

    def test_repeated_observation_preserves_uncertainty_and_conflict(self):
        counts = {"valid": 0, "invalid": 0, "unknown": 0, "errors": 0}
        seen, activities = set(), {}
        record = {"validity": "valid", "profile": {"uid": "123", "identity_matches_list": True}}
        self.assertEqual(account_observation(counts, seen, activities, "today", record), "new")
        uncertain = {"validity": "unknown", "profile": {"uid": "123", "error": "ocr"}}
        self.assertEqual(account_observation(counts, seen, activities, "today", uncertain), "identity_unconfirmed")
        self.assertEqual((counts["unknown"], counts["errors"]), (1, 1))
        conflict = {"validity": "invalid", "profile": {"uid": "123", "identity_matches_list": True}}
        self.assertEqual(account_observation(counts, seen, activities, "today", conflict), "conflicting_duplicate")
        self.assertEqual(counts["errors"], 2)

    def test_bottom_requires_stable_positions_and_identities(self):
        before = [(167, "collapsed", ["甲#1234"]), (270, "collapsed", ["乙#5678"])]
        stable = [(168, "collapsed", ["甲#1234"]), (271, "collapsed", ["乙#5678"])]
        moved = [(126, "collapsed", ["甲#1234"]), (229, "collapsed", ["乙#5678"])]
        changed = [(167, "collapsed", ["甲#1234"]), (270, "collapsed", ["丙#5678"])]
        self.assertTrue(VisitorExchangeAuditTask._same_view(before, stable))
        self.assertFalse(VisitorExchangeAuditTask._same_view(before, moved))
        self.assertFalse(VisitorExchangeAuditTask._same_view(before, changed))
        self.assertFalse(VisitorExchangeAuditTask._same_view(before[:1], before[:1]))

    def test_profile_fallback_requires_an_exact_fresh_read(self):
        task = object.__new__(VisitorExchangeAuditTask)
        task._last_identity_samples = []
        task.ocr = MagicMock(return_value=[Box(300, 185, 90, 15, 0.95, "[示例#4321]")])
        with patch.object(ExchangeRemarkFriendsTask, "_profile_identity", return_value=("示例#43211", "1234567890")):
            self.assertEqual(task._profile_identity(["示例#4321"]), ("示例#4321", "1234567890"))
            task.ocr.return_value = [Box(300, 185, 90, 15, 0.95, "[示例#43211]")]
            self.assertEqual(task._profile_identity(["示例#4321"]), ("示例#43211", "1234567890"))

    def test_remark_item_requires_exact_safe_neighbor(self):
        remark = Box(193, 315, 53, 17, 1.0, "修改备注")
        remove = Box(192, 346, 55, 18, 0.99, "移除好友")
        self.assertIs(safe_remark_menu_item([remark, remove]), remark)
        self.assertIsNone(safe_remark_menu_item([remark]))
        too_close = Box(192, 325, 55, 18, 0.99, "移除好友")
        self.assertIsNone(safe_remark_menu_item([remark, too_close]))
        other = Box(193, 315, 53, 17, 1.0, "修改设置")
        self.assertIsNone(safe_remark_menu_item([other, remove]))

    def test_menu_uid_mismatch_never_clicks_remark(self):
        task = object.__new__(VisitorExchangeAuditTask)
        task.next_frame = MagicMock()
        task._audit = MagicMock()
        task.click = MagicMock()
        menu = [Box(193, 315, 53, 17, 1.0, "修改备注"), Box(192, 346, 55, 18, 0.99, "移除好友")]
        wrong_uid = [Box(295, 241, 80, 20, 0.99, "9876543210")]
        task.ocr = MagicMock(side_effect=[menu, wrong_uid, wrong_uid, wrong_uid])
        self.assertFalse(task._open_editor("1234567890"))
        task.click.assert_not_called()

    def test_unknown_menu_stops_without_escape_or_other_clicks(self):
        task = object.__new__(VisitorExchangeAuditTask)
        task._find_row = MagicMock(return_value=({"top": 117}, {}))
        task._audit = MagicMock()
        task.next_frame = MagicMock()
        task._in_visitor = MagicMock(return_value=True)
        task._selected_tab = MagicMock(return_value="today")
        task.click = MagicMock()
        task.ocr = MagicMock(return_value=[])
        task.send_key = MagicMock()
        with self.assertRaises(VisitorTraversalError):
            task._profile_and_remark(["访客#1234"], set(), "today", True)
        task.send_key.assert_not_called()
        self.assertEqual(task.click.call_count, 1)

    def test_visitor_process_is_read_only(self):
        task = object.__new__(VisitorExchangeAuditTask)
        task._audit = MagicMock()
        task._detail = MagicMock(return_value=({"validity": "valid", "reason": "exchange_icon"}, {"top": 117}))
        task._collapse = MagicMock(return_value=True)
        task._profile_and_remark = MagicMock(return_value={"uid": "1234567890", "remark": "a12"})
        task.input_text = MagicMock(side_effect=AssertionError("must not write remarks"))
        identity = {
            "keys": ["访客#1234"],
            "label": "a12(访客#1234)",
            "has_remark": True,
            "list_ocr_samples": [],
            "visit_time_text": [],
        }
        result = task._process_visitor({"top": 117}, identity, "today", set())
        self.assertEqual(result["validity"], "valid")
        self.assertEqual(result["profile"]["uid"], "1234567890")
        task.input_text.assert_not_called()


if __name__ == "__main__":
    unittest.main()

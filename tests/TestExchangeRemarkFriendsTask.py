"""Tests for ExchangeRemarkFriendsTask."""

import unittest
from unittest.mock import MagicMock

from ok.feature.Box import Box

from src.tasks.onetime.ExchangeRemarkFriendsTask import (
    ExchangeRemarkFriendsTask,
    choose_remark,
    parse_exchange_rows,
    uid_consensus,
)


def text_box(text, x, y, width=120, height=18):
    return Box(x, y, width, height, 0.99, text)


class TestParseExchangeRows(unittest.TestCase):
    def test_two_columns_and_unremarked_entry(self):
        boxes = [
            text_box("a14（測試甲#1234）", 408, 223),
            text_box("測試乙#5678", 722, 223),
            text_box("a12（測試丙#9012）", 408, 303),
        ]
        rows = parse_exchange_rows(boxes, frame_width=1280)
        self.assertEqual({row["key"] for row in rows}, {"測試甲#1234", "測試乙#5678", "測試丙#9012"})
        for row in rows:
            self.assertTrue(row["label"])
            self.assertGreater(row["x"], 330)
            self.assertLess(row["x"], 715)
            self.assertGreaterEqual(row["y"], 210)
            self.assertLess(row["y"], 520)
        by_key = {row["key"]: row for row in rows}
        self.assertLess(by_key["測試甲#1234"]["x"], 410)
        self.assertGreater(by_key["測試乙#5678"]["x"], 640)
        self.assertLess(by_key["測試甲#1234"]["y"], by_key["測試丙#9012"]["y"])

    def test_scrolled_rows_need_no_fixed_vertical_grid(self):
        boxes = [
            text_box("測試甲#1234", 408, 219),
            text_box("測試乙#5678", 722, 299),
            text_box("測試丙#9012", 408, 379),
            text_box("測試丁#3456", 722, 459),
        ]
        rows = parse_exchange_rows(boxes, frame_width=1280)
        self.assertEqual({row["key"] for row in rows}, {"測試甲#1234", "測試乙#5678", "測試丙#9012", "測試丁#3456"})
        self.assertEqual(len(rows), 4)

    def test_split_ocr_fragments_form_one_identity(self):
        boxes = [
            text_box("a14", 408, 223, 29),
            text_box("（測試甲#1234）", 438, 223, 115),
            text_box("測試乙", 722, 303, 52),
            text_box("#5678", 775, 303, 45),
        ]
        rows = parse_exchange_rows(boxes, frame_width=1280)
        self.assertEqual({row["key"] for row in rows}, {"測試甲#1234", "測試乙#5678"})
        self.assertEqual(len(rows), 2)

    def test_duplicate_ocr_boxes_do_not_duplicate_a_friend(self):
        boxes = [
            text_box("a14（測試甲#1234）", 408, 223),
            text_box("a14（測試甲#1234）", 409, 224),
            text_box("測試乙#5678", 722, 223),
        ]
        rows = parse_exchange_rows(boxes, frame_width=1280)
        self.assertEqual(len(rows), 2)
        self.assertEqual({row["key"] for row in rows}, {"測試甲#1234", "測試乙#5678"})

    def test_filters_outside_list_partial_and_non_identity_text(self):
        boxes = [
            text_box("本次情報交流參與好友（15）", 558, 178, 180),
            text_box("測試甲#1234", 408, 223),
            text_box("邀請好友", 995, 571),
            text_box("測試乙#5678", 30, 303),
            text_box("測試丙#9012", 408, 540),
            text_box("只有名稱", 722, 303),
            text_box("測試丁#", 408, 383),
        ]
        rows = parse_exchange_rows(boxes, frame_width=1280)
        self.assertEqual([row["key"] for row in rows], ["測試甲#1234"])


class TestChooseRemark(unittest.TestCase):
    def test_empty_current_uses_add(self):
        self.assertEqual(choose_remark("", "新備註", "更新備註"), "新備註")
        self.assertEqual(choose_remark("", "", "更新備註"), "")

    def test_existing_remark_uses_update(self):
        self.assertEqual(choose_remark("舊備註", "新備註", "更新備註"), "更新備註")
        self.assertEqual(choose_remark("舊備註", "新備註", ""), "")
        self.assertEqual(choose_remark("舊備註", "", "更新備註"), "更新備註")

    def test_existing_target_is_always_skipped(self):
        self.assertEqual(choose_remark("新備註", "新備註", "更新備註"), "")
        self.assertEqual(choose_remark("更新備註", "新備註", "更新備註"), "")
        self.assertEqual(choose_remark("相同備註", "相同備註", "相同備註"), "")

    def test_both_targets_empty_disables_both_branches(self):
        self.assertEqual(choose_remark("", "", ""), "")
        self.assertEqual(choose_remark("舊備註", "", ""), "")


class TestUidConsensus(unittest.TestCase):
    def test_requires_two_distinct_scales(self):
        samples = [{"scale": 2, "uid": "1234567890"}, {"scale": 2, "uid": "1234567890"}]
        self.assertIsNone(uid_consensus(samples))
        samples.append({"scale": 3, "uid": "1234567890"})
        self.assertEqual(uid_consensus(samples), "1234567890")

    def test_conflicting_candidates_on_one_scale_do_not_vote(self):
        samples = [
            {"scale": 2, "uid": "1234567890"},
            {"scale": 2, "uid": "12345678901"},
            {"scale": 3, "uid": "1234567890"},
        ]
        self.assertIsNone(uid_consensus(samples))
        samples.append({"scale": 4, "uid": "1234567890"})
        self.assertEqual(uid_consensus(samples), "1234567890")

    def test_tie_is_not_accepted(self):
        samples = [
            {"scale": 2, "uid": "1234567890"},
            {"scale": 3, "uid": "1234567890"},
            {"scale": 4, "uid": "9876543210"},
            {"scale": 5, "uid": "9876543210"},
        ]
        self.assertIsNone(uid_consensus(samples))


class TestChineseMarkers(unittest.TestCase):
    def setUp(self):
        self.task = object.__new__(ExchangeRemarkFriendsTask)
        self.task._match_ui = MagicMock(return_value=None)
        self.task.adv_box = MagicMock(side_effect=lambda roi: Box(*roi))

    def test_simplified_and_traditional_labels(self):
        labels = {
            "progress_title": ("交流进展", "交流進展"),
            "details_button": ("查看详情", "查看詳情"),
            "remark_action": ("修改备注", "修改備註"),
            "editor_title": ("请输入好友的备注名", "請輸入好友的備註名"),
            "editor_placeholder": ("请输入好友的备注名", "請輸入好友的備註名"),
        }
        for marker, values in labels.items():
            for value in values:
                with self.subTest(marker=marker, text=value):
                    self.task.ocr = MagicMock(return_value=[text_box(value, 200, 345, 80, 18)])
                    self.assertIsNotNone(self.task._marker(marker, (180, 338, 245, 34)))

    def test_title_allows_slash_prefix_misread_as_one(self):
        self.task.ocr = MagicMock(return_value=[text_box("1/交流进展", 180, 120)])
        self.assertIsNotNone(self.task._marker("progress_title", (155, 104, 145, 56)))

    def test_split_traditional_label_stays_within_one_row(self):
        self.task.ocr = MagicMock(return_value=[text_box("修改", 200, 345, 30), text_box("備註", 232, 346, 30)])
        result = self.task._marker("remark_action", (180, 338, 245, 34))
        self.assertEqual(result.name, "修改備註")
        self.assertEqual((result.x, result.y, result.width, result.height), (200, 345, 62, 19))

    def test_unknown_language_or_unrelated_menu_item_is_not_a_match(self):
        for text in ("Edit remark", "移除好友", "修改"):
            self.task.ocr = MagicMock(return_value=[text_box(text, 200, 345)])
            self.assertIsNone(self.task._marker("remark_action", (180, 338, 245, 34)))
        self.task.ocr = MagicMock(side_effect=AssertionError("unknown markers must not use fallback"))
        self.assertIsNone(self.task._marker("unsupported_language", (180, 338, 245, 34)))

    def test_placeholder_text_is_not_treated_as_existing_remark(self):
        self.task._marker = MagicMock(return_value=None)
        for placeholder in ("请输入好友的备注名", "請輸入好友的備註名"):
            self.task.ocr = MagicMock(return_value=[text_box(placeholder, 450, 350)])
            self.assertEqual(self.task._read_editor({"has_remark": False}), "")
            self.assertIsNone(self.task._read_editor({"has_remark": True}))


class TestReadOnlyWorkflow(unittest.TestCase):
    def test_row_opens_and_reads_without_typing_or_saving(self):
        task = object.__new__(ExchangeRemarkFriendsTask)
        task._audit = MagicMock()
        task.click = MagicMock()
        task._wait_for = MagicMock(return_value=True)
        task._in_profile = MagicMock(return_value=True)
        task._wait_profile_identity = MagicMock(return_value=("測試甲#1234", "123456789"))
        task._open_editor = MagicMock(return_value=True)
        task._read_editor = MagicMock(return_value="a14")
        task.send_key = MagicMock()
        task.input_text = MagicMock(side_effect=AssertionError("read-only workflow typed text"))
        task.sleep = MagicMock()
        task._return_to_exchange = MagicMock(return_value=True)
        row = {
            "label": "a14（測試甲#1234）",
            "key": "測試甲#1234",
            "ocr_status": "ok",
            "card": {"x1": 329, "y1": 210, "x2": 636, "y2": 283, "column": 0},
            "x": 369,
            "y": 246,
            "has_remark": True,
        }
        uid, result = task._process_row(row, set())
        self.assertEqual((uid, result), ("123456789", "ok"))
        task.input_text.assert_not_called()
        task.send_key.assert_called_once_with("esc")
        task.click.assert_called_once_with(369, 246, after_sleep=1.0)
        events = [call.args[0] for call in task._audit.call_args_list]
        self.assertIn("remark_read", events)
        self.assertIn("row_finished", events)


if __name__ == "__main__":
    unittest.main()

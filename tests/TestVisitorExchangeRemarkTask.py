"""Contract tests for direct visitor remark writing; no game interaction."""

import unittest
from unittest.mock import MagicMock, PropertyMock, mock_open, patch

from ok import Box

from src.tasks.onetime.VisitorExchangeAuditTask import VisitorExchangeAuditTask, VisitorTraversalError
from src.tasks.onetime.VisitorExchangeRemarkTask import VisitorExchangeRemarkTask, account_remark_observation


class TestVisitorExchangeRemark(unittest.TestCase):
    def task(self):
        task = object.__new__(VisitorExchangeRemarkTask)
        task._begin_account_log = MagicMock()
        task._audit_path = "0123_test.jsonl"
        task._check_owner = MagicMock()
        for name in (
            "_audit",
            "next_frame",
            "click",
            "send_key_down",
            "send_key_up",
            "send_key",
            "input_text",
            "sleep",
        ):
            setattr(task, name, MagicMock())
        task._remark_targets = {"add": "a09", "update": "b09"}
        task._in_editor = MagicMock(return_value=True)
        task._in_profile = MagicMock(return_value=True)
        task._wait_for = MagicMock(return_value=True)
        task._wait_profile_identity = MagicMock(return_value=("访客#1234", "1234567890"))
        task._last_uid_samples = [{"scale": 2, "uid": "1234567890"}, {"scale": 3, "uid": "1234567890"}]
        task._open_editor = MagicMock(return_value=True)
        task._confirm_button = MagicMock(return_value=Box(700, 450, 40, 20, 0.99, "确认"))
        return task

    @staticmethod
    def profile():
        return {"identity": "访客#1234", "uid": "1234567890"}

    def test_today_only_is_default_and_can_be_disabled(self):
        task = self.task()
        task.config = {}
        self.assertEqual(task._selected_tabs(), ("today",))
        task.config[task.CFG_TODAY_ONLY] = True
        self.assertEqual(task._selected_tabs(), ("today",))
        task.config[task.CFG_TODAY_ONLY] = False
        self.assertEqual(task._selected_tabs(), ("today", "yesterday"))

    def test_run_never_selects_yesterday_when_today_only(self):
        for today_only, expected in ((True, ["today"]), (False, ["today", "yesterday"])):
            task = self.task()
            task._init_topmost_mixin()
            task.config = {task.CFG_TODAY_ONLY: today_only}
            task._load_remark_targets = MagicMock(return_value={"add": "a09", "update": "b09"})
            task._open_visitor = MagicMock(return_value=True)
            task._select_tab = MagicMock(return_value=True)
            task._scroll_top = MagicMock(return_value=True)
            task.screenshot = MagicMock()
            task.log_info = MagicMock()
            with (
                patch.object(VisitorExchangeRemarkTask, "screen_width", new_callable=PropertyMock, return_value=1280),
                patch.object(VisitorExchangeRemarkTask, "screen_height", new_callable=PropertyMock, return_value=720),
                patch("src.tasks.onetime.VisitorExchangeRemarkTask.Path"),
                patch("src.tasks.onetime.VisitorExchangeRemarkTask.range", return_value=[], create=True),
                self.assertRaises(VisitorTraversalError),
            ):
                task.run()
            self.assertEqual([call.args[0] for call in task._select_tab.call_args_list], expected)

    def test_empty_write_and_verify(self):
        task = self.task()
        task._read_editor = MagicMock(side_effect=["", "a09", "a09"])
        profile = self.profile()
        task._write_remark(profile, False)
        task.input_text.assert_called_once_with("a09")
        task.send_key_down.assert_called_once_with("ctrl")
        task.send_key_up.assert_called_once_with("ctrl")
        task._open_editor.assert_called_once_with("1234567890")
        self.assertEqual(
            (profile["old_remark"], profile["new_remark"], profile["remark_status"]), ("", "a09", "saved_verified")
        )

    def test_existing_z_is_not_upgraded_same_day(self):
        task = self.task()
        task._read_editor = MagicMock(return_value="a09")
        profile = self.profile()
        task._write_remark(profile, True)
        self.assertEqual(profile["remark_status"], "already_target")
        task.input_text.assert_not_called()

    def test_stale_blank_list_still_skips_today_target(self):
        task = self.task()
        task._read_editor = MagicMock(return_value="a09")
        profile = self.profile()
        task._write_remark(profile, False)
        self.assertEqual(profile["remark_status"], "already_target")
        task.input_text.assert_not_called()

    def test_menu_uid_retry_rechecks_before_open(self):
        task = self.task()
        result = {"uid": "234567890", "uid_ocr_samples": []}
        task.ocr = MagicMock(
            side_effect=[
                [Box(192, 345, 55, 19, 0.99, "修改备注"), Box(192, 377, 55, 19, 0.99, "移除好友")],
                [Box(295, 241, 87, 25, 0.99, "1234567890")],
                [],
                [Box(295, 241, 87, 25, 0.99, "1234567890")],
            ]
        )
        self.assertTrue(task._retry_editor_after_uid_mismatch(result, set(), "today"))
        self.assertEqual(result["uid"], "1234567890")
        task._open_editor.assert_called_once_with("1234567890")

    def test_existing_old_value_updates_to_y(self):
        task = self.task()
        task._read_editor = MagicMock(side_effect=["a08", "b09", "b09"])
        task._write_remark(self.profile(), True)
        task.input_text.assert_called_once_with("b09")

    def test_existing_y_and_empty_branch_skip(self):
        task = self.task()
        task._read_editor = MagicMock(return_value="b09")
        profile = self.profile()
        task._write_remark(profile, True)
        self.assertEqual(profile["remark_status"], "already_target")
        task._remark_targets["update"] = ""
        task._read_editor.return_value = "other"
        task._write_remark(profile, True)
        self.assertEqual(profile["remark_status"], "branch_disabled")
        task.input_text.assert_not_called()

    def test_failed_input_never_confirms(self):
        task = self.task()
        task._read_editor = MagicMock(side_effect=["", "wrong"])
        with self.assertRaises(VisitorTraversalError):
            task._write_remark(self.profile(), False)
        task._confirm_button.assert_not_called()
        self.assertEqual(task.click.call_count, 1)

    def test_post_save_name_ocr_may_fluctuate_when_uid_still_matches(self):
        task = self.task()
        task._wait_profile_identity.return_value = ("访客#12341", "1234567890")
        task._read_editor = MagicMock(side_effect=["", "a09", "a09"])
        profile = self.profile()
        task._write_remark(profile, False)
        self.assertEqual(profile["remark_status"], "saved_verified")
        task._open_editor.assert_called_once_with("1234567890")

    def test_save_must_be_reopened_and_verified(self):
        task = self.task()
        task._read_editor = MagicMock(side_effect=["", "a09", "wrong"])
        with self.assertRaises(VisitorTraversalError):
            task._write_remark(self.profile(), False)
        task._open_editor.assert_called_once()

    def test_unconfirmed_uid_stops_before_reopening(self):
        task = self.task()
        task._last_uid_samples = [{"scale": 2, "uid": "1234567890"}]
        task._read_editor = MagicMock(side_effect=["", "a09"])
        with self.assertRaises(VisitorTraversalError):
            task._write_remark(self.profile(), False)
        task._open_editor.assert_not_called()

    def test_confirm_requires_unique_exact_text_in_box(self):
        task = self.task()
        task.ocr = MagicMock(return_value=[Box(700, 450, 40, 20, 0.99, "确认")])
        self.assertEqual(VisitorExchangeRemarkTask._confirm_button(task).name, "确认")
        task.ocr.return_value = [Box(700, 450, 40, 20, 0.99, "确认删除")]
        self.assertIsNone(VisitorExchangeRemarkTask._confirm_button(task))
        task.ocr.return_value = [Box(700, 450, 40, 20, 0.99, "確認"), Box(760, 450, 40, 20, 0.99, "確認")]
        self.assertIsNone(VisitorExchangeRemarkTask._confirm_button(task))

    def test_nonvalid_never_opens_profile(self):
        for validity in ("invalid", "unknown"):
            task = self.task()
            task._detail = MagicMock(return_value=({"validity": validity}, {"top": 117}))
            task._collapse = MagicMock(return_value=True)
            task._profile_and_remark = MagicMock()
            identity = {"keys": ["访客#1234"], "has_remark": False}
            task.screenshot = MagicMock()
            result = task._process_visitor({"top": 117}, identity, "today", set())
            task._profile_and_remark.assert_not_called()
            self.assertEqual(result["validity"], validity)
            counts = {"valid": 0, "invalid": 0, "unknown": 0, "errors": 0}
            seen = set()
            self.assertEqual(account_remark_observation(counts, seen, {}, "today", result), "new")
            self.assertEqual(account_remark_observation(counts, seen, {}, "today", result), "duplicate")
            self.assertEqual(counts[validity], 1)

    def test_profile_uid_consensus_required_before_editor(self):
        task = self.task()
        task._find_row = MagicMock(return_value=({"top": 117}, {}))
        task._in_visitor = MagicMock(return_value=True)
        task._selected_tab = MagicMock(return_value="today")
        task.ocr = MagicMock(return_value=[Box(140, 165, 80, 20, 0.99, "查看个人名片")])
        task._last_uid_samples = [{"scale": 2, "uid": "1234567890"}]
        with self.assertRaises(VisitorTraversalError):
            task._profile_and_remark(["访客#1234"], set(), "today", False)
        task._open_editor.assert_not_called()
        task.input_text.assert_not_called()

    def test_waits_for_scrollbar_during_initial_loading(self):
        task = self.task()
        task._guard_visitor = MagicMock()
        with (
            patch.object(VisitorExchangeRemarkTask, "frame", new_callable=PropertyMock, return_value=object()),
            patch(
                "src.tasks.onetime.VisitorExchangeRemarkTask.visitor_scrollbar",
                side_effect=[None, None, {"at_top": True}],
            ),
            patch.object(VisitorExchangeAuditTask, "_scroll_top", return_value=True) as parent,
        ):
            self.assertTrue(task._scroll_top())
        self.assertEqual(task.sleep.call_count, 2)
        parent.assert_called_once()

    def test_run_starts_before_entry_guard(self):
        task = self.task()
        task._init_topmost_mixin()
        task._load_remark_targets = MagicMock(return_value={"add": "a09", "update": "b09"})
        task._open_visitor = MagicMock(return_value=False)
        task.screenshot = MagicMock()
        with (
            patch.object(VisitorExchangeRemarkTask, "screen_width", new_callable=PropertyMock, return_value=1280),
            patch.object(VisitorExchangeRemarkTask, "screen_height", new_callable=PropertyMock, return_value=720),
            patch("src.tasks.onetime.VisitorExchangeRemarkTask.Path"),
            self.assertRaisesRegex(RuntimeError, "F"),
        ):
            task.run()
        task._open_visitor.assert_called_once()

    def test_read_real_configuration_and_missing_file(self):
        task = self.task()
        with patch("src.tasks.onetime.VisitorExchangeRemarkTask.Path") as path:
            path.return_value.__truediv__.return_value.exists.return_value = False
            self.assertEqual(task._load_remark_targets(), {"add": "", "update": ""})
            config_file = path.return_value.__truediv__.return_value
            config_file.exists.return_value = True
            config_file.open = mock_open(read_data='{"未备注时写入的备注":"a09","已有备注时更新为":"b09"}')
            self.assertEqual(task._load_remark_targets(), {"add": "a09", "update": "b09"})


if __name__ == "__main__":
    unittest.main()

import unittest
from unittest.mock import Mock, call

import numpy as np
from ok import Box, TaskDisabledException

from src.core.base_mixin.game_flow_mixin import GameFlowMixin
from src.core.base_mixin.world_menu_mixin import _scene_template
from src.data.lang import get_lang_accessor


class LoginHarness(GameFlowMixin):
    def __init__(self, locale="zh_CN"):
        self.lang = get_lang_accessor(locale)
        self.frame = np.zeros((720, 1280, 3), np.uint8)
        self._logged_in = True
        self.now = 0
        self.ocr = Mock(return_value=[])
        self.click = Mock()
        self.next_frame = Mock()
        self.in_world = Mock(return_value=False)
        self.find_one = Mock(return_value=None)
        self.send_key = Mock()
        self.back = Mock()
        self.log_info = Mock()
        self.ensure_main = Mock()

    def active_time(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def paste(self, name, x, y):
        icon, mask = _scene_template(name)
        h, w = icon.shape[:2]
        crop = self.frame[y : y + h, x : x + w]
        if mask is None:
            crop[:] = icon
        else:
            crop[mask != 0] = icon[mask != 0]


def word(text, confidence=0.99):
    return Box(620, 464, 40, 24, confidence, text)


class TestInactiveLogoutRecovery(unittest.TestCase):
    def test_is_main_recovers_stale_session_and_consumes_frame(self):
        for locale, message, label in (
            ("zh_CN", "长时间没有操作自动登出", "确认"),
            ("zh_TW", "長時間沒有操作自動登出", "確認"),
            ("zh_CN", "与服务器重连失败", "确认"),
            ("zh_TW", "登入認證已失效", "確認"),
        ):
            with self.subTest(message=message):
                task = LoginHarness(locale)
                button = word(label)
                task.ocr.side_effect = [[word(message)], [button]]
                self.assertFalse(task.is_main(esc=True))
                self.assertFalse(task._logged_in)
                task.click.assert_called_once_with(button, down_time=0.1, after_sleep=1)
                task.back.assert_not_called()
                task.find_one.assert_not_called()

    def test_wrong_message_or_ambiguous_confirm_cannot_trigger_login(self):
        for messages, buttons in (
            ([word("是否确认登出")], [word("确认")]),
            ([word("长时间没有操作自动登出", 0.7)], [word("确认")]),
            ([word("长时间没有操作自动登出")], []),
            ([word("长时间没有操作自动登出")], [word("确认")] * 2),
        ):
            task = LoginHarness()
            task.ocr.side_effect = [messages, buttons]
            task._handle_login_scene()
            task.click.assert_not_called()

    def test_yellow_circle_requires_matching_dialog_and_background(self):
        for name in ("YellowConfirmButtonType1", "YellowConfirmButtonType1Hover"):
            task = LoginHarness()
            task.paste(name, 706, 470)
            message = [word("长时间没有操作自动登出")]
            task.ocr.side_effect = [message, [], [word("确认删除好友")], message, []]
            self.assertTrue(task._handle_login_scene())
            task.click.assert_not_called()
            task.frame[462:502, 540:740] = (0, 242, 255)
            task.paste(name, 706, 470)
            self.assertFalse(task._handle_login_scene())
            task.click.assert_not_called()
            self.assertTrue(task._handle_login_scene())
            task.click.assert_called_once()
            self.assertEqual(task.click.call_args.args[0].x, 706)

    def test_title_continue_and_announcement(self):
        for locale, label in (("zh_CN", "点击任意位置继续"), ("zh_TW", "按下任意位置繼續")):
            task = LoginHarness(locale)
            task.paste("LoginExit", 34, 601)
            task.paste("LoginAnnouncementClose", 1178, 59)
            task.ocr.side_effect = [[], [word("公告")]]
            self.assertTrue(task._handle_login_scene())
            task.click.assert_not_called()
            self.assertTrue(task._handle_login_scene())
            self.assertEqual(task.click.call_args.args[0].x, 1178)
            task.frame[59:87, 1178:1204] = 0
            button = word(label)
            task.ocr.side_effect = [[], [button]]
            self.assertTrue(task._handle_login_scene())
            self.assertIs(task.click.call_args.args[0], button)

    def test_loading_has_priority_and_does_not_send_input(self):
        task = LoginHarness()
        task.paste("LoadingIcon", 23, 44)
        self.assertFalse(task.is_main(esc=True))
        task.ocr.assert_not_called()
        task.click.assert_not_called()
        task.back.assert_not_called()

    def test_world_and_menu_are_distinct(self):
        for name, x in (("WorldMenu", 1170), ("RegionalDevelopmentButton", 185), ("RegionalDevelopmentButton1", 185)):
            task = LoginHarness()
            self.assertFalse(task._world_ready())
            task.paste(name, x, 20)
            self.assertEqual(task._jump_scene(), "world")
        task = LoginHarness("zh_TW")
        task.ocr.side_effect = [[], [], [word("探索等級")], [], [word("工業簡報")]]
        self.assertEqual(task._jump_scene(), "menu")

    def test_jump_runs_existing_main_recovery_across_logout_title_and_loading(self):
        task = LoginHarness()
        del task.ensure_main  # Exercise GameFlowMixin.ensure_main with a simulated clock and frames.
        task.check_resolution = task.info_set = Mock()
        task.tr = str
        scenes = iter(["logout"] * 3 + ["title", "loading"] + ["world"] * 5 + ["menu"] * 2)

        def next_frame():
            scene = next(scenes)
            task.frame.fill(0)
            task.in_world.return_value = scene == "world"
            if scene == "title":
                task.paste("LoginExit", 34, 601)
            if scene == "loading":
                task.paste("LoadingIcon", 23, 44)

            def ocr(*, box, log):
                labels = {
                    ("logout", 350): "长时间没有操作自动登出",
                    ("logout", 530): "确认",
                    ("title", 1030): "点击任意位置继续",
                    ("menu", 1030): "好友",
                }
                label = labels.get((scene, box.x))
                return [word(label)] if label else []

            task.ocr.side_effect = ocr

        def wait_until(condition, *, time_out, **kwargs):
            deadline = task.now + time_out
            while task.now < deadline:
                if condition():
                    return True
                task.sleep(0.25)
            return False

        task.next_frame.side_effect = next_frame
        task.wait_until = wait_until
        self.assertEqual(task.universal_jump(), "menu")
        self.assertEqual([c.args[0].name for c in task.click.call_args_list], ["确认", "点击任意位置继续"])
        task.send_key.assert_called_once_with("esc")
        task.back.assert_not_called()

    def test_jump_uses_remaining_budget_and_rechecks_destination(self):
        task = LoginHarness()
        task._jump_scene = Mock(side_effect=["logout", "logout", "loading", "world", "world", "menu", "menu"])
        self.assertEqual(task.universal_jump(), "menu")
        task.ensure_main.assert_called_once_with(esc=False, time_out=179.65)
        task.send_key.assert_called_once_with("esc")
        self.assertTrue(task._logged_in)

    def test_stable_target_only_and_bounded_backtracking(self):
        task = LoginHarness()
        task._jump_scene = Mock(side_effect=["menu", "page", "page", "menu", "menu", "world", "world"])
        self.assertEqual(task.universal_jump("world"), "world")
        self.assertEqual(task.send_key.call_args_list, [call("esc"), call("esc")])
        task = LoginHarness()
        task._jump_scene = Mock(return_value="page")
        with self.assertRaisesRegex(RuntimeError, "navigation limit"):
            task.universal_jump()
        self.assertEqual(task.send_key.call_count, 4)

    def test_expired_budget_cancellation_and_invalid_target(self):
        task = LoginHarness()
        with self.assertRaises(ValueError):
            task.universal_jump("other")
        task.next_frame.assert_not_called()
        task._jump_scene = Mock(return_value="loading")
        with self.assertRaisesRegex(RuntimeError, "timed out"):
            task.universal_jump(time_out=0.5)
        self.assertEqual(task.now, 0.5)
        task.next_frame.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            task.universal_jump()
        task.ensure_main.assert_not_called()
        task.send_key.assert_not_called()

    def test_browser_and_other_resolutions_keep_original_recovery(self):
        for browser in (True, False):
            task = LoginHarness()
            if browser:
                task.executor = Mock()
                task.executor.get_preferred_device.return_value = {"device": "browser"}
            else:
                task.frame = np.zeros((1080, 1920, 3), np.uint8)
            task.wait_login = Mock(return_value=True)
            self.assertTrue(task.is_main())
            task.wait_login.assert_called_once()
            with self.assertRaisesRegex(RuntimeError, "1280x720"):
                task.universal_jump()
            task.ocr.assert_not_called()
            task.click.assert_not_called()

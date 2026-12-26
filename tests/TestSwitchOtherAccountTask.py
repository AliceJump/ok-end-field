import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import BaseTask, TaskDisabledException

from src.tasks.onetime.SwitchOtherAccountTask import SwitchOtherAccountTask as Switch
from src.tasks.onetime.SwitchOtherAccountTask import WindowNotReady, accounts, other_row

A = "130****0001"
B = "131****0002"


def word(name, y, x=10, confidence=0.99):
    return SimpleNamespace(name=name, y=y, x=x, width=50, confidence=confidence)


def panel():
    return [word(A, 5), word(B, 85), word("最近", 5, 200), word("上次登录", 30), word("上次登入", 110)]


class TestAccountSelection(unittest.TestCase):
    def test_current_first(self):
        self.assertEqual(other_row(panel(), A)[0], B)

    def test_current_second(self):
        words = panel()
        words[2].y = 85
        self.assertEqual(other_row(list(reversed(words)), B)[0], A)

    def test_missing_or_duplicate_marker(self):
        for words in [[*panel(), word("最近", 85)], [b for b in panel() if b.name != "最近"]]:
            with self.assertRaises(RuntimeError):
                other_row(words, A)

    def test_wrong_selection(self):
        with self.assertRaises(RuntimeError):
            other_row(panel(), B)

    def test_wrong_count(self):
        for words in [panel()[1:], [*panel(), word("132****0003", 160)]]:
            with self.assertRaises(RuntimeError):
                other_row(words, A)

    def test_duplicate_or_unreliable_row(self):
        for bad in [word(A, 85), word(B, 85, confidence=0.8), word(B, 15), word("131***0002", 85)]:
            words = panel()
            words[1] = bad
            with self.assertRaises(RuntimeError):
                other_row(words, A)

    def test_requires_both_login_labels(self):
        with self.assertRaises(RuntimeError):
            other_row(panel()[:-1], A)

    def test_country_code_and_arrow(self):
        self.assertEqual(accounts([word("+86 130＊＊＊＊0001 ▼", 1)])[0][0], A)

    def test_split_same_row_only(self):
        self.assertEqual(accounts([word("130****", 1), word("0001", 2, 65)])[0][0], A)
        self.assertFalse(accounts([word("130****", 1), word("0001", 85, 65)]))
        self.assertFalse(accounts([word("130****", 1), word("0001", 1, 165)]))


class TestSwitchFlow(unittest.TestCase):
    def setUp(self):
        self.t = Mock(spec=Switch)
        self.t.tr.side_effect = lambda s: s
        self.t.active_time.side_effect = range(100)
        self.t._wait = lambda *args: Switch._wait(self.t, *args)
        # 用实际框架换算坐标，只记录最终的点击，不连接设备。
        screen = object.__new__(Switch)
        screen._executor = SimpleNamespace(
            method=SimpleNamespace(width=1280, height=720), device_manager=SimpleNamespace(supported_ratio=16 / 9)
        )
        screen.click = self.t.click
        self.t.box_of_screen = screen.box_of_screen
        self.t.click_relative = screen.click_relative

    def test_game_ocr_regions_match_720p_calibration(self):
        t = self.t
        t.screen_width, t.screen_height = 1280, 720
        t.ocr.return_value = []
        t.in_world.return_value = False
        with self.assertRaises(WindowNotReady):
            Switch._owner_uid(t)
        Switch._confirm(t, ("确认退出当前账号",))
        Switch._title_ready(t)
        Switch._logout_button(t)
        Switch._menu(t)
        Switch._world_ready(t)
        boxes = [call.kwargs["box"] for call in t.ocr.call_args_list]
        self.assertEqual(
            {(b.x, b.y, b.width, b.height) for b in boxes},
            {
                (60, 690, 118, 30),
                (69, 694, 94, 26),
                (45, 685, 150, 35),
                (300, 250, 680, 250),
                (1010, 310, 270, 115),
                (1150, 138, 86, 46),
                (1030, 125, 250, 330),
                (850, 0, 430, 90),
            },
        )

    def test_switch_clicks_match_720p_calibration(self):
        t = self._login_ready()
        t._menu.return_value = t._logout_button.return_value = True
        t._owner_uid.side_effect = ["0000009999", "0000001234", "0000001234"]
        t._confirm.side_effect = ["return", "logout"]
        t._selected.return_value = (A, "field", "login")
        t._pick.return_value = "login"
        t._enter_world.side_effect = lambda original: Switch._enter_world(t, original)
        self.assertEqual(Switch._switch(t), "1234")
        self.assertEqual(
            [c.args[:2] for c in t.click.call_args_list],
            [(86, 607), ("return",), (1249, 161), ("logout",), (1180, 376)],
        )

    def test_retry_only_transient_reads(self):
        fn = Mock(side_effect=[WindowNotReady(), None, True])
        self.assertTrue(self.t._wait("登录", fn))
        for error in [RuntimeError("mismatch"), TaskDisabledException()]:
            with self.assertRaises(type(error)):
                self.t._wait("登录", Mock(side_effect=error))

    def test_alternate_uid_crop_requires_three_matching_reads(self):
        t = self.t
        t.screen_width, t.screen_height = 1280, 720
        t.ocr.side_effect = [[]] * 5 + [[word("1234567890", 0)]] * 3
        self.assertEqual(Switch._owner_uid(t), "1234567890")
        self.assertEqual(t.ocr.call_count, 8)
        self.assertEqual(t.ocr.call_args.kwargs["box"].x, 69)

    def test_hud_template_and_ocr(self):
        t = self.t
        t.in_world.return_value = True
        self.assertTrue(Switch._world_ready(t))
        t.ocr.assert_not_called()
        t.in_world.return_value = False
        t.ocr.return_value = [word("ESC", 7, 1220)]
        self.assertTrue(Switch._world_ready(t))
        t.ocr.return_value = [word("ESC", 70, 1220)]
        self.assertFalse(Switch._world_ready(t))

    def test_unchanged_or_unstable_uid_is_not_success(self):
        t = self.t
        t._qt.return_value = None
        t._activate_game.return_value = True
        t._world_ready.return_value = True
        t.find_one.return_value = None
        for second in ("1234567890", "9876543210"):
            t._title_ready.side_effect = [True, False]
            t._owner_uid.side_effect = ["1234567890", second]
            with self.assertRaises(RuntimeError):
                Switch._enter_world(t, "1234567890" if second == "1234567890" else "5555555555")
        t.log_info.assert_not_called()

    def test_ui_hints_do_not_authorize_logout(self):
        t = self.t
        t.ocr.return_value = [word("好友", 200, confidence=0.80)]
        self.assertTrue(Switch._menu(t))
        t.ocr.return_value = [word("帳戶登出", 150, confidence=0.84)]
        self.assertFalse(Switch._logout_button(t))
        t.ocr.return_value[0].confidence = 0.85
        self.assertTrue(Switch._logout_button(t))

    def test_logout_requires_both_prompt_and_unique_button(self):
        t = self.t
        prompt = word("确认退出当前账号", 350, 510, 0.85)
        button = word("确认", 430, 750, 0.85)
        t.ocr.return_value = [prompt, button]
        for b in (prompt, button):
            b.confidence = 0.84
            self.assertIsNone(Switch._confirm(t, (prompt.name,)))
            b.confidence = 0.85
        self.assertIs(Switch._confirm(t, (prompt.name,)), button)
        t.ocr.return_value.append(word("确认", 430, 700))
        self.assertIsNone(Switch._confirm(t, (prompt.name,)))

    def test_selected_requires_reliable_account_and_login_in_same_frame(self):
        t = self.t
        row, button = word(A, 200, confidence=0.85), word("登入", 340, 520, 0.85)
        t._qt_words.return_value = [row, button]
        for b in (row, button):
            b.confidence = 0.84
            self.assertIsNone(Switch._selected(t))
            b.confidence = 0.85
        self.assertEqual(Switch._selected(t), (A, row, button))

    def test_missing_confirmation_times_out_before_confirm_click(self):
        t = self.t
        t._activate_game.return_value = t._menu.return_value = True
        t._owner_uid.return_value = "1234567890"
        t._confirm.side_effect = lambda prompts: Switch._confirm(t, prompts)
        t.ocr.return_value = [word("退出至登录界面", 330), word("确认", 430, 750, 0.84)]
        with self.assertRaisesRegex(RuntimeError, "退出至登录界面确认"):
            Switch._switch(t)
        t.click.assert_called_once()
        self.assertEqual(t.click.call_args.args[:2], (86, 607))
        self.assertEqual(t.click.call_args.kwargs["after_sleep"], 0.8)
        t._qt_click.assert_not_called()

    def test_timeout_names_step(self):
        with self.assertRaisesRegex(RuntimeError, "登录"):
            self.t._wait("登录", lambda: False, 3)

    def test_delayed_panel_and_readback(self):
        t = self.t
        t._qt.side_effect = [1, None]
        t._qt_words.side_effect = [[], panel()]
        t._selected.return_value = (B, None, "login")
        self.assertEqual(Switch._pick(t, A), "login")
        t._qt_click.assert_called_once()

    def test_incomplete_ocr_waits_for_one_reliable_frame(self):
        t = self.t
        weak_marker, weak_label, partial_label, ready = (panel() for _ in range(4))
        weak_marker[2].confidence = 0.84
        weak_label[3].confidence = 0.79
        partial_label[4].name = "上次登"
        ready[2].confidence, ready[3].confidence = 0.85, 0.80
        t._qt.side_effect = [1, None]
        t._qt_words.side_effect = [weak_marker, weak_label, partial_label, ready]
        t._selected.return_value = (B, None, "login")
        self.assertEqual(Switch._pick(t, A), "login")
        self.assertEqual(t._qt_words.call_count, 4)
        self.assertIs(t._qt_click.call_args.args[1], ready[1])
        t._qt_click.assert_called_once()

    def test_persistently_weak_marker_never_clicks(self):
        t = self.t
        words = panel()
        words[2].confidence = 0.84
        t._qt_words.return_value = words
        with self.assertRaisesRegex(RuntimeError, "最近标记"):
            Switch._pick(t, A)
        t._qt_click.assert_not_called()

    def test_conflict_stops_even_if_another_label_is_missing(self):
        duplicate, wrong, conflict = (panel()[:-1] for _ in range(3))
        duplicate[1].name = A
        wrong[2].y = 85
        conflict.append(word("最近", 85))
        for words in (duplicate, wrong, conflict):
            self.t._qt_words.reset_mock()
            self.t._qt_words.side_effect = [words, panel()]
            with self.assertRaises(RuntimeError):
                Switch._pick(self.t, A)
            self.t._qt_words.assert_called_once()
        self.t._qt_click.assert_not_called()

    def test_reject_wrong_readback(self):
        t = self.t
        t._qt.side_effect = [1, None]
        t._qt_words.return_value = panel()
        t._selected.return_value = (A, None, "login")
        with self.assertRaises(RuntimeError):
            Switch._pick(t, A)
        t._qt_click.assert_called_once()

    def test_unpause_resumes_task_but_defers_monitor_until_switch_finishes(self):
        task = object.__new__(Switch)
        task._init_topmost_mixin()
        task._task_pause_started_at = None
        task._active_time_paused_total = 0
        task.start_topmost_monitor = Mock()
        task._is_topmost_enabled = Mock(return_value=True)

        def switch():
            task.pause()
            task.unpause()
            self.assertTrue(task._topmost_paused)
            task.start_topmost_monitor.assert_not_called()
            return "done"

        task._switch = switch
        with patch.object(BaseTask, "pause"), patch.object(BaseTask, "unpause") as unpause:
            self.assertEqual(task.run(), "done")
            unpause.assert_called_once()
        self.assertFalse(task._switching)
        self.assertFalse(task._topmost_paused)
        task.start_topmost_monitor.assert_called_once()

    def test_monitor_restored_on_failure(self):
        task = object.__new__(Switch)
        task._init_topmost_mixin()
        task._is_topmost_enabled = Mock(return_value=True)
        task.start_topmost_monitor = Mock()
        for error in (RuntimeError("stop"), TaskDisabledException()):
            with self.subTest(error=type(error)):
                task.start_topmost_monitor.reset_mock()
                task._switch = Mock(side_effect=error)
                with self.assertRaises(type(error)):
                    task.run()
                self.assertFalse(task._switching)
                self.assertFalse(task._topmost_paused)
                task.start_topmost_monitor.assert_called_once()

    def _login_ready(self):
        t = self.t
        t._qt.return_value = None
        t._activate_game.return_value = True
        t._title_ready.side_effect = [True, False]
        t._world_ready.return_value = True
        t.find_one.return_value = None
        return t

    def test_low_confidence_uid_prevents_logout(self):
        t = self.t
        t._activate_game.return_value = True
        t.screen_width, t.screen_height = 1280, 720
        t.ocr.return_value = [word("1234567890", 700, confidence=0.84)]
        t._owner_uid.side_effect = lambda: Switch._owner_uid(t)
        with self.assertRaisesRegex(RuntimeError, "切换前 UID"):
            Switch._switch(t)
        t.back.assert_not_called()
        t.click.assert_not_called()
        t._qt_click.assert_not_called()

    def test_uid_recheck_retries_reads_only(self):
        t = self._login_ready()
        t._owner_uid.side_effect = ["1234567890", WindowNotReady(), "1234567890"]
        self.assertEqual(Switch._enter_world(t, "0000009999"), "7890")
        self.assertEqual(t._owner_uid.call_count, 3)
        t.click.assert_called_once()
        self.assertEqual(t.click.call_args.args[:2], (1180, 376))
        self.assertEqual(t.click.call_args.kwargs["after_sleep"], 4)
        self.assertEqual(t.click.call_args.kwargs["down_time"], 0.01)
        t._qt_click.assert_not_called()

    def test_uid_recheck_is_bounded(self):
        t = self._login_ready()
        t._owner_uid.side_effect = ["1234567890", *([WindowNotReady()] * 10)]
        with self.assertRaisesRegex(RuntimeError, "UID 复核"):
            Switch._enter_world(t, "0000009999")
        t.click.assert_called_once()
        t.log_info.assert_not_called()

    def test_uid_recheck_propagates_cancellation(self):
        t = self._login_ready()
        t._owner_uid.side_effect = ["1234567890", TaskDisabledException()]
        with self.assertRaises(TaskDisabledException):
            Switch._enter_world(t, "0000009999")
        t.log_info.assert_not_called()

    def test_title_retry_and_close_only(self):
        t = self.t
        t._qt.return_value = None
        t._activate_game.return_value = True
        t._title_ready.side_effect = [True, True, False]
        t._world_ready.return_value = True
        t.find_one.side_effect = ["close", "claim", None]
        t._owner_uid.return_value = "0000001234"
        self.assertEqual(Switch._enter_world(t, "0000009999"), "1234")
        self.assertEqual([c.args[:2] for c in t.click.call_args_list], [(1180, 376), (1180, 376), ("close",)])

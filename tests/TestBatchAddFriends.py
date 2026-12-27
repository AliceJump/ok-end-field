"""批量添加好友离线回归。名片模式对照 MaaEnd v3.7.0 的 rejectedrows_test.go 和三个流程文件。"""

import unittest
from unittest.mock import Mock, call, patch

import numpy as np
from ok import Box

from src.core.config_migration import apply_value_migrations, collect_config_migrations
from src.data.lang import get_lang_accessor
from src.tasks.onetime.BatchAddFriendsProfile import (
    PROFILE_VALLEY_OFFSET,
    TPL_ADD,
    TPL_CLOSE,
    TPL_MORE,
    TPL_SELECTED,
    TPL_VALLEY,
    _positive_count,
)
from src.tasks.onetime.BatchAddFriendsTask import BatchAddFriendsTask


class _OfflineTask(BatchAddFriendsTask):
    screen_width = 1280
    screen_height = 720

    def __init__(self):
        self.config = {self.CFG_FAST_MODE: False}
        self.lang = get_lang_accessor("zh_CN")
        self._template_cache = {}
        self.tr = str
        for name in (
            "click",
            "click_box",
            "sleep",
            "send_key_down",
            "send_key_up",
            "log_info",
            "log_warning",
            "log_error",
        ):
            setattr(self, name, Mock())
        self.active_time = Mock(return_value=0)
        self.next_frame = Mock()
        self.ensure_main = Mock(side_effect=AssertionError("unexpected recovery"))
        self.exit_is_set = Mock(return_value=False)
        self._stable = Mock(return_value=True)
        self.ocr = Mock(return_value=[])
        self.find_template = Mock(return_value=None)
        self._profile_template = Mock(return_value=None)
        self._loading = Mock(return_value=False)

    def wait_until(self, condition, **kwargs):
        for _ in range(3):
            if result := condition():
                return result
        return None


class TestBatchAddFriends(unittest.TestCase):
    def setUp(self):
        self.t = _OfflineTask()

    def test_entry_failure_does_not_dump_frame_or_read_screen_text(self):
        t = self.t
        t.config[t.CFG_FAST_MODE] = True
        t.on_add_page = Mock(return_value=False)
        t.on_friend_page = Mock(return_value=False)
        t.wait_ui_stable = Mock()
        t.ensure_main = Mock()
        t.enter_friend_add_page = Mock(return_value=True)
        t._dispatch_add = Mock()
        with (
            patch.object(_OfflineTask, "frame", np.zeros((2, 2, 3), dtype=np.uint8)),
            patch("cv2.imwrite") as write_image,
            patch("os.makedirs") as make_directory,
        ):
            BatchAddFriendsTask.run.__wrapped__(t)
        make_directory.assert_not_called()
        write_image.assert_not_called()
        t.ocr.assert_not_called()
        t.log_warning.assert_not_called()
        t.ensure_main.assert_called_once_with(time_out=60)
        t._dispatch_add.assert_called_once()

    def test_profile_entry_does_not_use_legacy_navigation(self):
        t = self.t
        t.on_add_page = Mock(side_effect=AssertionError("legacy entry"))
        t._profile_template.side_effect = lambda roi, name: (691, 25) if name == TPL_SELECTED else None
        t.add_strangers_by_profile = Mock()
        BatchAddFriendsTask.run.__wrapped__(t)
        t.add_strangers_by_profile.assert_called_once()
        t.click.assert_not_called()
        t.ensure_main.assert_not_called()

    def test_unselected_tab_requires_selected_after_click(self):
        t = self.t
        t._profile_template.side_effect = lambda roi, name: (690, 20) if name == TPL_ADD else None
        self.assertFalse(t._enter_profile_list())
        t.click.assert_called_once_with(690, 20, after_sleep=0.2)
        t.ensure_main.assert_not_called()

    def test_world_menu_friend_click_uses_top_edge_minus_15(self):
        t = self.t
        t._profile_template.side_effect = [None, None, (1235, 40), (1235, 40), (691, 24)]
        t.ocr.return_value = [Box(950, 230, 48, 20)]
        t.find_template.return_value = (692, 25)
        self.assertTrue(t._enter_profile_list())
        t.click.assert_any_call(974, 215, after_sleep=0)
        t.send_key_up.assert_called_once_with("alt")

    def test_repeat_menu_click_only_after_six_seconds(self):
        t = self.t
        t.active_time.side_effect = [0, 0, 6, 6, 6, 12, 12, 12, 18]
        t._in_menu_list = Mock(return_value=False)
        self.assertFalse(t._open_profile_world_menu((1235, 40)))
        self.assertEqual(t.click.call_count, 3)
        self.assertEqual(t.send_key_up.call_count, 3)

    def test_loading_needs_both_icon_and_text(self):
        t = self.t
        t._profile_template.return_value = (538, 624, 203, 44)
        self.assertFalse(BatchAddFriendsTask._loading(t))
        t.ocr.return_value = [Box(0, 0, 1, 1)]
        self.assertTrue(BatchAddFriendsTask._loading(t))
        box = t.ocr.call_args.kwargs["box"]
        self.assertEqual((box.x, box.y, box.width, box.height), (474, 664, 330, 30))
        t._profile_template.return_value = None
        self.assertFalse(BatchAddFriendsTask._loading(t))

    def test_no_scan_during_loading(self):
        t = self.t
        t._loading.side_effect = [True, True, False]
        probe = Mock(return_value="sent")
        self.assertEqual(t._observe(probe), "sent")
        probe.assert_called_once()

    def test_pick_next_row_by_index(self):
        t = self.t
        t.ocr.return_value = [Box(0, y, 1, 1) for y in (300, 100, 200)]
        for n in range(4):
            with self.subTest(rejected=n):
                expected = (n, 100 * (n + 1)) if n < 3 else None
                self.assertEqual(t._pick_profile_row(set(range(n))), expected)

    def test_rejected_index_ignores_y_drift(self):
        self.t.ocr.return_value = [Box(0, 110, 1, 1), Box(0, 210, 1, 1)]
        self.assertEqual(self.t._pick_profile_row({0}), (1, 210))

    def test_avatar_box_and_menu_not_found(self):
        t = self.t
        t.ocr.return_value = [Box(120, 300, 60, 20)]
        _, center = t._pick_profile_row(set())
        t.ocr.return_value = []
        self.assertEqual(t._judge_profile(center), "reject")
        t.click.assert_called_once_with(89, 310, after_sleep=0)
        t.click_box.assert_not_called()

    def test_fourth_empty_refresh_ends(self):
        t = self.t
        button = Box(1100, 650, 40, 20)
        t._profile_text = Mock(return_value=button)
        self.assertEqual(t.add_strangers_by_profile(), 0)
        self.assertEqual(t.click_box.call_count, 4)
        self.assertEqual(t._stable.call_args_list, [call(0.8, button)] * 4)

    def test_reset_empty_counter_and_blacklist(self):
        t = self.t
        t.config[t.CFG_MAX_ATTEMPTS] = 2
        button = Box(1100, 650, 40, 20)
        steps = iter(["refresh"] * 3 + ["row"] + ["refresh"] * 3 + ["row"])
        seen = []

        def scan(rejected):
            seen.append(set(rejected))
            action = next(steps)
            return action, (0, 200) if action == "row" else button

        t._profile_scan = scan
        t.close_profile = Mock(return_value=True)
        t._judge_profile = Mock(side_effect=["reject", "sent"])
        self.assertEqual(t.add_strangers_by_profile(), 1)
        self.assertEqual(seen[4], {0})
        self.assertFalse(seen[-1])

    def test_rejects_do_not_carry_across_runs(self):
        t = self.t
        t.config[t.CFG_MAX_ATTEMPTS] = 1
        t.ocr.return_value = [Box(0, 100, 1, 1)]
        t.close_profile = Mock(return_value=True)
        t._judge_profile = Mock(side_effect=["reject", "sent"])
        self.assertEqual(t.add_strangers_by_profile(), 0)
        self.assertEqual(t.add_strangers_by_profile(), 1)

    def test_success_rescans_current_first_button(self):
        t = self.t
        t.config[t.CFG_MAX_COUNT] = 2
        t.ocr.side_effect = [[Box(0, 100, 1, 1)], [Box(0, 300, 1, 1)]]
        t.close_profile = Mock(return_value=True)
        t._judge_profile = Mock(return_value="sent")
        self.assertEqual(t.add_strangers_by_profile(), 2)
        self.assertEqual(t._judge_profile.call_args_list, [call(100), call(300)])

    def test_default_limits(self):
        for value in (None, -1, 0, "0", ""):
            self.assertEqual(_positive_count(value, 20), 20)
            self.assertEqual(_positive_count(value, 30), 30)
        self.assertEqual(_positive_count("5", 30), 5)

    def test_switches_off_do_not_read_numbers(self):
        self.assertTrue(self.t.profile_matches_filters())
        self.t.ocr.assert_not_called()
        self.t._profile_template.assert_not_called()

    def test_independent_zero_and_missing_levels(self):
        t = self.t
        for switch, lo, hi in t.PROFILE_LEVEL_FILTERS:
            for value, expected in ((None, False), (1, False), (0, True)):
                with self.subTest(switch=switch, value=value):
                    t.config = {switch: True, lo: 0, hi: 0}
                    t._read_number = Mock(return_value=value)
                    t._read_level_near_icon = Mock(return_value=value)
                    self.assertEqual(t.profile_matches_filters(), expected)

    def test_enabled_default_range_requires_region_icon(self):
        self.t.config.update({self.t.CFG_VALLEY_LIMIT: True, self.t.CFG_VALLEY_MAX: 99})
        self.assertFalse(self.t.profile_matches_filters())
        self.t.ocr.assert_not_called()

    def test_war_echo_is_independent(self):
        self.t.config[self.t.CFG_REQUIRE_WAR_ECHO] = True
        self.assertFalse(self.t.profile_matches_filters())
        self.t._profile_template.return_value = (325, 123)
        self.assertTrue(self.t.profile_matches_filters())

    def test_existing_nondefault_filters_migrated_once(self):
        t = self.t
        _, migrations = collect_config_migrations(BatchAddFriendsTask)
        settings = {t.CFG_AUTHORITY_MIN: 20, t.CFG_VALLEY_MAX: 0, t.CFG_WULING_MAX: 99}
        apply_value_migrations(settings, migrations)
        self.assertTrue(settings[t.CFG_AUTHORITY_LIMIT])
        self.assertTrue(settings[t.CFG_VALLEY_LIMIT])
        self.assertNotIn(t.CFG_WULING_LIMIT, settings)
        settings[t.CFG_AUTHORITY_LIMIT] = False
        self.assertFalse(apply_value_migrations(settings, migrations)[1])
        self.assertFalse(settings[t.CFG_AUTHORITY_LIMIT])
        self.assertEqual(apply_value_migrations({}, migrations), ({}, False))

    def test_icon_is_not_rescaled_twice(self):
        t = self.t
        t.screen_width, t.screen_height = 2560, 1440
        t._profile_template.return_value = (320, 1040, 82, 52)
        t._read_number = Mock(return_value=12)
        self.assertEqual(t._read_level_near_icon(TPL_VALLEY, PROFILE_VALLEY_OFFSET), 12)
        b = t._read_number.call_args.args[0]
        self.assertEqual((b.x, b.y, b.width, b.height), (498, 1002, 82, 72))

    def test_close_needs_profile_and_close_icon(self):
        t = self.t
        t._profile_template.side_effect = lambda roi, name, **kwargs: (1230, 10, 30, 30) if name == TPL_CLOSE else None
        self.assertFalse(t.close_profile())
        t.click_box.assert_not_called()
        t._profile_template.side_effect = lambda roi, name, **kwargs: (
            (1230, 10, 30, 30) if name in (TPL_CLOSE, TPL_MORE) else None
        )
        self.assertFalse(t.close_profile(fallback=True))
        t.click_box.assert_not_called()
        t.click_box.side_effect = lambda *args, **kwargs: setattr(t._profile_template, "side_effect", None)
        t._add_selected = Mock(return_value=True)
        self.assertTrue(t.close_profile())
        t.click_box.assert_called_once()

    def test_close_waits_for_list_without_profile_markers(self):
        for fallback in (False, True):
            for selected, authority, more, expected in (
                (True, True, False, False),
                (True, False, True, False),
                (False, False, False, False),
                (True, False, False, True),
            ):
                with self.subTest(fallback=fallback, selected=selected, authority=authority, more=more):
                    t = _OfflineTask()
                    t._profile_close_target = Mock(return_value=(1230, 10, 30, 30))
                    t._profile_ready = Mock(return_value=authority)
                    t._profile_template.return_value = more
                    t._add_selected = Mock(return_value=selected)
                    self.assertEqual(t.close_profile(fallback=fallback), expected)
                    t.click_box.assert_called_once()

    def test_delayed_return_to_list(self):
        t = self.t
        t._profile_ready = Mock(side_effect=[True, False])
        t._add_selected = Mock(return_value=True)
        self.assertTrue(t.close_profile(point=(1230, 10, 30, 30)))
        self.assertEqual(t._profile_ready.call_count, 2)
        t.click_box.assert_called_once()

    def test_residual_menu_failure_stops_before_scan(self):
        for visible, stable in ((False, True), (True, False), (True, True)):
            with self.subTest(visible=visible, stable=stable):
                t = _OfflineTask()
                t._enter_profile_list = Mock(return_value=True)
                menu = Box(10, 20, 40, 30)
                t._profile_menu_item = Mock(side_effect=[menu] + [menu if visible else None] * 3)
                t._stable.return_value = stable
                t.close_profile = Mock(return_value=False)
                t.add_strangers_by_profile = Mock()
                t.run_profile()
                t.add_strangers_by_profile.assert_not_called()
                self.assertEqual(t.close_profile.call_count, int(visible and stable))
                t.log_warning.assert_called_once()

    def test_residual_menu_never_applies(self):
        t = self.t
        t._profile_menu_item = Mock(return_value=Box(1, 1, 40, 20))
        t.close_profile = Mock(return_value=True)
        t._clear_profile_menu()
        t.click_box.assert_called_once()
        t.close_profile.assert_called_once()

    def _open(self):
        t = _OfflineTask()
        t._profile_menu_item = Mock(return_value=Box(1, 1, 40, 20))
        t._profile_opened = Mock(return_value=True)
        t._profile_button = Mock(return_value=Box(900, 620, 40, 20))
        t.close_profile = Mock(return_value=True)
        return t

    def test_unconfirmed_request_closes_and_skips_row(self):
        t = self._open()
        t.ocr.return_value = [Box(1100, y, 60, 20) for y in (100, 200)]
        t._request_status = Mock(side_effect=[None, None, None, "sent"])
        t.config[t.CFG_MAX_COUNT] = 1
        self.assertEqual(t.add_strangers_by_profile(), 1)
        self.assertEqual(t.click.call_args_list, [call(89, 110, after_sleep=0), call(89, 210, after_sleep=0)])
        self.assertEqual(t.close_profile.call_count, 2)

    def test_close_failure_stops_without_changing_request_result(self):
        for status, expected in (("sent", 1), (None, 0)):
            with self.subTest(status=status):
                t = self._open()
                t._request_status = Mock(return_value=status)
                t.close_profile.return_value = False
                t._profile_scan = Mock(side_effect=[("row", (0, 200))])
                self.assertEqual(t.add_strangers_by_profile(), expected)
                t._profile_scan.assert_called_once()
                t.close_profile.assert_called_once()
                t.log_warning.assert_called_once()
                t.log_info.assert_called_with(f"名片筛选结束，共确认 {expected} 个好友申请，判定 1 人")

    def test_open_timeout_without_close_target_never_rescans(self):
        t = self._open()
        t._profile_opened.return_value = False
        t._profile_scan = Mock(side_effect=[("row", (0, 200))])
        t.config[t.CFG_MAX_ATTEMPTS] = 1
        self.assertEqual(t.add_strangers_by_profile(), 0)
        t.click.assert_called_once_with(89, 200, after_sleep=0)
        t.click_box.assert_called_once()
        t.close_profile.assert_not_called()
        t.log_warning.assert_called_once()

    def test_full_ends_without_close(self):
        t = self._open()
        t._request_status = Mock(return_value="full")
        self.assertEqual(t._judge_profile(200), "full")
        t.close_profile.assert_not_called()

    def test_missing_authority_cannot_qualify(self):
        t = self.t
        t._profile_button = Mock(return_value=Box(900, 620, 40, 20))
        self.assertFalse(t._profile_opened())
        t._profile_ready = Mock(return_value=True)
        self.assertTrue(t._profile_opened())
        t._profile_button.return_value = None
        self.assertFalse(t._profile_opened())

    def test_open_timeout_rejects_only_after_confirmed_close(self):
        t = self._open()
        t._profile_opened.return_value = False
        t._profile_close_target = Mock(return_value=(1230, 10, 30, 30))
        self.assertEqual(t._judge_profile(200), "reject")
        t.click_box.assert_called_once()
        t.close_profile.assert_called_once()
        t.close_profile.return_value = False
        self.assertEqual(t._judge_profile(200), "stop")
        t._profile_close_target.return_value = None
        self.assertEqual(t._judge_profile(200), "stop")
        self.assertEqual(t.close_profile.call_count, 2)

    def test_card_opened_timeout_uses_fallback_close(self):
        t = self._open()
        t._profile_decision = Mock(return_value=None)
        self.assertEqual(t._judge_profile(200), "reject")
        t.close_profile.assert_called_once_with(fallback=True)
        t.click_box.assert_called_once()

    def test_button_disappears_after_qualification(self):
        t = self._open()
        t._profile_button.return_value = None
        self.assertEqual(t._judge_profile(200), "stop")
        t.click_box.assert_called_once()
        t.close_profile.assert_not_called()

    def test_freezes_compare_only_target(self):
        t = self.t
        t.active_time = Mock(side_effect=[0, 0.8, 1.6])
        before = np.arange(48, dtype=np.uint8).reshape(4, 4, 3)
        after = 255 - before
        changed_elsewhere = after.copy()
        changed_elsewhere[2:, 2:] = 0
        t.next_frame = Mock(side_effect=[before, after, changed_elsewhere])
        self.assertTrue(BatchAddFriendsTask._stable(t, 0.8, Box(0, 0, 2, 2)))
        self.assertEqual(t.sleep.call_args_list, [call(0.8), call(0.8)])

    def test_maaend_chinese_patterns(self):
        for locale in ("zh_CN", "zh_TW"):
            lang = get_lang_accessor(locale).friend_mixin
            for pattern, cn, tw in (
                (lang.profile_refresh, "换一批", "換一批"),
                (lang.profile_request, "申请好友", "申請好友"),
                (lang.view_profile, "查看个人名片", "查看個人名片"),
                (lang.request_sent, "已发送好友申请", "已傳送好友申請"),
                (lang.network_loading, "正在连接到终末地网络", "正在連線到終末地網路"),
                (lang.profile_full, "你的好友列表已满，无法再发送申请", "你的好友列表已滿，無法再傳送申請"),
            ):
                self.assertRegex(cn, pattern)
                self.assertRegex(tw, pattern)
            self.assertNotRegex("好友列表已满", lang.profile_full)

import unittest
import unittest.mock
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok import Box

from src.core.BattleConfig import KEY_COMBAT_720P
from src.data.FeatureList import FeatureList as fL
from src.tasks.mixin.battle_mixin import BattleMixin
from src.tasks.onetime.ActivityBattleTask import ActivityBattleTask
from src.tasks.onetime.BaiQuArenaTask import BaiQuArenaTask, arena_cards, arena_over_ten
from src.tasks.onetime.WarEchoTask import WarEchoTask


def card_frame(count=0, over_ten=False, size=(1920, 1080)):
    # 内存构造牌头、数字和警告条，只验证颜色判定；不依赖截图文件。
    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
    for index in range(count):
        left = 160 + index * 277
        frame[250:320, left : left + 170] = 240
        frame[260:295, left + 20 : left + 35] = 40
    if over_ten:
        frame[860:895, 1300:1580] = (30, 50, 240)
    return cv2.resize(frame, size)


class TestBaiQuArenaTask(unittest.TestCase):
    def test_card_headers_and_warning_at_multiple_sizes(self):
        for size in ((1920, 1080), (1280, 720), (2560, 1440)):
            for count in range(6):
                for over_ten in (False, True):
                    with self.subTest(size=size, count=count, over_ten=over_ten):
                        frame = card_frame(count, over_ten, size)
                        self.assertEqual(arena_cards(frame), count)
                        self.assertEqual(arena_over_ten(frame), over_ten)

    def test_dialog_white_background_is_not_a_full_hand(self):
        frame = card_frame(5)
        frame[200:350] = 240
        self.assertEqual(arena_cards(frame), 0)

    def test_red_outside_warning_region_does_not_stop_drawing(self):
        frame = card_frame(3)
        frame[:200] = (0, 0, 255)
        frame[950:] = (0, 0, 255)
        self.assertFalse(arena_over_ten(frame))

    def test_draws_once_then_stops_when_power_exceeds_ten(self):
        task = Mock()
        task.frame = card_frame(3)
        task._draw_page.return_value = True

        def flip(condition, **kwargs):
            task.frame = card_frame(4, over_ten=True)
            self.assertTrue(condition())
            self.assertGreater(kwargs["settle_time"], 0)
            return True

        task.wait_until.side_effect = flip
        BaiQuArenaTask._draw_cards(task)
        task.click_relative.assert_called_once_with(0.95, 0.76)
        task._click_transition.assert_called_once_with(task._challenge_button, {"team"})

    def test_resuming_over_ten_does_not_draw_an_extra_card(self):
        task = Mock(frame=card_frame(4, over_ten=True))
        task._draw_page.return_value = True
        BaiQuArenaTask._draw_cards(task)
        task.click_relative.assert_not_called()
        task._click_transition.assert_called_once_with(task._challenge_button, {"team"})

    def test_full_hand_below_threshold_starts_challenge(self):
        task = Mock(frame=card_frame(5))
        task._draw_page.return_value = True
        BaiQuArenaTask._draw_cards(task)
        task.click_relative.assert_not_called()
        task._click_transition.assert_called_once_with(task._challenge_button, {"team"})

    def test_missing_card_change_stops_without_retry_or_start(self):
        task = Mock(frame=card_frame(2))
        task._draw_page.return_value = True
        task.wait_until.return_value = False
        with self.assertRaisesRegex(RuntimeError, "牌面变化"):
            BaiQuArenaTask._draw_cards(task)
        task.click_relative.assert_called_once()
        task._click_transition.assert_not_called()

    def test_unknown_draw_page_never_clicks(self):
        task = Mock()
        task._draw_page.return_value = False
        with self.assertRaises(RuntimeError):
            BaiQuArenaTask._draw_cards(task)
        task.click_relative.assert_not_called()

    def test_button_pages_do_not_require_ocr(self):
        for state, detector in (
            ("next", "_next_round_button"),
            ("final", "_leave_button"),
            ("team", "_team_button"),
            ("mechanics", "_find_battle_dialog_close"),
        ):
            with self.subTest(state=state):
                task = Mock()
                for name in (
                    "_next_round_button",
                    "_leave_button",
                    "_team_button",
                    "_find_battle_dialog_close",
                    "_draw_page",
                ):
                    getattr(task, name).return_value = None
                getattr(task, detector).return_value = object()
                self.assertEqual(BaiQuArenaTask._state(task), state)
                task.ocr.assert_not_called()

    def test_battle_space_uses_template_without_round_ocr(self):
        task = Mock()
        for name in ("_next_round_button", "_leave_button", "_draw_page", "_team_button", "_find_battle_dialog_close"):
            getattr(task, name).return_value = None
        task.get_battle_config.return_value = False
        task.find_one.return_value = object()
        self.assertEqual(BaiQuArenaTask._state(task), "space")
        task.find_one.assert_called_once_with(fL.battle_space_left)
        task.ocr.assert_not_called()

    def test_720p_space_state_probes_once_without_legacy_template(self):
        for hit in (True, False):
            with self.subTest(hit=hit), patch("src.combat_720p.combat.in_space", return_value=hit) as probe:
                task = Mock()
                for name in (
                    "_next_round_button",
                    "_leave_button",
                    "_draw_page",
                    "_team_button",
                    "_find_battle_dialog_close",
                ):
                    getattr(task, name).return_value = None
                task.get_battle_config.return_value = True
                task.is_main.return_value = True
                self.assertEqual(BaiQuArenaTask._state(task), "space" if hit else None)
                task.get_battle_config.assert_called_once_with(KEY_COMBAT_720P, False)
                probe.assert_called_once_with(task)
                task.find_one.assert_not_called()
                task.wait_battle_space.assert_not_called()

    def test_lower_activity_entry_is_kept_but_body_and_web_text_are_rejected(self):
        for width, height in ((1280, 720), (1920, 1080), (2560, 1440)):
            with self.subTest(size=(width, height)):
                task = Mock(frame=np.zeros((height, width, 3), dtype=np.uint8))
                task.box.left = Box(0, 0, width // 2, height)
                task._activity_box.side_effect = lambda task=task: BaiQuArenaTask._activity_box(task)
                lower_entry = Mock(x=width * 0.05, y=height * 0.82)
                description = Mock(x=width * 0.43, y=height * 0.76)
                web_text = Mock(x=width * 0.146, y=height * 0.31)
                task.ocr.return_value = [description, web_text, lower_entry]
                self.assertEqual(BaiQuArenaTask._activity_page(task), [lower_entry])
                region = task.ocr.call_args.kwargs["box"]
                self.assertEqual((region.x, region.width), (0, width // 2))
                self.assertLess(region.y, lower_entry.y)
                self.assertGreater(region.y + region.height, lower_entry.y)

    def test_start_button_requires_draw_page_and_enabled_background(self):
        for draw_page in (False, True):
            for background in (140, 255):
                with self.subTest(draw_page=draw_page, background=background):
                    frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
                    if draw_page:
                        frame[790:850, 1650:1750] = (240, 190, 80)
                    frame[950:1025, 1440:1870] = background
                    task = Mock(frame=frame)
                    task._draw_page.side_effect = lambda task=task: BaiQuArenaTask._draw_page(task)
                    button = BaiQuArenaTask._challenge_button(task)
                    self.assertEqual(button is not None, draw_page and background == 255)
                    task.ocr.assert_not_called()

    def test_full_hand_with_disabled_draw_button_remains_draw_page(self):
        frame = card_frame(5)
        frame[800:850, 1650:1750] = (212, 208, 193)
        frame[950:1025, 1440:1870] = 255
        task = Mock(frame=frame)
        self.assertTrue(BaiQuArenaTask._draw_page(task))
        task._draw_page.side_effect = lambda: BaiQuArenaTask._draw_page(task)
        self.assertIsNotNone(BaiQuArenaTask._challenge_button(task))
        frame[950:1025, 1440:1870] = 140
        self.assertFalse(BaiQuArenaTask._draw_page(task))

    def test_transition_does_not_repeat_click_when_source_disappears(self):
        task = Mock()
        task._click_until_transition.side_effect = lambda *args: BaiQuArenaTask._click_until_transition(task, *args)
        task._wait_state.return_value = None
        locate = Mock(side_effect=[object(), None])
        with self.assertRaises(RuntimeError):
            BaiQuArenaTask._click_transition(task, locate, {"draw"})
        task.click_box.assert_called_once()

    def test_failed_transition_has_bounded_retries(self):
        task = Mock()
        task._click_until_transition.side_effect = lambda *args: BaiQuArenaTask._click_until_transition(task, *args)
        task._wait_state.return_value = None
        with self.assertRaises(RuntimeError):
            BaiQuArenaTask._click_transition(task, Mock(return_value=object()), {"draw"})
        self.assertEqual(task.click_box.call_count, 3)

    def test_transition_allows_loading_after_source_disappears(self):
        task = Mock()
        task._click_until_transition.side_effect = lambda *args: BaiQuArenaTask._click_until_transition(task, *args)
        task._wait_state.side_effect = [None, "activity"]
        locate = Mock(side_effect=[object(), None])
        self.assertEqual(BaiQuArenaTask._click_transition(task, locate, {"activity"}), "activity")
        task.click_box.assert_called_once()
        self.assertEqual([call.args[1] for call in task._wait_state.call_args_list], [3, 15])

    def test_last_click_allows_loading_after_source_disappears(self):
        task = Mock()
        task._click_until_transition.side_effect = lambda *args: BaiQuArenaTask._click_until_transition(task, *args)
        task._wait_state.side_effect = [None, None, None, "activity"]
        locate = Mock(side_effect=[object(), object(), object(), None])
        self.assertEqual(BaiQuArenaTask._click_transition(task, locate, {"activity"}, timeout=60), "activity")
        self.assertEqual(task.click_box.call_count, 3)
        self.assertEqual([call.args[1] for call in task._wait_state.call_args_list], [3, 3, 3, 60])

    def test_last_click_waits_even_if_source_is_still_visible(self):
        task = Mock()
        task._click_until_transition.side_effect = lambda *args: BaiQuArenaTask._click_until_transition(task, *args)
        task._wait_state.side_effect = [None, None, None, "activity"]
        locate = Mock(return_value=object())
        self.assertEqual(BaiQuArenaTask._click_transition(task, locate, {"activity"}, timeout=60), "activity")
        self.assertEqual(task.click_box.call_count, 3)
        self.assertEqual([call.args[1] for call in task._wait_state.call_args_list], [3, 3, 3, 60])

    def test_both_settlements_bypass_generic_combat_wait(self):
        for next_round, final in ((True, False), (False, True)):
            task = Mock()
            task._next_round_button.return_value = next_round
            task._leave_button.return_value = final
            with patch.object(BattleMixin, "is_battle_settlement") as generic:
                self.assertTrue(BaiQuArenaTask.is_battle_settlement(task))
                generic.assert_not_called()

    def test_light_search_uses_yingtuo_forward_steps(self):
        task = Mock()
        task.start_touch_challenge.side_effect = lambda: BattleMixin.start_touch_challenge(task)
        task._find_battle_dialog_close.return_value = None
        task._fight_in_battle_space.side_effect = lambda: BaiQuArenaTask._fight_in_battle_space(task)
        task.strafe_search.return_value = [object()]
        BaiQuArenaTask._fight(task)
        task.strafe_search.assert_called_once()
        options = task.strafe_search.call_args.kwargs
        self.assertEqual(options["keys"], ("w",))
        self.assertEqual(options["duration"], 0.25)
        self.assertEqual(options["time_out"], 60)
        task.press_key.assert_called_once_with("f")
        task.auto_battle.assert_called_once()

    def test_inner_combat_exit_detects_activity_settlement(self):
        for next_round, final in ((True, False), (False, True)):
            task = Mock()
            task._next_round_button.return_value = next_round
            task._leave_button.return_value = final
            with patch.object(BattleMixin, "_check_single_exit_condition") as generic:
                self.assertTrue(BaiQuArenaTask._check_single_exit_condition(task))
                generic.assert_not_called()

    def test_missing_light_never_starts_auto_battle(self):
        task = Mock()
        task.start_touch_challenge.side_effect = lambda: BattleMixin.start_touch_challenge(task)
        task._find_battle_dialog_close.return_value = None
        task._fight_in_battle_space.side_effect = lambda: BaiQuArenaTask._fight_in_battle_space(task)
        task.strafe_search.return_value = None
        with self.assertRaisesRegex(RuntimeError, "触碰点"):
            BaiQuArenaTask._fight(task)
        task.press_key.assert_not_called()
        task.auto_battle.assert_not_called()

    def test_no_settlement_is_not_treated_as_success(self):
        task = Mock()
        task.start_touch_challenge.side_effect = lambda: BattleMixin.start_touch_challenge(task)
        task._find_battle_dialog_close.return_value = None
        task._fight_in_battle_space.side_effect = lambda: BaiQuArenaTask._fight_in_battle_space(task)
        task.strafe_search.return_value = "combat"
        task._wait_state.return_value = None
        with self.assertRaisesRegex(RuntimeError, "战斗结算"):
            BaiQuArenaTask._fight(task)

    def test_two_rounds_exit_to_activity_without_main_world_wait(self):
        task = Mock()
        task._wait_state.side_effect = ["activity", "draw", "team", "space", "next", "draw", "team", "space", "final"]
        self.assertTrue(BaiQuArenaTask._run_once(task))
        self.assertEqual(task._draw_cards.call_count, 2)
        self.assertEqual(task._fight.call_count, 2)
        task._click_transition.assert_any_call(task._next_round_button, {"draw"})
        task._click_transition.assert_any_call(task._leave_button, {"activity"}, timeout=60)
        task.ensure_main.assert_not_called()

    def test_resume_final_settlement_does_not_start_another_run(self):
        task = Mock()
        task._wait_state.return_value = "final"
        self.assertTrue(BaiQuArenaTask._run_once(task))
        task._open_activity.assert_not_called()
        task._fight.assert_not_called()

    def test_unknown_start_does_not_escape_out_of_an_unrecognized_battle(self):
        task = Mock()
        task._wait_state.return_value = None
        task.is_main.return_value = False
        with self.assertRaises(RuntimeError):
            BaiQuArenaTask._run_once(task)
        task.ensure_main.assert_not_called()
        task.press_key.assert_not_called()

    def test_final_settlement_exits_without_reading_result(self):
        task = Mock()
        task._wait_state.return_value = "final"
        task.ocr.side_effect = AssertionError("Result OCR must not run")
        self.assertTrue(BaiQuArenaTask._run_once(task))
        task._click_transition.assert_called_once_with(task._leave_button, {"activity"}, timeout=60)
        task._open_activity.assert_not_called()
        task.ocr.assert_not_called()

    def test_failed_exit_stops_remaining_games_without_counting(self):
        task = Mock(config={"刷取次数": 3})
        task._run_once.side_effect = lambda: BaiQuArenaTask._run_once(task)
        task._wait_state.return_value = "final"
        task._click_transition.side_effect = RuntimeError("页面切换失败")
        with self.assertRaisesRegex(RuntimeError, "页面切换失败"):
            BaiQuArenaTask.run.__wrapped__(task)
        task._run_once.assert_called_once()
        self.assertFalse(any("已完成" in call.args[0] for call in task.log_info.call_args_list))

    def test_default_run_completes_one_game(self):
        task = Mock(config={})
        self.assertTrue(BaiQuArenaTask.run.__wrapped__(task))
        task._run_once.assert_called_once()

    def test_configured_runs_complete_two_rounds_each(self):
        task = Mock(config={"刷取次数": 2})
        task._run_once.side_effect = lambda: BaiQuArenaTask._run_once(task)
        task._wait_state.side_effect = [
            "activity",
            "draw",
            "team",
            "space",
            "next",
            "draw",
            "team",
            "space",
            "final",
        ] * 2
        self.assertTrue(BaiQuArenaTask.run.__wrapped__(task))
        self.assertEqual(task._open_activity.call_count, 2)
        self.assertEqual(task._fight.call_count, 4)
        self.assertEqual(task._draw_cards.call_count, 4)
        self.assertEqual(
            sum(call.args == (task._leave_button, {"activity"}) for call in task._click_transition.call_args_list),
            2,
        )

    def test_early_final_settlement_counts_and_continues_remaining_games(self):
        task = Mock(config={"刷取次数": 3})
        task._run_once.side_effect = lambda: BaiQuArenaTask._run_once(task)
        task._wait_state.side_effect = ["activity", "draw", "team", "space", "final"] * 3
        task.ocr.side_effect = AssertionError("Result OCR must not run")
        self.assertTrue(BaiQuArenaTask.run.__wrapped__(task))
        self.assertEqual(task._open_activity.call_count, 3)
        self.assertEqual(task._fight.call_count, 3)
        self.assertEqual(task._click_transition.call_count, 3)
        self.assertEqual(task._run_once.call_count, 3)
        task.ocr.assert_not_called()

    def test_out_of_range_count_never_starts(self):
        for count in (0, -1, 1000):
            with self.subTest(count=count):
                task = Mock(config={"刷取次数": count})
                with self.assertRaises(ValueError):
                    BaiQuArenaTask.run.__wrapped__(task)
                task._run_once.assert_not_called()


class TestActivityBattleFlow(unittest.TestCase):
    def test_activity_base_runs_battle_steps_in_order_and_skips_cleared_stages(self):
        task = Mock()
        task._open_activity_entry.side_effect = lambda: ActivityBattleTask._open_activity_entry(task)
        task._run_activity_stages.side_effect = lambda: ActivityBattleTask._run_activity_stages(task)
        task.run_activity_battle.side_effect = lambda **kwargs: ActivityBattleTask.run_activity_battle(task, **kwargs)
        task._activity_stages.return_value = (1, 2)
        task._select_stage_for_battle.return_value = True
        task.stage_skip_checks = [lambda stage: stage == 1]

        self.assertTrue(WarEchoTask.run_activity_battle(task))

        call = unittest.mock.call
        self.assertEqual(
            task.mock_calls,
            [
                call.ensure_main(time_out=400),
                call._open_activity_entry(),
                call._activity_entry_matcher(),
                call._select_activity(task._activity_entry_matcher.return_value),
                call._open_stage_selection(),
                call._run_activity_stages(),
                call._activity_stages(),
                call.run_activity_battle(stages=(1, 2), transition_recovery=task._recover_battle_entry),
                call._select_stage_for_battle(1),
                call._select_stage_for_battle(2),
                call.run_stage_battle(2, transition_recovery=task._recover_battle_entry),
                call._on_activity_completed(),
            ],
        )

    def test_activity_does_not_enter_when_menu_item_cannot_be_selected(self):
        task = Mock()
        task._open_activity_entry.side_effect = lambda: ActivityBattleTask._open_activity_entry(task)
        task._run_activity_stages.side_effect = lambda: ActivityBattleTask._run_activity_stages(task)
        task.run_activity_battle.side_effect = lambda **kwargs: ActivityBattleTask.run_activity_battle(task, **kwargs)
        task._select_activity.return_value = False

        with self.assertRaisesRegex(RuntimeError, "未找到活动入口"):
            WarEchoTask.run_activity_battle(task)

        task._open_stage_selection.assert_not_called()
        task._activity_stages.assert_not_called()

    def test_activity_closes_only_a_matched_dialog_before_combat(self):
        for close in (None, object()):
            with self.subTest(close=close):
                task = Mock()
                task.BATTLE_DIALOG_CLOSE_REGION = WarEchoTask.BATTLE_DIALOG_CLOSE_REGION
                task.wait_feature.return_value = close
                task._find_battle_dialog_close.side_effect = lambda **kwargs: WarEchoTask._find_battle_dialog_close(
                    task, **kwargs
                )
                task._dismiss_battle_dialog.side_effect = lambda **kwargs: WarEchoTask._dismiss_battle_dialog(
                    task, **kwargs
                )

                WarEchoTask._fight_in_battle_space(task)

                task.start_touch_challenge.assert_called_once_with()
                task.auto_battle.assert_called_once_with()
                self.assertEqual(task.wait_feature.call_args.args, (fL.close_white,))
                self.assertNotIn("frame_processor", task.wait_feature.call_args.kwargs)
                self.assertEqual(task.wait_feature.call_args.kwargs["time_out"], 2)
                self.assertEqual(task.wait_feature.call_args.kwargs["settle_time"], 0.2)
                self.assertFalse(task.wait_feature.call_args.kwargs["raise_if_not_found"])
                if close is None:
                    task.click.assert_not_called()
                else:
                    task.click.assert_called_once_with(close, after_sleep=0.2)
                    self.assertLess(
                        task.mock_calls.index(unittest.mock.call.click(close, after_sleep=0.2)),
                        task.mock_calls.index(unittest.mock.call.start_touch_challenge()),
                    )

    @staticmethod
    def _war_echo_task(enabled):
        task = object.__new__(WarEchoTask)
        task.get_battle_config = Mock(return_value=enabled)
        task.box_of_screen = Mock(side_effect=lambda *region: region)
        task.find_one = Mock(return_value=None)
        task.wait_feature = Mock(return_value=None)
        task.next_frame = Mock()
        task.log_info = Mock()
        task.click = Mock()
        return task

    def test_720p_recovery_checks_one_frame_and_never_clicks_twice(self):
        for team, close in ((None, None), (None, object()), (object(), object())):
            with self.subTest(team=team, close=close):
                task = self._war_echo_task(True)
                task.find_one.side_effect = [team, close]
                task._recover_battle_entry()
                task.wait_feature.assert_not_called()
                task.next_frame.assert_not_called()
                if team:
                    task.find_one.assert_called_once_with(feature=fL.give_gift, box=task.CHALLENGE_BUTTON_REGION)
                    task.click.assert_called_once_with(team, after_sleep=0.5)
                else:
                    task.find_one.assert_called_with(
                        fL.close_white, box=task.BATTLE_DIALOG_CLOSE_REGION, use_gray_scale=True
                    )
                    if close:
                        task.click.assert_called_once_with(close, after_sleep=0.2)
                    else:
                        task.click.assert_not_called()

    def test_legacy_recovery_and_720p_after_entry_keep_stable_dialog_wait(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                task = self._war_echo_task(enabled)
                if enabled:
                    task.start_touch_challenge = Mock(return_value=True)
                    task.auto_battle = Mock(return_value=True)
                    task._fight_in_battle_space()
                else:
                    task.find_one.return_value = object()
                    task._recover_battle_entry()
                task.wait_feature.assert_called_once_with(
                    fL.close_white, box=task.BATTLE_DIALOG_CLOSE_REGION, use_gray_scale=True,
                    time_out=2, settle_time=0.2, raise_if_not_found=False,
                )

    def test_war_echo_completion_button_ends_only_720p_combat_without_clicking(self):
        for enabled, hit in ((True, True), (True, False), (False, True)):
            with (
                self.subTest(enabled=enabled, hit=hit),
                patch.object(BattleMixin, "is_battle_settlement", return_value=False),
            ):
                task = self._war_echo_task(enabled)
                task.find_one.side_effect = [None, object() if hit else None]
                self.assertIs(task.is_battle_settlement(), enabled and hit)
                task.get_battle_config.assert_called_once_with(KEY_COMBAT_720P, False)
                task.next_frame.assert_not_called()
                task.click.assert_not_called()
                if enabled:
                    task.wait_feature.assert_not_called()
                    task.find_one.assert_called_with(fL.select_confirm, box=(0.844, 0.873, 0.875, 0.923))
                else:
                    task.find_one.assert_not_called()
                    task.wait_feature.assert_called_once()
                    self.assertEqual(task.wait_feature.call_args.args, (fL.skip_dialog_cancel,))
                    self.assertEqual(task.wait_feature.call_args.kwargs["time_out"], 0.5)

    def test_720p_failure_cross_uses_same_match_then_rechecks_before_click(self):
        task = self._war_echo_task(True)
        task.find_one.return_value = object()
        task._click_until_transition = Mock()
        with patch.object(BattleMixin, "is_battle_settlement") as generic:
            self.assertTrue(task.is_battle_settlement())
            generic.assert_not_called()
        task.wait_feature.assert_not_called()
        task.find_one.assert_called_once()
        # 瞬时命中的叉号复核时已消失，不能点击。
        self.assertIsNone(task._handle_failed_result(1))
        task._click_until_transition.assert_not_called()
        self.assertEqual(task.wait_feature.call_args.kwargs["time_out"], 0.5)
        self.assertEqual(task.wait_feature.call_args.kwargs["settle_time"], 0.2)
        for match in (task.find_one.call_args, task.wait_feature.call_args):
            self.assertEqual(match.args, (fL.skip_dialog_cancel,))
            self.assertEqual(match.kwargs["box"], (0.68, 0.90, 0.71, 0.94))
            self.assertTrue(match.kwargs["use_gray_scale"])
            self.assertEqual(match.kwargs["threshold"], 0.7)
            self.assertEqual(match.kwargs["frame_processor"](32), 223)

    def test_war_echo_reuses_yingtuo_settlement_timeout(self):
        task = Mock()
        task._challenge_result_button.side_effect = lambda: WarEchoTask._challenge_result_button(task)
        task._click_until_transition.side_effect = lambda locate, wait_target, **kwargs: (
            WarEchoTask._click_until_transition(task, locate, wait_target, **kwargs)
        )
        task.wait_until.side_effect = [None, "overview"]

        self.assertTrue(WarEchoTask._handle_challenge_result(task, 1))

        call = unittest.mock.call
        self.assertEqual(
            task.wait_feature.call_args_list,
            [
                call(
                    fL.select_confirm,
                    box=task.box_of_screen.return_value,
                    time_out=0.5,
                    settle_time=0.2,
                    raise_if_not_found=False,
                ),
                *[
                    call(
                        fL.select_confirm,
                        box=task.box_of_screen.return_value,
                        time_out=0.5,
                        settle_time=0.2,
                        raise_if_not_found=False,
                    )
                ]
                * 2,
            ],
        )
        self.assertEqual(task.click_relative.call_args_list, [unittest.mock.call(0.906, 0.898)] * 2)

    def test_war_echo_reopens_requested_stage_after_overview_return(self):
        task = Mock(
            CHALLENGE_BUTTON_REGION=WarEchoTask.CHALLENGE_BUTTON_REGION,
            STAGE_TABS=WarEchoTask.STAGE_TABS,
            STAGE_CARDS=WarEchoTask.STAGE_CARDS,
        )
        task.wait_until.return_value = "overview"

        self.assertTrue(WarEchoTask._select_stage(task, 2))

        self.assertEqual(
            task.click_relative.call_args_list,
            [
                unittest.mock.call(0.50, 0.60),
                unittest.mock.call(0.21, 0.04),
            ],
        )

    def test_skip_checks_stop_at_first_matching_condition(self):
        task = Mock()
        first, second, last = Mock(return_value=False), Mock(return_value=True), Mock()
        task.stage_skip_checks = [first, second, last]
        self.assertTrue(ActivityBattleTask.run_activity_battle(task, stages=[(2, "hard")]))
        first.assert_called_once_with((2, "hard"))
        second.assert_called_once_with((2, "hard"))
        last.assert_not_called()
        task.run_stage_battle.assert_not_called()

    def test_result_handlers_retry_unmatched_and_stop_on_success_or_failure(self):
        for outcome in (True, False):
            with self.subTest(outcome=outcome):
                task = Mock()
                first = Mock(side_effect=[None, None])
                matched = Mock(side_effect=[None, outcome])
                last = Mock(return_value=None)
                task.stage_result_handlers = [first, matched, last]

                def wait_until(dispatch, **kwargs):
                    self.assertIsNone(dispatch())
                    return dispatch()

                task.wait_until.side_effect = wait_until
                self.assertEqual(ActivityBattleTask._handle_stage_result(task, (2, "hard")), outcome)
                self.assertEqual(first.call_count, 2)
                matched.assert_called_with((2, "hard"))
                last.assert_called_once_with((2, "hard"))

    def test_unmatched_result_timeout_is_failure(self):
        task = Mock(stage_result_handlers=[Mock(return_value=None)])
        task.wait_until.side_effect = lambda dispatch, **kwargs: dispatch()
        self.assertFalse(ActivityBattleTask._handle_stage_result(task, 1))

    def test_selected_stage_reaches_result_handler_after_battle(self):
        task = Mock()
        task.battle_and_exit.side_effect = lambda stage, **kwargs: ActivityBattleTask.battle_and_exit(
            task, stage, **kwargs
        )
        self.assertTrue(ActivityBattleTask.run_stage_battle(task, (2, "hard")))
        task._handle_stage_result.assert_called_once_with((2, "hard"))
        self.assertLess(
            task.mock_calls.index(unittest.mock.call._fight_in_battle_space()),
            task.mock_calls.index(unittest.mock.call._handle_stage_result((2, "hard"))),
        )

    def test_failed_result_is_unmatched_without_cross(self):
        task = Mock()
        task._failed_leave_button.return_value = None
        self.assertIsNone(WarEchoTask._handle_failed_result(task, 1))
        task._click_until_transition.assert_not_called()

    def test_failed_result_returns_to_detail_and_continues_remaining_stages(self):
        task = Mock()
        task._click_until_transition.side_effect = lambda locate, wait, **kwargs: wait(3)
        task.wait_until.return_value = "detail"
        task.stage_skip_checks = []
        task.run_stage_battle.side_effect = lambda stage, **kwargs: WarEchoTask._handle_failed_result(task, stage)
        self.assertTrue(ActivityBattleTask.run_activity_battle(task, stages=[1, 2]))
        self.assertIs(task.wait_until.call_args.args[0], task._stage_page)
        self.assertEqual(task._click_until_transition.call_args.kwargs["point"], (0.63, 0.918))
        self.assertEqual(task._select_stage_for_battle.call_args_list, [unittest.mock.call(1), unittest.mock.call(2)])
        self.assertEqual(task.run_stage_battle.call_count, 2)
        task._handle_stage_failure.assert_not_called()

    def test_failed_result_requires_confirmed_return(self):
        task = Mock()
        task._click_until_transition.return_value = None
        with self.assertRaisesRegex(RuntimeError, "未能返回"):
            WarEchoTask._handle_failed_result(task, 1)

    def test_failure_cross_ends_combat_without_generic_settlement_detection(self):
        task = Mock()
        with patch.object(BattleMixin, "is_battle_settlement") as generic:
            self.assertTrue(WarEchoTask.is_battle_settlement(task))
            generic.assert_not_called()


if __name__ == "__main__":
    unittest.main()

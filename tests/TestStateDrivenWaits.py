import threading
import unittest
from types import SimpleNamespace
from typing import ClassVar
from unittest.mock import Mock, patch

from ok import Box

from src.core.base_mixin.game_flow_mixin import GameFlowMixin
from src.core.base_mixin.runtime_mixin import RuntimeMixin
from src.core.BaseEfTask import BaseEfTask
from src.core.BattleConfig import ULT_RELEASE_MODE_ALT, ULT_RELEASE_MODE_HOLD
from src.data.FeatureList import FeatureList as fL
from src.tasks.mixin.battle_mixin import BattleMixin, _resolve_skill_bar_progress
from src.tasks.navigation.mixin.map_mixin import MapMixin


class _EnsureMainHarness(GameFlowMixin):
    def __init__(self, wait_results, simulated_time=None):
        self.wait_results = iter(wait_results)
        self.esc_checks = []
        self.sleeps = []
        self.logs = []
        self.simulated_time = simulated_time or [1]
        self.time_index = 0
        self.wait_calls = []

    def tr(self, message, **kwargs):
        return message

    def check_resolution(self):
        pass

    def info_set(self, *args):
        pass

    def active_time(self):
        if self.time_index < len(self.simulated_time):
            return self.simulated_time[self.time_index]
        return self.simulated_time[-1]

    def is_main(self, esc=False, need_active=True):
        self.esc_checks.append(esc)
        return False

    def wait_until(self, condition, **kwargs):
        self.wait_calls.append(kwargs)
        condition()
        if self.time_index + 1 < len(self.simulated_time):
            self.time_index += 1
        return next(self.wait_results)

    def sleep(self, timeout):
        self.sleeps.append(timeout)

    def log_info(self, message):
        self.logs.append(message)


class _EnsureMapHarness(GameFlowMixin):
    def __init__(self, in_map):
        self.in_map = in_map
        self.keys = []

    def active_time(self):
        return 0

    def box_of_screen(self, *args):
        return object()

    def find_one(self, feature, **kwargs):
        return self.in_map

    def wait_until(self, condition, **kwargs):
        return condition()

    def press_key(self, key):
        self.keys.append(key)
        self.in_map = True

    def log_info(self, message):
        pass


class _SafeBackHarness(RuntimeMixin):
    def __init__(self):
        self.target_visible = False
        self.back_count = 0

    def active_time(self):
        return 0

    def wait_until(self, condition, **kwargs):
        return condition()

    def find_one(self, *args, **kwargs):
        return self.target_visible

    def back(self):
        self.back_count += 1
        self.target_visible = True

    def log_info(self, message):
        pass

    def log_warning(self, message):
        pass


class _BattleHarness:
    def __init__(self):
        self.wait_timeouts = []
        self.logs = []
        self.frames = 0
        self.combat = False
        self.settlement_results = [True]

    def active_time(self):
        return 1

    def get_battle_config(self, key, default=None):
        return default

    def next_frame(self):
        self.frames += 1

    def in_combat(self, required_yellow=0):
        return self.combat

    def find_feature(self, **kwargs):
        return True

    def is_battle_settlement(self):
        return self.settlement_results.pop(0)

    def log_info(self, message):
        self.logs.append(message)

    def sleep(self, timeout):
        raise AssertionError("settlement success must not use a fixed sleep")


class _UltHarness:
    def __init__(self, release_mode):
        self.release_mode = release_mode
        self.events = []

    def get_battle_config(self, key, default=None):
        return self.release_mode

    def _find_battle_ult(self, feature):
        return True

    def log_info(self, message):
        pass

    def send_key_down(self, key):
        self.events.append(("down", key))

    def send_key(self, key):
        self.events.append(("press", key))

    def send_key_up(self, key):
        self.events.append(("up", key))

    def active_time(self):
        self.events.append(("timestamp", None))
        return 42

    def wait_until(self, condition, **kwargs):
        self.events.append(("wait", None))

    def _has_detected_team_member(self, **kwargs):
        self.events.append(("detect", kwargs))


class _CombatExitHarness:
    def __init__(self):
        self.exit_check_count = 0

    def _check_single_exit_condition(self):
        raise AssertionError("existing exit condition must be reused")


class _ConfirmHarness(GameFlowMixin):
    def __init__(self):
        self.confirm_visible = True
        self.wait_timeouts = []
        self.clicks = []
        self.sleeps = []

    def next_frame(self):
        pass

    def active_time(self):
        return 0

    def find_confirm(self):
        return object() if self.confirm_visible else None

    def click(self, target, **kwargs):
        self.clicks.append(kwargs)
        self.confirm_visible = False

    def wait_until(self, condition, **kwargs):
        self.wait_timeouts.append(kwargs["time_out"])
        return condition()

    def sleep(self, timeout):
        self.sleeps.append(timeout)


class _RepeatingConfirmHarness(_ConfirmHarness):
    def sleep(self, timeout):
        self.sleeps.append(timeout)
        if timeout == 1:
            self.confirm_visible = True


class _TaskMapHarness:
    def __init__(self, arrived=True):
        self.box = type("Box", (), {"bottom_right": object(), "top": object()})()
        self.keys = []
        self.click_kwargs = []
        self.stable_waits = 0
        self.arrived = arrived
        self.wait_calls = []

    def ensure_main(self):
        pass

    def press_key(self, key, **kwargs):
        self.keys.append((key, kwargs))

    def wait_feature(self, **kwargs):
        return object()

    def wait_until(self, condition, **kwargs):
        self.wait_calls.append(kwargs)
        return condition()

    def find_one(self, *args, **kwargs):
        return object()

    def in_world(self):
        return self.arrived

    def _wait_for_transfer_arrival(self):
        return MapMixin._wait_for_transfer_arrival(self)

    def box_of_screen(self, *args):
        return object()

    def click(self, target, **kwargs):
        self.click_kwargs.append(kwargs)

    def wait_ui_stable(self, **kwargs):
        self.stable_waits += 1

    def log_warning(self, message):
        pass

    def to_near_transfer_point(self, need_track, need_location_list=None, need_reserve_icon_name=None):
        return True


class _RealWaitTask(BaseEfTask):
    def __init__(self):
        self.events = []
        self.now = 0.0
        self._active_time_paused_total = 0
        self._task_pause_started_at = None
        self._seen_executor_pause_start = None
        self._executor = SimpleNamespace(
            exit_event=threading.Event(),
            wait_scene_timeout=1,
            wait_until_settle_time=0,
            pause_start=None,
            paused=False,
            reset_scene=lambda: self.events.append("reset"),
        )
        self.ocr = Mock()
        self.find_one = Mock()

    def active_time(self):
        return self.now

    def next_frame(self):
        self.events.append("frame")
        self.now += 0.1
        return object()

    def sleep(self, seconds):
        self.events.append(("sleep", seconds))
        self.now += seconds


class TestFrameworkWaitCompatibility(unittest.TestCase):
    def test_active_time_freezes_and_resumes_across_task_pause(self):
        task = _RealWaitTask()
        with patch("src.core.BaseEfTask.time.monotonic", return_value=10) as clock:
            task._task_pause_started_at = clock()
            clock.return_value = 110
            self.assertEqual(BaseEfTask.active_time(task), 10)
            task._active_time_paused_total += clock() - task._task_pause_started_at
            task._task_pause_started_at = None
            self.assertEqual(BaseEfTask.active_time(task), 10)
            clock.return_value = 111
            self.assertEqual(BaseEfTask.active_time(task), 11)

    def test_real_ocr_and_feature_waits_refresh_by_default(self):
        task = _RealWaitTask()
        task.ocr.side_effect = [None, ["found"]]
        self.assertEqual(task.wait_ocr(match="found"), ["found"])
        self.assertEqual(task.events, ["reset", "frame", "frame"])
        task.events.clear()
        task.find_one.return_value = "feature"
        self.assertEqual(task.wait_feature("feature"), "feature")
        self.assertEqual(task.events, ["reset", "frame"])

    def test_real_region_ocr_resets_cache_without_full_frames(self):
        task = _RealWaitTask()
        task.ocr.side_effect = [None, ["region"]]
        self.assertEqual(task.wait_ocr(match="region", fresh_region=True), ["region"])
        self.assertNotIn("frame", task.events)
        self.assertEqual(task.events.count("reset"), 3)
        self.assertIn(("sleep", 0.01), task.events)
        self.assertTrue(task.ocr.call_args.kwargs["fresh_region"])

    def test_bounded_ocr_uses_region_only_when_independent_and_supported(self):
        task = _RealWaitTask()
        method = SimpleNamespace(region_size=(400, 300), session=SimpleNamespace(request_region=Mock()))
        task.executor.method = method
        box = Box(10, 20, 60, 40)
        for options, expected in (
            ({"box": box}, True),
            ({"x": 0.2, "y": 0.3, "to_x": 0.5}, True),
            ({"box": "bottom_right"}, True),
            ({"box": box, "fresh_region": False}, False),
            ({"box": box, "frame": object()}, False),
            ({"box": box, "post_action": Mock()}, False),
            ({"box": box, "screenshot": True}, False),
            ({"box": Box(0, 0, 400, 300)}, False),
            ({"box": "full_screen"}, False),
            ({}, False),
        ):
            with self.subTest(options=options):
                task.events.clear()
                task.wait_ocr(**options)
                self.assertIs(task.ocr.call_args.kwargs["fresh_region"], expected)
                self.assertEqual("frame" in task.events, not expected)
        method.session = object()
        task.wait_ocr(box=box)
        self.assertFalse(task.ocr.call_args.kwargs["fresh_region"])

    def test_wait_click_ocr_rechecks_region_and_clicks_latest_result(self):
        task = _RealWaitTask()
        task.executor.method = SimpleNamespace(region_size=(400, 300), session=SimpleNamespace(request_region=Mock()))
        task.ocr.side_effect = [["first"], ["latest"]]
        task.click_with_alt = Mock()
        task.wait_click_ocr(box=Box(10, 20, 60, 40), recheck_time=0.2, alt=True)
        self.assertNotIn("frame", task.events)
        self.assertEqual([call.kwargs["fresh_region"] for call in task.ocr.call_args_list], [True, True])
        task.click_with_alt.assert_called_once_with(["latest"], after_sleep=0)

    def test_wait_click_ocr_does_not_click_on_empty_region_recheck(self):
        task = _RealWaitTask()
        task.ocr.side_effect = [["first"], []]
        task.click = Mock()
        task.log_info = Mock()
        task.tr = str
        self.assertIsNone(task.wait_click_ocr(box=Box(10, 20, 60, 40), recheck_time=0.2, fresh_region=True))
        task.click.assert_not_called()

    def test_settling_resets_on_miss_and_post_action_only_runs_on_failure(self):
        task = _RealWaitTask()
        results = iter([True, False, True, True, True])
        post = Mock()
        pre = Mock()
        self.assertTrue(task.wait_until(lambda: next(results), 2, pre, post, 0.15))
        self.assertEqual(pre.call_count, 5)
        post.assert_called_once()

    def test_timeout_stop_and_exceptions(self):
        task = _RealWaitTask()
        post = Mock()
        self.assertIsNone(task.wait_until(lambda: False, 0.15, post_action=post))
        self.assertEqual(post.call_count, 2)
        from ok import WaitFailedException

        with self.assertRaises(WaitFailedException):
            task.wait_until(lambda: False, 0.1, raise_if_not_found=True)
        task.executor.exit_event.set()
        self.assertIsNone(task.wait_until(lambda: self.fail("stopped")))
        task.executor.exit_event.clear()
        with self.assertRaisesRegex(RuntimeError, "stopped"):
            task.wait_until(lambda: (_ for _ in ()).throw(RuntimeError("stopped")))


class TestStateDrivenWaits(unittest.TestCase):
    def test_battle_entry_prioritizes_destination_over_recovery(self):
        task = Mock()
        task.active_time.return_value = 0
        task.find_feature.return_value = [object()]
        recovery = Mock()

        self.assertTrue(BattleMixin.wait_battle_space(task, transition_recovery=recovery))

        task.find_feature.assert_called_once_with(feature=fL.battle_space_left)
        recovery.assert_not_called()
        task.sleep.assert_not_called()

    def test_battle_entry_keeps_polling_during_long_loading(self):
        task = Mock()
        task.active_time.side_effect = [0, 0, 120, 240]
        task.find_feature.side_effect = [[], [], [], [object()]]
        recovery = Mock()

        self.assertTrue(BattleMixin.wait_battle_space(task, transition_recovery=recovery))

        self.assertEqual(task.next_frame.call_count, 4)
        self.assertEqual(recovery.call_count, 3)
        self.assertEqual([call.args for call in task.sleep.call_args_list], [(0.1,)] * 3)
        task.log_info.assert_any_call("尚未检测到协议空间，继续检查入场状态")

    def test_battle_entry_recovers_on_first_missing_frame(self):
        task = Mock()
        task.active_time.return_value = 0
        task.find_feature.side_effect = [[], [object()]]
        recovery = Mock()

        self.assertTrue(BattleMixin.wait_battle_space(task, transition_recovery=recovery))

        recovery.assert_called_once_with()
        task.sleep.assert_called_once_with(0.1)

    def test_battle_entry_watchdog_stops_recovery_at_deadline(self):
        task = Mock()
        task.active_time.side_effect = [0, 300]
        task.find_feature.return_value = []
        recovery = Mock()

        self.assertFalse(BattleMixin.wait_battle_space(task, transition_recovery=recovery))

        recovery.assert_not_called()
        task.sleep.assert_not_called()

    def test_battle_entry_propagates_task_stop(self):
        task = Mock()
        task.active_time.return_value = 0
        task.next_frame.side_effect = RuntimeError("stopped")

        with self.assertRaisesRegex(RuntimeError, "stopped"):
            BattleMixin.wait_battle_space(task)

    def test_skill_bar_progress_full_scan_short_circuits_from_right(self):
        full_calls = []
        fill_calls = []

        def is_full(index):
            full_calls.append(index)
            return index == 2

        def read_fill(index):
            fill_calls.append(index)
            return 0.5

        self.assertEqual(_resolve_skill_bar_progress(is_full, read_fill), 3.0)
        self.assertEqual(full_calls, [2])
        self.assertEqual(fill_calls, [])

    def test_skill_bar_progress_reads_only_next_partial_bar(self):
        full_calls = []
        fill_calls = []

        def is_full(index):
            full_calls.append(index)
            return index == 1

        def read_fill(index):
            fill_calls.append(index)
            return 0.25

        self.assertEqual(_resolve_skill_bar_progress(is_full, read_fill), 2.25)
        self.assertEqual(full_calls, [2, 1])
        self.assertEqual(fill_calls, [2])

    def test_skill_bar_progress_worst_case_is_three_plus_one(self):
        full_calls = []
        fill_calls = []

        def is_full(index):
            full_calls.append(index)
            return False

        def read_fill(index):
            fill_calls.append(index)
            return 0.75

        self.assertEqual(_resolve_skill_bar_progress(is_full, read_fill), 0.75)
        self.assertEqual(full_calls, [2, 1, 0])
        self.assertEqual(fill_calls, [0])

    def test_ensure_main_observes_before_enabling_recovery(self):
        task = _EnsureMainHarness([None, True, True])

        task.ensure_main()

        # 第一段观察未过 → 恢复阶段疑似确认（按 ESC）+ 第二段 2 秒稳定（只观察不按键）
        self.assertEqual(task.esc_checks, [False, True, False])
        self.assertEqual(task.sleeps, [])

    def test_ensure_main_natural_success_requires_two_stages(self):
        task = _EnsureMainHarness([True, True])

        task.ensure_main()

        # 第一段疑似通过后仍须经过第二段稳定检查才最终确认，未进入恢复阶段
        self.assertEqual(task.esc_checks, [False, False])
        self.assertEqual(task.sleeps, [])

    def test_ensure_main_stage_two_failure_loops_recovery(self):
        task = _EnsureMainHarness([True, None, True, True])

        task.ensure_main()

        # 观察阶段第一段疑似通过但第二段 2 秒稳定失败 → 进入恢复阶段重新两段确认（循环），
        # 恢复阶段的第二段观察仍不按键（esc=False）
        self.assertEqual(task.esc_checks, [False, False, True, False])
        self.assertEqual(task.sleeps, [])

    def test_ensure_main_short_timeout_caps_phase_b(self):
        # 测试短超时场景（time_out=1.0）：相位B的超时时间应受限于剩余时间
        # 模拟时间：start=0, 相位A后=0.5, 相位B调用时剩余0.5秒
        task = _EnsureMainHarness([True, True], simulated_time=[0, 0.5, 0.5])

        task.ensure_main(time_out=1.0)

        # 验证第二个 wait_until (相位B) 使用了受限的超时时间
        self.assertEqual(len(task.wait_calls), 2)
        # 相位A: time_out=min(2.0, 1.0)=1.0
        self.assertEqual(task.wait_calls[0]["time_out"], 1.0)
        # 相位B: time_out=min(3.0, 0.5)=0.5, settle_time=min(2.0, 0.5)=0.5
        self.assertLessEqual(task.wait_calls[1]["time_out"], 0.5)
        self.assertLessEqual(task.wait_calls[1]["settle_time"], 0.5)
        self.assertEqual(task.esc_checks, [False, False])

    def test_ensure_main_near_deadline_skips_phase_b_when_no_time_remains(self):
        # 测试接近截止时间场景：相位A消耗大部分时间，相位B无剩余时间则返回False
        # 模拟时间：start=0, 相位A后=0.99, 剩余0.01秒
        # 当相位A返回False时，应尝试恢复路径
        task = _EnsureMainHarness([None, True, None], simulated_time=[0, 0.99, 1.0, 1.0])

        with self.assertRaises(Exception) as context:
            task.ensure_main(time_out=1.0)

        # 验证抛出正确的异常
        self.assertEqual(str(context.exception), "Please start in game world and in team!")
        # 相位A失败，进入恢复路径的相位A，相位B因剩余时间<=0而返回False
        self.assertEqual(len(task.wait_calls), 2)
        # 第一次相位A
        self.assertEqual(task.wait_calls[0]["time_out"], 1.0)
        # 恢复路径相位A，剩余时间接近0
        self.assertAlmostEqual(task.wait_calls[1]["time_out"], 0.01, places=2)

    def test_ensure_main_very_short_timeout_does_not_hang(self):
        # 测试极短超时场景（time_out=0.5）：确保不会挂起或超出预算
        # 模拟时间：start=0, 相位A后=0.3, 相位B有0.2秒剩余
        task = _EnsureMainHarness([True, True], simulated_time=[0, 0.3, 0.3])

        task.ensure_main(time_out=0.5)

        # 验证相位B的超时时间被正确限制
        self.assertEqual(len(task.wait_calls), 2)
        self.assertEqual(task.wait_calls[0]["time_out"], 0.5)
        # 相位B: 剩余0.2秒，time_out和settle_time都应<=0.2
        self.assertLessEqual(task.wait_calls[1]["time_out"], 0.2)
        self.assertLessEqual(task.wait_calls[1]["settle_time"], 0.2)
        self.assertEqual(task.esc_checks, [False, False])

    def test_ensure_main_recovery_stable_failure_keeps_looping(self):
        task = _EnsureMainHarness([None, True, None, True, True])

        task.ensure_main()

        # 恢复阶段第二段再次失败后继续循环：疑似(ESC) → 稳定(不按键) → 成功
        self.assertEqual(task.esc_checks, [False, True, False, True, False])
        self.assertEqual(task.sleeps, [])
        self.assertEqual(len([m for m in task.logs if "第二段稳定检查未通过" in m]), 1)

    def test_ensure_map_does_not_toggle_an_open_map(self):
        task = _EnsureMapHarness(in_map=True)

        task.ensure_map()

        self.assertEqual(task.keys, [])

    def test_ensure_map_waits_for_state_after_key(self):
        task = _EnsureMapHarness(in_map=False)

        task.ensure_map()

        self.assertEqual(task.keys, ["m"])

    def test_safe_back_observes_before_single_recovery_action(self):
        task = _SafeBackHarness()

        result = task.safe_back(feature="target", time_out=5, once_time_out=1)

        self.assertTrue(result)
        self.assertEqual(task.back_count, 1)

    @patch("src.tasks.mixin.battle_mixin.AutoCombatLogic")
    def test_battle_settlement_returns_as_soon_as_state_appears(self, combat_logic):
        combat_logic.return_value.run.return_value = True
        task = _BattleHarness()

        result = BattleMixin.auto_battle(task)

        self.assertTrue(result)
        self.assertEqual(task.frames, 1)
        self.assertIn("检测到战斗结算状态，战斗完成", task.logs)

    @patch("src.tasks.mixin.battle_mixin.AutoCombatLogic")
    def test_battle_restarts_when_combat_returns_during_settlement_wait(self, combat_logic):
        combat_logic.return_value.run.side_effect = [True, True]
        task = _BattleHarness()
        task.combat = True
        task.settlement_results = [False, True]

        result = BattleMixin.auto_battle(task)

        self.assertTrue(result)
        self.assertEqual(combat_logic.return_value.run.call_count, 2)
        self.assertEqual(task.frames, 2)

    def test_team_recovery_ignores_confirmed_dead_slots(self):
        task = type("TeamMatchHarness", (), {})()
        task._battle_team_disabled_slots = {1}
        battle_team = ["佩丽卡", "狼卫", "陈千语", "管理员"]

        self.assertTrue(
            BattleMixin._is_detected_team_frame_matched(
                task,
                ["佩丽卡", "?", "陈千语", "管理员"],
                battle_team,
                False,
            )
        )
        self.assertFalse(
            BattleMixin._is_detected_team_frame_matched(
                task,
                ["佩丽卡", "?", "?", "管理员"],
                battle_team,
                False,
            )
        )
        self.assertTrue(
            BattleMixin._is_detected_team_frame_matched(
                task,
                ["?", "?", "?", "?"],
                battle_team,
                True,
            )
        )

    def test_all_ultimate_ready_probe_reuses_current_team_slot_mapping(self):
        task = type("UltReadyHarness", (), {})()
        task._battle_member_count = 3
        calls = []
        task._find_battle_ult = lambda feature: calls.append(feature) or object()

        self.assertTrue(BattleMixin.are_all_battle_ults_ready(task))
        self.assertEqual(calls, ["ult_1", "ult_2", "ult_3"])

    def test_all_ultimate_ready_probe_stops_on_missing_slot(self):
        task = type("UltReadyHarness", (), {})()
        task._battle_member_count = 4
        calls = []
        task._find_battle_ult = lambda feature: calls.append(feature) or (None if feature == "ult_3" else object())

        self.assertFalse(BattleMixin.are_all_battle_ults_ready(task))
        self.assertEqual(calls, ["ult_1", "ult_2", "ult_3"])

    def test_all_ultimate_ready_probe_requires_known_member_count(self):
        task = type("UltReadyHarness", (), {})()
        task._battle_member_count = 0
        task._find_battle_ult = lambda feature: object()

        self.assertFalse(BattleMixin.are_all_battle_ults_ready(task))

    def test_alt_ult_records_release_before_wait_and_team_detection(self):
        task = _UltHarness(ULT_RELEASE_MODE_ALT)

        self.assertTrue(BattleMixin.use_ult(task, "2"))
        self.assertEqual(
            task.events,
            [
                ("down", "alt"),
                ("press", "2"),
                ("up", "alt"),
                ("timestamp", None),
                ("detect", {"time_out": 1, "require_four_unknown": True}),
                ("detect", {}),
            ],
        )
        self.assertEqual(task._last_ult_release_time, 42)

    def test_alt_ult_can_skip_team_recovery_for_timed_scheduler(self):
        task = _UltHarness(ULT_RELEASE_MODE_ALT)

        self.assertTrue(BattleMixin.use_ult(task, "2", wait_for_team_recovery=False))
        self.assertEqual(
            task.events,
            [
                ("down", "alt"),
                ("press", "2"),
                ("up", "alt"),
                ("timestamp", None),
            ],
        )
        self.assertEqual(task._last_ult_release_time, 42)

    def test_hold_ult_records_release_immediately_after_key_up(self):
        task = _UltHarness(ULT_RELEASE_MODE_HOLD)

        self.assertTrue(BattleMixin.use_ult(task, "3"))
        self.assertEqual(
            task.events,
            [
                ("down", "3"),
                ("detect", {"time_out": 1, "require_four_unknown": True}),
                ("up", "3"),
                ("timestamp", None),
                ("detect", {}),
            ],
        )
        self.assertEqual(task._last_ult_release_time, 42)

    def test_ultimate_hud_freeze_requires_both_confirmed_boundaries(self):
        for mode in (ULT_RELEASE_MODE_ALT, ULT_RELEASE_MODE_HOLD):
            with self.subTest(mode=mode):
                task = _UltHarness(mode)
                task._has_detected_team_member = Mock(side_effect=[True, True])
                with patch("src.tasks.mixin.battle_mixin.time.monotonic", side_effect=[10.0, 12.0]):
                    self.assertTrue(BattleMixin.use_ult(task, "2"))
                self.assertEqual(task._last_ult_hud_frozen_seconds, 2.0)

                # No recovery confirmation: do not credit a guessed freeze duration.
                task._has_detected_team_member = Mock(side_effect=[True, False])
                with patch("src.tasks.mixin.battle_mixin.time.monotonic", return_value=20.0):
                    self.assertTrue(BattleMixin.use_ult(task, "2"))
                self.assertEqual(task._last_ult_hud_frozen_seconds, 0.0)

                # Neither an absent HUD nor an Alt no-wait release proves a freeze.
                task._has_detected_team_member = Mock(side_effect=[False, True])
                self.assertTrue(BattleMixin.use_ult(task, "2"))
                self.assertEqual(task._last_ult_hud_frozen_seconds, 0.0)

    def test_combat_exit_counter_reuses_existing_detection(self):
        task = _CombatExitHarness()

        self.assertFalse(BattleMixin.is_combat_ended(task, True))
        self.assertTrue(BattleMixin.is_combat_ended(task, True))
        self.assertEqual(task.exit_check_count, 0)

    def test_click_confirm_waits_for_disappearance_without_fixed_sleep(self):
        task = _ConfirmHarness()

        result = task.click_confirm(disappear_time_out=2)

        self.assertTrue(result)
        self.assertEqual(task.clicks, [{}])
        self.assertEqual(task.wait_timeouts, [2])
        self.assertEqual(task.sleeps, [])

    def test_click_confirm_keeps_explicit_after_sleep_contract(self):
        task = _ConfirmHarness()

        result = task.click_confirm(after_sleep=0.5, disappear_time_out=0)

        self.assertTrue(result)
        self.assertEqual(task.wait_timeouts, [])
        self.assertEqual(task.sleeps, [0.5])

    def test_click_confirm_keeps_delay_after_rechecked_confirmation(self):
        task = _RepeatingConfirmHarness()

        result = task.click_confirm(after_sleep=0.5, recheck_time=1)

        self.assertTrue(result)
        self.assertEqual(len(task.clicks), 2)
        self.assertEqual(task.sleeps, [0.5, 1, 0.5])

    def test_task_map_transition_uses_feature_and_stability_waits(self):
        task = _TaskMapHarness()

        result = MapMixin.task_to_transfer_point(task, need_location_list=[])

        self.assertTrue(result)
        self.assertEqual(task.keys, [("j", {})])
        self.assertEqual(task.click_kwargs, [{}])
        self.assertEqual(task.stable_waits, 1)
        self.assertEqual(task.wait_calls[-1]["settle_time"], 2.0)

    def test_task_map_transition_requires_world_esc_after_transfer(self):
        task = _TaskMapHarness(arrived=False)

        result = MapMixin.task_to_transfer_point(task, need_location_list=[])

        self.assertFalse(result)

    def test_in_team_rejects_missing_physical_slot_even_with_digit_hits(self):
        boxes = [Box(index * 100, 10, 20, 20) for index in range(1, 4)]

        class StubTask:
            _battle_member_count = 0

            def _battle_feature_boxes(self, prefix):
                return boxes

            def find_one(self, feature, box):
                matches = {
                    ("skill_1", boxes[0].x): Box(101, 11, 10, 10, confidence=0.99),
                    ("skill_2", boxes[1].x): None,
                    ("skill_3", boxes[2].x): Box(301, 11, 10, 10, confidence=0.98),
                }
                return matches.get((feature, box.x))

            def log_debug(self, message):
                self.last_log = message

        task = StubTask()
        self.assertFalse(BattleMixin.in_team(task))
        self.assertEqual(task._battle_member_count, 0)

    def test_in_team_rejects_two_boxes_instead_of_four_fixed_positions(self):
        boxes = [Box(index * 100, 10, 20, 20) for index in range(1, 3)]

        class StubTask:
            _battle_member_count = 0

            def _battle_feature_boxes(self, prefix):
                return boxes

            def find_one(self, feature, box):
                if feature == "skill_1" and box.x == boxes[0].x:
                    return Box(101, 11, 10, 10, confidence=0.99)
                return None

            def log_debug(self, message):
                self.last_log = message

        task = StubTask()
        self.assertFalse(BattleMixin.in_team(task))
        self.assertEqual(task._battle_member_count, 0)

    def test_in_team_accepts_skill_one_in_last_slot(self):
        boxes = [Box(index * 100, 10, 20, 20) for index in range(1, 5)]

        class StubTask:
            _battle_member_count = 0
            frame = None

            def _battle_feature_boxes(self, prefix):
                return boxes

            def find_one(self, feature, box):
                if feature == "skill_1" and box.x == boxes[-1].x:
                    return Box(401, 11, 10, 10, confidence=0.99)
                return None

            def log_debug(self, message):
                self.last_log = message

            def detect_team_slot(self, slot, frame=None):
                return "known" if slot == 0 else "?"

        task = StubTask()
        self.assertTrue(BattleMixin.in_team(task))
        self.assertEqual(task._battle_member_count, 1)

    def test_detect_team_stable_ignores_all_unknown_slots(self):
        import numpy as np

        class StubTask:
            frame = np.zeros((10, 10, 3), dtype=np.uint8)
            _battle_team: ClassVar = ["余烬", "赵昭"]
            detect_calls = 0

            def next_frame(self):
                return object()

            def detect_team(self, _frame):
                self.detect_calls += 1
                return ["?", "?", "?", "?"]

            def sleep(self, _interval):
                pass

        task = StubTask()

        self.assertEqual(
            BattleMixin.detect_team_stable(task, max_attempts=3, confidence=2),
            (["?"], False),
        )
        self.assertEqual(task.detect_calls, 3)

    def test_detect_team_stable_accepts_recognized_team(self):
        class StubTask:
            def __init__(self):
                self.detect_calls = 0

            def active_time(self):
                # 利用 detect_team 的调用次数模拟时间推进
                return float(self.detect_calls)

            def next_frame(self):
                return object()

            def detect_team(self, _frame):
                self.detect_calls += 1
                return ["first", "second", "third", "fourth"]

            def sleep(self, _interval):
                pass

        task = StubTask()

        self.assertEqual(
            BattleMixin.detect_team_stable(task, max_attempts=3, confidence=2),
            (["first", "second", "third", "fourth"], True),
        )
        self.assertEqual(task.detect_calls, 2)

    @patch.object(BattleMixin, "detect_team")
    def test_detected_team_member_rechecks_current_frame(self, detect_team):
        """_has_detected_team_member 会用最新帧重新调用 detect_team 匹配。"""
        detect_team.return_value = ["余烬", "别礼"]

        class StubTask(BattleMixin):
            _battle_team: ClassVar = ["余烬", "别礼"]
            _call_count = 0

            def __init__(self):
                pass

            def active_time(self):
                return self._call_count * 0.1  # 递增时间，确保循环终会超时

            def next_frame(self):
                self._call_count += 1
                import numpy as np

                return np.zeros((10, 10, 3), dtype=np.uint8)

            def log_info(self, message):
                pass

        task = StubTask()
        self.assertTrue(BattleMixin._has_detected_team_member(task))
        self.assertEqual(detect_team.call_count, 2)


if __name__ == "__main__":
    unittest.main()

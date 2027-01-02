import re
import threading
import types
import unittest
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import ANY, Mock, call, patch

from src.data.FeatureList import FeatureList as fL
from src.data.world_map import stages_cost
from src.tasks.mixin.navigation_detection_scope import get_navigation_detection_scope
from src.tasks.mixin.search_mixin import SearchMixin
from src.tasks.onetime.BattleTask import BattleContext, BattleTask


class _ToEndTaskHarness:
    def __init__(self):
        self.events = []
        self._now = 0.0
        self.width = 1920
        self.height = 1080
        self.box = SimpleNamespace(bottom_right=object())
        self.lang = SimpleNamespace(
            daily_battle_mixin=SimpleNamespace(
                k_b8a81b7a="abandon",
                k_39d12e73_1="claim",
            )
        )

    def wait_ocr(self, **kwargs):
        self.events.append("ocr_miss")

    def find_one(self, **kwargs):
        return None

    def wait_feature(self, **kwargs):
        if kwargs["feature"] == fL.space_get_claim:
            self.events.append("icon_miss")
        return None

    def click(self, *args, **kwargs):
        self.events.append(("click", kwargs.get("key")))

    def send_key_down(self, key):
        self.events.append(("down", key))

    def send_key_up(self, key):
        self.events.append(("up", key))

    def yolo_detect(self, *args, **kwargs):
        self.events.append("yolo_hit")
        return [SimpleNamespace(x=200, y=300, width=20, height=20)]

    def find_feature(self, *args, **kwargs):
        self.events.append("feature_hit")
        return SimpleNamespace(x=200, y=300, width=20, height=20)

    def box_of_screen(self, *args, **kwargs):
        return object()

    def align_ocr_or_find_target_to_center(self, *args, **kwargs):
        self.events.append("align")
        scope = get_navigation_detection_scope(self)
        kind = "yolo" if kwargs.get("use_yolo") else "feature"
        self.events.append(("seed", scope.latest(kind, args[0]) is not None))
        return False

    def move_keys(self, *args, **kwargs):
        self.events.append("move")

    def active_and_send_mouse_delta(self, *args, **kwargs):
        self.events.append("mouse_delta")

    def rotate_search(self, check_func, **kwargs):
        self.events.append("rotate")
        return check_func()

    def strafe_search(self, check_func, **kwargs):
        self.events.append("strafe")
        return check_func()

    def sleep(self, timeout):
        self._now += timeout
        self.events.append(("sleep", timeout))

    def active_time(self):
        return self._now

    def scale_distance(self, value):
        return value

    def mark_task_failure(self, message, **kwargs):
        self.events.append(("failure", message))

    def log_info(self, *args, **kwargs):
        pass


def _make_impl(task):
    """裸 BattleTask 实例绑定 harness 的属性与方法，避免触发框架 __init__/property。"""
    impl = BattleTask.__new__(BattleTask)
    impl.__dict__.update(vars(task))
    for name in dir(_ToEndTaskHarness):
        if name.startswith("_"):
            continue
        member = getattr(_ToEndTaskHarness, name)
        if callable(member):
            setattr(impl, name, types.MethodType(member, impl))
    return impl


class TestDailyBattleToEnd(unittest.TestCase):
    def test_reward_tier_requires_current_on_target_row(self):
        task = _ToEndTaskHarness()
        task.REWARD_TIER_STAGE_SET = BattleTask.REWARD_TIER_STAGE_SET
        task.REWARD_TIER_KEEP = BattleTask.REWARD_TIER_KEEP
        task.REWARD_TIER_LOW = BattleTask.REWARD_TIER_LOW
        task.REWARD_TIER_HIGH = BattleTask.REWARD_TIER_HIGH
        task.battle_ctx = BattleContext(stage_name="技能提升", stage_reward_tier_override="高阶")
        task.lang.daily_battle_mixin = SimpleNamespace(
            k_a6ee3a67=re.compile("切换奖励"), k_25e74dce=re.compile("当前"), k_70b20820=re.compile("选择")
        )
        task.wait_click_ocr = Mock(return_value=False)
        task.wait_until = lambda condition, **kwargs: condition()
        task.safe_back = Mock(return_value=True)
        task.click = Mock()
        self.assertFalse(BattleTask._switch_stage_reward_tier(task))

        task.wait_click_ocr.return_value = True
        high = SimpleNamespace(name="当前", center=lambda: (480, 415))
        low = SimpleNamespace(name="选择", center=lambda: (480, 705))
        task.ocr = Mock(return_value=[high, low])
        self.assertTrue(BattleTask._switch_stage_reward_tier(task))
        task.click.assert_not_called()

        task.battle_ctx.stage_reward_tier_override = "低阶"
        task.ocr.side_effect = [[high, low], [high]]
        self.assertFalse(BattleTask._switch_stage_reward_tier(task))
        task.click.assert_called_once_with(low)

    def test_double_claim_uses_selected_multiplier_and_keeps_last_single_run(self):
        for stamina, permit, expected, clicks in [
            (120, True, 40, [1, 2]),
            (120, False, 80, [1, 2, 1]),
            (40, True, 0, [1]),
        ]:
            with self.subTest(stamina=stamina, permit=permit):
                task = Mock(_battle_stage_cost=40, battle_ctx=BattleContext(left_ticket=stamina))
                task.config = {BattleTask.CFG_DOUBLE_CLAIM: True}
                task.CFG_DOUBLE_CLAIM = BattleTask.CFG_DOUBLE_CLAIM
                task._select_claim_multiplier = lambda task=task: BattleTask._select_claim_multiplier(task)
                task.box_of_screen.side_effect = lambda *coords: coords
                task.wait_feature.side_effect = [True, True, permit, True]
                self.assertEqual(BattleTask.get_claim(task), expected)
                options = [fL.battle_cost_x1 if n == 1 else fL.battle_cost_x2 for n in clicks]
                self.assertEqual(
                    [entry.kwargs["feature"] for entry in task.wait_click_feature.call_args_list],
                    [*options, fL.skip_dialog_confirm],
                )
                if 2 in clicks:
                    box = task.wait_feature.call_args_list[2].kwargs["box"]
                    self.assertTrue(box[0] < 1544 / 1920 < box[2] and box[1] < 658 / 1080 < box[3])

    def test_missing_single_check_retries_without_claiming(self):
        task = Mock(_battle_stage_cost=40, battle_ctx=BattleContext(left_ticket=120))
        task._select_claim_multiplier = lambda: BattleTask._select_claim_multiplier(task)

        def wait(feature, **kwargs):
            if feature == fL.get_claim_page:
                return True
            self.assertEqual(feature, fL.battle_claim_checked)
            kwargs["post_action"]()
            return False

        task.wait_feature.side_effect = wait
        self.assertIsNone(BattleTask.get_claim(task))
        task.find_one.assert_called_once_with(fL.battle_cost_x1, box=task.wait_click_feature.call_args.kwargs["box"])
        task.click.assert_called_once_with(task.find_one.return_value, after_sleep=0.2)
        task.wait_click_feature.assert_called_once()
        task.mark_task_failure.assert_called_once()

    def test_gather_reward_rechecks_real_ocr_before_clicking(self):
        class Task(BattleTask):
            def __init__(self):
                self.now = 0
                self._executor = SimpleNamespace(
                    exit_event=threading.Event(),
                    wait_scene_timeout=1,
                    wait_until_settle_time=0,
                    reset_scene=lambda: None,
                )
                self.battle_ctx = BattleContext()
                self.lang = SimpleNamespace(daily_battle_mixin=SimpleNamespace(k_39d12e73_1="claim"))
                self.box_of_screen = Mock(return_value=object())
                self._open_index = Mock()
                self.to_stage = Mock(return_value=True)
                self._transfer_to_gather_stage = Mock(return_value=False)
                self._prepare_gather_navigation = Mock(return_value=False)
                self.log_info = Mock()
                self.tr = lambda message: message
                self.mark_task_failure = Mock()
                self.click_with_alt = Mock()
                self.find_one = Mock(return_value=object())

            def active_time(self):
                return self.now

            def next_frame(self):
                self.now += 0.1
                return object()

            def sleep(self, seconds):
                self.now += seconds

        for recheck in (None, ["moved"]):
            with self.subTest(recheck=recheck):
                task = Task()
                task.ocr = Mock(side_effect=[["old"], ["old"], recheck])
                with patch("src.tasks.onetime.BattleTask.gather_retransfer_learning", return_value=nullcontext(None)):
                    self.assertEqual(task._gather_retry_navigate(), recheck is not None)
                if recheck is None:
                    task.click_with_alt.assert_not_called()
                    task.find_one.assert_not_called()
                else:
                    task.click_with_alt.assert_called_once_with(recheck, after_sleep=0)
                    task.find_one.assert_called_once()

    def test_failed_gather_navigation_cannot_enter_activation(self):
        task = SimpleNamespace(battle_ctx=BattleContext(), navigate_to_gather=Mock(return_value=False))
        self.assertFalse(BattleTask.battle_gather(task))

    def test_failed_gather_retry_navigation_cannot_claim_reward(self):
        task = Mock()
        task._navigate_via_zip_line.return_value = False
        task.navigate_until_target.return_value = False
        self.assertFalse(BattleTask._gather_retry_navigate(task))
        task.navigate_until_target.assert_called_once()
        task.wait_ocr.assert_not_called()
        task.wait_click_ocr.assert_not_called()

    def test_gather_retry_requires_reward_page_after_claim_click(self):
        for page in (None, object()):
            with self.subTest(page=bool(page)):
                task = Mock()
                task.battle_ctx = BattleContext()
                task.lang.daily_battle_mixin.k_39d12e73_1 = "claim"
                task._transfer_to_gather_stage.return_value = False
                task._prepare_gather_navigation.return_value = False
                task.wait_ocr.return_value = [object()]
                task.wait_click_ocr.return_value = True
                task.wait_feature.return_value = page
                self.assertEqual(BattleTask._gather_retry_navigate(task), bool(page))
                task.wait_click_ocr.assert_called_once()
                task.wait_feature.assert_called_once_with(
                    feature=fL.get_claim_page, time_out=3, raise_if_not_found=False
                )
                task.click_confirm.assert_not_called()

    def test_gather_retry_extra_mode_does_not_require_reward_page(self):
        task = Mock()
        task.battle_ctx = BattleContext(is_extra_mode=True)
        task.lang.daily_battle_mixin.k_b8a81b7a = "abandon"
        task._transfer_to_gather_stage.return_value = False
        task._prepare_gather_navigation.return_value = False
        task.wait_ocr.return_value = [object()]
        task.wait_click_ocr.return_value = True
        self.assertTrue(BattleTask._gather_retry_navigate(task))
        task.click_confirm.assert_called_once()
        task.wait_feature.assert_not_called()

    def test_to_battle_passes_recovery_and_only_starts_after_entry(self):
        for entered in (True, False):
            with self.subTest(entered=entered):
                task = Mock()
                task.battle_ctx = BattleContext(category_name="normal")
                task.wait_battle_space.return_value = entered
                task.auto_battle.return_value = True
                recovery = Mock()
                with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
                    self.assertEqual(BattleTask.to_battle(task, transition_recovery=recovery), entered)
                task.wait_battle_space.assert_called_once_with(transition_recovery=recovery)
                self.assertEqual(task.auto_battle.call_count, int(entered))
                self.assertEqual(task.start_touch_challenge.call_count, int(entered))

    def test_to_battle_does_not_start_when_challenge_fails(self):
        task = Mock()
        task.battle_ctx = BattleContext(category_name="危境再现")
        task.wait_battle_space.return_value = True
        task.start_touch_challenge.return_value = False
        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(BattleTask.to_battle(task))
        task.auto_battle.assert_not_called()

    def test_recycle_recovery_checks_current_entry_button(self):
        task = Mock()
        task.battle_ctx = BattleContext(left_ticket=100)
        task._battle_stage_cost = 20
        button = object()
        task.find_one.side_effect = [None, button, None, button]
        task.get_claim.return_value = 80
        task.to_end.side_effect = [True, False]

        def enter(transition_recovery):
            transition_recovery()
            transition_recovery()
            return True

        task.to_battle.side_effect = enter
        self.assertFalse(BattleTask.battle_recycle(task))

        entry_box = task.box_of_screen.return_value
        self.assertEqual(
            [call.kwargs for call in task.find_one.call_args_list],
            [
                {"feature": fL.give_gift, "box": entry_box},
                {"feature": fL.give_gift, "box": entry_box},
                {"feature": fL.restart_battle, "vertical_variance": 0.1},
                {"feature": fL.restart_battle, "vertical_variance": 0.1},
            ],
        )
        self.assertEqual(task.click.call_count, 2)
        task.to_restart.assert_called_once_with()

    def test_failed_claim_stops_before_leaving_or_running_extra(self):
        task = Mock(_battle_stage_cost=40, battle_ctx=BattleContext(left_ticket=40, extra_run_limit=1))
        task.get_claim = lambda: BattleTask.get_claim(task)
        task._select_claim_multiplier.return_value = 1
        task.wait_click_feature.return_value = False
        task.find_feature.side_effect = AssertionError("unexpected leave battle search")

        self.assertFalse(BattleTask.battle_recycle(task))
        self.assertFalse(task.wait_click_feature.call_args.kwargs["raise_if_not_found"])
        self.assertEqual(task.battle_ctx.left_ticket, 40)

    def test_recycle_does_not_wait_for_battle_after_failed_restart(self):
        task = Mock()
        task.battle_ctx = BattleContext(left_ticket=100)
        task._battle_stage_cost = 20
        task.get_claim.return_value = 80
        task.to_restart.return_value = False

        self.assertFalse(BattleTask.battle_recycle(task))

        self.assertEqual(task.to_battle.call_count, 1)

    def test_stage_cost_is_numeric_property(self):
        category, expected_cost = next(iter(stages_cost.items()))
        task = BattleTask.__new__(BattleTask)
        task.battle_ctx = BattleContext(category_name=category)

        self.assertEqual(task._battle_stage_cost, expected_cost)

    def test_yolo_hit_disables_subsequent_middle_clicks(self):
        task = _ToEndTaskHarness()
        feature = _make_impl(task)
        feature.battle_ctx = BattleContext(category_name="normal")

        with patch(
            "src.tasks.onetime.BattleTask.is_world_map_text",
            return_value=False,
        ):
            result = feature.to_end()

        self.assertFalse(result)
        middle_click_indexes = [index for index, event in enumerate(task.events) if event == ("click", "middle")]
        self.assertEqual(0, len(middle_click_indexes))
        self.assertEqual(4, task.events.count("icon_miss"))
        self.assertEqual(0, task.events.count("rotate"))
        self.assertEqual(1, task.events.count("strafe"))
        self.assertIn(("seed", True), task.events)
        self.assertIsNone(get_navigation_detection_scope(feature))

    def test_gather_hit_also_preserves_view_and_seeds_alignment(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="gather")

        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=True):
            self.assertFalse(feature.to_end())

        self.assertNotIn(("click", "middle"), feature.events)
        self.assertEqual(0, feature.events.count("rotate"))
        self.assertIn(("seed", True), feature.events)

    def test_recent_detection_is_forwarded_without_extra_rotation(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        checks = iter([True, True, False])

        def detect(*args, **kwargs):
            if next(checks, False):
                return [SimpleNamespace(x=200, y=300, width=20, height=20)]
            return []

        feature.yolo_detect = detect
        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(feature.to_end())

        self.assertEqual(0, feature.events.count("rotate"))
        self.assertNotIn(("click", "middle"), feature.events)
        self.assertIn(("seed", True), feature.events)

    def test_rotating_search_stops_at_first_detection(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature.rotate_search = types.MethodType(SearchMixin.rotate_search, feature)
        feature._executor = SimpleNamespace(method=SimpleNamespace(width=1920))

        def detect(*args, **kwargs):
            if "mouse_delta" in feature.events:
                return [SimpleNamespace(x=200, y=300, width=20, height=20)]
            return []

        feature.yolo_detect = detect
        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(feature.to_end())

        self.assertEqual(1, feature.events.count("mouse_delta"))
        self.assertIn(("seed", True), feature.events)
        self.assertEqual(1, feature.events.count(("click", "middle")))

    def test_misleading_claim_icon_does_not_confirm_reward_arrival(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature.click_with_alt = Mock()
        feature.wait_feature = Mock(
            side_effect=lambda **kwargs: object() if kwargs["feature"] == fL.space_get_claim else kwargs["pre_action"]()
        )
        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(feature.to_end())
        self.assertEqual(feature.click_with_alt.call_count, 3)
        feature.wait_feature.assert_any_call(
            feature=fL.get_claim_page, pre_action=ANY, time_out=5, raise_if_not_found=False
        )
        self.assertIn("align", feature.events)

    def test_claim_retry_uses_fresh_prompt_and_skips_missing_prompt(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature.log_info = Mock()
        first, moved = object(), object()
        prompts = iter([object(), object(), first, None, moved])
        feature.click_with_alt = Mock()

        def wait_page(*, feature, pre_action=None, **kwargs):
            if feature == fL.space_get_claim:
                return next(prompts)
            self.assertEqual(feature, fL.get_claim_page)
            for _ in range(3):
                pre_action()
            return object()

        feature.wait_feature = Mock(side_effect=wait_page)
        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertTrue(feature.to_end())
        self.assertEqual(feature.click_with_alt.call_args_list, [call(first), call(moved)])
        self.assertEqual(feature.wait_feature.call_count, 6)
        logs = [entry.args[0] for entry in feature.log_info.call_args_list]
        self.assertIn("未识别到领取提示，跳过点击", logs)
        self.assertIn("已进入奖励页", logs)

    def test_existing_reward_page_does_not_move_or_click(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature.find_one = Mock(return_value=object())
        feature.wait_ocr = Mock()
        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertTrue(feature.to_end())
        feature.wait_ocr.assert_not_called()
        self.assertEqual(feature.events, [])

    def test_rotate_search_sine_path_uses_preview_defaults_and_keeps_legacy_yaw_budget(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature._executor = SimpleNamespace(method=SimpleNamespace(width=1920, height=1080))
        moves = []
        sleeps = []
        checks = 0

        feature.active_and_send_mouse_delta = lambda **kwargs: moves.append(kwargs)
        feature.sleep = lambda timeout: sleeps.append(timeout)

        def check():
            nonlocal checks
            checks += 1
            return False

        result = SearchMixin.rotate_search(
            feature,
            check,
            segments=40,
            step_ratio=0.1,
            between_delay=0.1,
        )

        self.assertIsNone(result)
        self.assertEqual(80, checks)
        self.assertEqual(80, len(moves))
        self.assertEqual(40 * int(feature.width * 0.1), sum(move["dx"] for move in moves))
        self.assertAlmostEqual(4.0, sum(sleeps))
        self.assertAlmostEqual(40 * 2 * 0.005, sum(move["delay"] * move["steps"] for move in moves))

        cumulative_pitch = 0
        pitch_positions = []
        for move in moves:
            cumulative_pitch += move["dy"]
            pitch_positions.append(cumulative_pitch)

        self.assertEqual([0] * 10, [pitch_positions[index - 1] for index in range(8, 81, 8)])
        self.assertEqual(240, max(pitch_positions))
        self.assertEqual(-240, min(pitch_positions))

    def test_to_end_restores_methods_after_task_stop(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        original = dict(vars(feature))

        with (
            patch("src.tasks.onetime.BattleTask.is_world_map_text", side_effect=RuntimeError("stopped")),
            self.assertRaisesRegex(RuntimeError, "stopped"),
        ):
            feature.to_end()

        self.assertEqual(original, vars(feature))

    def test_middle_reset_still_runs_when_marker_is_missing(self):
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature.yolo_detect = lambda *args, **kwargs: []

        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(feature.to_end())

        self.assertIn(("click", "middle"), feature.events)
        self.assertEqual(1, feature.events.count("rotate"))

    def test_normal_reward_search_has_no_redundant_one_second_sleep(self):
        task = _ToEndTaskHarness()
        task = _ToEndTaskHarness()
        task.yolo_detect = lambda *args, **kwargs: []
        feature = _make_impl(task)
        feature.battle_ctx = BattleContext(category_name="normal")

        with patch(
            "src.tasks.onetime.BattleTask.is_world_map_text",
            return_value=False,
        ):
            result = feature.to_end()

        self.assertFalse(result)
        self.assertNotIn(("sleep", 1), task.events)

    def test_rotation_miss_runs_escape_scan_until_exhausted(self):
        """旋转整圈落空且没到点位时，必须走满兜底的每一轮（中键复位 + 按住 D）。"""
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature.yolo_detect = lambda *args, **kwargs: []

        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(feature.to_end())

        self.assertEqual(1, feature.events.count("rotate"))
        self.assertEqual(BattleTask.ESCAPE_ATTEMPTS, feature.events.count(("down", BattleTask.ESCAPE_MOVE_KEY)))
        self.assertEqual(BattleTask.ESCAPE_ATTEMPTS, feature.events.count(("up", BattleTask.ESCAPE_MOVE_KEY)))
        # 秘境类没有二次寻路可退，必须走 mark_task_failure 带上现场截图
        self.assertIn(("failure", "未找到战斗奖励点"), feature.events)

    def test_escape_hit_continues_into_alignment(self):
        """兜底命中后要接着走对中，不能把结果丢掉直接判负。"""
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature.yolo_detect = lambda *args, **kwargs: []
        feature._escape_blocked_view = Mock(return_value=SimpleNamespace(x=1, y=1, width=2, height=2))

        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(feature.to_end())

        feature._escape_blocked_view.assert_called_once()
        self.assertIn("align", feature.events)

    def test_escape_skipped_when_marker_already_found(self):
        """旋转已经扫到终点时不得再平移，否则会把刚找到的目标带出视野。"""
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature._escape_blocked_view = Mock(return_value=None)

        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            feature.to_end()

        feature._escape_blocked_view.assert_not_called()

    def test_escape_skipped_when_recent_observation_exists(self):
        """旋转期间闪现过一帧、观测还在有效期内时，也不得再按 D 平移。"""
        feature = _make_impl(_ToEndTaskHarness())
        feature.battle_ctx = BattleContext(category_name="normal")
        feature._escape_blocked_view = Mock(return_value=None)
        box = SimpleNamespace(x=200, y=300, width=20, height=20)
        armed = {"on": False}
        feature.yolo_detect = lambda *args, **kwargs: [box] if armed["on"] else []

        def rotate_miss_but_observe(check_func):
            """旋转本身落空，但期间命中过一帧，作用域会把它记成观测。"""
            feature.events.append("rotate")
            armed["on"] = True
            feature.yolo_detect(name="battle_end", box=object(), conf=0.7)
            armed["on"] = False
            return None

        feature.rotate_search = rotate_miss_but_observe

        with patch("src.tasks.onetime.BattleTask.is_world_map_text", return_value=False):
            self.assertFalse(feature.to_end())

        feature._escape_blocked_view.assert_not_called()


if __name__ == "__main__":
    unittest.main()

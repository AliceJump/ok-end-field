"""720P PC 战斗策略用例。移植来源与许可见 docs/zh-CN/第三方组件声明.md。"""

# SPDX-License-Identifier: AGPL-3.0-only

import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from src.combat_720p.analyzer import Analyzer, Detection
from src.combat_720p.strategy import Strategy
from src.combat_720p.timeline import Timeline


def analyzer():
    frame = Mock(spec_set=Analyzer)
    frame.get_character_select.return_value = 1
    frame.get_character_combo_full.return_value = []
    frame.get_character_health_normal.return_value = [1, 2, 3, 4]
    frame.get_character_health_dangerous.return_value = []
    frame.get_enemy_attack_ground_dodge.return_value = False
    frame.get_enemy_dodge.return_value = False
    frame.get_enemy_dodge_compat.return_value = False
    frame.has_label_in_frames.return_value = True
    frame.get_enemy_locked.return_value = False
    frame.get_enemy_facing_back.return_value = False
    frame.get_enemy_facing_left.return_value = False
    frame.get_enemy_facing_right.return_value = False
    frame.has_label_in_duration.return_value = False
    frame.get_end_skill_full.return_value = []
    frame.get_energy_level.return_value = 0
    frame.get_character_combo_active.return_value = False
    frame.get_enemy_accumulating_power.return_value = False
    return frame


class TestCombat720pStrategy(unittest.TestCase):
    def test_lock_retries_require_both_time_and_frames_then_restart_cycle(self):
        strategy = Strategy({"enable_lock_target": True}, 0)
        frame = analyzer()
        for now, expected in (
            (0, [("lock", 0)]),
            (0.9, []),
            (1, []),
            (1.25, [("lock", 0)]),
            (1.5, []),
            (1.75, []),
            (2, []),
            (2.25, [("lock", 0)]),
            (3, []),
            (3.1, [("forward", 0), ("lock", 0)]),
            (4, []),
            (5, []),
            (6, [("lock", 0)]),
        ):
            with self.subTest(now=now):
                self.assertEqual(strategy.step(now, frame), expected)
        frame.has_label_in_duration.assert_called_with("EnemyLocked", 3, now=6)

    def test_lock_retry_uses_exact_elapsed_second_for_both_confirmation_and_attempt(self):
        # 0.14 + 1 以浮点数计算大于 1.14，按 Go 的整数 Duration 应当恰好允许重试。
        strategy = Strategy({"enable_lock_target": True}, 0.14)
        frame = analyzer()
        self.assertEqual(strategy.step(0.14, frame), [("lock", 0)])
        for now in (0.4, 0.7, 1.139999999):
            self.assertEqual(strategy.step(now, frame), [])
        self.assertEqual(strategy.step(1.14, frame), [("lock", 0)])
        for now in (1.4, 1.7, 2.139999999):
            self.assertEqual(strategy.step(now, frame), [])
        self.assertEqual(strategy.step(2.14, frame), [("lock", 0)])

    def test_locked_pursuit_checks_time_after_resetting_loss_timer(self):
        # noLockStart 采样时尚差 1 ns，随后 time.Since(lastDodgeAt) 恰好满五秒。
        clock = Mock(side_effect=[4.999999999, 5.0, 5.000000001, 5.000000002, 5.000000003, 5.000000004])
        frame = analyzer()
        frame.get_enemy_locked.return_value = True
        strategy = Strategy({"enable_lock_target": True}, 0, clock=clock)
        self.assertEqual(strategy.step(4.999999999, frame), [("forward", 0)])
        frame.has_label_in_duration.assert_called_once_with("EnemyLocked", 3, now=5.000000003)
        clock.side_effect = None
        clock.return_value = 10.000000001
        self.assertEqual(strategy.step(10.000000001, frame), [])
        clock.return_value = 10.000000002
        self.assertEqual(strategy.step(10.000000002, frame), [("forward", 0)])

    def test_pause_and_missing_hud_restart_loss_confirmation(self):
        strategy = Strategy({"enable_lock_target": True}, 0)
        frame = analyzer()
        frame.get_enemy_locked.return_value = True
        self.assertEqual(strategy.step(0, frame), [])
        frame.get_enemy_locked.return_value = False
        self.assertEqual(strategy.step(0.25, frame), [])
        self.assertEqual(strategy.step(0.5, frame), [])
        frame.has_label_in_frames.return_value = False
        self.assertEqual(strategy.step(3, frame), [])
        frame.has_label_in_frames.assert_called_with("CharacterSelect", 1, False)
        frame.has_label_in_frames.return_value = True
        self.assertEqual(strategy.step(3.75, frame), [])
        strategy.pause(4)
        self.assertEqual(strategy.step(4.75, frame), [])
        self.assertEqual(strategy.step(5, frame), [("lock", 0)])

    def test_direction_priority_and_delayed_queue_order(self):
        for direction in ("back", "left", "right"):
            with self.subTest(direction=direction):
                strategy = Strategy({
                    "enable_lock_target": True, "enable_health_dangerous_switch": True,
                    "enable_dodge": True, "enable_combo": True, "enable_skill": True, "enable_end_skill": True,
                }, 0)
                frame = analyzer()
                self.assertEqual(strategy.step(0, frame), [("lock", 0)])
                frame.get_enemy_facing_back.return_value = direction == "back"
                frame.get_enemy_facing_left.return_value = direction != "right"
                frame.get_enemy_facing_right.return_value = True
                frame.get_character_health_normal.return_value = [3, 2]
                frame.get_character_health_dangerous.return_value = [1]
                frame.has_label_in_duration.return_value = True
                frame.get_enemy_dodge.return_value = True
                frame.get_character_combo_active.return_value = True
                frame.get_end_skill_full.return_value = [4]
                frame.get_energy_level.return_value = 1
                self.assertEqual(strategy.step(3, frame), [("dodge", 0), ("combo", 0), ("ultimate", 4), ("skill", 1)])
                self.assertEqual(strategy.drain(3.0015), [(direction, 0), ("switch", 3)])
                self.assertEqual(strategy.drain(3.0035), [("sleep", 0), ("sleep", 0)])
                self.assertEqual(strategy.drain(3.0045), [("lock", 0)])
                self.assertEqual(strategy.drain(4), [])
                self.assertEqual(frame.mark_label_used.call_args_list, [call("EndSkillFull"), call("EnergyLevelFull")])

    def test_switch_due_during_decision_precedes_later_skill_in_same_drain(self):
        now = 10.0
        frame = analyzer()
        frame.get_character_health_dangerous.return_value = [1]
        frame.get_character_health_normal.return_value = [2]

        def read_energy(unused):
            nonlocal now
            now += 0.003
            return 1

        frame.get_energy_level.side_effect = read_energy
        strategy = Strategy({"enable_health_dangerous_switch": True, "enable_skill": True}, now, clock=lambda: now)
        self.assertEqual(strategy.step(now, frame), [("switch", 2), ("skill", 1)])
        self.assertEqual(strategy.drain(now + 1), [])

    def test_switch_delay_starts_at_enqueue_not_frame_capture(self):
        now = 0.0
        frame = analyzer()
        frame.get_character_health_normal.return_value = [2]

        def read_health():
            nonlocal now
            now = 0.050
            return [1]

        frame.get_character_health_dangerous.side_effect = read_health
        strategy = Strategy({"enable_health_dangerous_switch": True}, now, clock=lambda: now)
        self.assertEqual(strategy.step(now, frame), [])
        self.assertEqual(strategy.drain(now + 0.001), [("switch", 2)])

    def test_exact_millisecond_deadline_uses_elapsed_time(self):
        frame = analyzer()
        frame.get_character_health_normal.return_value = [2]
        frame.get_character_health_dangerous.return_value = [1]
        strategy = Strategy({"enable_health_dangerous_switch": True}, 0.017)
        self.assertEqual(strategy.step(0.017, frame), [])
        self.assertEqual(strategy.drain(0.017999999), [])
        self.assertEqual(strategy.drain(0.018), [("switch", 2)])

    def test_exit_unlock_is_queued_before_sampling_final_drain_cutoff(self):
        clock = Mock()
        frame = analyzer()
        frame.get_character_health_dangerous.return_value = [1]
        strategy = Strategy({"enable_health_dangerous_switch": True}, 0, clock=clock)
        for now, slot in ((0, 2), (0.0005, 3), (0.0008, 4)):
            clock.return_value = now
            frame.get_character_health_normal.return_value = [slot]
            self.assertEqual(strategy.step(now, frame), [])
        # 第一次切人早于解锁，第二次在解锁入队和出队之间到期，第三次仍在截止时间之后。
        clock.return_value = 0.0015
        self.assertEqual(strategy.finish(0.0014), [("switch", 2), ("lock", 0), ("switch", 3)])
        self.assertEqual(strategy.drain(0.0018), [("switch", 4)])

    def test_recovery_offsets_share_one_clock_even_when_facing_lookup_is_slow(self):
        now = 0.0
        frame = analyzer()
        strategy = Strategy({"enable_lock_target": True}, now, clock=lambda: now)
        self.assertEqual(strategy.step(now, frame), [("lock", 0)])

        def read_direction():
            nonlocal now
            now += 0.0025
            return True

        now = 3.0
        frame.get_enemy_facing_back.return_value = True
        frame.get_enemy_facing_left.side_effect = read_direction
        self.assertEqual(strategy.step(now, frame), [("back", 0), ("sleep", 0)])
        frame.get_enemy_facing_right.assert_called_once_with()
        self.assertEqual(strategy.drain(3.004), [("sleep", 0), ("lock", 0)])

    def test_ground_and_compat_dodge_reset_pursuit_timer(self):
        strategy = Strategy({"enable_dodge": True, "enable_dodge_compat": True, "enable_lock_target": True}, 0)
        frame = analyzer()
        frame.get_enemy_locked.return_value = True
        frame.get_enemy_attack_ground_dodge.return_value = True
        self.assertEqual(strategy.step(5, frame), [("dodge", 0)])
        frame.get_enemy_dodge_compat.assert_not_called()
        frame.get_enemy_attack_ground_dodge.return_value = False
        frame.get_enemy_dodge_compat.return_value = True
        self.assertEqual(strategy.step(6, frame), [("dodge", 0)])
        frame.get_enemy_dodge_compat.return_value = False
        frame.get_enemy_dodge.return_value = True
        self.assertEqual(strategy.step(10, frame), [])
        self.assertEqual(strategy.step(11, frame), [("forward", 0)])
        self.assertEqual(strategy.step(12, frame), [])
        frame.get_enemy_dodge.assert_not_called()

    def test_used_votes_need_fresh_majority_before_recasting(self):
        strategy = Strategy({"enable_skill": True, "enable_end_skill": True}, 0)
        frame = Analyzer()
        detections = [
            Detection("CharacterSelect", (45, 610, 10, 10), 1),
            Detection("CharacterHealthNormal", (45, 615, 10, 10), 1),
            Detection("CharacterHealthNormal", (125, 615, 10, 10), 1),
            Detection("EndSkillFull", (1230, 555, 10, 10), 1),
            Detection("EnergyLevelFull", (560, 640, 10, 10), 1),
        ]
        frame.update(0, detections)
        self.assertEqual(strategy.step(0, frame), [("ultimate", 2), ("skill", 1)])
        frame.update(0.1, detections)
        self.assertEqual(strategy.step(0.1, frame), [])
        frame.update(0.2, detections)
        self.assertEqual(strategy.step(0.2, frame), [("ultimate", 2), ("skill", 2)])

    def test_first_frame_count_and_first_ultimate_only(self):
        strategy = Strategy({"enable_end_skill": True}, 0)
        frame = analyzer()
        frame.get_character_health_normal.return_value = [1]
        frame.get_character_combo_full.return_value = [3, 4]
        frame.get_end_skill_full.return_value = [2, 4]
        self.assertEqual(strategy.step(0, frame), [])
        frame.mark_label_used.assert_called_once_with("EndSkillFull")
        frame.get_character_health_normal.return_value = [1, 2, 3, 4]
        frame.get_end_skill_full.return_value = [4, 3]
        self.assertEqual(strategy.step(1, frame), [("ultimate", 2)])
        self.assertEqual(strategy.character_count, 2)

    def test_overlapping_health_labels_cannot_create_a_fifth_operator(self):
        frame = analyzer()
        frame.get_character_health_normal.return_value = [1, 2, 3, 4]
        frame.get_character_health_dangerous.return_value = [1]
        frame.get_end_skill_full.return_value = [4]
        strategy = Strategy({"enable_end_skill": True}, 0)
        self.assertEqual(strategy.step(0, frame), [("ultimate", 4)])
        self.assertEqual(strategy.character_count, 4)

    def test_overlapping_health_labels_keep_timeline_slots_in_range(self):
        frame = analyzer()
        frame.get_character_health_dangerous.return_value = [1, 2, 3, 4]
        frame.get_end_skill_full.return_value = [4]
        timeline = Mock(spec_set=Timeline, finished=True, front=SimpleNamespace(kind="ultimate", slot=4))
        strategy = Strategy({}, 0, timeline)
        self.assertEqual(strategy.step(0, frame), [("ultimate", 4)])
        timeline.select.assert_called_once_with(0, 4, [], [4], 0, False)
        timeline.pop.assert_called_once_with()

    def test_interrupt_ignores_reserve_and_target_and_shares_skill_rotation(self):
        strategy = Strategy({
            "enable_lock_target": True, "enable_skill": True, "enable_break_accumulating_power": True,
            "reserve_skill_level": 2, "skill_mode_1": "never", "skill_mode_2": "once", "skill_mode_3": "",
        }, 0)
        frame = analyzer()
        frame.get_character_health_normal.return_value = [1, 2]
        frame.get_character_health_dangerous.return_value = [3]
        frame.get_energy_level.return_value = 1
        frame.get_enemy_accumulating_power.return_value = True
        self.assertEqual(strategy.step(0, frame), [("lock", 0), ("skill", 2)])
        frame.get_enemy_accumulating_power.assert_called_once_with(True)
        frame.get_enemy_accumulating_power.return_value = False
        frame.get_energy_level.return_value = 3
        self.assertEqual(strategy.step(0.1, frame), [])
        frame.has_label_in_duration.return_value = True
        frame.get_energy_level.return_value = 2
        self.assertEqual(strategy.step(0.2, frame), [])
        frame.get_energy_level.return_value = 3
        self.assertEqual(strategy.step(0.3, frame), [("skill", 3)])
        self.assertEqual(strategy.step(0.4, frame), [("skill", 3)])
        frame.get_energy_level.return_value = 0
        self.assertEqual(strategy.step(0.5, frame), [])
        self.assertEqual(frame.mark_label_used.call_args_list, [call("EnergyLevelFull")] * 5)

    def test_zero_count_falls_back_to_four_for_rotation_only(self):
        strategy = Strategy({
            "enable_skill": True, "skill_mode_1": "never", "skill_mode_2": "never",
            "skill_mode_3": "never", "skill_mode_4": "once",
        }, 0)
        frame = analyzer()
        frame.get_character_health_normal.return_value = []
        frame.get_energy_level.return_value = 1
        self.assertEqual(strategy.step(0, frame), [("skill", 4)])
        self.assertEqual(strategy.step(1, frame), [])
        self.assertEqual(strategy.character_count, 0)
        self.assertEqual(frame.mark_label_used.call_args_list, [call("EnergyLevelFull")] * 2)

    def test_timeline_uses_entry_snapshot_and_preserves_same_frame_defensive_order(self):
        action = SimpleNamespace(kind="skill", slot=2, no_energy_cost=False)
        timeline = Mock(spec_set=Timeline, finished=False, front=action)
        strategy = Strategy({
            "enable_dodge": True, "enable_lock_target": True, "enable_health_dangerous_switch": True,
            "enable_combo": False, "enable_skill": False, "reserve_skill_level": 2,
        }, 0, timeline)
        frame = analyzer()
        frame.get_character_combo_full.return_value = [1, 2, 3, 4]
        frame.get_character_health_normal.return_value = [1]
        frame.get_character_health_dangerous.return_value = [2]
        frame.get_enemy_attack_ground_dodge.return_value = True
        frame.has_label_in_duration.return_value = True
        frame.get_character_combo_active.return_value = True
        frame.get_energy_level.return_value = 1
        self.assertEqual(strategy.step(0, frame, selected=2, combos=[]), [
            ("dodge", 0), ("lock", 0), ("combo", 0), ("skill", 2),
        ])
        self.assertEqual(strategy.character_count, 2)
        frame.get_character_select.assert_not_called()
        frame.get_character_combo_full.assert_not_called()
        self.assertEqual(frame.get_character_combo_active.call_count, 2)
        frame.mark_label_used.assert_called_once_with("EnergyLevelFull")
        timeline.pop.assert_called_once_with()
        self.assertEqual(strategy.drain(0.001), [("switch", 1)])

    def test_timeline_selects_with_screen_slots_and_waits_for_ultimate(self):
        timeline = Mock(spec_set=Timeline, finished=True, front=None)

        def select(*args):
            timeline.finished = False
            timeline.front = SimpleNamespace(kind="ultimate", slot=2)
            return True

        timeline.select.side_effect = select
        strategy = Strategy({"skip_combo_cooldown": True, "enable_lock_target": True}, 0, timeline)
        frame = analyzer()
        frame.get_character_health_normal.return_value = [1, 2]
        frame.get_character_combo_full.return_value = [3]
        frame.get_character_combo_active.return_value = True
        frame.get_end_skill_full.return_value = [2]
        frame.get_energy_level.return_value = 2
        self.assertEqual(strategy.step(0, frame), [("lock", 0)])
        timeline.select.assert_not_called()
        frame.has_label_in_duration.return_value = True
        self.assertEqual(strategy.step(0.1, frame), [("combo", 0)])
        timeline.select.assert_called_once_with(0.1, 2, [3], [2], 2, True)
        frame.get_end_skill_full.return_value = [4]
        frame.has_label_in_duration.return_value = False
        self.assertEqual(strategy.step(0.2, frame), [("combo", 0)])
        timeline.pop.assert_not_called()
        frame.mark_label_used.assert_not_called()
        frame.has_label_in_duration.return_value = True
        self.assertEqual(strategy.step(0.3, frame), [("combo", 0), ("ultimate", 2)])
        timeline.pop.assert_called_once_with()
        frame.mark_label_used.assert_called_once_with("EndSkillFull")
        self.assertEqual(timeline.update.call_args_list, [call(0), call(0.1), call(0.2), call(0.3)])

    def test_timeline_skips_invalid_slot_and_marks_only_paid_skill(self):
        timeline = Mock(spec_set=Timeline, finished=False)
        timeline.front = SimpleNamespace(kind="skill", slot=3, no_energy_cost=False)
        strategy = Strategy({"enable_skill": True, "reserve_skill_level": 3}, 0, timeline)
        frame = analyzer()
        frame.get_character_health_normal.return_value = [1, 2]
        self.assertEqual(strategy.step(0, frame), [])
        timeline.pop.assert_called_once_with()
        timeline.front = SimpleNamespace(kind="skill", slot=2, no_energy_cost=False)
        self.assertEqual(strategy.step(1, frame), [])
        timeline.pop.assert_called_once_with()
        frame.get_energy_level.return_value = 1
        self.assertEqual(strategy.step(2, frame), [("skill", 2)])
        timeline.front = SimpleNamespace(kind="skill", slot=1, no_energy_cost=True)
        frame.get_energy_level.return_value = -1
        self.assertEqual(strategy.step(3, frame), [("skill", 1)])
        self.assertEqual(timeline.pop.call_count, 3)
        frame.mark_label_used.assert_called_once_with("EnergyLevelFull")

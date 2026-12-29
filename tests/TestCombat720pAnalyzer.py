# SPDX-License-Identifier: AGPL-3.0-only
# 画面分析规则的来源与许可见 docs/zh-CN/第三方组件声明.md。
import unittest

from src.combat_720p.analyzer import Analyzer, Detection


def hit(label, x=0, y=0, w=1, h=1):
    return Detection(label, (x, y, w, h), 0.9)


class TestCombat720pAnalyzer(unittest.TestCase):
    def setUp(self):
        self.a = Analyzer()

    def test_vote_counts_frames_including_empty_and_requires_strict_majority(self):
        a = self.a
        self.assertFalse(a.get_enemy_locked_reliable())
        locked = hit('EnemyLocked')
        detections = [locked, locked, locked]
        a.update(0, detections)
        detections.clear()
        self.assertTrue(a.get_enemy_locked_reliable())
        a.update(1, [])
        self.assertFalse(a.get_enemy_locked_reliable())
        self.assertFalse(a.get_enemy_locked())
        a.update(2, [locked])
        self.assertTrue(a.get_enemy_locked_reliable())
        a.update(3, [])
        self.assertFalse(a.get_enemy_locked_reliable())
        a.update(4, [locked])
        self.assertTrue(a.get_enemy_locked_reliable())
        a.update(5, [])
        self.assertFalse(a.get_enemy_locked_reliable())

    def test_history_pruning_and_inclusive_duration(self):
        a = self.a
        a.update(1, [hit('EnemyTarget', 339, 1, 2), hit('EnemyBossHealth'), hit('EnemyLocked')])
        a.update(4, [])
        self.assertTrue(a.get_enemy_target_center())
        self.assertTrue(a.has_label_in_duration('EnemyLocked', 3, now=4))
        self.assertFalse(a.get_enemy_target_center(4.001))
        self.assertTrue(a.get_enemy_boss_health(6))
        self.assertTrue(a.get_enemy_target(6))
        a.update(6.001, [hit('EnemyTarget', 940)])
        self.assertFalse(a.get_enemy_boss_health())
        self.assertTrue(a.get_enemy_target())
        self.assertFalse(a.get_enemy_target_center())
        self.assertFalse(a.get_enemy_target(12))
        a.update(31, [])
        self.assertEqual(a.frame_count(), 4)
        self.assertEqual(a.frame_count(31.001), 3)
        a.update(34, [hit('MenuList')])
        self.assertEqual(a.frame_count(), 3)

    def test_duration_includes_exact_nanosecond_boundary_with_fractional_origin(self):
        a = self.a
        a.update(0.1, [hit('EnemyTarget', 340), hit('EnemyLocked'), hit('EnemyBossHealth')])
        a.mark_label_used('EnemyLocked')
        a.update(3.1, [])
        self.assertTrue(a.get_enemy_target_center())
        self.assertTrue(a.has_label_in_duration('EnemyLocked', 3, now=3.1))
        self.assertFalse(a.get_enemy_target_center(3.100000001))
        self.assertFalse(a.has_label_in_duration('EnemyLocked', 3, now=3.100000001))
        self.assertTrue(a.get_enemy_target(5.1))
        self.assertTrue(a.get_enemy_boss_health(5.1))
        self.assertFalse(a.get_enemy_target(5.100000001))
        self.assertFalse(a.get_enemy_boss_health(5.100000001))

    def test_history_boundary_differs_for_count_and_hit_with_no_usable_boxes(self):
        for start, cutoff in ((0.1, 30.1), (0.2, 30.2)):
            with self.subTest(start=start):
                a = Analyzer()
                a.update(start, [hit('EnemyLocked')])
                a.update(cutoff, [], hit=False)
                self.assertEqual(a.frame_count(), 2)
                a.update(cutoff, [], hit=True)
                self.assertEqual(a.frame_count(), 2)
                self.assertFalse(a.has_label_in_duration('EnemyLocked', 30))

    def test_explicit_miss_ignores_candidates_but_still_counts_for_voting(self):
        a = self.a
        candidates = [hit('EnemyLocked'), hit('EnergyLevelFull', 540, 600)]
        a.update(0, candidates)
        a.update(1, candidates, hit=False)
        self.assertEqual(a.frame_count(), 2)
        self.assertFalse(a.get_enemy_locked())
        self.assertFalse(a.get_enemy_locked_reliable())
        self.assertIs(a.entry(), False)

    def test_empty_update_defers_pruning_until_count_or_next_hit(self):
        a = self.a
        for now in (0, 1):
            a.update(now, [hit('EnemyLocked')])
        a.update(32, [])
        self.assertTrue(a.get_enemy_locked_reliable())
        self.assertFalse(a.has_label_in_duration('EnemyLocked', 3))
        self.assertEqual(a.frame_count(), 1)
        self.assertFalse(a.get_enemy_locked_reliable())

    def test_entry_overcomes_stale_votes_on_second_extra_frame(self):
        a = self.a
        self.assertIs(a.entry(), False)
        for now in range(4):
            a.update(now, [hit('CharacterLevel')])
        energy = [hit('EnergyLevelEmpty', 541, 600)]
        a.update(20, energy)
        self.assertIsNone(a.entry())
        a.update(21, energy)
        self.assertIsNone(a.entry(1))
        a.update(22, energy)
        self.assertIs(a.entry(2), True)
        a.update(23, [])
        self.assertIs(a.entry(), True)

    def test_entry_checks_latest_energy_anywhere_and_stops_on_miss_or_limit(self):
        a = self.a
        a.update(0, [hit('EnergyLevelFull', 540, 600), hit('CharacterLevel')])
        self.assertIsNone(a.entry())
        a.update(1, [])
        self.assertIs(a.entry(1), False)
        a.update(2, [hit('EnergyLevelFull', 1, 2)])
        self.assertIsNone(a.entry())
        a.update(3, [hit('EnergyLevelEmpty', 615, 600)])
        self.assertEqual(a.get_energy_level(), -1)
        self.assertIsNone(a.entry(1))
        a.update(4, [hit('EnergyLevelEmpty', 615, 600)])
        self.assertIs(a.entry(2), False)

    def test_energy_counts_each_full_region_and_only_first_empty_region(self):
        a = self.a
        self.assertEqual(a.get_energy_level(), -1)
        a.update(0, [hit('EnergyLevelEmpty', 540, 600), hit('EnergyLevelFull', 615, 600),
                     hit('EnergyLevelFull', 739, 679), hit('EnergyLevelFull', 539, 600)])
        self.assertEqual(a.get_energy_level(True), 2)
        a.mark_label_used('EnergyLevelFull')
        self.assertEqual(a.get_energy_level(True), 0)
        self.assertEqual(a.get_energy_level(), 2)
        a.update(31, [hit('EnergyLevelFull', 589, 610, 102)])
        self.assertEqual(a.get_energy_level(True), 3)

    def test_consumption_covers_all_old_slots_but_not_future_frames(self):
        a = self.a
        ready = [hit('EndSkillFull', 1240, 590), hit('EndSkillFull', 1083, 600),
                 hit('EndSkillFullADB', 1160, 550), hit('EndSkillFull', 1160, 600),
                 hit('EnergyLevelFull', 542, 600), hit('EnemyAccumulatingPower')]
        for now in range(3):
            a.update(now, ready)
        self.assertEqual(a.get_end_skill_full(True), [1, 2, 4])
        a.mark_label_used('EndSkillFull')
        self.assertEqual(a.get_end_skill_full(True), [])
        self.assertEqual(a.get_end_skill_full(), [1, 2, 4])
        self.assertEqual(a.get_energy_level(True), 1)
        self.assertTrue(a.get_enemy_accumulating_power(True))
        a.mark_label_used('EnergyLevelFull')
        a.mark_label_used('EnemyAccumulatingPower')
        self.assertTrue(a.entry())
        self.assertTrue(a.has_label_in_duration('EnemyAccumulatingPower', 0))
        for now in (3, 4):
            a.update(now, ready)
            self.assertEqual(a.get_end_skill_full(True), [])
            self.assertEqual(a.get_energy_level(True), -1)
            self.assertFalse(a.get_enemy_accumulating_power(True))
        a.update(5, ready)
        self.assertEqual(a.get_end_skill_full(True), [1, 2, 4])
        self.assertEqual(a.get_energy_level(True), 1)
        self.assertTrue(a.get_enemy_accumulating_power(True))

    def test_selection_uses_first_voted_slot_and_latest_matching_box(self):
        a = self.a
        self.assertIsNone(a.get_character_select_box())
        a.update(0, [hit('CharacterSelect', 255, 580), hit('CharacterSelect', 95, 580)])
        self.assertEqual(a.get_character_select(), 2)
        a.update(1, [hit('CharacterSelect', 110, 601), hit('CharacterSelect', 120, 620)])
        a.update(2, [hit('CharacterSelect', 15, 580)])
        self.assertEqual(a.get_character_select(), 2)
        self.assertEqual(a.get_character_select_box(), (110, 601, 1, 1))
        a.update(3, [hit('CharacterSelect', 865, 50)])
        self.assertEqual(a.get_character_select(), 0)
        self.assertIsNone(a.get_character_select_box())
        self.assertTrue(a.has_label_in_frames('CharacterSelect', 1))

    def test_character_and_menu_windows(self):
        a = self.a
        detections = [hit('CharacterComboFull', 94, 580, 2), hit('CharacterComboEmpty', 175, 580),
                      hit('CharacterHealthNormal', 334, 679), hit('CharacterHealthDangerous', 14, 580, 2),
                      hit('CharacterDied', 255, 580), hit('CharacterLevel'), hit('CharacterComboActive'),
                      hit('MenuList'), hit('MenuOperators')]
        for now in range(3):
            a.update(now, detections)
        self.assertTrue(a.get_character_combo_active())
        a.update(3, [])
        self.assertFalse(a.get_character_combo_active())
        self.assertEqual(a.get_character_combo_full(), [1, 2])
        self.assertEqual(a.get_character_combo_empty(), [3])
        self.assertEqual(a.get_character_health_normal(), [4])
        self.assertEqual(a.get_character_health_dangerous(), [1])
        self.assertTrue(a.get_menu_list())
        self.assertTrue(a.get_menu_operators())
        a.update(4, [])
        self.assertEqual(a.get_character_combo_full(), [])
        self.assertFalse(a.get_menu_list())
        self.assertFalse(a.get_menu_operators())
        self.assertEqual(a.get_character_died(), [4])
        self.assertTrue(a.get_character_level())

    def test_facing_regions_are_independent(self):
        a = self.a
        a.update(0, [hit('EnemyFacing', 650, 200)])
        self.assertFalse(a.get_enemy_facing_left())
        self.assertTrue(a.get_enemy_facing_right())
        self.assertFalse(a.get_enemy_facing_back())
        for now in (1, 2):
            a.update(now, [hit('EnemyFacing', 649, 480, 2)])
        self.assertTrue(a.get_enemy_facing_left())
        self.assertTrue(a.get_enemy_facing_right())
        self.assertTrue(a.get_enemy_facing_back())

    def test_latest_label_box_counts_misses_and_preserves_detector_order(self):
        a = self.a
        a.update(0, [hit('EnemyDodge', 100, 100)])
        a.update(1, [hit('EnemyDodge', 600, 400), hit('EnemyDodge', 850, 400)])
        a.mark_label_used('EnemyDodge')
        a.update(2, [])
        self.assertIsNone(a._latest_label_box('EnemyDodge', 0))
        self.assertIsNone(a._latest_label_box('EnemyDodge', 1))
        self.assertEqual(a._latest_label_box('EnemyDodge', 2), (600, 400, 1, 1))
        self.assertFalse(a.get_enemy_dodge_compat())

    def test_pc_ultimate_regions_overlap_and_have_different_bottom_edges(self):
        for x, y, slots in (
            (1019, 535, []), (1020, 535, [1]), (1082, 634, [1, 2]), (1085, 634, [2]),
            (1146, 599, [2, 3]), (1146, 600, [2]), (1208, 599, [3, 4]), (1208, 600, []),
            (1275, 599, [4]), (1276, 599, []), (1082, 635, []),
        ):
            with self.subTest(x=x, y=y):
                a = Analyzer()
                a.update(0, [hit('EndSkillFull', x, y), hit('EndSkillFullADB', 1020, 535)])
                self.assertEqual(a.get_end_skill_full(), slots)

    def test_dodge_compat_uses_first_box_center_in_half_open_rectangle(self):
        a = self.a
        self.assertFalse(a.get_enemy_dodge_compat())
        a.update(0, [Detection('EnemyDodge', (499, 264, 3, 3), 0.1), hit('EnemyDodge'),
                     hit('EnemyAttackGroundDodge', 600, 400)])
        self.assertTrue(a.get_enemy_dodge())
        self.assertFalse(a.get_enemy_dodge_compat())
        self.assertTrue(a.get_enemy_attack_ground_dodge())
        for now, (x, y, expected) in enumerate(((779, 589, False), (780, 589, True), (779, 590, True)), 1):
            a.update(now, [hit('EnemyDodge', x, y)])
            self.assertEqual(a.get_enemy_dodge_compat(), expected)
        a.update(4, [])
        self.assertFalse(a.get_enemy_dodge_compat())
        self.assertFalse(a.get_enemy_dodge())
        self.assertFalse(a.get_enemy_attack_ground_dodge())

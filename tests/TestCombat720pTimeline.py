import base64
import gzip
import json
import unittest
from unittest.mock import patch

from src.combat_720p import timeline as axis
from src.combat_720p.analyzer import Analyzer, Detection
from src.combat_720p.strategy import Strategy
from src.combat_720p.timeline import Timeline


def share_code(data):
    raw = data if isinstance(data, bytes) else json.dumps(data).encode()
    return base64.urlsafe_b64encode(gzip.compress(raw, mtime=0)).decode().rstrip("=")


def scenario(name, *tracks):
    return {"name": name, "data": {"tracks": [{"actions": actions} for actions in tracks]}}


def project(*tracks, fps=30, end=None):
    return {
        "kind": "EndaxisProject",
        "fps": fps,
        "scenarios": [{
            "battle": {"simulationRange": {"endFrame": end}},
            "tracks": [None if casts is None else {"skillCasts": casts} for casts in tracks],
        }],
    }


def cast(identifier, group, key="unknown", *, start=None, after="", action=""):
    return {
        "id": identifier,
        "source": {"skillGroupKey": group, "skillKey": key, "action": action},
        "placement": {"startFrame": start, "afterCastId": after},
    }


class TestCombat720pTimeline(unittest.TestCase):
    def load(self, data):
        code = share_code(data)
        result = Timeline.from_code(" \n" + code + "=" * (-len(code) % 4) + "\t")
        self.assertIsNotNone(result)
        self.assertTrue(result.finished)
        self.assertIsNone(result.front)
        return result

    def test_pc_selection_and_dispatch_use_the_original_slot_numbers(self):
        for count in (2, 4):
            with self.subTest(count=count):
                state = Analyzer()
                health = [Detection("CharacterHealthNormal", (30 + n * 80, 600, 5, 5), 1) for n in range(count)]
                state.update(0, health + [Detection("EndSkillFull", (1240, 550, 5, 5), 1)])
                timeline = self.load({"scenarioList": [scenario(
                    "last", *([[]] * (count - 1)), [{"type": "ultimate", "startTime": 300}],
                )]})
                strategy = Strategy({"skip_combo_cooldown": True}, 0, timeline)
                self.assertEqual(state.get_end_skill_full(), [4])
                # Selection uses the screen slot directly, dispatch applies the party offset.
                self.assertEqual(strategy.step(0, state), [("ultimate", 4)] if count == 4 else [])
                self.assertEqual(timeline.selected_name, "last" if count == 4 else "")

    def test_empty_or_out_of_team_timeline_does_not_switch_to_regular_skills(self):
        for empty in (False, True):
            with self.subTest(empty=empty):
                state = Analyzer()
                energy = Detection("EnergyLevelFull", (552, 632, 18, 10), 1)
                health = Detection("CharacterHealthNormal", (30, 600, 5, 5), 1)
                state.update(0, [energy, health] if empty else [energy])
                actions = [] if empty else [{"type": "skill", "startTime": 300}]
                timeline = self.load({"scenarioList": [scenario("test", actions)]})
                strategy = Strategy({"enable_skill": True, "skip_combo_cooldown": True}, 0, timeline)
                self.assertEqual(strategy.step(0, state), [])
                for t in (1, 2):
                    state.update(t, [energy, health])
                    self.assertEqual(strategy.step(t, state), [])
                self.assertEqual(strategy.character_count, 1 if empty else 0)
                self.assertEqual(state.get_character_health_normal(), [1])
                self.assertEqual(state.get_energy_level(True), 1)

    def test_invalid_share_codes(self):
        code = share_code({"scenarioList": []})
        for bad in (
            "", "   ===", "!" + code, "aGVsbG8", code[:-6], share_code(b"{bad"), share_code([]),
            share_code(b'{"scenarioList":[], "ignored":NaN}'),
            share_code(project(fps=0)), share_code(project(fps=-1)), share_code(project(fps=True)),
            share_code({"scenarioList": "bad"}), share_code({"scenarioList": [1]}),
            share_code({"scenarioList": [scenario("bad", [{"type": "skill", "startTime": "300"}])]}),
        ):
            with self.subTest(code=bad):
                self.assertIsNone(Timeline.from_code(bad))

    def test_gzip_members_share_size_limit_and_reject_trailing_padding(self):
        def encode(data):
            return base64.urlsafe_b64encode(data).decode().rstrip("=")

        data = gzip.compress(b'{"scenarioList":') + gzip.compress(b'[]}')
        code = encode(data)
        self.assertIsNotNone(Timeline.from_code(code[:4] + "\r\n" + code[4:]))
        for invalid in (encode(data + b"\0"), encode(data[:-1]), "\x1c" + code,
                        encode(data + gzip.compress(b" " * (5 << 20)))):
            self.assertIsNone(Timeline.from_code(invalid))

    def test_go_json_accepts_null_root_and_replaces_invalid_string_data(self):
        timeline = self.load(b"null")
        self.assertFalse(timeline.has_ultimate_free_scenario)
        self.assertFalse(timeline.select(0, 1, [], [], 0, True))
        data = (b'{"SCENARIOLIST":[{"NAME":"a\xffb\\ud800", "name":null,'
                b'"DATA":{"TRACKS":[{"ACTIONS":[{"TYPE":"skill","STARTTIME":300}]}]}}],'
                b'"irrelevant":' + b'9' * 5000 + b'}')
        timeline = self.load(data)
        self.assertTrue(timeline.select(0, 1, [], [], -1, True))
        self.assertEqual(timeline.selected_name, "a\ufffdb\ufffd")
        self.assertEqual(timeline.front.start, 300)
        self.assertEqual(timeline.energy_level, -1)

    def test_go_json_merges_repeated_struct_fields_and_resets_nullable_start(self):
        timeline = self.load(b'''{
            "KIND":"EndaxisProject", "FPS":60, "SCENARIOS":[{"Tracks":[{"skillCasts":[
                {"id":"first", "SOURCE":{"skillGroupKey":"stanceTermination"},
                 "source":{"skillKey":"chr_0003_endminf_attack1"}, "placement":{"STARTFRAME":0}},
                {"id":"second", "source":{"action":"ultimate"},
                 "placement":{"startFrame":600,"afterCastID":"first"}, "Placement":{"startFrame":null}}
            ]}]}]
        }''')
        self.assertTrue(timeline.select(0, 1, [], [1], 0, True))
        self.assertTrue(timeline.front.no_energy_cost)
        self.assertEqual(timeline.front.duration, 9)
        timeline.pop()
        timeline.update(0.15)
        self.assertEqual((timeline.front.id, timeline.front.start), ("second", 309))
        self.assertIsNone(Timeline.from_code(share_code(b'{"FPS":true,"fps":30,"kind":"EndaxisProject"}')))

    def test_reloading_clears_queued_and_paused_state_even_on_failure(self):
        timeline = Timeline()
        self.assertFalse(timeline.select(0, 1, [1], [], 3, False))
        for invalid in ("bad", share_code(project(fps=0)), share_code({"SCENARIOLIST": False})):
            self.assertTrue(timeline.set_timeline_code(share_code(project([cast("a", "battleSkill", start=0)]))))
            self.assertTrue(timeline.select(1, 1, [1], [], 3, False))
            self.assertEqual(timeline.front.id, "a")
            self.assertFalse(timeline.set_timeline_code(invalid))
            self.assertTrue(timeline.finished)
            self.assertIsNone(timeline.front)
            self.assertEqual(timeline.energy_level, 0)
            self.assertFalse(timeline.has_ultimate_free_scenario)
            self.assertFalse(timeline.select(2, 1, [1], [], 3, False))

    def test_plain_size_limit(self):
        raw = b'{"scenarioList":[]}'.ljust(5 << 20)
        self.assertIsNotNone(Timeline.from_code(share_code(raw)))
        self.assertIsNone(Timeline.from_code(share_code(raw + b" ")))

    def test_selection_and_reset(self):
        timeline = self.load({"scenarioList": [
            scenario("仅普攻", [{"type": "attack"}]),
            scenario("终结技", [], [{"type": "ultimate", "startTime": 300}]),
            scenario("战技", [{"type": "battleSkill", "startTime": 300}]),
        ]})
        self.assertTrue(timeline.has_ultimate_free_scenario)
        self.assertFalse(timeline.select(1, 2, [2], [2], 3, False))
        self.assertTrue(timeline.select(2, 2, [1, 2], [1], 0, False))
        self.assertEqual(timeline.selected_name, "战技")
        self.assertEqual((timeline.front.kind, timeline.front.slot), ("skill", 1))
        self.assertFalse(timeline.select(3, 2, [], [2], 2, False))
        self.assertTrue(timeline.finished)
        self.assertIsNone(timeline.front)
        self.assertTrue(timeline.select(4, 2, [], [2], 2, True))
        self.assertEqual(timeline.energy_level, 2)
        self.assertEqual(timeline.selected_name, "终结技")
        self.assertEqual((timeline.front.kind, timeline.front.slot), ("ultimate", 2))

    def test_out_of_team_slot_is_skipped_by_caller_only_when_due(self):
        timeline = self.load({"scenarioList": [
            scenario("空轴", [{"type": "comboSkill"}]),
            scenario("越界", [], [], [{"type": "ultimate", "startTime": 360}]),
        ]})
        self.assertFalse(timeline.has_ultimate_free_scenario)
        self.assertFalse(timeline.select(0, 3, [], [], 1, True))
        self.assertTrue(timeline.select(0, 2, [], [], 1, True))
        self.assertIsNone(timeline.front)
        timeline.update(1)
        self.assertEqual(timeline.front.slot, 3)
        timeline.pop()
        self.assertTrue(timeline.finished)

    def test_front_pauses_until_pop_and_preserves_tail(self):
        timeline = self.load({"scenarioList": [scenario("等待", [
            {"type": "skill", "startTime": 300},
            {"type": "skill", "startTime": 360},
            {"type": "attack", "startTime": 390, "duration": 30},
        ])]})
        self.assertTrue(timeline.select(0, 1, [1], [], 0, False))
        first = timeline.front
        self.assertEqual(first.start, 300)
        timeline.update(5)
        self.assertIs(timeline.front, first)
        timeline.pop()
        timeline.update(5.99)
        self.assertIsNone(timeline.front)
        timeline.update(6)
        self.assertEqual(timeline.front.start, 360)
        timeline.update(9)
        timeline.pop()
        self.assertIsNone(timeline.front)
        timeline.update(9.99)
        self.assertFalse(timeline.finished)
        timeline.update(10)
        self.assertTrue(timeline.finished)
        timeline.pop()
        self.assertTrue(timeline.select(11, 1, [1], [], 1, False))
        self.assertEqual(timeline.front.start, 300)

    def test_elapsed_time_reaches_frame_twelve_at_exactly_two_hundred_ms(self):
        timeline = self.load({"scenarioList": [scenario("边界", [{"type": "skill", "startTime": 312}])]})
        self.assertTrue(timeline.select(0.1, 1, [], [], 1, True))
        timeline.update(0.299999999)
        self.assertIsNone(timeline.front)
        timeline.update(0.3)
        self.assertEqual(timeline.front.start, 312)
        timeline.pop()
        self.assertTrue(timeline.finished)

    def test_duration_seconds_truncation_matches_reference(self):
        timeline = self.load({"scenarioList": [scenario("截断", [{"type": "skill", "startTime": 546}])]})
        self.assertTrue(timeline.select(0, 1, [], [], 1, True))
        timeline.update(4.1)  # int(4.1 * 60) == 245 in the reference implementation.
        self.assertIsNone(timeline.front)
        timeline.update(4.100000001)
        self.assertEqual(timeline.front.start, 546)

    def test_live_clock_accounts_for_time_between_front_and_pop(self):
        now = 0.0
        code = share_code({"scenarioList": [scenario("恢复", [
            {"type": "skill", "startTime": 300}, {"type": "skill", "startTime": 360},
        ])]})
        timeline = Timeline.from_code(code, clock=lambda: now)
        self.assertTrue(timeline.select(0, 1, [], [], 2, True))
        self.assertEqual(timeline.front.start, 300)
        now = 0.2
        timeline.pop()
        now = 1.1
        self.assertIsNone(timeline.front)
        now = 1.2
        self.assertEqual(timeline.front.start, 360)

    def test_paused_clock_samples_elapsed_then_pause_duration(self):
        ticks = iter((0, 1, 1, 2, 2.000000001, 3, 3, 3, 3))
        code = share_code({"scenarioList": [scenario("边界", [{"type": "skill", "startTime": 360}])]})
        timeline = Timeline.from_code(code, clock=lambda: next(ticks))
        self.assertTrue(timeline.select(0, 1, [], [], 0, True))
        head = timeline.front
        self.assertEqual(head.start, 360)
        # 两次 time.Since 相差 1 ns，此轮逻辑帧为 359；队首和暂停起点均需保留。
        self.assertIsNone(timeline.front)
        self.assertIs(timeline.front, head)
        timeline.pop()
        self.assertTrue(timeline.finished)

    def test_project_float64_conversion_and_signed_frame_overflow(self):
        timeline = self.load(project([cast("x", "battleSkill", start=-(2**53 + 1))], fps=60))
        self.assertTrue(timeline.select(0, 1, [], [], 0, True))
        self.assertEqual(timeline.front.start, 300 - 2**53)
        legacy = self.load({"scenarioList": [scenario("溢出", [
            {"type": "skill", "startTime": 300}, {"type": "attack", "startTime": 2**63 - 1, "duration": 1},
        ])]})
        self.assertTrue(legacy.select(0, 1, [1], [], 1, False))
        legacy.pop()
        self.assertTrue(legacy.finished)
        self.assertIsNone(Timeline.from_code(share_code(project([cast("x", "skill", start=2**63)]))))

    def test_selection_notices_are_throttled_per_message_across_timelines(self):
        first = self.load({"scenarioList": [scenario("无动作", [])]})
        second = self.load({"scenarioList": []})
        with (
            patch.dict(axis._LAST_NOTICE, clear=True),
            patch.object(axis, "_LOG") as logger,
            patch.object(axis.time, "monotonic", side_effect=[0, 2.999, 3, 3, 3]),
        ):
            for timeline in (first, second, second):
                self.assertFalse(timeline.select(0, 1, [], [], 0, False))
            self.assertEqual(logger.info.call_count, 2)
            self.assertFalse(first.select(0, 1, [], [], 0, True))
            self.assertEqual(logger.info.call_count, 4)  # 跳过空方案和无匹配方案分别计时。

    def test_stable_order_across_tracks_and_equal_frames(self):
        timeline = self.load({"scenarioList": [scenario("同帧", [
            {"type": "skill", "startTime": 330, "id": "b"},
            {"type": "battleSkill", "startTime": 330, "id": "a"},
            {"type": "dodge", "startTime": 330},
        ], [
            {"type": "ultimate", "startTime": 330, "id": "c"},
            {"type": "skill", "startTime": 299, "id": "d"},
            {"type": "switch", "startTime": 330},
        ])]})
        self.assertTrue(timeline.select(10, 2, [], [2], 1, True))
        self.assertEqual(timeline.front.id, "d")
        timeline.pop()
        self.assertIsNone(timeline.front)
        timeline.update(10.5)
        for expected in ("b", "a", "c"):
            self.assertEqual(timeline.front.id, expected)
            timeline.pop()
        self.assertTrue(timeline.finished)

    def test_reverse_chain_uses_real_widths_and_keeps_empty_slots(self):
        timeline = self.load(project(None, [
            cast("c", "stanceTermination", after="b"),
            cast("b", "enhancedBattleSkill", "chr_0003_endminf_normal_skill", after="a"),
            cast("a", "basicAttack", "chr_0003_endminf_attack1", start=0),
        ]))
        self.assertTrue(timeline.select(0, 2, [], [], 0, True))
        timeline.update(0.29)
        self.assertIsNone(timeline.front)
        timeline.update(0.3)
        self.assertEqual((timeline.front.slot, timeline.front.kind), (2, "skill"))
        self.assertEqual((timeline.front.start, timeline.front.duration), (318, 58))
        self.assertFalse(timeline.front.no_energy_cost)
        timeline.pop()
        timeline.update(38 / 30)
        self.assertTrue(timeline.front.no_energy_cost)
        self.assertEqual((timeline.front.start, timeline.front.duration), (376, 78))
        timeline.pop()
        self.assertFalse(timeline.finished)
        timeline.update(77 / 30)
        self.assertTrue(timeline.finished)

    def test_unknown_width_cycle_missing_reference_and_cross_track(self):
        timeline = self.load(project([
            cast("a", "battleSkill", start=0),
            cast("b", "ultimate", after="a"),
            cast("c", "battleSkill", after="b"),
            cast("d", "ultimate", after="e"),
            cast("e", "ultimate", after="d"),
            cast("f", "battleSkill", after="missing"),
            cast("g", "ultimate", after="other"),
        ], [cast("other", "basicAttack", "chr_0003_endminf_attack1", start=0)]))
        self.assertTrue(timeline.has_ultimate_free_scenario)
        self.assertTrue(timeline.select(0, 2, [], [], 0, True))
        self.assertEqual(timeline.skipped_casts, 6)
        self.assertEqual(timeline.front.duration, 78)
        timeline.pop()
        timeline.update(1.3)
        self.assertTrue(timeline.finished)

    def test_explicit_action_wins_and_simulation_end_does_not_trim_queue(self):
        timeline = self.load(project([
            cast("a", "ultimate", action="basicAttack", start=0),
            cast("b", "ultimate", action="battleSkill", start=0),
            cast("c", "battleSkill", action="ultimate", start=30),
        ], end=15))
        self.assertFalse(timeline.select(0, 1, [], [], 0, True))
        self.assertTrue(timeline.select(0, 1, [], [1], 0, True))
        self.assertEqual(timeline.front.kind, "skill")
        timeline.pop()
        timeline.update(0.5)
        self.assertFalse(timeline.finished)
        timeline.update(1)
        self.assertEqual(timeline.front.kind, "ultimate")
        self.assertEqual(timeline.front.duration, 172)
        timeline.pop()
        self.assertTrue(timeline.finished)

    def test_half_frames_round_away_from_zero_and_end_overrides_duration(self):
        timeline = self.load(project([
            cast("a", "battleSkill", start=-1),
            cast("b", "battleSkill", start=1),
        ], fps=120, end=121))
        self.assertTrue(timeline.select(0, 1, [], [], 1, True))
        self.assertEqual((timeline.front.start, timeline.front.duration), (299, 20))
        timeline.pop()
        self.assertIsNone(timeline.front)
        timeline.update(1 / 60)
        self.assertEqual(timeline.front.start, 301)
        timeline.pop()
        timeline.update(1)
        self.assertFalse(timeline.finished)
        timeline.update(61 / 60)
        self.assertTrue(timeline.finished)

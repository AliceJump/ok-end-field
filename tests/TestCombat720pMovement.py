"""PC 开战移动的动作序列，使用记录端口，不导入 SDK。"""

import unittest

from src.combat_720p.movement import ACTIONS, REQUIRED_NODES, Movement

AXIS = "CharacterControllerForwardAxisAction"
YAW = "CharacterControllerYawDeltaAction"
PITCH = "CharacterControllerPitchDeltaAction"
TARGET = "CharacterMoveToTargetAction"
LOST = "CharacterMoveToTargetNotFoundAction"
FORWARD = "__CharacterControllerAxisLongPressForwardAction"
BACKWARD = "__CharacterControllerAxisLongPressBackwardAction"
SPRINT = "__CharacterControllerShiftClickAction"
SWIPE = "__CharacterControllerDeltaSwipeAction"
ALT_DOWN = "__CharacterControllerDeltaAltKeyDownAction"
CENTER = "__CharacterControllerDeltaClickCenterAction"
ALT_UP = "__CharacterControllerDeltaAltKeyUpAction"
EMPTY = (0, 0, 0, 0)


def walk(node, duration):
    return node, EMPTY, {node: {"duration": duration}}, False


def swipe(x, y, dx, dy):
    override = {
        "begin": [x, y, 1, 1],
        "end": [x + dx, y + dy, 1, 1],
        "custom_action_param": {"dx": dx, "dy": dy},
    }
    return SWIPE, EMPTY, {SWIPE: override}, False


class RecordingPort:
    def __init__(self):
        self.events = []
        self.stop_on = None
        self.stopped = False
        self.success = True

    def check(self):
        if self.stopped:
            raise InterruptedError

    def action(self, name, box=EMPTY, overrides=None, *, release=False):
        self.events.append((name, box, overrides, release))
        if self.stop_on == name:
            self.stopped = True
        return self.success

    def sleep(self, seconds):
        self.events.append(("sleep", seconds))
        if self.stop_on == seconds:
            raise InterruptedError


class TestCombat720pMovement(unittest.TestCase):
    def setUp(self):
        self.motion = Movement()
        self.port = RecordingPort()

    def act(self, name, box=EMPTY, **params):
        self.assertIs(self.motion.run(name, self.port, box, params), True)

    def test_pc_actions_and_dependencies(self):
        self.assertEqual(ACTIONS, {AXIS, YAW, PITCH, TARGET, LOST})
        self.assertEqual(REQUIRED_NODES, {FORWARD, BACKWARD, SPRINT, SWIPE, ALT_DOWN, CENTER, ALT_UP})

    def test_axis_uses_signed_steps_of_100_ms_without_mobile_minimum(self):
        for axis in (1, -3, 0, None):
            self.act(AXIS, axis=axis)
        self.act(AXIS)
        self.assertEqual(self.port.events, [walk(FORWARD, 100), walk(BACKWARD, 300)])

    def test_alignment_includes_boundary_and_backstep_is_strictly_below_y480(self):
        self.act(TARGET, (510, 470, 21, 21))  # 中心 (520, 480)
        self.act(TARGET, (750, 471, 21, 21), align_threshold=120)
        self.act(TARGET, (630, 470, 20, 20), align_threshold=0)
        self.assertEqual(self.port.events, [walk(FORWARD, 200), walk(BACKWARD, 200), walk(FORWARD, 200)])

    def test_turn_precedes_backstep_and_divides_toward_zero(self):
        self.act(TARGET, (508, 500, 21, 20))  # -122 / 3 -> -40
        self.act(TARGET, (751, 500, 20, 20), align_threshold=None)
        self.act(TARGET, (631, 500, 20, 20), align_threshold=0)
        self.assertEqual(self.port.events, [swipe(640, 360, -40, 0), swipe(600, 360, 40, 0), swipe(640, 360, 0, 0)])

    def test_far_target_walks_then_sprints_twice_and_does_not_guide_search(self):
        self.act(TARGET, (100, 550, 19, 20), far_target_width=20)
        self.act(LOST, delta=-405)
        sprint = (SPRINT, EMPTY, None, False)
        self.assertEqual(self.port.events, [
            walk(FORWARD, 200), ("sleep", 0.3), sprint, ("sleep", 2.0), sprint, swipe(640, 360, 90, 0),
        ])

    def test_last_hit_used_once_even_if_aligned_and_equal_to_far_width(self):
        self.act(TARGET, (629, 200, 20, 20), far_target_width=20)
        self.act(AXIS, axis=1)
        self.act(LOST, delta=45)
        self.act(LOST, delta=-45)
        self.assertEqual(self.port.events, [
            walk(FORWARD, 200), walk(FORWARD, 100), swipe(640, 360, -90, 0), swipe(550, 360, 90, 0),
        ])

    def test_latest_hit_wins_and_fresh_session_does_not_inherit_cursor_or_side(self):
        self.act(TARGET, (510, 200, 20, 20))
        self.act(TARGET, (630, 200, 20, 20))
        self.act(LOST, delta=45)
        self.assertEqual(self.port.events[-1], swipe(640, 360, 90, 0))
        self.act(TARGET, (500, 200, 20, 20))
        self.assertTrue(Movement().run(LOST, self.port, EMPTY, {"delta": 45}))
        self.assertEqual(self.port.events[-1], swipe(640, 360, 90, 0))

    def test_go_signed_remainder_and_recenter_only_on_next_rotation(self):
        for axis, dx, dy in ((YAW, -320, 0), (PITCH, 0, -180)):
            with self.subTest(axis=axis):
                motion, port = Movement(), RecordingPort()
                motion.run(axis, port, EMPTY, {"delta": -360 + (dx + dy) // 2})
                motion.run(axis, port, EMPTY, {"delta": -1})
                motion.run(LOST, port, EMPTY, {"delta": 45})
                self.assertEqual(port.events, [
                    swipe(640, 360, dx, dy), swipe(640 + dx, 360 + dy, -2 if dx else 0, -2 if dy else 0),
                    (ALT_DOWN, EMPTY, None, False), (CENTER, EMPTY, None, False), (ALT_UP, EMPTY, None, True),
                    swipe(640, 360, 90, 0),
                ])

    def test_stop_during_recenter_releases_alt_without_further_swipe(self):
        for name in (ALT_DOWN, CENTER):
            with self.subTest(name=name):
                motion, port = Movement(), RecordingPort()
                motion.run(YAW, port, EMPTY, {"delta": 161})
                port.stop_on = name
                with self.assertRaises(InterruptedError):
                    motion.run(LOST, port, EMPTY, {"delta": 45})
                self.assertEqual(port.events[-1], (ALT_UP, EMPTY, None, True))
                expected = [SWIPE, ALT_DOWN, ALT_UP] if name == ALT_DOWN else [SWIPE, ALT_DOWN, CENTER, ALT_UP]
                self.assertEqual([event[0] for event in port.events], expected)

    def test_failed_instant_action_keeps_timing_but_cancel_stops_sprint(self):
        self.port.success = False
        self.port.stop_on = 2.0
        with self.assertRaises(InterruptedError):
            self.act(TARGET, (50, 50, 5, 5), far_target_width=10)
        self.assertEqual(self.port.events, [
            walk(FORWARD, 200), ("sleep", 0.3), (SPRINT, EMPTY, None, False), ("sleep", 2.0),
        ])

    def test_invalid_parameters_do_not_consume_the_last_target(self):
        self.act(TARGET, (510, 200, 20, 20))
        for name, params in (
            (AXIS, {"axis": True}), (LOST, {"delta": 1.0}), (TARGET, {"far_target_width": "1"}),
            (TARGET, {"align_threshold": 1 << 63}), ("unknown", {}),
        ):
            self.assertFalse(self.motion.run(name, self.port, EMPTY, params))
        self.act(LOST, delta=45)
        self.assertEqual(self.port.events, [walk(FORWARD, 200), swipe(640, 360, -90, 0)])

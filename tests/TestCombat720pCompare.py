"""Compare in-memory replay records without loading the native SDK or launching a worker."""

import io
import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from scripts.testing import check_combat_720p as replay


def scene(name, result, *events):
    return {"scene": name, "result": result, "events": list(events), "balanced": replay.balanced(events)}


def trace():
    success = {"succeeded": True, "cancelled": False}
    cancelled = {"succeeded": False, "cancelled": True}
    return [
        scene("blank.space", "idle"),
        scene("blank.observe", "idle"),
        scene("blank.challenge", "idle"),
        scene("blank.confirm", "idle"),
        scene("blank.challenge_war_echo", "idle"),
        scene("blank.confirm_war_echo", "idle"),
        scene("blank.challenge_umbral", "idle"),
        scene("blank.confirm_umbral", "idle"),
        scene("blank.trial_guarded_fight", "idle"),
        scene("blank.fight", "idle"),
        scene("trial.exit", success),
        scene("trial.operator3", success, ("click_key", 114), ("down", 0), ("up", 0)),
        scene("cancel", cancelled, ("down", 0), ("up", 0)),
        scene("close", "closed"),
    ]


def child(records, code=0):
    lines = [replay.TRACE_PREFIX + json.dumps(row).encode() for row in records]
    return SimpleNamespace(stdout=b"SDK log\n" + b"\n".join(lines) + b"\nOFFLINE_OK\n", stderr=b"", returncode=code)


class TestCombat720pCompare(unittest.TestCase):
    def test_balanced_tracks_keys_and_contacts_separately(self):
        self.assertTrue(replay.balanced([("click_key", 114), ("down", 0), ("key_down", 0), ("up", 0), ("key_up", 0)]))
        for events in (
            [("down", 0)], [("key_up", 65)], [("up", 1), ("down", 1)], [("unexpected", [])],
            [("key_down", 65), ("key_down", 65), ("key_up", 65), ("key_up", 65)],
            [("down", 0), ("key_up", 0)], [("down", 1), ("up", 0)],
        ):
            with self.subTest(events=events):
                self.assertFalse(replay.balanced(events))

    def test_first_scene_result_and_cancel_status_ignore_noise(self):
        left, right = trace(), trace()
        right[0].update(elapsed=2, task_id=345)
        self.assertIsNone(replay.first_difference(left, right))
        right[-2]["result"]["cancelled"] = False
        self.assertEqual(replay.first_difference(left, right)[0], "cancel.result")
        right[3]["result"] = "started"
        self.assertEqual(replay.first_difference(left, right), ("blank.confirm.result", "idle", "started"))

    def test_missing_event_and_scene_report_exact_index(self):
        left, right = trace(), trace()
        right[-2]["events"].pop()
        self.assertEqual(replay.first_difference(left, right), ("cancel.events[1]", ("up", 0), None))
        self.assertEqual(replay.first_difference(left, left[:-1]), (f"scene[{len(left) - 1}]", "close", None))

    def test_each_activity_blank_requires_idle_and_no_input(self):
        args = SimpleNamespace(image=None, level_fixture=None)
        for index, name in enumerate(("challenge_war_echo", "confirm_war_echo", "challenge_umbral", "confirm_umbral"), 4):
            with self.subTest(name=name):
                baseline, other = trace(), trace()
                self.assertTrue(replay.complete_trace(baseline, args))
                other[index]["result"] = "touch"
                difference = replay.first_difference(baseline, other)
                self.assertEqual(difference, (f"blank.{name}.result", "idle", "touch"))
                self.assertFalse(replay.complete_trace(other, args))
                other[index] = scene(f"blank.{name}", "idle", ("click_key", 114))
                self.assertFalse(replay.complete_trace(other, args))

    def test_operator3_direct_click_preserves_mouse_features(self):
        class Controller:
            def get_features(self):
                return 3

        enum = SimpleNamespace(UseKeyboardDownAndUpInsteadOfClick=2)
        modules = {"maa.define": SimpleNamespace(MaaControllerFeatureEnum=enum), "numpy": Mock()}
        with patch.dict("sys.modules", modules):
            self.assertEqual(replay.fixture(Controller).get_features(), 3)
            controller = replay.fixture(Controller, direct_click_key=True)
            self.assertEqual(controller.get_features(), 1)
            self.assertTrue(controller.click_key(114))
            self.assertEqual(controller.events, [("click_key", 114)])

    def test_clear_optional_image_votes_by_observation_only(self):
        session = Mock()
        session.run.side_effect = ["combat", "combat", "idle", "idle", "idle"]
        controller = SimpleNamespace(image=Mock(), black_after=2, events=[])
        replay.clear_hud_votes(session, controller)
        self.assertIsNone(controller.black_after)
        controller.image.fill.assert_called_once_with(0)
        self.assertEqual(session.run.call_args_list, [call("observe")] * 5)
        session.run.side_effect = ["combat"] * 5
        with self.assertRaises(AssertionError):
            replay.clear_hud_votes(session, controller)

    @patch.object(replay.subprocess, "run")
    def test_two_successes_with_different_input_order_fail(self, run):
        left, right = trace(), trace()
        events = right[-3]["events"]
        events.append(events.pop(0))  # Same balanced events and successful jobs, different F3 order.
        run.side_effect = [child(left), child(right)]
        errors = io.StringIO()
        with redirect_stderr(errors):
            self.assertEqual(replay.compare(SimpleNamespace(language="zh_tw", image=None, level_fixture=None)), 1)
        self.assertIn("trial.operator3.events[0]", errors.getvalue())
        commands = [call.args[0] for call in run.call_args_list]
        self.assertEqual([cmd[cmd.index("--engine") + 1] for cmd in commands], ["reference", "python"])
        self.assertNotEqual(*[call.kwargs["cwd"] for call in run.call_args_list])
        for command in commands:
            self.assertIn("--trace-child", command)
            self.assertIn("zh_tw", command)
            self.assertNotIn("--compare", command)

    @patch.object(replay.subprocess, "run")
    def test_incomplete_invalid_or_failed_replays_do_not_match(self, run):
        args = SimpleNamespace(language="zh_cn", image=None, level_fixture=None)
        bad_balance = trace()
        bad_balance[-2]["events"].pop()  # The reported balance is stale. Recheck actual events.
        for result in (child([]), child(trace()[1:]), child(trace(), 1), child(bad_balance)):
            run.return_value = result
            with redirect_stderr(io.StringIO()):
                self.assertEqual(replay.compare(args), 1)
        run.return_value = child(trace())
        with redirect_stdout(io.StringIO()) as out:
            self.assertEqual(replay.compare(args), 0)
        self.assertIn("COMPARE_OK", out.getvalue())

"""PC 副本动作契约。只使用虚拟时钟、识别框和内存中的 SDK 替身。"""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from src.combat_720p import FrameUnavailable, stage_actions as stage

BOX = (640, 310, 80, 50)
EMPTY = (0, 0, 0, 0)
OFFSET = [-18, 12, -30, 7]
SHIFTED = (622, 322, 50, 57)
DOWN = call("__AutoAltClickAltKeyDownAction", EMPTY, pipeline_override=None)
UP = call("__AutoAltClickAltKeyUpAction", EMPTY, pipeline_override=None)


def click(box):
    return call("__AutoAltClickMouseClickAction", box, pipeline_override=None)


def inner(action):
    name = "__RepeatUntilActionInner"
    node = {"action": action, "pre_delay": 0, "post_delay": 0, "rate_limit": 0}
    return call(name, BOX, pipeline_override={name: node})


class Harness:
    def __init__(self):
        self.now_ns = 0
        self.context = Mock()
        self.context.run_action.return_value = SimpleNamespace(success=True)
        self.context.run_recognition.return_value = SimpleNamespace(hit=False)
        self.session = Mock()
        self.session.tasker.stopping = False
        self.session.capture.side_effect = lambda: SimpleNamespace(shape=(720, 1280, 3), timestamp=self.now_ns)
        self.port = stage.StagePort(self.session, self.context)
        self.port.sleep = Mock(side_effect=self.advance)

    def advance(self, seconds):
        self.now_ns += round(seconds * 1_000_000_000)

    def repeat(self, *, found=True, **overrides):
        wait = {"wait_nodes": ["ready"]} if found else {"wait_node": "prompt"}
        params = {"action": "Click", **wait, **overrides}
        return stage.repeat_until(self.port, BOX, params, found=found, clock=lambda: self.now_ns)


class TestAltClick(unittest.TestCase):
    def test_offset_updates_all_four_coordinates_without_mutating_the_original(self):
        h = Harness()
        original = list(BOX)
        self.assertTrue(stage.alt_click(h.port, original, {"target_offset": OFFSET}))
        self.assertEqual(h.context.run_action.call_args_list, [DOWN, click(SHIFTED), UP])
        self.assertEqual(original, list(BOX))

    def test_absent_or_invalid_offset_keeps_original_box(self):
        for offset in (None, [], [1, 2, 3], [0, 0, 0, 0, 0], [1, True, 3, 4], [1, 2, 3.5, 4], "1234"):
            with self.subTest(offset=offset):
                h = Harness()
                self.assertTrue(stage.alt_click(h.port, BOX, {"target_offset": offset}))
                self.assertEqual(h.context.run_action.call_args_list, [DOWN, click(BOX), UP])

    def test_failed_down_skips_click_and_failed_click_still_releases_alt(self):
        ok = SimpleNamespace(success=True)
        for failure in (None, SimpleNamespace(success=False)):
            for down_failed in (True, False):
                with self.subTest(failure=failure, down_failed=down_failed):
                    h = Harness()
                    h.context.run_action.side_effect = [failure, ok] if down_failed else [ok, failure, ok]
                    self.assertFalse(stage.alt_click(h.port, BOX, None))
                    expected = [DOWN, UP] if down_failed else [DOWN, click(BOX), UP]
                    self.assertEqual(h.context.run_action.call_args_list, expected)

    def test_interrupted_down_or_click_still_attempts_release(self):
        ok = SimpleNamespace(success=True)
        for down in (True, False):
            with self.subTest(down=down):
                h = Harness()
                h.context.run_action.side_effect = ([] if down else [ok]) + [InterruptedError(), ok]
                with self.assertRaises(InterruptedError):
                    stage.alt_click(h.port, BOX, None)
                self.assertEqual(h.context.run_action.call_args_list, [DOWN, UP] if down else [DOWN, click(BOX), UP])

    def test_sdk_click_exception_is_a_miss_after_release_but_release_exception_is_fatal(self):
        ok = SimpleNamespace(success=True)
        for error in (RuntimeError, OSError, ValueError):
            with self.subTest(error=error):
                h = Harness()
                h.context.run_action.side_effect = [ok, error("click failed"), ok]
                self.assertFalse(stage.alt_click(h.port, BOX, None))
                self.assertEqual(h.context.run_action.call_args_list, [DOWN, click(BOX), UP])
                h = Harness()
                h.context.run_action.side_effect = [ok, ok, error("release failed")]
                with self.assertRaisesRegex(error, "release failed"):
                    stage.alt_click(h.port, BOX, None)
                self.assertEqual(h.context.run_action.call_args_list, [DOWN, click(BOX), UP])

    def test_guard_failure_between_down_and_click_does_not_block_release(self):
        h = Harness()
        h.session.guard.side_effect = [None, RuntimeError("window lost")]
        with self.assertRaisesRegex(RuntimeError, "window lost"):
            stage.alt_click(h.port, BOX, {})
        self.assertEqual(h.context.run_action.call_args_list, [DOWN, UP])

    def test_failed_release_is_fatal_unless_post_stop_owns_auto_up(self):
        h = Harness()
        ok = SimpleNamespace(success=True)
        h.context.run_action.side_effect = [ok, ok, SimpleNamespace(success=False)]
        with self.assertRaisesRegex(RuntimeError, stage.ALT_UP):
            stage.alt_click(h.port, BOX, None)
        self.assertEqual(h.context.run_action.call_args_list, [DOWN, click(BOX), UP])
        h.session.tasker.stopping = True
        self.assertFalse(h.port.action(stage.ALT_UP, release=True))
        self.assertEqual(h.context.run_action.call_count, 3)


class TestRepeatUntil(unittest.TestCase):
    def test_three_default_windows_each_poll_six_times_after_the_action_finishes(self):
        for found in (True, False):
            with self.subTest(found=found):
                h = Harness()
                starts = []

                def slow_action(*args, **kwargs):
                    starts.append(h.now_ns)
                    h.advance(0.125)
                    return SimpleNamespace(success=True)

                h.context.run_action.side_effect = slow_action
                h.context.run_recognition.return_value = SimpleNamespace(hit=not found)
                self.assertFalse(h.repeat(found=found))
                self.assertEqual(starts, [0, 3_125_000_000, 6_250_000_000])
                self.assertEqual(h.context.run_action.call_args_list, [inner({"type": "Click", "param": {}})] * 3)
                self.assertEqual(h.port.sleep.call_args_list, [call(0.5)] * 18)
                polls = h.context.run_recognition.call_args_list
                self.assertEqual([item.args[0] for item in polls], ["ready" if found else "prompt"] * 18)
                self.assertEqual([item.args[1].timestamp for item in polls], [
                    start + 125_000_000 + tick * 500_000_000 for start in starts for tick in range(1, 7)
                ])
                self.assertEqual(h.now_ns, 9_375_000_000)

    def test_explicit_zero_interval_and_nonpositive_counts_use_the_defaults(self):
        for count in (0, -1):
            with self.subTest(count=count):
                h = Harness()
                self.assertFalse(h.repeat(interval_ms=0, repeat_count=count))
                self.assertEqual(h.now_ns, 9_000_000_000)
                self.assertEqual(h.context.run_action.call_count, 3)
                self.assertEqual(h.session.capture.call_count, 18)

    def test_found_shares_image_until_first_hit_and_refreshes_next_tick(self):
        h = Harness()
        h.context.run_recognition.side_effect = [SimpleNamespace(hit=hit) for hit in (False, False, False, False, True)]
        self.assertTrue(h.repeat(wait_nodes=["a", "b", "c"]))
        calls = h.context.run_recognition.call_args_list
        self.assertEqual([item.args[0] for item in calls], ["a", "b", "c", "a", "b"])
        first, second = calls[0].args[1], calls[3].args[1]
        self.assertIsNot(first, second)
        self.assertTrue(all(item.args[1] is first for item in calls[:3]))
        self.assertTrue(all(item.args[1] is second for item in calls[3:]))
        self.assertEqual(h.session.capture.call_count, 2)
        self.assertEqual(h.context.run_action.call_count, 1)
        self.assertEqual(h.now_ns, 1_000_000_000)

    def test_not_found_checks_deadline_tick_in_a_short_window_and_keeps_original_box(self):
        h = Harness()
        h.context.run_recognition.side_effect = [SimpleNamespace(hit=True, box=SHIFTED), SimpleNamespace(hit=False)]
        self.assertTrue(h.repeat(found=False, interval_ms=200, repeat_count=20))
        self.assertEqual(h.context.run_action.call_args_list, [inner({"type": "Click", "param": {}})] * 2)
        self.assertEqual(h.port.sleep.call_args_list, [call(0.2), call(0.2)])
        self.assertEqual(h.now_ns, 400_000_000)

    def test_last_sleep_is_clamped_to_remaining_time_including_recognition_latency(self):
        h = Harness()

        def slow_miss(*args):
            h.advance(0.075)
            return SimpleNamespace(hit=False)

        h.context.run_recognition.side_effect = slow_miss
        self.assertFalse(h.repeat(interval_ms=700, repeat_count=1))
        self.assertEqual(h.port.sleep.call_args_list, [call(0.5), call(0.125)])
        self.assertEqual(h.now_ns, 775_000_000)
        self.assertEqual(h.session.capture.call_count, 2)

    def test_failed_action_still_polls_and_missing_frame_never_counts_as_disappearance(self):
        for found in (True, False):
            with self.subTest(found=found):
                h = Harness()
                h.context.run_action.return_value = SimpleNamespace(success=False)
                image = SimpleNamespace(shape=(720, 1280, 3))
                h.session.capture.side_effect = [FrameUnavailable("missing"), image]
                h.context.run_recognition.return_value = SimpleNamespace(hit=found)
                self.assertTrue(h.repeat(found=found))
                h.context.run_action.assert_called_once()
                h.context.run_recognition.assert_called_once_with("ready" if found else "prompt", image, None)
                self.assertEqual(h.now_ns, 1_000_000_000)

    def test_inner_sdk_exception_still_observes_the_screen_and_rechecks_the_guard(self):
        for error in (RuntimeError, OSError, ValueError):
            with self.subTest(error=error):
                h = Harness()
                h.context.run_action.side_effect = error("action failed")
                h.context.run_recognition.return_value = SimpleNamespace(hit=True)
                self.assertTrue(h.repeat())
                h.context.run_action.assert_called_once()
                h.session.capture.assert_called_once()
        h = Harness()

        def lose_window(*args, **kwargs):
            h.session.guard.side_effect = RuntimeError("window lost")
            raise OSError("action failed")

        h.context.run_action.side_effect = lose_window
        with self.assertRaisesRegex(RuntimeError, "window lost"):
            h.repeat()
        h.session.capture.assert_not_called()
        h.port.sleep.assert_not_called()

    def test_recognition_error_skips_candidate_for_found_but_counts_as_miss_for_not_found(self):
        for error in (RuntimeError("unavailable"), None):
            with self.subTest(error=error):
                h = Harness()
                h.context.run_recognition.side_effect = [error, SimpleNamespace(hit=True)]
                self.assertTrue(h.repeat(wait_nodes=["bad", "ready"]))
                self.assertEqual(h.session.capture.call_count, 1)
                self.assertEqual(h.context.run_recognition.call_count, 2)
                h = Harness()
                h.context.run_recognition.side_effect = [error]
                self.assertTrue(h.repeat(found=False))
                self.assertEqual(h.context.run_recognition.call_count, 1)

    def test_nested_alt_retries_the_same_shifted_box_without_double_applying_offset(self):
        h = Harness()
        h.context.run_recognition.side_effect = [SimpleNamespace(hit=False), SimpleNamespace(hit=True)]
        self.assertTrue(h.repeat(action="", custom_action="AutoAltClickAction",
                                 custom_action_param={"target_offset": OFFSET}, interval_ms=100))
        self.assertEqual(h.context.run_action.call_args_list, [DOWN, click(SHIFTED), UP] * 2)

    def test_custom_action_precedes_builtin_and_forwards_inner_params_verbatim(self):
        for extra in ({}, {"custom_action_param": {"axis": -200, "nested": [True, None]}}):
            with self.subTest(extra=extra):
                h = Harness()
                h.context.run_recognition.return_value = SimpleNamespace(hit=True)
                custom = {"custom_action": "CharacterControllerForwardAxisAction", **extra}
                self.assertTrue(h.repeat(**custom))
                self.assertEqual(h.context.run_action.call_args_list, [inner({"type": "Custom", "param": custom})])

    def test_invalid_parameters_issue_no_action_or_capture(self):
        for invalid in (
            {"wait_nodes": []}, {"wait_nodes": "ready"}, {"found": False, "wait_node": ""},
            {"action": ""}, {"action": 123}, {"custom_action": []},
            {"interval_ms": -1}, {"interval_ms": True}, {"repeat_count": 0.5},
        ):
            with self.subTest(invalid=invalid):
                h = Harness()
                self.assertFalse(h.repeat(**invalid))
                h.context.run_action.assert_not_called()
                h.session.capture.assert_not_called()

    def test_cancellation_before_action_after_sleep_or_inside_recognition_stops_immediately(self):
        for phase in ("before", "sleep", "recognition"):
            with self.subTest(phase=phase):
                h = Harness()
                if phase == "before":
                    h.session.tasker.stopping = True
                elif phase == "sleep":
                    h.port.sleep.side_effect = lambda seconds: setattr(h.session.tasker, "stopping", True)
                else:
                    h.context.run_recognition.side_effect = InterruptedError()
                with self.assertRaises(InterruptedError):
                    h.repeat(found=False)
                self.assertEqual(h.context.run_action.call_count, int(phase != "before"))
                self.assertEqual(h.session.capture.call_count, int(phase == "recognition"))


class TestStageRegistration(unittest.TestCase):
    def setUp(self):
        self.h = Harness()
        self.callbacks = Mock(session=self.h.session, failure=None)
        with patch.dict("sys.modules", {"maa.custom_action": SimpleNamespace(CustomAction=object)}):
            stage.register(self.callbacks)
        calls = self.h.session.resource.register_custom_action.call_args_list
        self.registrations = dict(item.args for item in calls)

    def test_reward_focus_reads_the_selected_ocr_child_without_clicking(self):
        h = self.h
        argv = SimpleNamespace(custom_action_name="FocusOCRAction", box=BOX, custom_action_param=json.dumps({
            "node": " CommonSanityText ", "focus": "当前理智 %s",
        }))
        icon = SimpleNamespace(filtered_results=[SimpleNamespace(text="wrong")])
        ocr = SimpleNamespace(filtered_results=[], all_results=[None, SimpleNamespace(text=" 80/135 ")])
        h.context.get_node_data.return_value = {"recognition": {"type": "And", "param": {
            "all_of": [{"recognition": "TemplateMatch"}, {"recognition": "OCR"}], "box_index": 1,
        }}}
        h.context.run_recognition.return_value = SimpleNamespace(
            hit=True, best_result=SimpleNamespace(sub_results=[icon, ocr]),
        )
        with self.assertLogs(stage.LOG, level="INFO") as out:
            self.assertTrue(self.registrations[argv.custom_action_name].run(h.context, argv))
        self.assertEqual(out.records[0].getMessage(), "当前理智 80/135")
        h.context.get_node_data.assert_called_once_with("CommonSanityText")
        h.context.run_action.assert_not_called()
        ocr.filtered_results = [SimpleNamespace(text=" ")]
        self.assertFalse(self.registrations[argv.custom_action_name].run(h.context, argv))
        h.context.run_recognition.return_value.hit = False
        self.assertFalse(self.registrations[argv.custom_action_name].run(h.context, argv))
        self.callbacks.fail.assert_not_called()

    def test_focus_resolves_named_children_and_rejects_invalid_and_cycles(self):
        h = self.h
        leaf = SimpleNamespace(filtered_results=[SimpleNamespace(text="40")])
        child = SimpleNamespace(best_result=SimpleNamespace(sub_results=[leaf]))
        root = SimpleNamespace(hit=True, best_result=SimpleNamespace(sub_results=[child]))
        nodes = {"root": {"recognition": "And", "all_of": ["nested"]},
                 "nested": {"recognition": "And", "all_of": [{"recognition": "OCR"}]}}
        h.context.get_node_data.side_effect = nodes.get
        self.assertIs(stage._ocr_detail(h.context, "root", root), leaf)
        nodes["nested"]["all_of"] = ["root"]
        self.assertIsNone(stage._ocr_detail(h.context, "root", root))
        nodes["nested"]["box_index"] = 1
        self.assertIsNone(stage._ocr_detail(h.context, "root", root))
        self.assertFalse(stage.focus_ocr(h.port, {"node": " "}))
        h.session.capture.assert_not_called()

    def test_failed_model_suppresses_later_actions_from_the_same_frame(self):
        self.callbacks.failure = RuntimeError("model failed")
        self.assertFalse(self.registrations[stage.ALT_ACTION].run(self.h.context, None))
        self.h.context.run_action.assert_not_called()
        self.callbacks.fail.assert_not_called()

    def test_clear_hit_count_attempts_every_named_node_even_in_strict_mode(self):
        context = self.h.context
        for strict in (False, True):
            context.clear_hit_count.reset_mock()
            context.clear_hit_count.side_effect = [False, True]
            params = {"nodes": ["first", "", "last"], "strict": strict}
            argv = SimpleNamespace(custom_action_name="ClearHitCount", custom_action_param=json.dumps(params), box=BOX)
            self.assertIs(self.registrations["ClearHitCount"].run(context, argv), not strict)
            self.assertEqual([c.args[0] for c in context.clear_hit_count.call_args_list], ["first", "last"])
        self.assertFalse(stage.clear_hit_count(context, {"nodes": []}))

    def test_invalid_json_preserves_alt_click_box_and_rejects_repeat_without_callback_failure(self):
        for name in (stage.UNTIL_FOUND, stage.UNTIL_GONE, stage.ALT_ACTION):
            with self.subTest(name=name):
                argv = SimpleNamespace(custom_action_name=name, custom_action_param="{bad", box=list(BOX))
                self.assertIs(self.registrations[name].run(self.h.context, argv), name == stage.ALT_ACTION)
        self.assertEqual(self.h.context.run_action.call_args_list, [DOWN, click(BOX), UP])
        self.callbacks.fail.assert_not_called()

    def test_dispatch_converts_box_and_passes_params_to_the_correct_repeat_variant(self):
        h = self.h
        registrations = self.registrations
        expected = {
            stage.ALT_ACTION, stage.UNTIL_FOUND, stage.UNTIL_GONE, "ClearHitCount", "FocusOCRAction", *stage.movement.ACTIONS,
        }
        self.assertEqual(set(registrations), expected)
        for name, found in ((stage.UNTIL_FOUND, True), (stage.UNTIL_GONE, False)):
            args = {"action": "Click", "wait_nodes": ["ready"]} if found else {"action": "Click", "wait_node": "prompt"}
            argv = SimpleNamespace(custom_action_name=name, custom_action_param=json.dumps(args), box=list(BOX))
            with patch.object(stage, "repeat_until", return_value=True) as repeat:
                self.assertTrue(registrations[name].run(h.context, argv))
                port, box, params = repeat.call_args.args
                self.assertIs(port.session, h.session)
                self.assertIs(port.context, h.context)
                self.assertEqual((box, params, repeat.call_args.kwargs), (BOX, args, {"found": found}))
        self.callbacks.fail.assert_not_called()

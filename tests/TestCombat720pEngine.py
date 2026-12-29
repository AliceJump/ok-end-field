"""Deterministic PC combat flow fixtures. No native packages, screenshots, or real clock."""

import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

from src.combat_720p import FrameUnavailable, native, stage_actions
from src.combat_720p.analyzer import Detection
from src.combat_720p.callbacks import LEVEL_CROP, Callbacks, ContextPort
from src.combat_720p.config import DEFAULT_ATTACH
from src.combat_720p.engine import DISPLACING, GATE, LEVEL, PREFIX, REQUIRED_NODES, RESTART, SCREEN, Engine, execute

SELECT = Detection("CharacterSelect", (29, 594, 40, 37), 0.9)
ENERGY = Detection("EnergyLevelEmpty", (552, 632, 18, 10), 0.95)
LEVEL_DET = Detection("CharacterLevel", (20, 639, 10, 8), 0.9)
LOCKED = Detection("EnemyLocked", (640, 310, 12, 12), 0.9)


class Replay:
    def __init__(self, *frames, hits=()):
        self.now = 0.0
        self.frames = frames
        self.hits = set(hits)
        self.captures = 0
        self.events = []
        self.lookups = []
        self.delays = []
        self.cancel_at = None
        self.fail_action = None

    def check(self):
        if self.cancel_at is not None and self.captures >= self.cancel_at:
            raise InterruptedError

    def capture(self):
        self.check()
        self.captures += 1
        if self.captures > 150:
            raise AssertionError("Replay exhausted without an exit")
        self.now += 0.25
        return self.captures

    def detect(self, image):
        self.check()
        return self.frames[min(image - 1, len(self.frames) - 1)] or None

    def hit(self, name, image, **overrides):
        self.lookups.append((name, image, overrides))
        return name in self.hits or (name, image) in self.hits

    def action(self, name, *, release=False):
        if not release:
            self.check()
        self.events.append((name.removeprefix(PREFIX), release))
        if name == self.fail_action:
            raise RuntimeError("action failed")

    def sleep(self, seconds):
        self.delays.append(seconds)
        self.now += seconds

    def engine(self):
        return Engine(lambda: self.now)


class TestCombat720pEngine(unittest.TestCase):
    def test_entry_callback_rejects_missing_arguments_without_poisoning_next_probe(self):
        session = Mock()
        session.resource.node_list = REQUIRED_NODES
        session.tasker.stopping = False
        callbacks = Callbacks(session)
        callbacks.engine = Engine(lambda: 0.0)
        modules = {
            "maa.custom_action": SimpleNamespace(CustomAction=object),
            "maa.custom_recognition": SimpleNamespace(CustomRecognition=object),
        }
        with patch.dict("sys.modules", modules):
            callbacks.register(native.ENTRY, native.ACTION)
        name, entry = session.resource.register_custom_recognition.call_args.args
        self.assertEqual(name, "AutoFightEntryRecognition")
        self.assertEqual(session.resource.register_custom_action.call_args.args[0], "AutoFightMainAction")
        context = Mock()
        self.assertIsNone(entry.analyze(context, None))
        self.assertIsNone(entry.analyze(context, SimpleNamespace(image=None)))
        context.run_recognition.assert_not_called()
        args = SimpleNamespace(image=SimpleNamespace(shape=(720, 1280, 3)), roi=(0, 0, 1280, 720))
        context.run_recognition.side_effect = [None, SimpleNamespace(hit=True, all_results=[ENERGY])]
        self.assertIsNone(entry.analyze(context, args))
        self.assertEqual(entry.analyze(context, args), args.roi)
        self.assertIsNone(callbacks.failure)

    def test_probe_reuses_history_and_never_sends_actions(self):
        port = Replay([ENERGY])
        engine = port.engine()
        for _ in range(5):
            engine.analyzer.update(0, [LEVEL_DET])
        self.assertTrue(engine.entry(port, port.capture()))
        self.assertEqual(port.captures, 3)
        self.assertEqual(port.events, [])

    def test_entry_frame_loss_counts_as_a_miss_without_discarding_history(self):
        port = Replay([ENERGY])
        engine = port.engine()
        for _ in range(5):
            engine.analyzer.update(0, [LEVEL_DET])
        port.capture = Mock(side_effect=FrameUnavailable("extra"))
        self.assertFalse(engine.entry(port, 1))
        port.capture.assert_called_once_with()
        self.assertEqual(engine.analyzer.frame_count(), 6)
        port.detect = Mock(side_effect=FrameUnavailable("first"))
        self.assertFalse(engine.entry(port, 1))
        self.assertEqual(engine.analyzer.frame_count(), 6)
        port.detect.side_effect = RuntimeError("window lost")
        with self.assertRaisesRegex(RuntimeError, "window lost"):
            engine.entry(port, 1)
        self.assertEqual(port.events, [])

    def test_countdown_capture_loss_skips_wait_but_still_checks_cancellation(self):
        for during_retry in (False, True):
            with self.subTest(during_retry=during_retry):
                port = Replay([SELECT], hits=[GATE, LEVEL])

                # Lose just the gate frame or the first restart retry, then resume normal capture.
                def lose_one_frame(capture=port.capture, lost_at=2 if during_retry else 1):
                    image = capture()
                    if image == lost_at:
                        raise FrameUnavailable("countdown")
                    return image

                port.capture = lose_one_frame
                self.assertEqual(port.engine().fight(port, DEFAULT_ATTACH), "level_ocr")
                self.assertEqual(port.delays, [1.0] if during_retry else [])
                self.assertEqual(port.events, [("AttackTouchDown", False), ("AttackTouchUp", True)])
        port = Replay([])
        port.capture = Mock(side_effect=FrameUnavailable("countdown"))
        port.cancel_at = 0
        with self.assertRaises(InterruptedError):
            port.engine().fight(port, DEFAULT_ATTACH)
        self.assertEqual(port.events, [])

    def test_gate_and_ocr_exit_then_switch_off_before_attack_release(self):
        port = Replay([SELECT], hits=[GATE, (RESTART, 3), LEVEL, DISPLACING])
        reason = port.engine().fight(port, {**DEFAULT_ATTACH, "start_operator": 3})
        self.assertEqual(reason, "level_ocr")
        self.assertEqual(port.delays, [1.0, 1.0])
        self.assertIn((LEVEL, 4, {"roi": list(SELECT.box), "roi_offset": [-25, 72, 20, 4]}), port.lookups)
        self.assertIn((DISPLACING, 5, {"roi": [15, 580, 80, 100]}), port.lookups)
        self.assertEqual(port.events, [
            ("SwitchCharacterOperators3", False), ("AttackTouchDown", False),
            ("SwitchCharacterOperators2", False), ("AttackTouchUp", True),
        ])
        self.assertEqual(port.captures, 17)

    def test_ocr_window_reopens_at_exactly_five_seconds_and_reuses_exit_samples(self):
        port = Replay([SELECT], hits=[(LEVEL, 3)])
        engine = port.engine()
        frame_times = iter((3.2, 8.199999999, 8.2))

        def capture():
            port.now = next(frame_times)
            port.captures += 1
            return port.captures

        port.capture = capture
        strategy = Mock()
        strategy.step.return_value = []
        self.assertEqual(engine._fight(port, strategy, ()), "level_ocr")
        self.assertEqual([image for name, image, _ in port.lookups if name == LEVEL], [1, 3])
        self.assertEqual(strategy.step.call_count, 2)
        strategy.step.assert_called_with(8.199999999, engine.analyzer, selected=1, combos=[])

    def test_missing_hud_uses_only_requested_exit_nodes(self):
        port = Replay([], hits=["first_miss_unrelated", "second"])
        attach = {**DEFAULT_ATTACH, "enable_attack": False, "pause_exit_nodes": ["first", "second", "third"]}
        self.assertEqual(port.engine().fight(port, attach), "second")
        self.assertEqual([item[0] for item in port.lookups], [GATE, "first", "second"])
        self.assertEqual(port.events, [])

    def test_timeout_is_distinct_from_recognizing_settlement(self):
        port = Replay([])
        self.assertEqual(port.engine().fight(port, DEFAULT_ATTACH), "hud_timeout")
        self.assertEqual(port.now, 13.75)  # Gate, first missing frame, 10 seconds, switch probe, 3 seconds.
        self.assertEqual(port.events, [("AttackTouchDown", False), ("AttackTouchUp", True)])

    def test_level_exit_rechecks_reliable_lock_after_release(self):
        port = Replay([SELECT, LEVEL_DET, LOCKED])
        self.assertEqual(port.engine().fight(port, DEFAULT_ATTACH), "level")
        self.assertEqual(port.events[-2:], [("AttackTouchUp", True), ("LockTarget", False)])

    def test_skill_and_combo_are_dispatched_before_hud_loss(self):
        combat = [SELECT, Detection("CharacterHealthNormal", SELECT.box, 1.0),
                  Detection("CharacterComboActive", SELECT.box, 1.0), Detection("EnergyLevelFull", ENERGY.box, 1.0)]
        port = Replay([], combat, [], hits=["settle"])
        attach = {**DEFAULT_ATTACH, "enable_lock_target": False, "reserve_skill_level": 0, "pause_exit_nodes": ["settle"]}
        self.assertEqual(port.engine().fight(port, attach), "settle")
        self.assertEqual(port.events, [
            ("AttackTouchDown", False), ("ComboClick", False), ("SkillOperators1", False), ("AttackTouchUp", True),
        ])

    def test_cancel_skips_post_fight_and_releases_attack(self):
        port = Replay([SELECT])
        port.cancel_at = 2
        with self.assertRaises(InterruptedError):
            port.engine().fight(port, DEFAULT_ATTACH)
        self.assertEqual(port.events, [("AttackTouchDown", False), ("AttackTouchUp", True)])
        self.assertEqual(port.captures, 2)

    def test_main_frame_failure_skips_operator_switch_but_releases_and_unlocks_before_failing(self):
        port = Replay([SELECT, LOCKED], hits=[DISPLACING])
        failed = FrameUnavailable("in battle")
        port.detect = Mock(side_effect=[failed] + [[SELECT, LOCKED]] * 12)
        engine = port.engine()
        with self.assertRaises(FrameUnavailable) as raised:
            engine.fight(port, DEFAULT_ATTACH)
        self.assertIs(raised.exception, failed)
        self.assertEqual([name for name, *_ in port.lookups], [GATE])
        self.assertEqual(port.events, [("AttackTouchDown", False), ("AttackTouchUp", True), ("LockTarget", False)])
        self.assertEqual(port.captures, 14)
        self.assertEqual(engine._samples, 13)  # Includes the failed frame, excludes the raw countdown capture.

    def test_exit_observation_preserves_result_and_propagates_cancellation(self):
        port = Replay([], hits=["settle"])
        port.detect = Mock(side_effect=[None, FrameUnavailable("switch"), FrameUnavailable("tail")])
        reason = port.engine().fight(port, {**DEFAULT_ATTACH, "pause_exit_nodes": ["settle"]})
        self.assertEqual(reason, "settle")
        self.assertEqual(port.events, [("AttackTouchDown", False), ("AttackTouchUp", True)])
        self.assertEqual(port.captures, 4)
        for failures, expected in (
            ([FrameUnavailable("in battle"), FrameUnavailable("tail")], FrameUnavailable),
            ([FrameUnavailable("in battle"), InterruptedError()], InterruptedError),
            ([None, RuntimeError("window lost")], RuntimeError),
            ([None, None, InterruptedError()], InterruptedError),
        ):
            port = Replay([], hits=["settle"])
            port.detect = Mock(side_effect=failures)
            with self.assertRaises(expected):
                port.engine().fight(port, {**DEFAULT_ATTACH, "pause_exit_nodes": ["settle"]})
            self.assertEqual(port.events[-1], ("AttackTouchUp", True))

    def test_pc_dispatch_covers_attack_click_all_slots_and_movement_groups(self):
        port = Replay([])
        execute(port, [("attack", 0), ("combo", 0), ("lock", 0), ("dodge", 0), ("sleep", 0)])
        self.assertEqual(port.events, [
            ("AttackClick", False), ("ComboClick", False), ("LockTarget", False), ("Dodge", False),
        ])
        self.assertEqual(port.delays, [1.0])
        for slot in range(1, 5):
            execute(port, [("skill", slot), ("ultimate", slot), ("switch", slot)])
            self.assertEqual(port.events[-3:], [
                (f"SkillOperators{slot}", False), (f"EndSkillOperators{slot}", False),
                (f"SwitchCharacterOperators{slot}", False),
            ])
        for direction in ("Back", "Forward", "Left", "Right"):
            execute(port, [(direction.lower(), 0)])
            self.assertEqual(port.events[-3:], [
                (f"Move{direction}KeyDown", False), ("Dodge", False), (f"Move{direction}KeyUp", True),
            ])

    def test_warning_triggers_one_dodge_without_lock_or_directional_movement(self):
        # Iron Coin stage, 720p. The flash center is inside the compatibility exclusion zone.
        flash = Detection("EnemyDodge", (318, 286, 776, 297), 0.924)
        ground = Detection("EnemyAttackGroundDodge", flash.box, flash.score)
        for warning, enabled, compat, expected in (
            (flash, True, False, [("Dodge", False)]),
            (flash, True, True, []),
            (flash, False, False, []),
            (ground, True, True, [("Dodge", False)]),
            (ground, False, False, []),
        ):
            with self.subTest(label=warning.label, enabled=enabled, compat=compat):
                port = Replay([], [SELECT, warning], [SELECT], [SELECT, LEVEL_DET])
                attach = dict(DEFAULT_ATTACH, enable_attack=False, enable_lock_target=False,
                              enable_dodge=enabled, enable_dodge_compat=compat)
                self.assertEqual(port.engine().fight(port, attach), "level")
                self.assertEqual(port.events, expected)

    def test_direction_released_on_failed_dodge(self):
        port = Replay([])
        port.fail_action = PREFIX + "Dodge"
        with self.assertRaisesRegex(RuntimeError, "action failed"):
            execute(port, [("left", 0), ("lock", 0)])
        self.assertEqual(port.events, [("MoveLeftKeyDown", False), ("Dodge", False), ("MoveLeftKeyUp", True)])

    def test_instant_failure_preserves_following_skill_but_not_held_input_failures(self):
        session = Mock()
        session.tasker.stopping = False
        context = Mock()
        port = ContextPort(session, context)
        for failure in (None, SimpleNamespace(success=False)):
            with self.subTest(failure=failure):
                context.run_action.reset_mock()
                context.run_action.side_effect = [failure, SimpleNamespace(success=True)]
                execute(port, [("combo", 0), ("skill", 1)])
                self.assertEqual([item.args[0] for item in context.run_action.call_args_list], [
                    PREFIX + "ComboClick", PREFIX + "SkillOperators1",
                ])
                context.run_action.side_effect = None
                context.run_action.return_value = failure
                for name in ("AttackTouchDown", "AttackTouchUp", "MoveLeftKeyDown", "MoveLeftKeyUp"):
                    with self.assertRaises(RuntimeError):
                        port.action(PREFIX + name, release=name.endswith("Up"))
        context.run_action.side_effect = RuntimeError("controller lost")
        with self.assertRaisesRegex(RuntimeError, "controller lost"):
            execute(port, [("combo", 0)])

    def test_detector_uses_all_results_and_rejects_incorrect_dimensions(self):
        context = Mock()
        session = Mock()
        session.tasker.stopping = False
        item = SimpleNamespace(label=ENERGY.label, box=list(ENERGY.box), score=ENERGY.score)
        context.run_recognition.return_value = SimpleNamespace(hit=True, all_results=[item], filtered_results=[])
        port = ContextPort(session, context)
        image = SimpleNamespace(shape=(720, 1280, 3))
        self.assertEqual(port.detect(image), [ENERGY])
        context.run_recognition.assert_called_once_with(SCREEN, image, None)
        with self.assertRaises(ValueError):
            port.detect(SimpleNamespace(shape=(1080, 1920, 3)))
        context.run_recognition.assert_called_once()

    def test_fight_copies_level_ocr_rules_and_uses_exact_dynamic_pixels(self):
        session = Mock()
        session.tasker.stopping = False
        resource = session.resource
        resource.node_list = REQUIRED_NODES
        param = {"expected": ["LV", "Lv"], "threshold": 0.3, "only_rec": True, "engine": "Default",
                 "roi": [20, 646, 300, 18], "roi_offset": [0, 0, 0, 0]}
        resource.get_node_data.return_value = {"recognition": {"type": "OCR", "param": param}}
        modules = {
            "maa.custom_action": SimpleNamespace(CustomAction=object),
            "maa.custom_recognition": SimpleNamespace(CustomRecognition=object),
        }
        image = MagicMock(shape=(720, 1280, 3))
        dynamic = {"roi": [281, 597, 15, 13], "roi_offset": [-25, 48, 20, 4]}
        for supported in (True, False):
            with self.subTest(supported=supported), patch.dict("sys.modules", modules):
                resource.override_pipeline.reset_mock()
                resource.override_pipeline.return_value = supported
                callbacks = Callbacks(session)
                callbacks.engine = Mock()
                callbacks.register(native.ENTRY, native.ACTION)
                resource.override_pipeline.assert_called_once_with({LEVEL_CROP: {"recognition": {
                    "type": "OCR", "param": {**param, "roi": [0, 0, 0, 0]},
                }}})
                self.assertEqual(param["roi"], [20, 646, 300, 18])
                context = Mock()
                context.get_node_data.return_value = {"attach": DEFAULT_ATTACH}
                context.run_recognition.return_value = SimpleNamespace(hit=False)
                action = resource.register_custom_action.call_args.args[1]
                self.assertTrue(action.run(context, SimpleNamespace(node_name="AutoFight")))
                port = callbacks.engine.fight.call_args.args[0]
                self.assertIs(port.hit(LEVEL, image, **dynamic), False)
                if supported:
                    image.__getitem__.assert_called_once_with((slice(645, 662), slice(256, 291)))
                    copied = image.__getitem__.return_value.copy
                    copied.assert_called_once_with()
                    context.run_recognition.assert_called_once_with(LEVEL_CROP, copied.return_value)
                else:
                    context.run_recognition.assert_called_once_with(LEVEL, image, {LEVEL: dynamic})

    def test_level_crop_falls_back_on_sdk_failure_and_preserves_cancellation(self):
        session = Mock()
        session.tasker.stopping = False
        context = Mock()
        image = MagicMock(shape=(720, 1280, 3))
        dynamic = {"roi": list(SELECT.box), "roi_offset": [-25, 72, 20, 4]}
        for failure in (None, RuntimeError("unsupported"), InterruptedError()):
            with self.subTest(failure=failure):
                context.run_recognition.reset_mock()
                context.run_recognition.side_effect = [failure, SimpleNamespace(hit=True)]
                port = ContextPort(session, context, level_crop=True)
                if isinstance(failure, InterruptedError):
                    with self.assertRaises(InterruptedError):
                        port.hit(LEVEL, image, **dynamic)
                    context.run_recognition.assert_called_once()
                else:
                    self.assertTrue(port.hit(LEVEL, image, **dynamic))
                    self.assertEqual(context.run_recognition.call_count, 2)
                    context.run_recognition.assert_called_with(LEVEL, image, {LEVEL: dynamic})
                image.__getitem__.assert_called_with((slice(666, 707), slice(4, 64)))

    def test_crop_is_limited_to_in_bounds_dynamic_level_ocr(self):
        session = Mock()
        session.tasker.stopping = False
        context = Mock()
        image = MagicMock(shape=(720, 1280, 3))
        port = ContextPort(session, context, level_crop=True)
        dynamic = {"roi": list(SELECT.box), "roi_offset": [-25, 72, 20, 4]}
        for node, overrides in (
            (DISPLACING, dynamic), (LEVEL, {}), (LEVEL, {**dynamic, "threshold": 0.7}),
            (LEVEL, {**dynamic, "roi": [24, 594, 40, 37]}), (LEVEL, {**dynamic, "roi": [29, 620, 40, 37]}),
        ):
            port.hit(node, image, **overrides)
            context.run_recognition.assert_called_with(node, image, {node: overrides} if overrides else None)
        image.__getitem__.assert_not_called()

    def test_optional_recognition_errors_do_not_hide_missing_model_or_cancellation(self):
        session = Mock()
        session.tasker.stopping = False
        context = Mock()
        image = SimpleNamespace(shape=(720, 1280, 3))
        port = ContextPort(session, context)
        context.run_recognition.return_value = None
        self.assertIsNone(port.hit(LEVEL, image))
        with self.assertRaises(RuntimeError):
            port.detect(image)
        context.run_recognition.side_effect = RuntimeError("node unavailable")
        self.assertIsNone(port.hit(DISPLACING, image))
        with self.assertRaisesRegex(RuntimeError, "node unavailable"):
            port.detect(image)
        context.run_recognition.side_effect = InterruptedError()
        with self.assertRaises(InterruptedError):
            port.hit(GATE, image)
        session.guard.side_effect = RuntimeError("window lost")
        with self.assertRaisesRegex(RuntimeError, "window lost"):
            port.hit(LEVEL, image)

    def test_restart_error_continues_without_waiting_for_countdown(self):
        port = Replay([])
        port.hit = Mock(side_effect=[True, None])
        port.engine()._wait_restart(port)
        self.assertEqual(port.captures, 1)
        self.assertEqual(port.delays, [])

    def test_detector_distinguishes_miss_from_no_usable_results_on_hit(self):
        image = SimpleNamespace(shape=(720, 1280, 3))
        session = Mock()
        session.tasker.stopping = False
        context = Mock()
        cases = [(False, [], True), (True, None, True), (True, [], False), (True, [object()], False)]
        for hit, items, admitted in cases:
            with self.subTest(hit=hit, items=items):
                context.run_recognition.return_value = SimpleNamespace(hit=hit, all_results=items)
                engine = Engine(lambda: 32.0)
                engine.analyzer.update(0, [ENERGY])
                engine.analyzer.update(1, [ENERGY])
                engine._observe(ContextPort(session, context), image)
                self.assertIs(engine.analyzer.entry(), admitted)

    def test_start_confirmation_is_observation_only_and_stops_on_combat(self):
        session = Mock(agent=None)
        session.wait.return_value.get.return_value.node_id_list = [1]
        for suffix, started, touch in (
            ("", "ProtocolSpaceFightStartSuccess", "ProtocolSpaceTouchStartTouch"),
            ("_war_echo", "WarEchoFightStart", "WarEchoTouchStart"),
            ("_umbral", "UmbralMonumentFightStart", "UmbralMonumentTouchStart"),
        ):
            for phase in ("challenge", "confirm"):
                for node, probe, expected in (
                    (started, False, "started"), (touch, False, "touch"), (touch, True, "touch"),
                    (native.SLEEP, True, "combat"), (native.SLEEP, False, "idle"),
                ):
                    with self.subTest(phase=phase, node=node, probe=probe):
                        session.probe.reset_mock()
                        session.probe.return_value = probe
                        session.tasker.get_node_detail.return_value = SimpleNamespace(
                            name=node, completed=True, action=SimpleNamespace(success=True),
                        )
                        self.assertEqual(native.Session.run(session, phase + suffix), expected)
                        self.assertEqual(session.probe.call_count, int(node == native.SLEEP))
                        holder, overrides = session.tasker.post_task.call_args.args
                        self.assertEqual(holder, native.HOLDER)
                        self.assertEqual(overrides[holder]["next"], [started, touch, native.SLEEP])
                        self.assertEqual(overrides[holder]["post_delay"], 0)
                        if phase == "confirm":
                            self.assertEqual(overrides[native.SLEEP]["post_delay"], 0)
                        for name in (touch, started):
                            self.assertEqual(overrides[name]["action"], "DoNothing")
                            self.assertEqual(overrides[name]["next"], [])
                            self.assertEqual(overrides[name]["on_error"], [])

    def test_approach_keeps_original_movement_and_prompt_actions_in_one_task(self):
        for operation, (entry, popup, move, target, lost) in native.APPROACHES.items():
            started, touch = native.STAGE_NODES[operation.removeprefix("approach")]
            for selected, result in ((started, "started"), ("AutoFight", "combat")):
                with self.subTest(operation=operation, result=result):
                    session = Mock(agent=None)
                    session.wait.return_value.get.return_value.node_id_list = [1, 2, 3]
                    session.tasker.get_node_detail.return_value = SimpleNamespace(
                        name=selected, completed=True, action=SimpleNamespace(success=True),
                    )
                    self.assertEqual(native.Session.run(session, operation), result)
                    session.tasker.post_task.assert_called_once()
                    root, overrides = session.tasker.post_task.call_args.args
                    self.assertEqual(root, entry)
                    self.assertEqual(overrides[entry]["next"][-4:], [started, touch, "AutoFight", move])
                    if popup:
                        self.assertTrue(overrides[entry]["next"][0].endswith(popup))
                    self.assertEqual(overrides[move], {"next": [
                        started, touch, "AutoFight", move, "[JumpBack]" + target, "[JumpBack]" + lost,
                    ]})
                    self.assertNotIn(target, overrides)
                    self.assertNotIn(lost, overrides)
                    self.assertNotIn("action", overrides.get(touch, {}))
                    after = "ProtocolSpaceFightStartWait" if operation == "approach" else touch
                    self.assertEqual(overrides[after]["next"], [started, "AutoFight"])
                    for stop in (started, "AutoFight"):
                        self.assertEqual(overrides[stop], native._observe_only())
                    self.assertNotIn(native.HOLDER, overrides)
                    session.probe.assert_not_called()

    def test_trial_preparation_uses_original_retries_and_stops_before_navigation(self):
        session = Mock(agent=None)
        session.wait.return_value.get.return_value.node_id_list = [1]
        session.tasker.get_node_detail.return_value = SimpleNamespace(
            name=native.TRIAL_CONFIRM, completed=True, action=SimpleNamespace(success=True),
        )
        self.assertEqual(native.Session.run(session, "trial_prepare"), "prepared")
        entry, overrides = session.tasker.post_task.call_args.args
        self.assertEqual(entry, native.HOLDER)
        self.assertEqual(overrides[entry]["next"][:2], [native.TRIAL_TEAM, native.TRIAL_START])
        self.assertEqual(overrides[native.TRIAL_CONFIRM], {"next": [], "on_error": []})
        self.assertNotIn(native.TRIAL_START, overrides)
        self.assertNotIn(native.TRIAL_TEAM, overrides)
        self.assertEqual(overrides["AutoFight"], native._observe_only())

    def test_trial_checks_outcome_without_triggering_item_collection_or_leave(self):
        session = Mock(agent=None)
        session.wait.return_value.get.return_value.node_id_list = [1, 2, 3]
        for node, result in ((native.TRIAL_WIN, "won"), (native.TRIAL_LOSS, "lost")):
            session.tasker.get_node_detail.return_value = SimpleNamespace(
                name=node, completed=True, action=SimpleNamespace(success=True),
            )
            self.assertEqual(native.Session.run(session, "trial_result"), result)
            entry, overrides = session.tasker.post_task.call_args.args
            self.assertEqual(overrides[entry]["next"], [native.TRIAL_FINISH])
            self.assertEqual(overrides[native.TRIAL_FINISH]["next"], [native.TRIAL_WIN, native.TRIAL_LOSS])
            self.assertEqual(overrides[node], native._observe_only())

    def test_space_exit_keeps_original_motion_and_disables_reward_and_retry_clicks(self):
        session = Mock(agent=None, defaults=DEFAULT_ATTACH)
        session.wait.return_value.get.return_value.node_id_list = [1]
        for node, expected in (
            (native.REWARD_PAGE, "reward"), (native.REWARD_CONFIRM, "reward_confirm"), (native.EXIT_FAILED, "failed"),
        ):
            session.tasker.get_node_detail.return_value = SimpleNamespace(
                name=node, completed=True, action=SimpleNamespace(success=True),
            )
            result = native.Session.run(session, "space_fight", DEFAULT_ATTACH)
            self.assertEqual(result, expected)
            entry, overrides = session.tasker.post_task.call_args.args
            self.assertEqual(entry, native.HOLDER)
            self.assertEqual(overrides[entry]["next"], [
                native.REWARD_PAGE, native.EXIT_TOUCH, native.EXIT_FAILED, "[JumpBack]AutoFight",
                "[JumpBack]" + native.EXIT_MOVE, "[JumpBack]" + native.EXIT_LOST,
            ])
            if node == native.EXIT_FAILED:
                self.assertEqual(overrides[node], native._observe_only())
            else:
                self.assertEqual(overrides[node], {"next": [], "on_error": []})
            self.assertEqual(overrides["AutoFight"], {"attach": DEFAULT_ATTACH})
            self.assertNotIn(native.EXIT_TOUCH, overrides)

    def test_trial_prioritizes_finish_and_only_clicks_close_with_its_background(self):
        session = Mock(agent=None, defaults=DEFAULT_ATTACH)
        session.wait.return_value.get.return_value.node_id_list = [1]
        attach = {**DEFAULT_ATTACH, "pause_exit_nodes": [native.TRIAL_FINISH]}
        for node, expected in (
            (native.TRIAL_FINISH, "settled"), (native.TRIAL_TARGET, "trial_close"),
            (native.TRIAL_BACKGROUND, "trial_wait"), ("AutoFight", "finished"), (native.SLEEP, "idle"),
        ):
            session.tasker.get_node_detail.return_value = SimpleNamespace(
                name=node, completed=True, action=SimpleNamespace(success=True),
            )
            self.assertEqual(native.Session.run(session, "fight", attach), expected)
            _, overrides = session.tasker.post_task.call_args.args
            self.assertEqual(overrides[native.HOLDER]["next"], [
                native.TRIAL_FINISH, native.TRIAL_TARGET, native.TRIAL_BACKGROUND, "AutoFight", native.SLEEP,
            ])
            close = overrides[native.TRIAL_TARGET]
            self.assertEqual(close["all_of"], [native.TRIAL_BACKGROUND, native.TRIAL_CLOSE])
            self.assertEqual((close["box_index"], close["action"], close["next"]), (1, "Custom", []))
            self.assertEqual(close["custom_action"], "RepeatUntilNotFoundAction")
            self.assertEqual(close["custom_action_param"], {"action": "Click", "wait_node": native.TRIAL_BACKGROUND})
            self.assertEqual(overrides[native.TRIAL_FINISH]["action"], "DoNothing")
        self.assertEqual(native.Session.run(session, "trial_guarded_fight", attach), "idle")
        _, overrides = session.tasker.post_task.call_args.args
        self.assertEqual(overrides[native.HOLDER]["next"], [
            native.TRIAL_FINISH, native.TRIAL_BACKGROUND, "AutoFight", native.SLEEP,
        ])
        self.assertNotIn(native.TRIAL_TARGET, overrides)
        self.assertEqual(overrides[native.TRIAL_BACKGROUND]["action"], "DoNothing")
        session.probe.assert_not_called()

    def test_failed_screencap_never_reclassifies_stop_or_guard_failure(self):
        session = Mock(callbacks=None)
        session.tasker.stopping = False
        job = SimpleNamespace(job_id=4, done=True, succeeded=False, failed=True)
        with self.assertRaises(FrameUnavailable):
            native.Session.wait(session, job, capture=True)
        for stopping, failed in ((False, False), (True, True)):
            session.tasker.stopping = stopping
            job.failed = failed
            with self.assertRaisesRegex(RuntimeError, "失败或取消"):
                native.Session.wait(session, job, capture=True)
        session.guard.side_effect = RuntimeError("window lost")
        with self.assertRaisesRegex(RuntimeError, "window lost"):
            native.Session.wait(session, job, capture=True)

    def test_capture_empty_sdk_buffer_and_failed_cache_are_missing_frames(self):
        session = Mock(engine="python")
        session.tasker.stopping = False
        get = session.wait.return_value.get
        get.return_value = SimpleNamespace(size=0, shape=(0, 0, 3))
        with self.assertRaises(FrameUnavailable):
            native.Session.capture(session)
        get.side_effect = RuntimeError("Failed to get cached image.")
        with self.assertRaises(FrameUnavailable):
            native.Session.capture(session)
        get.side_effect = RuntimeError("unexpected error")
        with self.assertRaisesRegex(RuntimeError, "unexpected error"):
            native.Session.capture(session)
        session.guard.side_effect = InterruptedError("shutdown")
        with self.assertRaises(InterruptedError):
            native.Session.capture(session)

    def test_callback_failure_wins_over_successful_idle_job(self):
        session = Mock()
        session.tasker.stopping = False
        session.callbacks = Callbacks(session)
        session.callbacks.failure = ValueError("bad recognition")
        for done in (True, False):
            with self.assertRaisesRegex(ValueError, "bad recognition"):
                native.Session.wait(session, SimpleNamespace(job_id=1, done=done, succeeded=True))

    def test_python_start_does_not_spawn_reference_service(self):
        session = Mock(engine="python")
        session.resource.custom_recognition_list = [native.ENTRY]
        session.resource.custom_action_list = [native.ACTION, *stage_actions.ACTIONS]
        session.resource.get_node_data.return_value = {"attach": DEFAULT_ATTACH}
        session.resource.node_list = [
            native.SLEEP, native.SPACE, native.TOUCH, native.STARTED, "ProtocolSpaceTouchStartPrompt", SCREEN,
            "AutoFight", "WarEchoFightSuccessText",
            "WarEchoFightStart", "WarEchoTouchStart", "UmbralMonumentFightStart", "UmbralMonumentTouchStart",
            native.TRIAL_FINISH, native.TRIAL_BACKGROUND, native.TRIAL_CLOSE, native.TRIAL_TARGET,
            "WarEchoFightFinished", "UmbralMonumentFightFinished", "ProtocolSpaceFightStartWait",
            "WarEchoTouchObjective", "UmbralMonumentTouchObjective", *stage_actions.REQUIRED_NODES,
            *(node for path in native.APPROACHES.values() for node in path if node),
            native.TRIAL_START, native.TRIAL_TEAM, native.TRIAL_CONFIRM, "TrialOfSwordmancyStartTrialButton",
            "InTeam", "YellowConfirmButtonType2", native.EXIT_TOUCH, native.EXIT_FAILED,
            native.EXIT_MOVE, native.EXIT_LOST, native.REWARD_PAGE, native.REWARD_CONFIRM,
            "InNoticeRewards", "GrayCancelButton", "YellowConfirmButtonType1", "CheckOperationFailedText", "CommonSanityText",
            native.TRIAL_WIN, native.TRIAL_LOSS, "WhiteConfirmButtonType1", "WhiteCancelButton",
            "TrialOfSwordmancyFightFinishButton",
        ]
        with (
            patch.object(Callbacks, "register") as register,
            patch("src.combat_720p.stage_actions.register") as register_stage,
        ):
            native.Session._bind_engine(session, {"name": "Win32-Front"})
        register.assert_called_once_with(native.ENTRY, native.ACTION)
        register_stage.assert_called_once_with(session.callbacks)
        session._start_reference.assert_not_called()
        with patch.object(Callbacks, "register"), patch("src.combat_720p.stage_actions.register"):
            session.resource.get_node_data.return_value = {"attach": {**DEFAULT_ATTACH, "enable_attack": 1}}
            with self.assertRaisesRegex(RuntimeError, "战斗参数"):
                native.Session._bind_engine(session, {})
            session.resource.node_list.remove("CommonSanityText")
            with self.assertRaisesRegex(RuntimeError, "CommonSanityText"):
                native.Session._bind_engine(session, {})

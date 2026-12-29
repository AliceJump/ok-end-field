import queue
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

from ok import FinishedException, TaskDisabledException

from src.combat_720p import client, combat, native, worker
from src.combat_720p.config import DEFAULT_ATTACH, KEY_COMBAT_720P
from src.core.learning.policy import learning_allowed
from src.tasks.mixin.battle_mixin import BattleMixin
from src.tasks.onetime.DailyWarEchoTask import DailyWarEchoTask
from src.tasks.onetime.DailyYingTuoTask import DailyYingTuoTask
from src.tasks.onetime.DemoBattleTask import DemoBattleTask
from src.tasks.trigger.AutoCombatTask import AutoCombatTask


def harness(enabled=True):
    executor = SimpleNamespace(
        check_enabled=Mock(), exit_event=threading.Event(), blocked_by_pause=Mock(return_value=False), current_task=None
    )
    return SimpleNamespace(
        get_battle_config={KEY_COMBAT_720P: enabled}.get,
        lang=SimpleNamespace(locale="zh_TW"),
        executor=executor,
        hwnd=SimpleNamespace(hwnd=42),
        width=1280,
        height=720,
        paused=False,
        active_time=Mock(return_value=0),
        next_frame=Mock(),
        sleep=Mock(),
        log_info=Mock(),
        log_error=Mock(),
        is_battle_settlement=Mock(return_value=False),
        press_key=Mock(),
        check_resolution=Mock(),
        _combat_logic=Mock(),
        strafe_search=Mock(),
        active_and_send_mouse_delta=Mock(return_value=True),
    )


class TestCombat720pRouting(unittest.TestCase):
    @patch.object(combat, "time")
    @patch.object(combat, "request")
    def test_trigger_switch_is_explicit_and_exclusive(self, request, clock):
        task = harness(False)
        AutoCombatTask._init_topmost_mixin(task)
        task._TOPMOST_START_DELAY = AutoCombatTask._TOPMOST_START_DELAY
        task.stop_topmost_monitor = Mock()
        AutoCombatTask.run(task)
        task._combat_logic.run.assert_called_once()
        request.assert_not_called()
        task.get_battle_config = {KEY_COMBAT_720P: True}.get
        request.side_effect = ["idle", "finished", client.CombatError("missing"), "finished"]
        clock.monotonic.return_value = 1.0
        self.assertFalse(AutoCombatTask.run(task))
        self.assertAlmostEqual(task._combat_720p_retry_at, 1.1)
        self.assertFalse(AutoCombatTask.run(task))
        request.assert_called_once_with(task, "fight", attach=DEFAULT_ATTACH, background=True)
        clock.monotonic.return_value = 1.1
        self.assertTrue(AutoCombatTask.run(task))
        self.assertFalse(AutoCombatTask.run(task))
        clock.monotonic.return_value = 31.09
        self.assertFalse(AutoCombatTask.run(task))
        self.assertEqual(request.call_count, 3)
        clock.monotonic.return_value = 31.1
        self.assertTrue(AutoCombatTask.run(task))
        task.sleep.assert_not_called()
        task.log_error.assert_called_once()
        task._combat_logic.run.assert_called_once()

    @patch.object(combat, "prepare_trial", return_value=True)
    def test_demo_stops_before_restart_when_combat_720p_fails(self, prepare):
        task = Mock()
        task.read_level.return_value = 6
        task.get_battle_config.return_value = True
        task.auto_battle.return_value = False
        self.assertFalse(DemoBattleTask.battle_demo(task))
        task.ensure_main.assert_not_called()
        task.auto_battle.assert_called_once()
        task.mark_task_failure.assert_called_once()
        task.wait_click_feature.assert_not_called()
        prepare.assert_called_once_with(task)

    @patch.object(combat, "prepare_trial", return_value=False)
    def test_trial_team_failure_does_not_submit_combat(self, prepare):
        task = Mock()
        task.read_level.return_value = 6
        task.get_battle_config.return_value = True
        self.assertFalse(DemoBattleTask.battle_demo(task))
        prepare.assert_called_once_with(task)
        task.auto_battle.assert_not_called()
        task.wait_click_feature.assert_not_called()

    @patch.object(combat, "request", side_effect=["ready", "prepared", "reward", "failed", "reward_confirm"])
    def test_trial_and_space_exit_hand_off_only_after_expected_evidence(self, request):
        task = harness()
        self.assertTrue(combat.prepare_trial(task))
        request.assert_called_with(task, "trial_prepare", deadline=45)
        self.assertTrue(combat.fight_to_reward(task))
        request.assert_called_with(task, "space_fight", deadline=420, attach=DEFAULT_ATTACH)
        self.assertFalse(combat.fight_to_reward(task))
        task.log_error.assert_called_once()
        self.assertFalse(combat.fight_to_reward(task))
        self.assertIn("确认弹窗", task.log_error.call_args.args[0])
        task.press_key.assert_not_called()

    @patch.object(combat, "request", side_effect=["ready", "prepared", "lost"])
    def test_demo_requires_victory_after_host_detects_settlement(self, request):
        task = Mock()
        task.executor = harness().executor
        task.paused = False
        task.active_time.return_value = 0
        task.read_level.return_value = 6
        task.get_battle_config.return_value = True
        task.auto_battle.return_value = True
        self.assertFalse(DemoBattleTask.battle_demo(task))
        self.assertEqual([c.args[1] for c in request.call_args_list], ["ready", "trial_prepare", "trial_result"])
        task.wait_click_feature.assert_not_called()
        task.mark_task_failure.assert_called_once()
        self.assertIn("演算战斗失败", task.log_error.call_args.args[0])

    @patch.object(combat, "request", side_effect=["ready", "prepared", "won"] * 3)
    def test_demo_restarts_only_after_each_trial_is_won(self, request):
        task = Mock()
        task.executor = harness().executor
        task.paused = False
        task.active_time.return_value = 0
        task.read_level.return_value = 6
        task.get_battle_config.return_value = True
        task.auto_battle.return_value = True
        self.assertTrue(DemoBattleTask.battle_demo(task))
        self.assertEqual([c.args[1] for c in request.call_args_list], ["ready", "trial_prepare", "trial_result"] * 3)
        self.assertEqual(task.wait_click_feature.call_count, 3)
        self.assertEqual(task.auto_battle.call_count, 3)
        task.mark_task_failure.assert_not_called()

    def test_exit_nodes_are_specific_and_inherited(self):
        task = harness()
        for task_cls, expected in (
            (DemoBattleTask, "TrialOfSwordmancyFightFinish"),
            (DailyWarEchoTask, "WarEchoFightFinished"),
            (DailyYingTuoTask, "UmbralMonumentFightFinished"),
        ):
            task.combat_720p_pause_exit_node = task_cls.combat_720p_pause_exit_node
            self.assertEqual(combat.fight_parameters(task), {**DEFAULT_ATTACH, "pause_exit_nodes": [expected]})
        self.assertNotIn("pause_exit_nodes", combat.fight_parameters(harness()))

    @patch.object(combat, "request", side_effect=["trial_wait", "trial_wait", "trial_close", "settled"])
    def test_trial_waits_for_close_template_then_guards_after_one_sdk_close(self, request):
        task = harness()
        task.combat_720p_pause_exit_node = DemoBattleTask.combat_720p_pause_exit_node
        self.assertTrue(BattleMixin.auto_battle(task))
        self.assertEqual([item.args[1] for item in request.call_args_list], ["fight"] * 3 + ["trial_guarded_fight"])
        for item in request.call_args_list:
            self.assertEqual(item.kwargs, {"deadline": 420, "attach": combat.fight_parameters(task)})
        task.log_error.assert_not_called()
        task.press_key.assert_not_called()

    @patch.object(combat, "request", side_effect=["trial_close", "idle", client.Paused(), "trial_wait"])
    def test_trial_background_after_sdk_close_ends_round_even_after_pause(self, request):
        task = harness()
        task.combat_720p_pause_exit_node = DemoBattleTask.combat_720p_pause_exit_node
        self.assertFalse(BattleMixin.auto_battle(task))
        self.assertEqual([item.args[1] for item in request.call_args_list], ["fight"] + ["trial_guarded_fight"] * 3)
        task.log_error.assert_called_once()
        task.press_key.assert_not_called()

    @patch.object(combat, "request", side_effect=[client.CombatError("SDK close failed")])
    def test_trial_sdk_retry_exhaustion_is_terminal_without_host_retry(self, request):
        task = harness()
        task.combat_720p_pause_exit_node = DemoBattleTask.combat_720p_pause_exit_node
        self.assertFalse(BattleMixin.auto_battle(task))
        request.assert_called_once_with(task, "fight", deadline=420, attach=combat.fight_parameters(task))
        self.assertIn("SDK close failed", task.log_error.call_args.args[0])
        task.press_key.assert_not_called()

    @patch.object(combat, "request", side_effect=["ready", "idle", "space", "ready", "combat"])
    def test_space_recovery_and_already_in_combat(self, request):
        task = harness()
        recover = Mock()
        self.assertTrue(BattleMixin.wait_battle_space(task, recover))
        recover.assert_called_once()
        self.assertTrue(BattleMixin.start_touch_challenge(task))
        self.assertEqual(
            request.call_args_list,
            [
                call(task, "ready", deadline=None),
                call(task, "space", deadline=300),
                call(task, "space", deadline=300),
                call(task, "ready", deadline=None),
                call(task, "approach", deadline=60),
            ],
        )
        task.strafe_search.assert_not_called()
        task.press_key.assert_not_called()

    @patch.object(combat, "request")
    def test_first_frame_settlement_preempts_admission_and_observation(self, request):
        for no_battle in (False, True):
            with self.subTest(no_battle=no_battle):
                task = harness()
                task.is_battle_settlement.side_effect = lambda t=task: t.next_frame.called
                self.assertTrue(BattleMixin.auto_battle(task, no_battle=no_battle))
                task.next_frame.assert_called_once()
                task.is_battle_settlement.assert_called_once()
                request.assert_not_called()

    @patch.object(combat, "request", side_effect=["idle"])
    def test_settlement_after_idle_does_not_need_a_finished_reply(self, request):
        task = harness()
        task.is_battle_settlement.side_effect = [False, True]
        self.assertTrue(BattleMixin.auto_battle(task))
        request.assert_called_once_with(task, "fight", deadline=420, attach=DEFAULT_ATTACH)
        self.assertEqual(task.next_frame.call_count, 2)

    @patch.object(combat, "request", side_effect=[client.CombatError("timeout")])
    def test_paused_settlement_is_discarded_and_rechecked(self, request):
        task = harness()
        task.is_battle_settlement.side_effect = [True, False]
        task.executor.blocked_by_pause.side_effect = [True]
        self.assertFalse(BattleMixin.auto_battle(task))
        self.assertEqual(task.next_frame.call_count, 2)
        request.assert_called_once()

    @patch.object(combat, "request", side_effect=["idle", "finished", "finished"])
    def test_multiple_waves(self, request):
        task = harness()
        task.is_battle_settlement.side_effect = [False, False, False, True]
        with patch("src.tasks.mixin.battle_mixin.AutoCombatLogic") as legacy:
            self.assertTrue(BattleMixin.auto_battle(task))
            legacy.assert_not_called()
        self.assertEqual(request.call_count, 3)
        request.assert_called_with(task, "fight", deadline=420, attach=DEFAULT_ATTACH)

    @patch.object(combat, "request", return_value="combat")
    def test_standstill_only_observes(self, request):
        task = harness()
        task.is_battle_settlement.side_effect = [False, True]
        self.assertTrue(BattleMixin.auto_battle(task, no_battle=True))
        request.assert_called_once_with(task, "observe", deadline=420)
        task.press_key.assert_not_called()

    @patch.object(combat, "request", side_effect=["idle", client.CombatError("timeout")])
    def test_idle_never_starts_settlement_timer(self, request):
        task = harness()
        task.active_time.side_effect = [0, 0, 300]
        self.assertFalse(BattleMixin.auto_battle(task))
        self.assertEqual(task.is_battle_settlement.call_count, 2)
        self.assertEqual(request.call_count, 2)

    @patch.object(combat, "request", side_effect=client.Paused())
    def test_resume_observes_settlement_before_starting_another_fight(self, request):
        task = harness()
        task.is_battle_settlement.side_effect = [False, True]
        self.assertTrue(BattleMixin.auto_battle(task))
        request.assert_called_once()
        self.assertEqual(task.next_frame.call_count, 2)

    @patch.object(combat, "request", side_effect=[client.Paused(), TaskDisabledException()])
    def test_pause_does_not_complete_battle_and_stop_propagates(self, request):
        task = harness()
        with self.assertRaises(TaskDisabledException):
            BattleMixin.auto_battle(task)
        task.sleep.assert_called_once()
        self.assertTrue(learning_allowed())


class TestCombat720pChallenge(unittest.TestCase):
    def setUp(self):
        self.task = harness()
        self.task.move_keys = Mock()

    def tearDown(self):
        # The SDK job owns movement and interaction even if the operation fails or pauses.
        self.task.strafe_search.assert_not_called()
        self.task.move_keys.assert_not_called()
        self.task.press_key.assert_not_called()

    def assert_stage_requests(self, request, operation="approach", deadline=60, attempts=1):
        self.assertEqual(
            request.call_args_list,
            [call(self.task, "ready", deadline=None)] + [call(self.task, operation, deadline=deadline)] * attempts,
        )

    def test_space_and_approach_budgets_begin_after_cold_start(self):
        for operation, budget in (("space", 300), ("space", 60), ("approach", 60)):
            with self.subTest(operation=operation, budget=budget):
                self.task.active_time.return_value = 0

                def reply(task, name, *, deadline):
                    if name == "ready":
                        task.active_time.return_value = 70
                        return "ready"
                    return "space" if name == "space" else "started"

                with patch.object(combat, "request", side_effect=reply) as request:
                    if operation == "space":
                        self.assertTrue(combat.wait_space(self.task, None, budget))
                    else:
                        self.assertTrue(combat.start_challenge(self.task))
                    self.assert_stage_requests(request, operation, 70 + budget)

    @patch.object(combat, "request")
    def test_nonpositive_space_budget_does_not_start_worker(self, request):
        for budget in (0, -1):
            self.assertFalse(combat.wait_space(self.task, None, budget))
        request.assert_not_called()

    def test_ready_failure_prevents_observation_and_approach(self):
        recover = Mock()
        for stage, args in ((combat.wait_space, (recover, 60)), (combat.start_challenge, ())):
            with self.subTest(stage=stage), patch.object(
                combat, "request", side_effect=client.CombatError("startup")
            ) as request:
                self.assertFalse(stage(self.task, *args))
                request.assert_called_once_with(self.task, "ready", deadline=None)
        recover.assert_not_called()
        self.task.next_frame.assert_not_called()

    @patch.object(combat, "request", side_effect=["ready", "idle"])
    def test_frame_at_space_deadline_skips_recovery(self, request):
        recover = Mock()
        self.task.next_frame.side_effect = lambda: setattr(self.task.active_time, "return_value", 60)
        self.assertFalse(combat.wait_space(self.task, recover, 60))
        self.assert_stage_requests(request, "space")
        recover.assert_not_called()
        self.task.log_error.assert_called_once()

    @patch.object(combat, "request", side_effect=["ready", "idle", "space"])
    def test_paused_space_frame_is_discarded_without_resetting_deadline(self, request):
        recover = Mock()

        def pause():
            self.task.active_time.return_value = 20
            self.task.paused = True

        self.task.next_frame.side_effect = pause
        self.task.sleep.side_effect = lambda seconds: setattr(self.task, "paused", False)
        self.assertTrue(combat.wait_space(self.task, recover, 60))
        self.assert_stage_requests(request, "space", attempts=2)
        self.task.sleep.assert_called_once_with(0.1)
        recover.assert_not_called()

    def test_each_stage_accepts_start_marker_or_combat_from_a_single_job(self):
        for task_cls, operation in (
            (None, "approach"),
            (DemoBattleTask, "approach"),
            (DailyWarEchoTask, "approach_war_echo"),
            (DailyYingTuoTask, "approach_umbral"),
        ):
            if task_cls is not None:
                self.task.combat_720p_pause_exit_node = task_cls.combat_720p_pause_exit_node
            for result in ("started", "combat"):
                with self.subTest(task_cls=task_cls, result=result), patch.object(
                    combat, "request", side_effect=["ready", result]
                ) as request:
                    self.assertTrue(BattleMixin.start_touch_challenge(self.task))
                    self.assert_stage_requests(request, operation)
        self.task.log_error.assert_not_called()

    def test_intermediate_or_unknown_reply_does_not_start_combat(self):
        for result in ("idle", "touch", "space", "finished", "unknown"):
            with self.subTest(result=result), patch.object(combat, "request", side_effect=["ready", result]) as request:
                self.assertFalse(combat.start_challenge(self.task))
                self.assert_stage_requests(request)

    @patch.object(combat, "request", side_effect=["ready", client.Paused(), "started", "combat"])
    def test_pause_during_job_or_on_return_retries_same_stage_with_original_deadline(self, request):
        self.task.combat_720p_pause_exit_node = DailyWarEchoTask.combat_720p_pause_exit_node
        self.task.executor.blocked_by_pause.side_effect = [False, True, False]
        self.task.active_time.return_value = 5

        def resume(seconds):
            self.task.active_time.return_value += seconds

        self.task.sleep.side_effect = resume
        self.assertTrue(combat.start_challenge(self.task))
        self.assert_stage_requests(request, "approach_war_echo", deadline=65, attempts=3)
        self.assertEqual(self.task.sleep.call_count, 2)

    @patch.object(combat, "request", side_effect=["ready", client.Paused()])
    def test_deadline_stops_paused_job_before_resubmission(self, request):
        self.task.active_time.side_effect = [0, 59, 60]
        self.assertFalse(combat.start_challenge(self.task))
        self.assert_stage_requests(request)

    @patch.object(combat, "request", side_effect=["ready", "started"])
    def test_confirmation_arriving_at_deadline_is_discarded(self, request):
        self.task.active_time.side_effect = [0, 59, 60]
        self.assertFalse(combat.start_challenge(self.task))
        self.assert_stage_requests(request)
        self.task.log_error.assert_called_once()

    def test_sdk_failure_or_broken_pipe_stops_without_host_fallback(self):
        for error in (client.CombatError("SDK failed"), OSError("pipe closed")):
            with self.subTest(error=error), patch.object(combat, "request", side_effect=["ready", error]) as request:
                self.task.log_error.reset_mock()
                self.assertFalse(combat.start_challenge(self.task))
                self.assert_stage_requests(request)
                self.task.log_error.assert_called_once()
                self.assertIn(str(error), self.task.log_error.call_args.args[0])

    @patch.object(combat, "request", side_effect=["ready", "combat"])
    def test_disable_before_accepting_combat_propagates(self, request):
        self.task.executor.check_enabled.side_effect = [None, TaskDisabledException()]
        with self.assertRaises(TaskDisabledException):
            combat.start_challenge(self.task)
        self.assert_stage_requests(request)
        self.task.log_error.assert_not_called()


class TestCombat720pClient(unittest.TestCase):
    @patch("win32process.GetWindowThreadProcessId", return_value=(1, 2))
    @patch("win32gui.GetForegroundWindow", return_value=42)
    @patch("win32gui.GetClientRect", return_value=(0, 0, 1280, 720))
    @patch("win32gui.IsWindow", return_value=True)
    def test_window_guards(self, valid, rect, foreground, process):
        task = harness()
        self.assertEqual(client.target(task, True), (42, 2, "zh_tw"))
        task.width = 1600
        with self.assertRaises(client.CombatError):
            client.target(task, True)
        task.width = 1280
        rect.return_value = (0, 0, 1920, 1080)
        with self.assertRaises(client.CombatError):
            client.target(task, False)
        rect.return_value = (0, 0, 1280, 720)
        foreground.return_value = 12
        self.assertIsNone(client.target(task, True))
        task.active_and_send_mouse_delta.assert_not_called()

    @patch.object(client, "_client", None)
    @patch.object(client, "target", return_value=(42, 2, "zh_tw"))
    @patch.object(client, "Client")
    def test_cold_start_does_not_consume_team_selection_time(self, factory, target):
        task = harness()
        connection = factory.return_value
        connection.owner, connection.window = task, target.return_value
        connection.last_used = client.time.monotonic()
        connection.process.poll.return_value = None

        def reply(owner, deadline, timeout, *, starting=False):
            if starting:
                self.assertIsNone(deadline)
                self.assertEqual(timeout, client.STARTUP_TIMEOUT)
                connection.process.stdin.write.assert_not_called()
                task.active_time.return_value = 70
                return "ready"
            self.assertEqual(deadline, 115)
            return "prepared"

        connection.receive.side_effect = reply
        self.assertTrue(combat.prepare_trial(task))
        connection.process.stdin.write.assert_called_once()
        self.assertEqual(connection.receive.call_count, 2)

    @patch.object(client, "_client", None)
    @patch.object(client, "target", return_value=(42, 2, "zh_tw"))
    @patch.object(client, "Client")
    def test_focus_loss_during_startup_closes_before_retry(self, factory, target):
        task = harness()
        first, second = Mock(), Mock()
        factory.side_effect = [first, second]
        first.receive.side_effect = client.FocusLost('focus')
        second.receive.side_effect = ['ready', 'space']
        self.assertEqual(client.request(task, 'space'), 'space')
        first.close.assert_called_once_with()
        self.assertEqual(factory.call_count, 2)
        self.assertEqual(target.call_count, 2)
        self.assertEqual(second.process.stdin.write.call_count, 1)
        client._close()

    @patch.object(client, "_client", None)
    @patch.object(client, "target", return_value=(42, 2, "zh_tw"))
    @patch.object(client, "Client")
    def test_focus_loss_cleanup_failure_never_restarts(self, factory, target):
        task = harness()
        factory.return_value.receive.side_effect = client.FocusLost('focus')
        factory.return_value.close.side_effect = client.CombatError('停止未确认')
        with self.assertRaisesRegex(client.CombatError, '停止未确认'):
            client.request(task, 'space')
        factory.assert_called_once()
        factory.return_value.process.stdin.write.assert_not_called()

    @patch.object(client, "_client", None)
    @patch.object(client, "target", return_value=(42, 2, "zh_tw"))
    @patch.object(client, "Client")
    def test_shared_client_stops_on_disable(self, factory, target):
        task = harness()
        connection = factory.return_value
        connection.owner, connection.window = task, target.return_value
        connection.last_used = client.time.monotonic()
        connection.process.poll.return_value = None
        connection.receive.side_effect = ["ready", "idle", TaskDisabledException()]
        self.assertEqual(client.request(task, "observe"), "idle")
        with self.assertRaises(TaskDisabledException):
            client.request(task, "observe")
        factory.assert_called_once()
        connection.close.assert_called_once()
        self.assertIsNone(client._client)

    def test_nonzero_shutdown_reports_pending_error_or_exit_code(self):
        for detail in ("停止未确认", None):
            with self.subTest(detail=detail):
                connection = SimpleNamespace(process=Mock(), reader=Mock(), messages=queue.Queue())
                connection.process.wait.return_value = 1
                connection.messages.put({"result": "finished"})
                if detail:
                    connection.messages.put({"error": detail})
                connection.messages.put(None)
                with self.assertRaisesRegex(client.CombatError, detail or "退出码 1"):
                    client.Client.close(connection)
                connection.process.stdin.close.assert_called_once()
                connection.reader.join.assert_called_once_with(timeout=1)

    @patch.object(client, "_client", None)
    @patch.object(client, "target", return_value=(42, 2, "zh_tw"))
    @patch.object(client, "Client")
    def test_pause_shutdown_failure_ends_round_instead_of_restarting(self, factory, target):
        task = harness()
        connection = factory.return_value
        connection.receive.side_effect = ["ready", client.Paused()]
        connection.close.side_effect = client.CombatError("停止未确认")
        self.assertFalse(combat.battle(task, False, 420))
        factory.assert_called_once()
        connection.receive.assert_any_call(task, 420, client.STARTUP_TIMEOUT, starting=True)
        self.assertEqual(connection.receive.call_count, 2)
        self.assertIn("停止未确认", task.log_error.call_args.args[0])
        task.sleep.assert_not_called()
        self.assertIsNone(client._client)

    @patch.object(client, "_client", None)
    @patch.object(client, "target", return_value=(42, 2, "zh_tw"))
    @patch.object(client, "Client")
    def test_cleanup_error_preserves_original_and_task_termination(self, factory, target):
        for original in (client.CombatError("模型缺失"), TaskDisabledException(), FinishedException()):
            with self.subTest(original=original):
                connection = factory.return_value
                connection.receive.side_effect = original
                connection.close.side_effect = client.CombatError("停止未确认")
                with self.assertRaises(type(original)) as raised:
                    client.request(harness(), "fight", attach=DEFAULT_ATTACH)
                self.assertIs(raised.exception, original)
                self.assertIn("停止未确认", raised.exception.__notes__[-1])
                self.assertIsNone(client._client)

    def test_task_deadline_precedes_startup_timeout(self):
        task = harness()
        connection = SimpleNamespace(window=(42,), messages=queue.Queue())
        self.assertGreater(client.STARTUP_TIMEOUT, 45 + 15 + 8 + 30)
        for deadline, reason in ((0, "自动战斗超时"), (420, "战斗服务启动超时")):
            with self.subTest(deadline=deadline), patch.object(
                client.time, "monotonic", side_effect=[0, client.STARTUP_TIMEOUT]
            ):
                with self.assertRaisesRegex(client.CombatError, reason):
                    client.Client.receive(connection, task, deadline, client.STARTUP_TIMEOUT, starting=True)

    def test_paused_or_cancelled_never_consumes_late_success(self):
        task = harness()
        connection = SimpleNamespace(window=(42,), messages=queue.Queue())
        connection.messages.put({"result": "finished"})
        task.executor.blocked_by_pause.return_value = True
        with self.assertRaises(client.Paused):
            client.Client.receive(connection, task, 420, 1)
        task.executor.blocked_by_pause.return_value = False
        with self.assertRaises(client.CombatError):
            client.Client.receive(connection, task, 0, 1)
        task.executor.check_enabled.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            client.Client.receive(connection, task, 420, 1)
        self.assertFalse(connection.messages.empty())

    def test_python_is_default_and_reference_is_explicit(self):
        with patch.dict(worker.os.environ, {}, clear=True):
            self.assertEqual(worker.selected_engine(), "python")
            worker.os.environ["OKEF_COMBAT_720P_ENGINE"] = " Reference "
            self.assertEqual(worker.selected_engine(), "reference")

    def test_read_requests_handles_fragmentation_multiple_commands_and_eof(self):
        requests = queue.Queue()
        closed = threading.Event()
        chunks = [b'{"operation":"ob', b'serve"}\n{"operation":"fight"}\n{"partial"']
        with patch.object(worker, "_pipe_chunks", return_value=iter(chunks)):
            worker.read_requests(requests, closed)
        self.assertTrue(closed.is_set())
        self.assertEqual(requests.get_nowait(), {"operation": "observe"})
        self.assertEqual(requests.get_nowait(), {"operation": "fight"})
        self.assertIsNone(requests.get_nowait())
        self.assertTrue(requests.empty())

    def test_interrupted_worker_always_closes(self):
        session = Mock()
        session.run.side_effect = InterruptedError()
        requests = queue.Queue()
        requests.put({"operation": "fight", "attach": DEFAULT_ATTACH})
        send = Mock()
        with self.assertRaises(InterruptedError):
            worker.serve(session, requests, threading.Event(), send)
        send.assert_called_once_with({"result": "ready"})
        session.close.assert_called_once()

    def test_reject_upscaled_capture(self):
        session = Mock()
        session.controller.resolution = (1920, 1080)
        session.wait.return_value.get.return_value.shape = (720, 1280, 3)
        with self.assertRaises(RuntimeError):
            native.Session.capture(session)

    def test_worker_guard_stops_on_focus_loss_and_eof(self):
        closed = threading.Event()
        with patch("psutil.Process") as process, patch("win32gui.GetForegroundWindow", return_value=142), \
             patch("win32gui.IsIconic", return_value=False), patch("win32gui.GetClassName", return_value="UnityWndClass"), \
             patch("win32gui.GetClientRect", return_value=(0, 0, 1280, 720)), \
             patch("win32process.GetWindowThreadProcessId", return_value=(1, 2)):
            process.return_value.name.return_value = "Endfield.exe"
            guard = worker.make_guard(42, 2, closed)
            with self.assertRaises(worker.FocusLost):
                guard()
            closed.set()
            with self.assertRaises(InterruptedError):
                guard()

import unittest
from unittest.mock import Mock

from ok import TaskDisabledException

from src.core.BaseEfTask import BaseEfTask
from src.tasks.daily.daily_task_runner import DailyTaskRunner


class _MultiAccountHarness:
    def __init__(self, account_count=2):
        self.config = {"critical": True, "after": True, "多账户模式": True}
        self._daily_boat_state_confirmed = False
        self.debug = False
        self._logged_in = True
        self.killed = False
        self.account_count = account_count
        self.current_account_index = 0
        self.current_user = ""
        self.current_account_id = ""

    def ensure_main(self, *args, **kwargs):
        pass

    def send_key(self, key):
        pass

    def log_info(self, *args, **kwargs):
        pass

    def tr(self, message, **kwargs):
        return message

    def screenshot(self, *args, **kwargs):
        pass

    def info_set(self, *args):
        pass

    def kill_game(self):
        self.killed = True

    def iter_multi_account_context(self, **kwargs):
        for index in range(self.account_count):
            self.current_account_index = index
            self.current_user = f"user-{index}"
            self.current_account_id = f"account-{index}"
            yield index, self.account_count


class TestDailyFatalAccountScope(unittest.TestCase):
    def test_unmanaged_exception_counts_failed_and_remaining_tasks(self):
        def fail():
            raise RuntimeError("unexpected")

        runner = DailyTaskRunner(_MultiAccountHarness(), [("critical", fail), ("after", self.fail)])
        with self.assertRaisesRegex(RuntimeError, "unexpected"):
            runner.run()

        (summary,) = runner.final_summary["per_round"]
        self.assertEqual(summary["failed"], ["critical"])
        self.assertEqual(summary["skipped"], ["after"])
        self.assertEqual(summary["all"], [])

    def test_disabled_task_reports_stop_reason(self):
        task = _MultiAccountHarness()
        task.info_set = Mock()
        runner = DailyTaskRunner(task, [("critical", Mock(side_effect=TaskDisabledException()))])
        with self.assertRaises(TaskDisabledException):
            runner.run()

        self.assertEqual(runner.final_summary["exception"], "任务已停止")
        self.assertEqual(runner.failure_details["account-0"]["critical"], "任务已停止")
        task.info_set.assert_any_call("当前失败的任务", "critical: 任务已停止")

    def test_stop_in_managed_task_never_runs_the_next_task_or_account(self):
        for fatal in (False, True):
            with self.subTest(fatal=fatal):
                task = _MultiAccountHarness()
                task.config["发生异常时终止游戏"] = True
                critical = Mock(side_effect=TaskDisabledException())
                policy = Mock(return_value=fatal)
                runner = DailyTaskRunner(task, [("critical", critical, None, policy), ("after", self.fail)])

                with self.assertRaises(TaskDisabledException):
                    runner.run()

                critical.assert_called_once_with()
                policy.assert_not_called()
                self.assertFalse(task.killed)
                self.assertEqual(task.current_account_index, 0)
                self.assertEqual(runner.failure_details, {"account-0": {"critical": "任务已停止"}})
                (summary,) = runner.final_summary["per_round"]
                self.assertEqual(summary["failed"], ["critical"])
                self.assertEqual(summary["skipped"], ["after"])

    def test_stop_in_failure_policy_never_selects_another_account(self):
        task = _MultiAccountHarness()
        policy = Mock(side_effect=TaskDisabledException())
        runner = DailyTaskRunner(task, [("critical", lambda: False, None, policy), ("after", self.fail)])

        with self.assertRaises(TaskDisabledException):
            runner.run()

        policy.assert_called_once_with()
        self.assertEqual(task.current_account_index, 0)
        self.assertEqual(runner.final_summary["exception"], "任务已停止")

    def test_stop_during_failure_capture_prevents_further_dispatch(self):
        def check(mark_first, error):
            task = _MultiAccountHarness()
            task.screenshot = Mock(side_effect=error)
            next_task = Mock(return_value=True)

            def critical():
                if mark_first:
                    BaseEfTask.mark_task_failure(task, "recorded")
                raise RuntimeError("ordinary")

            runner = DailyTaskRunner(task, [("critical", critical, None, lambda: False), ("after", next_task)])
            task.daily_runner = runner
            if isinstance(error, TaskDisabledException):
                with self.assertRaises(TaskDisabledException):
                    runner.run()
                next_task.assert_not_called()
                self.assertEqual(task.current_account_index, 0)
            else:
                runner.run()
                self.assertEqual(next_task.call_count, 2)
            expected = "recorded" if mark_first else "异常: ordinary"
            self.assertEqual(runner.failure_details["account-0"]["critical"], expected)

        for mark_first in (False, True):
            for error in (TaskDisabledException(), OSError("capture failed")):
                with self.subTest(mark_first=mark_first, error=error):
                    check(mark_first, error)

    def test_exception_shows_second_account_failure(self):
        task = _MultiAccountHarness()
        task.info_set = Mock()
        runner = DailyTaskRunner(task, [("critical", Mock(side_effect=[False, RuntimeError("unexpected")]))])
        with self.assertRaisesRegex(RuntimeError, "unexpected"):
            runner.run()

        task.info_set.assert_any_call("当前失败的任务", "critical: 异常: unexpected")
        self.assertEqual(runner.failure_details["account-0"]["critical"], "任务返回 False")

    def test_repeat_updates_failure_only_when_task_runs(self):
        for enabled in (False, True):
            with self.subTest(enabled=enabled):
                task = _MultiAccountHarness()
                task.iter_multi_account_context = Mock(return_value=[(0, 2), (1, 2)])
                run = Mock(side_effect=[False, RuntimeError("second")])
                runner = DailyTaskRunner(task, [("critical", run, Mock(side_effect=[True, enabled]))])
                if enabled:
                    with self.assertRaisesRegex(RuntimeError, "second"):
                        runner.run(repeat_times=2)
                else:
                    runner.run(repeat_times=2)
                self.assertEqual(
                    runner.failure_details[""]["critical"], "异常: second" if enabled else "任务返回 False"
                )

    def test_fatal_false_skips_only_current_account_and_continues_next_account(self):
        task = _MultiAccountHarness()
        calls = []

        def critical():
            calls.append((task.current_account_index, "critical"))
            return task.current_account_index != 0

        def after():
            calls.append((task.current_account_index, "after"))
            return True

        runner = DailyTaskRunner(
            task,
            [("critical", critical), ("after", after)],
            fatal_task_keys={"critical"},
        )
        runner.run()

        self.assertFalse(task.killed)
        self.assertEqual(calls, [(0, "critical"), (1, "critical"), (1, "after")])
        self.assertEqual(len(runner.final_summary["per_round"]), 2)
        self.assertEqual(runner.final_summary["per_round"][0]["failed"], ["critical"])
        self.assertEqual(runner.final_summary["per_round"][0]["skipped"], ["after"])
        self.assertEqual(runner.final_summary["per_round"][1]["success"], ["critical", "after"])
        self.assertEqual(runner.final_summary["status"], "部分失败")

    def test_fatal_exception_skips_only_current_account_and_continues_next_account(self):
        task = _MultiAccountHarness()
        calls = []

        def critical():
            calls.append((task.current_account_index, "critical"))
            if task.current_account_index == 0:
                raise RuntimeError("boom")
            return True

        def after():
            calls.append((task.current_account_index, "after"))
            return True

        runner = DailyTaskRunner(
            task,
            [("critical", critical), ("after", after)],
            fatal_task_keys={"critical"},
        )
        runner.run()

        self.assertFalse(task.killed)
        self.assertEqual(calls, [(0, "critical"), (1, "critical"), (1, "after")])
        self.assertIn("boom", runner.failure_details["account-0"]["critical"])
        self.assertEqual(runner.final_summary["per_round"][0]["skipped"], ["after"])
        self.assertEqual(runner.final_summary["per_round"][1]["success"], ["critical", "after"])

    def test_dynamic_false_result_can_continue_despite_static_fatal_key(self):
        task = _MultiAccountHarness(account_count=1)
        calls = []

        def critical():
            calls.append("critical")
            return False

        def after():
            calls.append("after")
            return True

        runner = DailyTaskRunner(
            task,
            [("critical", critical, None, lambda: False), ("after", after)],
            fatal_task_keys={"critical"},
        )
        runner.run()

        self.assertEqual(calls, ["critical", "after"])
        self.assertEqual(runner.final_summary["per_round"][0]["failed"], ["critical"])
        self.assertEqual(runner.final_summary["per_round"][0]["skipped"], [])

    def test_dynamic_exception_can_continue_when_failure_is_not_fatal(self):
        task = _MultiAccountHarness(account_count=1)
        calls = []

        def critical():
            calls.append("critical")
            raise RuntimeError("recoverable")

        def after():
            calls.append("after")
            return True

        runner = DailyTaskRunner(
            task,
            [("critical", critical, None, lambda: False), ("after", after)],
            fatal_task_keys={"critical"},
        )
        runner.run()

        self.assertEqual(calls, ["critical", "after"])
        self.assertIn("recoverable", runner.failure_details["account-0"]["critical"])
        self.assertEqual(runner.final_summary["per_round"][0]["failed"], ["critical"])
        self.assertEqual(runner.final_summary["per_round"][0]["success"], ["after"])

    def test_dynamic_true_result_still_aborts_current_account(self):
        task = _MultiAccountHarness(account_count=1)
        calls = []

        def critical():
            calls.append("critical")
            return False

        def after():
            calls.append("after")
            return True

        runner = DailyTaskRunner(
            task,
            [("critical", critical, None, lambda: True), ("after", after)],
            fatal_task_keys={"critical"},
        )
        runner.run()

        self.assertEqual(calls, ["critical"])
        self.assertEqual(runner.final_summary["per_round"][0]["skipped"], ["after"])


if __name__ == "__main__":
    unittest.main()

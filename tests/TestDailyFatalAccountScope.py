import unittest
from unittest.mock import Mock

from ok import TaskDisabledException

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

    def test_completed_round_does_not_own_an_error_before_the_next_task(self):
        def check(stage, failure):
            task = _MultiAccountHarness()
            task.info_set = Mock()
            accounts = task.iter_multi_account_context

            def switch(**kwargs):
                for item in accounts(**kwargs):
                    if item[0] and stage == "login":
                        raise RuntimeError("login")
                    yield item

            def home():
                if task.current_account_index:
                    raise RuntimeError("home")

            task.iter_multi_account_context = switch
            task.ensure_main = home
            critical = Mock(side_effect=[failure])
            runner = DailyTaskRunner(task, [("critical", critical, None, lambda: False)])
            with self.assertRaisesRegex(RuntimeError, stage):
                runner.run()

            critical.assert_called_once_with()
            summary = runner.final_summary
            self.assertEqual(summary["exception"], stage)
            self.assertEqual(summary["status"], "异常结束")
            self.assertEqual(runner.get_current_task_name(), "")
            self.assertFalse(any(key == "当前失败的任务" for (key, _), _kwargs in task.info_set.call_args_list))
            expected = "任务返回 False" if failure is False else "异常: first task"
            self.assertEqual(runner.failure_details, {"account-0": {"critical": expected}})
            self.assertEqual(summary["all_fail_tasks"], [(1, ["critical"])])
            self.assertEqual([item["round"] for item in summary["per_round"]], [1] if stage == "login" else [1, 2])
            self.assertEqual(summary["actual_repeat_total"], len(summary["per_round"]))
            if stage == "home":
                self.assertEqual(summary["per_round"][1]["skipped"], ["critical"])

        for stage in ("login", "home"):
            for failure in (False, RuntimeError("first task")):
                with self.subTest(stage=stage, failure=failure):
                    check(stage, failure)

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

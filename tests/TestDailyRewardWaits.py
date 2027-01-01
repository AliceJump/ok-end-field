import unittest
from types import SimpleNamespace
from unittest.mock import Mock, call

from src.tasks.onetime.ActivityRewardTask import ActivityRewardTask
from src.tasks.onetime.DailyRewardTask import DailyRewardTask


class _DailyRewardHarness(DailyRewardTask):
    def __init__(self, final_reward_clicked, *, gift=None, popup_found=False):
        self.click_results = iter([True, False, True, False, final_reward_clicked])
        self.popup_waits = 0
        self.gift = gift
        self.popup_found = popup_found
        self.messages = []
        self.clicks = []
        self.box = SimpleNamespace(
            top=object(),
            right=object(),
            left=object(),
            bottom=object(),
            bottom_right=object(),
            top_right=object(),
            center=object(),
        )
        keys = {
            name: name
            for name in (
                "k_8d0e83fc",
                "k_39d12e73_1",
                "k_23926d61",
                "k_d7613f0e",
                "k_105cdd5a",
                "k_3ecdd4bb",
                "k_727d1bec",
                "k_25d2b666",
                "k_4d0b4688",
                "k_1c5ad36e",
            )
        }
        self.lang = SimpleNamespace(daily_routine_mixin=SimpleNamespace(**keys))

    def info_set(self, *args):
        pass

    def log_info(self, message):
        self.messages.append(message)

    def press_key(self, key):
        pass

    def wait_click_ocr(self, **kwargs):
        return next(self.click_results)

    def find_one(self, **kwargs):
        return self.gift

    def click(self, result):
        self.clicks.append(result)

    def wait_pop_up(self):
        self.popup_waits += 1
        return self.popup_found

    def send_key(self, key):
        pass

    def wait_until(self, condition, **kwargs):
        return None

    def mark_task_failure(self, message):
        raise AssertionError(message)


class TestDailyRewardWaits(unittest.TestCase):
    def test_extra_reward_logs_only_the_observed_popup_outcome(self):
        for found, message in (
            (True, "检测到额外奖励弹窗，已尝试点击确认"),
            (False, "未确认额外奖励弹窗，领取结果未知"),
        ):
            with self.subTest(popup_found=found):
                gift = object()
                task = _DailyRewardHarness(final_reward_clicked=False, gift=gift, popup_found=found)

                self.assertTrue(task.claim_daily_rewards())

                self.assertEqual(task.clicks, [gift])
                self.assertEqual(task.popup_waits, 1)
                self.assertEqual([m for m in task.messages if "额外奖励弹窗" in m], [message])
                self.assertNotIn("额外奖励领取完成", task.messages)
                self.assertNotIn("日常奖励领取完成", task.messages)

    def test_missing_final_reward_does_not_wait_for_popup(self):
        task = _DailyRewardHarness(final_reward_clicked=False)

        self.assertTrue(task.claim_daily_rewards())

        self.assertEqual(task.popup_waits, 0)
        self.assertEqual(task.clicks, [])
        self.assertNotIn("日常奖励领取完成", task.messages)

    def test_clicked_final_reward_waits_for_popup(self):
        task = _DailyRewardHarness(final_reward_clicked=True)

        self.assertTrue(task.claim_daily_rewards())

        self.assertEqual(task.popup_waits, 1)


class TestWeeklyRewardWaits(unittest.TestCase):
    def test_tier_appearing_first_does_not_skip_task_points(self):
        task = Mock()
        row = SimpleNamespace(name="week_task_collect")
        task.find_one.side_effect = [None, SimpleNamespace(name="week_reward_collect"), None, row]

        def poll(condition, **kwargs):
            self.assertIsNone(condition())
            self.assertIsNone(condition())
            return condition()

        task.wait_until.side_effect = poll
        ActivityRewardTask.claim_weekly_rewards(task)
        task.assert_has_calls(
            [
                call.click_box(row, after_sleep=0),
                call.wait_click_feature(
                    feature="week_reward_collect", box=task.box.bottom_right, time_out=5, raise_if_not_found=False
                ),
            ]
        )

    def test_weekly_claim_order(self):
        row = SimpleNamespace(name="week_task_collect")
        tier = SimpleNamespace(name="week_reward_collect")
        for first, claimed in ((row, True), (row, False), (tier, True), (None, False)):
            with self.subTest(first=first, claimed=claimed):
                task = Mock()
                task.wait_until.side_effect = lambda condition, **kwargs: condition()
                task.find_one.side_effect = [row] if first is row else [None, first]
                task.wait_click_feature.return_value = claimed
                ActivityRewardTask.claim_weekly_rewards(task)
                searches = [call(row.name, box=task.box.top_right, frame=task.frame)]
                if first is not row:
                    searches.append(call(tier.name, box=task.box.bottom_right, frame=task.frame))
                self.assertEqual(task.find_one.call_args_list, searches)
                self.assertEqual(task.click_box.call_args_list, [call(row, after_sleep=0)] if first is row else [])
                if first:
                    task.wait_click_feature.assert_called_once_with(
                        feature=tier.name, box=task.box.bottom_right, time_out=5, raise_if_not_found=False
                    )
                else:
                    task.wait_click_feature.assert_not_called()
                self.assertEqual(task.wait_pop_up.call_count, int(claimed))


if __name__ == "__main__":
    unittest.main()

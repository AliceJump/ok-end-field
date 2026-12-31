import re
import unittest
from types import SimpleNamespace

from src.tasks.onetime.ActivityRewardTask import ActivityRewardTask
from src.tasks.onetime.DailyRewardTask import DailyRewardTask


class _DailyRewardHarness(DailyRewardTask):
    def __init__(self, final_reward_clicked):
        self.click_results = iter([True, False, True, False, final_reward_clicked])
        self.popup_waits = 0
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
        pass

    def press_key(self, key):
        pass

    def wait_click_ocr(self, **kwargs):
        return next(self.click_results)

    def find_one(self, **kwargs):
        return None

    def wait_pop_up(self):
        self.popup_waits += 1

    def send_key(self, key):
        pass

    def wait_until(self, condition, **kwargs):
        return None

    def mark_task_failure(self, message):
        raise AssertionError(message)


class TestDailyRewardWaits(unittest.TestCase):
    def test_missing_final_reward_does_not_wait_for_popup(self):
        task = _DailyRewardHarness(final_reward_clicked=False)

        self.assertTrue(task.claim_daily_rewards())

        self.assertEqual(task.popup_waits, 0)

    def test_clicked_final_reward_waits_for_popup(self):
        task = _DailyRewardHarness(final_reward_clicked=True)

        self.assertTrue(task.claim_daily_rewards())

        self.assertEqual(task.popup_waits, 1)


class _WeeklyRewardHarness(ActivityRewardTask):
    def __init__(self, *, row=False, tier=True, popup=True, page=True, still_due=False, returned=True):
        self.box = SimpleNamespace(left="left", right="right", top_right="row", bottom_right="tier")
        self.lang = SimpleNamespace(daily_routine_mixin=SimpleNamespace(k_13eea5dd=re.compile("每周事务")))
        self.visible = {"row": row, "tier": tier}
        self.page = page
        self.popup = popup
        self.still_due = still_due
        self.returned = returned
        self.events = []
        self.messages = []

    def log_info(self, message):
        self.messages.append(message)

    def wait_click_ocr(self, **kwargs):
        return True

    def next_frame(self):
        self.latest = object()
        return self.latest

    def wait_until(self, condition, **kwargs):
        return condition()

    def find_one(self, *, feature, box, frame):
        if feature != {"row": "week_task_collect", "tier": "week_reward_collect"}[box] or frame is not self.latest:
            raise AssertionError("Expected the matching weekly button on the current frame")
        return box if self.visible[box] else None

    def ocr(self, *, frame, match, box):
        if box != "right" or frame is not self.latest:
            raise AssertionError("Expected the weekly title on the current frame")
        return [SimpleNamespace(name="每周事务" if self.page else "理智补给")]

    def click_box(self, button, **kwargs):
        self.events.append(button)
        self.visible[button] = False

    def wait_pop_up(self, **kwargs):
        self.events.append("popup")
        self.page = self.returned
        self.visible["tier"] = self.still_due
        return self.popup


class TestWeeklyRewardWaits(unittest.TestCase):
    def test_reward_does_not_require_an_unclaimed_task(self):
        for row in (False, True):
            with self.subTest(row=row):
                task = _WeeklyRewardHarness(row=row)
                self.assertTrue(task.claim_weekly_rewards())
                self.assertEqual(task.events, (["row"] if row else []) + ["tier", "popup"])

    def test_no_reward_or_wrong_page(self):
        for options, expected in (
            ({"tier": False}, []),
            ({"row": True, "tier": False}, ["row"]),
            ({"page": False}, []),
        ):
            with self.subTest(options=options):
                task = _WeeklyRewardHarness(**options)
                self.assertFalse(task.claim_weekly_rewards())
                self.assertEqual(task.events, expected)

    def test_unconfirmed_reward_is_never_repeated_or_reported_claimed(self):
        for options in ({"popup": False}, {"still_due": True}, {"returned": False}):
            with self.subTest(options=options):
                task = _WeeklyRewardHarness(**options)
                self.assertFalse(task.claim_weekly_rewards())
                self.assertEqual(task.events, ["tier", "popup"])
                self.assertNotIn("已领取『每周事务』奖励", task.messages)


if __name__ == "__main__":
    unittest.main()

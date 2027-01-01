import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok.util.config import Config

from src.tasks.onetime.CreditShopTask import CreditShopTask


class TestCreditShopTask(unittest.TestCase):
    def _make_task(self, *, keep_credit=300, width=1920, height=1080):
        return SimpleNamespace(
            CFG_KEEP_CREDIT=CreditShopTask.CFG_KEEP_CREDIT,
            CFG_CREDIT_SHOP_WARNING=CreditShopTask.CFG_CREDIT_SHOP_WARNING,
            config={CreditShopTask.CFG_KEEP_CREDIT: keep_credit},
            width=width,
            height=height,
            refresh_count=0,
            refresh_cost_list=[80, 120, 160, 200],
            credit_good_search_box="goods_box",
            tr=lambda text: text,
            log_info=Mock(),
            info_set=Mock(),
            mark_task_failure=Mock(),
            wait_ui_stable=Mock(),
            back_shop=Mock(return_value=True),
            find_feature=Mock(return_value=[]),
            wait_ocr=Mock(return_value=[]),
            wait_click_feature=Mock(return_value=True),
            click_confirm=Mock(return_value=True),
            detect_ticket_number=Mock(return_value=0),
            box_of_screen=Mock(side_effect=lambda *coords: coords),
            _discount_near_priority=CreditShopTask._discount_near_priority,
        )

    def test_init_sets_fourth_refresh_cost_to_200(self):
        executor = SimpleNamespace(scene=None, pause_start=None)
        with tempfile.TemporaryDirectory() as tmp, patch.object(Config, "config_folder", tmp):
            task = CreditShopTask(executor, SimpleNamespace())

        self.assertEqual(task.refresh_cost_list, [80, 120, 160, 200])

    def test_buy_once_uses_1080p_normalized_discount_box_on_high_resolutions(self):
        for width, height in ((2560, 1440), (3840, 2160)):
            with self.subTest(resolution=(width, height)):
                task = self._make_task(keep_credit=300, width=width, height=height)

                finish, remaining, success = CreditShopTask.buy_once(task, 500)

                self.assertFalse(finish)
                self.assertEqual(remaining, 500)
                self.assertTrue(success)
                task.box_of_screen.assert_called_once_with(
                    120 / 1920,
                    156 / 1080,
                    1815 / 1920,
                    211 / 1080,
                )

    def test_refresh_blocks_when_refresh_cost_would_drop_to_or_below_reserve_credit(self):
        for balance in (579, 580):
            with self.subTest(balance=balance):
                task = self._make_task(keep_credit=500)

                self.assertEqual(CreditShopTask.refresh(task, balance), (False, balance))
                self.assertEqual(task.refresh_count, 0)
                task.back_shop.assert_not_called()
                task.wait_click_feature.assert_not_called()
                task.click_confirm.assert_not_called()

    def test_refresh_uses_default_reserve_when_setting_is_missing(self):
        task = self._make_task()
        task.config.clear()

        self.assertEqual(CreditShopTask.refresh(task, 380), (False, 380))
        self.assertEqual(CreditShopTask.refresh(task, 381), (True, 301))
        self.assertEqual(task.refresh_count, 1)
        task.click_confirm.assert_called_once_with()

    def test_refresh_honors_lower_configured_reserve_and_deducts_fourth_tier_200(self):
        task = self._make_task(keep_credit=100)
        task.refresh_count = 3

        refreshed, remaining = CreditShopTask.refresh(task, 350)

        self.assertTrue(refreshed)
        self.assertEqual(remaining, 150)
        self.assertEqual(task.refresh_count, 4)
        self.assertEqual(CreditShopTask.refresh(task, 1000), (False, 1000))
        task.click_confirm.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()

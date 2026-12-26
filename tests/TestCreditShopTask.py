"""信用商店离线模拟。所有识别、等待、通知和输入均由内存货架替代。"""

import gettext
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.data.FeatureList import FeatureList as fL
from src.gui.components.EndfieldCheckpointCard import extract_strategy_tags
from src.tasks.onetime.credit_shop_priority import (
    REFRESH_FEES,
    _balance,
    _fee,
    _price,
    item_price,
    refresh_minimum,
)
from src.tasks.onetime.CreditShopTask import CreditShopTask


def product(kind, price, tag=None, x=100):
    return SimpleNamespace(kind=kind, price=price, name=tag or kind, confidence=0.99, x=x, y=150, sold=False)


class Shop(CreditShopTask):
    width, height = 1280, 720

    def __init__(self, credit, pages, *, used=0, keep=300):
        self.config = {self.CFG_DRAW_FIRST: True, self.CFG_KEEP_CREDIT: keep}
        self.box = SimpleNamespace(top_right=None)
        self.lang = SimpleNamespace(daily_shop_mixin=SimpleNamespace(k_9a0004ef="信用"))
        self.balance = credit
        self.pages = pages
        self.used = used
        self.actions = []
        self.open_item = None
        self.refresh_open = False
        self.notifications = []
        self.sheet_fee = str(REFRESH_FEES[used]) if used < 4 else ""
        self.dialog_fee = None
        self.charge_offset = 0
        self.refresh_offset = 0
        self.credit_label = None
        self.stats = {}
        self.press_key = Mock()
        self.wait_click_ocr = Mock(return_value=True)
        self.wait_ui_stable = Mock(return_value=True)
        self.wait_pop_up = Mock(return_value=True)
        self.next_frame = Mock()
        self.tr = str
        self.info_set = self.stats.__setitem__
        self.buy_left = Mock(side_effect=AssertionError("新策略进入原有清仓逻辑"))

    def box_of_screen(self, *roi):
        return roi

    def log_info(self, message, notify=False):
        if notify:
            self.notifications.append(message)

    def wait_feature(self, feature, **kwargs):
        assert feature == fL.credit_shop_icon
        return self.open_item is None and not self.refresh_open

    def back(self):
        self.open_item = None
        self.refresh_open = False

    def find_feature(self, feature, box):
        assert box == self.credit_good_search_box
        return [p for p in self.pages.get(self.used, []) if p.kind == feature and not p.sold]

    def click(self, target):
        assert not self.refresh_open and self.open_item is None and not target.sold
        self.open_item = target

    def ocr(self, box, target_height, **kwargs):
        if box == self.credit_good_search_box:
            return self.find_feature("tag", box)
        if box[1] == 0:
            text = self.credit_label if self.credit_label is not None else f"{self.balance}/300"
        elif box[1] == 0.86:
            text = self.sheet_fee
        elif self.refresh_open:
            text = self.dialog_fee if self.dialog_fee is not None else f"消耗{REFRESH_FEES[self.used]}信用刷新"
        else:
            assert self.open_item and box[1] == 750 / 1080
            text = self.open_item.price
            if isinstance(text, tuple):
                text = text[int(target_height == 1440)]
        return [SimpleNamespace(name=str(text), confidence=0.99)] if text != "" else []

    def wait_click_feature(self, feature, **kwargs):
        if feature == fL.credit_shop_refresh:
            assert self.used < 4 and self.open_item is None and not self.refresh_open
            self.refresh_open = True
            return True
        assert feature == fL.skip_dialog_confirm
        item = self.open_item
        cost = item_price(str(item.price))
        assert cost is not None and self.balance >= cost
        self.actions.append((self.used, item.kind, cost))
        self.balance -= cost + self.charge_offset
        item.sold = True
        self.open_item = None
        return True

    def click_confirm(self):
        assert self.refresh_open and self.used < 4
        cost = REFRESH_FEES[self.used]
        assert self.balance >= cost + 420
        self.actions.append((self.used, "refresh", cost))
        self.balance -= cost + self.refresh_offset
        self.used += 1
        self.refresh_open = False
        return True


class TestCreditShopTask(unittest.TestCase):
    def test_defaults_and_task_tags(self):
        t = CreditShopTask(SimpleNamespace(scene=None, pause_start=None), SimpleNamespace())
        self.assertIs(t.default_config[t.CFG_DRAW_FIRST], False)
        self.assertNotIn("允许用余量购买普通商品", t.default_config)
        self.assertEqual(t.config_type[t.CFG_DRAW_FIRST]["sub_configs"], {False: [t.CFG_KEEP_CREDIT]})
        self.assertEqual(t.config_type["抽卡优先策略"]["callback"], t.show_draw_priority_help)
        t.config = dict(t.default_config)
        self.assertEqual(extract_strategy_tags(t.name, t), ["自动兑换"])
        t.config[t.CFG_DRAW_FIRST] = True
        self.assertEqual(extract_strategy_tags(t.name, t), ["抽卡道具优先"])
        with Path("i18n/zh_TW/LC_MESSAGES/ok.mo").open("rb") as f:
            tr = gettext.GNUTranslations(f).gettext
        for key in (t.CFG_DRAW_FIRST, t.CFG_KEEP_CREDIT):
            self.assertNotEqual(tr(t.config_description[key]), t.config_description[key])
        self.assertEqual(tr(t.CFG_DRAW_FIRST), "抽卡道具優先")

    def test_missing_switch_stays_on_legacy_path(self):
        t = Shop(1900, {})
        t.config = {t.CFG_KEEP_CREDIT: 300}
        t.detect_ticket_number = Mock(return_value=1900)
        t.buy_once = Mock(return_value=(True, 200, True))
        self.assertTrue(t.credit_shop())
        t.buy_once.assert_called_once_with(1900)
        self.assertEqual(t.actions, [])

    def test_disabled_switch_ignores_saved_extra_and_preserves_legacy_flow(self):
        t = Shop(1900, {}, keep=360)
        t.config["允许用余量购买普通商品"] = True
        t.config[t.CFG_DRAW_FIRST] = False
        t.detect_ticket_number = Mock(return_value=1900)
        t.buy_once = Mock(return_value=(False, 550, True))
        t.refresh = Mock(return_value=(False, 550))
        t.buy_left = Mock(return_value=True)
        with patch.dict("sys.modules", {"src.tasks.onetime.credit_shop_priority": None}):
            self.assertTrue(t.credit_shop())
        t.buy_once.assert_called_once_with(1900)
        t.refresh.assert_called_once_with(550)
        t.buy_left.assert_called_once_with(550)
        self.assertEqual(t.config[t.CFG_KEEP_CREDIT], 360)
        self.assertEqual(extract_strategy_tags("买信用商店", t), ["自动兑换"])
        self.assertEqual(t.actions, [])

    def test_refresh_minimum_includes_one_draw(self):
        self.assertEqual([refresh_minimum(i) for i in range(5)], [500, 540, 580, 620, None])

    def test_refresh_every_boundary_and_keep_does_not_block_draws(self):
        for used, minimum in enumerate((500, 540, 580, 620)):
            for gap in (-1, 0, 1):
                with self.subTest(used=used, gap=gap):
                    t = Shop(minimum + gap, {used + 1: [product(fL.weapon_quota, 420)]}, used=used, keep=900)
                    self.assertTrue(t.credit_shop())
                    if gap < 0:
                        self.assertFalse(t.actions)
                        self.assertIn(f"第{used + 1}次", t.notifications[-1])
                        self.assertIn(str(minimum), t.notifications[-1])
                        self.assertIn(str(minimum - 1), t.notifications[-1])
                        self.assertIn("还差 1", t.notifications[-1])
                    else:
                        self.assertEqual(
                            t.actions, [(used, "refresh", minimum - 420), (used + 1, fL.weapon_quota, 420)]
                        )
                        self.assertEqual(t.balance, gap)

    def test_every_page_full_price_does_not_force_four_refreshes(self):
        for initial in (1900, 2000):
            t = Shop(initial, {i: [product(fL.weapon_quota, 420)] for i in range(5)})
            self.assertTrue(t.credit_shop())
            self.assertEqual(t.used, 2)
            self.assertEqual(t.balance, initial - 3 * 420 - 80 - 120)
            self.assertEqual(len(t.actions), 5)
            self.assertIn(f"还差 {580 - t.balance}", t.notifications[-1])

    def test_real_prices_make_five_visits_possible_with_overflow(self):
        for initial in (1900, 2000):
            pages = {
                i: [product("tag", 1, "-99%"), product(fL.orobertyl, 200), product(fL.credit_can_buy, 70)]
                for i in range(5)
            }
            t = Shop(initial, pages)
            self.assertTrue(t.credit_shop())
            self.assertEqual(t.used, 4)
            self.assertEqual(t.balance, 339 if initial == 1900 else 369)
            self.assertEqual([c for _, k, c in t.actions if k == "refresh"], [80, 120, 160, 200])
            purchases = [a for a in t.actions if a[1] != "refresh"]
            self.assertEqual(purchases[:5], [(i, fL.orobertyl, 200) for i in range(5)])
            extras = [(4, "tag", 1)]
            if initial == 2000:
                extras.append((4, fL.credit_can_buy, 70))
            self.assertEqual(purchases[5:], extras)
            self.assertIn(str(t.balance), t.notifications[-1])
            t.buy_left.assert_not_called()

    def test_real_zero_even_at_zero_balance_and_unverified_prices(self):
        for price in ("免费", "免費", 0, "0信用点", "0信用點", "", "?0", "-99%", "00", ("0", "10"), 1, 10):
            with self.subTest(price=price):
                t = Shop(0, {0: [product("tag", price, "-99%")]})
                self.assertTrue(t.credit_shop())
                self.assertEqual(
                    t.actions, [(0, "tag", 0)] if price in ("免费", "免費", 0, "0信用点", "0信用點") else []
                )

    def test_strict_mode_keeps_619_and_processes_free_items_after_draws(self):
        pages = {
            3: [
                product("tag", 0, "免費"),
                product("tag", 2, "95%", 310),
                product(fL.orobertyl, 100),
                product(fL.weapon_quota, 420),
            ]
        }
        t = Shop(1139, pages, used=3, keep=0)
        self.assertTrue(t.credit_shop())
        self.assertEqual(t.actions, [(3, fL.weapon_quota, 420), (3, fL.orobertyl, 100), (3, "tag", 0)])
        self.assertEqual(t.balance, 619)
        self.assertIn("还差 1", t.notifications[-1])
        self.assertFalse(t.refresh_open)

    def test_no_paid_goods_before_last_page_even_with_excess_credit(self):
        pages = {i: [product("tag", 1, "99%"), product(fL.credit_can_buy, 10)] for i in range(4)}
        t = Shop(3000, pages, keep=0)
        t.config["允许用余量购买普通商品"] = True
        self.assertTrue(t.credit_shop())
        self.assertEqual(t.actions, [(i, "refresh", fee) for i, fee in enumerate(REFRESH_FEES)])

    def test_last_page_rechecks_surplus_and_skips_items_over_budget(self):
        for keep in (0, 300, 900):
            items = [
                product(fL.orobertyl, 200),
                product("tag", 20, "95%"),
                product(fL.credit_can_buy, 31),
                product(fL.credit_can_buy, 30),
                product(fL.credit_can_buy, 1),
            ]
            t = Shop(750, {4: items}, used=3, keep=keep)
            self.assertTrue(t.credit_shop())
            self.assertEqual(
                t.actions, [(3, "refresh", 200), (4, fL.orobertyl, 200), (4, "tag", 20), (4, fL.credit_can_buy, 30)]
            )
            self.assertEqual(t.balance, 300)

    def test_last_page_carryover_boundary_and_free_goods(self):
        for remaining in (299, 300, 301):
            free = product("tag", "免費", "免費")
            paid = product("tag", 1, "99%", 310)
            t = Shop(remaining + 620, {4: [paid, free, product(fL.weapon_quota, 420)]}, used=3)
            self.assertTrue(t.credit_shop())
            self.assertTrue(free.sold)
            self.assertEqual(paid.sold, remaining == 301)
            self.assertEqual(t.balance, min(remaining, 300))

    def test_unaffordable_last_page_draw_blocks_spending_even_above_carryover(self):
        items = [product(fL.weapon_quota, 420), product("tag", 1, "99%"), product(fL.credit_can_buy, 2)]
        t = Shop(620, {4: [product(fL.weapon_quota, 10), *items]}, used=3)
        self.assertTrue(t.credit_shop())
        self.assertEqual(t.balance, 410)
        self.assertFalse(any(p.sold for p in items))
        self.assertIn("还差 10", t.notifications[-1])

    def test_unaffordable_draw_never_triggers_paid_extras_or_refresh(self):
        t = Shop(410, {0: [product(fL.weapon_quota, 420), product("tag", 0, "0")]}, keep=0)
        self.assertTrue(t.credit_shop())
        self.assertEqual(t.actions, [(0, "tag", 0)])
        self.assertIn("武库配额", t.notifications[-1])
        self.assertIn("还差 10", t.notifications[-1])

    def test_recheck_higher_dialog_fee_after_manual_refresh(self):
        t = Shop(619, {}, used=3)
        t.sheet_fee = ""
        self.assertTrue(t.credit_shop())
        self.assertEqual(t.actions, [])
        self.assertIn("620", t.notifications[-1])
        self.assertFalse(t.refresh_open)

    def test_unreadable_fee_balance_or_priority_price_stops(self):
        for field, bad in (
            ("dialog_fee", ""),
            ("dialog_fee", "180"),
            ("credit_label", "?"),
            ("credit_label", "1.1/300"),
        ):
            t = Shop(1900, {})
            setattr(t, field, bad)
            self.assertFalse(t.credit_shop())
            self.assertFalse(t.actions)
            self.assertIn("接管", t.notifications[-1])
        t = Shop(1900, {0: [product(fL.orobertyl, "")]})
        self.assertFalse(t.credit_shop())
        self.assertFalse(t.actions)

    def test_debit_mismatch_never_retries_or_buys_ordinary_goods(self):
        for refresh in (True, False):
            t = Shop(1900, {} if refresh else {0: [product(fL.orobertyl, 200)]})
            t.charge_offset = t.refresh_offset = 1
            self.assertFalse(t.credit_shop())
            self.assertEqual(len(t.actions), 1)
            self.assertIn("不符", t.notifications[-1])
            t.buy_left.assert_not_called()

    def test_unverified_free_claim_is_never_retried_or_refreshed_away(self):
        t = Shop(1900, {0: [product("tag", "0", "免费")]})
        t.wait_pop_up.return_value = False
        self.assertFalse(t.credit_shop())
        self.assertEqual(t.actions, [(0, "tag", 0)])
        self.assertIn("未能确认免费商品", t.notifications[-1])

    def test_unverified_last_refresh_never_unlocks_surplus(self):
        t = Shop(620, {4: [product("tag", 1, "99%"), product(fL.credit_can_buy, 10)]}, used=3)
        t.refresh_offset = 1
        self.assertFalse(t.credit_shop())
        self.assertEqual(t.actions, [(3, "refresh", 200)])
        self.assertIn("不符", t.notifications[-1])

    def test_no_bonus_spending_when_the_shelf_is_empty(self):
        t = Shop(2000, {})
        self.assertTrue(t.credit_shop())
        self.assertEqual(t.actions, [(i, "refresh", cost) for i, cost in enumerate(REFRESH_FEES)])
        self.assertEqual(t.balance, 1440)
        self.assertIn("1440", t.notifications[-1])

    def test_no_partial_numeric_or_discount_matches(self):
        self.assertEqual(_balance(["1.9k/300"]), 1900)
        self.assertEqual(_balance(["0／300"]), 0)
        self.assertIsNone(_balance(["500/300", "700/300"]))
        self.assertIsNone(_price(["1", "0"]))
        for text in ("180", "80%", "120/300", "80 120", "00:01:20", "201"):
            self.assertIsNone(_fee([text]))
        self.assertEqual(_fee(["消耗200信用", "1/4"]), 200)
        self.assertEqual(_fee(["消耗：80", "今日还能刷新4次", "10:22:03"]), 80)
        self.assertEqual(_price(["0", "信用點"]), 0)
        self.assertIsNone(_price(["10", "免費"]))
        self.assertIsNone(item_price(None))

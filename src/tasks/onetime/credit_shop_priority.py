"""信用交易所的抽卡优先策略。一次采购使用一个实例，不跨账号保存页码或余额。"""

import re
from decimal import Decimal

from src.data.FeatureList import FeatureList as fL

REFRESH_FEES = (80, 120, 160, 200)
DRAW_RESERVE = 420
_DRAW_ITEMS = ((fL.weapon_quota, "武库配额"), (fL.orobertyl, "嵌晶玉"))
_DISCOUNT = re.compile(r"[-−]?(?:99|95)[%％]?")


def refresh_minimum(used):
    """仅保证下一页买得起一件 420 的道具，余额等于门槛时允许刷新。"""
    return REFRESH_FEES[used] + DRAW_RESERVE if 0 <= used < len(REFRESH_FEES) else None


def ordinary_floor(used, keep):
    """本页抽卡道具已处理。付费普通商品要为所有未刷的页面留钱。"""
    return max(keep, sum(fee + DRAW_RESERVE for fee in REFRESH_FEES[used:]))


def item_price(text):
    """无读数与零元严格分开，不能用折扣或数字片段推算成交价。"""
    if not isinstance(text, str):
        return None
    if text in ("免费", "免費"):
        return 0
    match = re.fullmatch(r"(0|[1-9][0-9]{0,3})(?:信用[点點]?)?", text)
    return int(match[1]) if match else None


def _balance(words):
    values = []
    for word in words:
        match = re.fullmatch(r"([0-9]+(?:\.[0-9]{1,3})?)([kK]?)[/／][1-9][0-9]*[kK]?", word)
        if match and (match[2] or "." not in match[1]):
            values.append(int(Decimal(match[1]) * (1000 if match[2] else 1)))
    return values[0] if len(values) == 1 else None


def _fee(words):
    # 确认框可能同时显示「消耗：80」「剩余 4 次」和倒计时。多笔金额不选其中一笔猜测。
    amounts = []
    for word in words:
        text = re.sub(r"[0-9]+(?:[:：/／][0-9]+)+", " ", word)
        amounts.extend(int(n) for n in re.findall(r"(?<![0-9./／])([0-9]{2,})(?![0-9./／%％])", text))
    return amounts[0] if len(amounts) == 1 and amounts[0] in REFRESH_FEES else None


def _price(words):
    if len(words) == 2 and words[1] in ("信用", "信用点", "信用點"):
        return item_price("".join(words))
    return item_price(words[0]) if len(words) == 1 else None


class _Unconfirmed(Exception):
    """证据不足时结束本次采购，禁止落入原策略的剩余商品购买逻辑。"""


class DrawPriorityShop:
    def __init__(self, task):
        self.task = task
        self.paid_extras = task.config.get(task.CFG_PAID_EXTRAS, False) is True
        self.keep = task.config.get(task.CFG_KEEP_CREDIT, 300)
        self.used = 0
        self.credit = None
        self.unaffordable = None

    def _read(self, roi, parse, attempts=4):
        """使用不同帧和缩放比例确认数值，含价格为 0 的情形。"""
        t = self.task
        box = t.box_of_screen(*roi)
        previous = None
        for i in range(attempts):
            t.next_frame()
            boxes = t.ocr(box=box, target_height=(1080, 1440)[i % 2], log=False) or []
            current = parse([b.name.strip() for b in boxes]) if all(b.confidence >= 0.85 for b in boxes) else None
            if current is not None and current == previous:
                return current
            previous = current
        return None

    def _read_credit(self):
        amount = self._read((1400 / 1920, 0, 1, 70 / 1080), _balance)
        if amount is None:
            raise _Unconfirmed(self.task.tr("未能核实信用余额"))
        return amount

    def _check_shop(self):
        if not self.task.back_shop():
            raise _Unconfirmed(self.task.tr("未能返回信用交易所"))

    def _handover(self, reason, *, failed=False):
        t = self.task
        remaining = self.credit if self.credit is not None else t.tr("未知")
        message = t.tr("信用商店已停止。{reason}。上次核实余额 {credit}，请手动接管。").format(
            reason=reason, credit=remaining
        )
        t.info_set(t.CFG_CREDIT_SHOP_WARNING, message)
        t.log_info(message, notify=True)
        return not failed

    def _buy(self, item, draw_name=None):
        t = self.task
        self._check_shop()
        t.click(item)
        t.wait_ui_stable(refresh_interval=0.5)
        cost = self._read((1510 / 1920, 750 / 1080, 1660 / 1920, 810 / 1080), _price)
        if cost is None:
            self._check_shop()
            if draw_name:
                raise _Unconfirmed(t.tr("未能核实{item}的价格").format(item=draw_name))
            return

        if draw_name:
            if cost > self.credit:
                self.unaffordable = (draw_name, cost)
                self._check_shop()
                return
        elif cost > 0 and (
            not self.paid_extras or self.unaffordable or self.credit - cost < ordinary_floor(self.used, self.keep)
        ):
            self._check_shop()
            return

        if not t.wait_click_feature(
            feature=fL.skip_dialog_confirm,
            box=t.box_of_screen(0.816, 0.788, 0.855, 0.841),
            time_out=4,
            raise_if_not_found=False,
        ):
            raise _Unconfirmed(t.tr("未找到商品确认按钮"))
        rewarded = t.wait_pop_up()
        self._check_shop()
        expected = self.credit - cost
        self.credit = self._read_credit()
        if self.credit != expected:
            raise _Unconfirmed(t.tr("购买后信用变动与价格不符，未重复购买"))
        # 免费商品没有扣款可佐证。未见奖励弹窗时不重试，也不刷新掉这一页。
        if cost == 0 and not rewarded:
            raise _Unconfirmed(t.tr("未能确认免费商品已领取"))
        t.log_info(
            t.tr("购买成功: {name}，消耗信用: {cost}，剩余信用: {credit}").format(
                name=draw_name or t.tr("普通商品"), cost=cost, credit=self.credit
            )
        )

    def _visit_page(self):
        t = self.task
        for feature, name in _DRAW_ITEMS:
            for item in t.find_feature(feature=feature, box=t.credit_good_search_box) or []:
                self._buy(item, t.tr(name))

        # 未开启余量购买时也查免费标签和大折扣。只有详情页两次识别为零元才领。
        t.next_frame()
        tags = t.ocr(box=t.credit_good_search_box, target_height=1080, log=False) or []
        seen = []
        for tag in tags:
            label = tag.name.strip()
            if tag.confidence < 0.85 or not (item_price(label) == 0 or _DISCOUNT.fullmatch(label)):
                continue
            # 同一格的折扣和价格标签只打开一次。
            if any(abs(tag.x - b.x) < t.width * 0.075 and abs(tag.y - b.y) < t.height * 0.22 for b in seen):
                continue
            seen.append(tag)
            self._buy(tag)

        if self.paid_extras and not self.unaffordable and self.used == len(REFRESH_FEES):
            t.next_frame()
            for item in t.find_feature(feature=fL.credit_can_buy, box=t.credit_good_search_box) or []:
                if self.credit <= self.keep:
                    break
                self._buy(item)

    def _shortfall(self):
        used = self.used
        needed = refresh_minimum(used)
        return self._handover(
            self.task.tr("第{round}次刷新需留 {needed} 信用（刷新 {fee} 加道具 {reserve}），还差 {gap}").format(
                round=used + 1, needed=needed, fee=REFRESH_FEES[used], reserve=DRAW_RESERVE, gap=needed - self.credit
            )
        )

    def _run(self):
        t = self.task
        t.wait_ui_stable(refresh_interval=0.5)
        self._check_shop()
        self.credit = self._read_credit()
        # 当天手动刷新过或中途重跑时，优先按界面费用定位，确认框再次校验。
        fee = self._read((0.70, 0.86, 0.98, 0.99), _fee, attempts=2)
        if fee is not None:
            self.used = REFRESH_FEES.index(fee)
        while True:
            self._visit_page()
            if self.unaffordable:
                name, cost = self.unaffordable
                return self._handover(
                    t.tr("{item}售价 {cost}，还差 {gap}").format(item=name, cost=cost, gap=cost - self.credit)
                )
            minimum = refresh_minimum(self.used)
            if minimum is None:
                t.log_info(t.tr("信用商店四次刷新已用完，剩余 {credit} 信用。").format(credit=self.credit), notify=True)
                return True
            self.credit = self._read_credit()
            if self.credit < minimum:
                return self._shortfall()
            if not t.wait_click_feature(
                feature=fL.credit_shop_refresh,
                time_out=3,
                raise_if_not_found=False,
                vertical_variance=0.005,
                horizontal_variance=0.01,
            ):
                raise _Unconfirmed(t.tr("未找到刷新按钮"))
            t.wait_ui_stable(refresh_interval=0.3)
            quoted = self._read((0.25, 0.30, 0.75, 0.65), _fee)
            if quoted is None or REFRESH_FEES.index(quoted) < self.used:
                self._check_shop()
                raise _Unconfirmed(t.tr("未能核实刷新费用"))
            self.used = REFRESH_FEES.index(quoted)
            if self.credit < refresh_minimum(self.used):
                self._check_shop()
                return self._shortfall()
            if not t.click_confirm():
                raise _Unconfirmed(t.tr("信用商店刷新失败：未找到确认按钮"))
            t.wait_ui_stable(refresh_interval=0.5)
            self._check_shop()
            expected = self.credit - quoted
            self.credit = self._read_credit()
            if self.credit != expected:
                raise _Unconfirmed(t.tr("刷新后信用变动与费用不符，未重复刷新"))
            self.used += 1
            t.log_info(
                t.tr("信用商店刷新成功，消耗信用: {cost}，剩余信用: {credit}").format(cost=quoted, credit=self.credit)
            )

    def run(self):
        try:
            return self._run()
        except _Unconfirmed as exc:
            return self._handover(str(exc), failed=True)

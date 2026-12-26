"""批量添加好友的「名片筛选模式」（移植自 MaaEnd ``BatchAddFriends``）。

与原「快速模式」的区别
----------------------
快速模式只看列表右侧是否出现「添加好友」按钮，见到就点，**不判断对方是谁**。
本模式改为逐人进名片页读属性，只有满足筛选条件才发送申请：

1. 点列表里最上面一个「未被拒绝」的行 → 点其头像，展开二级菜单；
2. 菜单里 OCR「查看个人名片」并点击；
3. 在名片页读四个属性（可独立开关）：
   - 权限等级（``authorityLevel.png`` 定位图标 + OCR 右侧数字）；
   - 四号谷地建设等级（``valleyIV.png`` + OCR）；
   - 武陵建设等级（``wuling.png`` + OCR）；
   - 战争回响是否增辉（``echoesOfWarLustrous.png`` 模板）；
4. 全部通过 → 点「申请好友」→ 等「已发送好友申请」提示 → 关名片；
   任一不通过 → 直接关名片，并把这一行记入黑名单。

坐标
----
所有 ROI 都是 MaaEnd 的原始值，按 **1280x720** 标定，运行时按
``screen_width / 1280`` 等比换算，与快速模式共用同一套换算。

黑名单
------
按「按钮框的 y」记录被拒绝的行。列表不滚动时行位置稳定，因此能可靠跳过；
「换一批」后行位置全变，必须整体清空，否则会误跳过新出现的玩家。
"""

from __future__ import annotations

import re

# ---- 名片页 ROI（MaaEnd 原始值，1280x720 基准）----
#: 头像弹出的二级菜单（跟随点击行浮动，故纵向覆盖整片）
PROFILE_MENU_ROI = (2, 50, 434, 639)
#: 「权限等级」图标：名片页独有，作为「名片已打开」的判据
PROFILE_READY_ROI = (150, 280, 120, 60)
#: 「权限等级」数值区（图标右侧）
PROFILE_AUTHORITY_ROI = (335, 304, 34, 22)
#: 「地区建设概况」图标行（谷地/武陵图标都在这条带里）
PROFILE_REGION_ICON_ROI = (100, 500, 400, 120)
#: 谷地数值相对图标的偏移
PROFILE_VALLEY_OFFSET = (89, -19, 41, 36)
#: 武陵数值相对图标的偏移
PROFILE_WULING_OFFSET = (86, -19, 45, 38)
#: 「申请好友」按钮
PROFILE_ADD_FRIEND_ROI = (860, 600, 320, 80)
#: 名片页右上角 X
PROFILE_CLOSE_ROI = (1180, 0, 100, 60)
#: 战争回响增辉标识
PROFILE_WAR_ECHO_ROI = (292, 102, 336, 123)
#: 点「申请好友」后的结果提示（与「好友列表已满」同一位置、互斥）
PROFILE_SENT_TOAST_ROI = (481, 108, 304, 29)
#: 陌生人列表右侧按钮列（order_by Vertical 取最上面一行）
LIST_BUTTON_COLUMN_ROI = (992, 10, 284, 706)
#: 列表行里头像的 x（1280 基准）：列表左侧第一列
AVATAR_X = 120
#: ROI 与模板的标定基准分辨率（与宿主任务一致）
BASE_WIDTH = 1280
BASE_HEIGHT = 720

#: 模板（相对 assets/templates）
TPL_AUTHORITY = "batch_add_friends/authorityLevel.png"
TPL_VALLEY = "batch_add_friends/valleyIV.png"
TPL_WULING = "batch_add_friends/wuling.png"
TPL_WAR_ECHO = "batch_add_friends/echoesOfWarLustrous.png"
TPL_CLOSE = "batch_add_friends/CloseButtonType5.png"
#: 名片页「申请好友」按钮文案（各语言）
ADD_FRIEND_TEXTS = ("申请好友", "申請好友")
#: 「查看个人名片」菜单项文案（各语言）
VIEW_PROFILE_TEXTS = ("查看个人名片", "查看個人名片")
#: 「已发送好友申请」提示文案（各语言）
SENT_TOAST_TEXTS = ("已发送好友申请", "已傳送好友申請")
#: 名片页图标匹配阈值
PROFILE_ICON_THRESHOLD = 0.8
#: 文案正则缓存，避免每帧重复编译
_TEXT_PATTERN_CACHE: dict[str, re.Pattern[str]] = {}


class BatchAddFriendsProfileMixin:
    """名片筛选模式的识别与操作；由 ``BatchAddFriendsTask`` 混入。"""

    # 由宿主任务提供：_roi / find_template / load_template / rescale_template
    # / ocr / click / click_box / sleep / frame / screen_width / config / log_info

    CFG_PROFILE_MODE = "名片筛选模式"
    CFG_AUTHORITY_MIN = "权限等级下限"
    CFG_AUTHORITY_MAX = "权限等级上限"
    CFG_VALLEY_MIN = "四号谷地等级下限"
    CFG_VALLEY_MAX = "四号谷地等级上限"
    CFG_WULING_MIN = "武陵等级下限"
    CFG_WULING_MAX = "武陵等级上限"
    CFG_REQUIRE_WAR_ECHO = "要求战争回响增辉"
    CFG_MAX_ATTEMPTS = "最多判定人数"

    def _profile_config_defaults(self):
        """名片筛选模式的默认值与说明，由宿主任务在 ``__init__`` 里合并。"""
        return (
            {self.CFG_MAX_ATTEMPTS: 30},
            {
                self.CFG_MAX_ATTEMPTS: (
                    "判定过多少个陌生人就停止（含添加成功与被拒绝）。\n"
                    "名片筛选比快速模式慢很多，用它避免任务时间无限拖长。"
                ),
            },
        )

    # ---------- 名片页识别 ----------

    def profile_cards_opened(self):
        """名片页是否已打开：以「权限等级」图标为判据。"""
        return (
            self.find_template(PROFILE_READY_ROI, (TPL_AUTHORITY,), threshold=PROFILE_ICON_THRESHOLD) is not None
        )

    def read_authority_level(self):
        """读「权限等级」数值；读不到返回 None。"""
        return self._read_number(PROFILE_AUTHORITY_ROI)

    def read_valley_level(self):
        """读「四号谷地」等级：先定位图标，再按固定偏移读数字。"""
        return self._read_level_near_icon(TPL_VALLEY, PROFILE_VALLEY_OFFSET)

    def read_wuling_level(self):
        """读「武陵」等级：先定位图标，再按固定偏移读数字。"""
        return self._read_level_near_icon(TPL_WULING, PROFILE_WULING_OFFSET)

    def has_war_echo_lustrous(self):
        """名片上是否有「战争回响增辉」标识。"""
        return self.find_template(PROFILE_WAR_ECHO_ROI, (TPL_WAR_ECHO,), threshold=0.7) is not None

    def _read_level_near_icon(self, template, offset):
        """图标定位 + 偏移取值：图标没命中说明该地区未解锁，返回 None。"""
        icon = self.find_template(
            PROFILE_REGION_ICON_ROI, (template,), threshold=PROFILE_ICON_THRESHOLD, return_box=True
        )
        if icon is None:
            return None
        dx, dy, dw, dh = offset
        roi = (icon[0] + dx, icon[1] + dy, dw, dh)
        return self._read_number(roi)

    def _read_number(self, roi):
        """在 roi 内 OCR 出第一个整数；没有数字返回 None。"""
        import re

        try:
            boxes = self.ocr(box=self._roi(roi), log=False)
        except Exception:
            return None
        for box in boxes or ():
            match = re.search(r"\d+", getattr(box, "name", "") or "")
            if match:
                return int(match.group())
        return None

    # ---------- 菜单与名片 ----------

    def open_profile_menu(self, x, y):
        """点某一行玩家头像，展开二级菜单。"""
        self.click(x, y)
        self.sleep(0.6)

    def has_profile_menu(self):
        """二级菜单是否已展开：OCR「查看个人名片」。"""
        return bool(self.ocr(box=self._roi(PROFILE_MENU_ROI), match=self._profile_texts(VIEW_PROFILE_TEXTS), threshold=0.7))

    def click_view_profile(self):
        """点菜单里的「查看个人名片」。"""
        results = self.ocr(
            box=self._roi(PROFILE_MENU_ROI), match=self._profile_texts(VIEW_PROFILE_TEXTS), threshold=0.7
        )
        if not results:
            return False
        self.click_box(results[0])
        self.sleep(1.0)
        return True

    def close_profile(self):
        """点名片页右上角 X 关闭。"""
        hit = self.find_template(PROFILE_CLOSE_ROI, (TPL_CLOSE,), threshold=0.7)
        if hit is None:
            return False
        self.click(hit[0], hit[1])
        self.sleep(0.8)
        return True

    def click_add_friend_on_profile(self):
        """点名片页「申请好友」按钮。"""
        results = self.ocr(
            box=self._roi(PROFILE_ADD_FRIEND_ROI), match=self._profile_texts(ADD_FRIEND_TEXTS), threshold=0.7
        )
        if not results:
            return False
        self.click_box(results[0])
        self.sleep(0.5)
        return True

    def friend_request_sent(self):
        """是否出现「已发送好友申请」提示。"""
        return bool(
            self.ocr(box=self._roi(PROFILE_SENT_TOAST_ROI), match=self._profile_texts(SENT_TOAST_TEXTS), threshold=0.7)
        )

    def _profile_texts(self, texts):
        """把多语言文案编译成 ``re.Pattern``，供宿主 OCR 的 ``match`` 参数使用。"""
        if isinstance(texts, re.Pattern):
            return texts
        if not texts:
            return None
        pattern = "|".join(texts)
        if pattern not in _TEXT_PATTERN_CACHE:
            _TEXT_PATTERN_CACHE[pattern] = re.compile(pattern)
        return _TEXT_PATTERN_CACHE[pattern]

    # ---------- 筛选判定 ----------

    def profile_matches_filters(self):
        """在名片页读取全部启用条件；返回 ``(通过与否, 说明串)``。"""
        problems = []

        authority = self.read_authority_level()
        lo = int(self.config.get(self.CFG_AUTHORITY_MIN, 0) or 0)
        hi = int(self.config.get(self.CFG_AUTHORITY_MAX, 60) or 60)
        if authority is None:
            problems.append("权限等级未读到")
        elif not lo <= authority <= hi:
            problems.append(f"权限等级 {authority} 不在 {lo}-{hi}")

        valley = self.read_valley_level()
        if valley is not None:
            vlo = int(self.config.get(self.CFG_VALLEY_MIN, 0) or 0)
            vhi = int(self.config.get(self.CFG_VALLEY_MAX, 99) or 99)
            if not vlo <= valley <= vhi:
                problems.append(f"谷地等级 {valley} 不在 {vlo}-{vhi}")

        wuling = self.read_wuling_level()
        if wuling is not None:
            wlo = int(self.config.get(self.CFG_WULING_MIN, 0) or 0)
            whi = int(self.config.get(self.CFG_WULING_MAX, 99) or 99)
            if not wlo <= wuling <= whi:
                problems.append(f"武陵等级 {wuling} 不在 {wlo}-{whi}")

        if bool(self.config.get(self.CFG_REQUIRE_WAR_ECHO, False)) and not self.has_war_echo_lustrous():
            problems.append("未检测到战争回响增辉")

        return (not problems), "；".join(problems)

    # ---------- 主循环 ----------

    def add_strangers_by_profile(self):
        """名片筛选模式主循环。"""
        max_count = int(self.config.get(self.CFG_MAX_COUNT, 20))
        max_attempts = int(self.config.get(self.CFG_MAX_ATTEMPTS, 30) or 0)
        added = 0
        attempts = 0
        rejected_rows = set()
        empty_batches = 0

        while added < max_count and not self.exit_is_set():
            if max_attempts and attempts >= max_attempts:
                self.log_info(f"已判定 {attempts} 人，达到上限，停止")
                break

            row = self.find_next_profile_row(rejected_rows)
            if row is None:
                # 本屏没有可判定的行：换一批并清空黑名单
                empty_batches += 1
                if empty_batches >= 3 or not self.change_batch():
                    self.log_info(self.tr("陌生人列表里没有更多可判定的好友"))
                    break
                rejected_rows.clear()
                self.sleep(1.5)
                continue

            empty_batches = 0
            attempts += 1
            row_key = row[1]
            self.open_profile_menu(row[0], row[2])
            if not self.has_profile_menu():
                rejected_rows.add(row_key)
                continue
            if not self.click_view_profile():
                rejected_rows.add(row_key)
                continue
            if not self.profile_cards_opened():
                self.log_warning("名片页未能打开，跳过该行")
                rejected_rows.add(row_key)
                self.close_profile()
                continue

            passed, reason = self.profile_matches_filters()
            if passed:
                if self.click_add_friend_on_profile():
                    if self.friend_request_sent():
                        added += 1
                        self.log_info(f"已发送好友申请 {added}/{max_count}（判定 {attempts} 人）")
                    else:
                        self.log_warning("申请结果未确认，不计入成功")
                else:
                    self.log_warning("未找到名片页「申请好友」按钮")
            else:
                self.log_info(f"跳过：{reason}")
                rejected_rows.add(row_key)

            if self.friend_list_full():
                self.log_info(self.tr("好友列表已满，提前结束"))
                break
            self.close_profile()

        self.log_info(f"名片筛选模式结束，共发送 {added} 个好友申请，判定 {attempts} 人")
        return added

    def find_next_profile_row(self, rejected_rows):
        """找出最上面一个「未被拒绝」的可添加行，返回 ``(头像x, 行标识, 头像y)``。

        用按钮列 OCR 定位「添加好友」按钮所在的行（按钮文字命中的框就是那一行），
        再把 x 换到列表左侧头像区域——点头像才会弹出「查看个人名片」菜单。
        """
        results = self.ocr(
            box=self._roi(LIST_BUTTON_COLUMN_ROI),
            match=self._profile_texts((*ADD_FRIEND_TEXTS, "添加好友", "新增好友")),
            threshold=0.7,
        )
        if not results:
            return None
        for box in sorted(results, key=lambda item: item.y):
            # 行标识取按钮框 y 量化到 8 像素，容忍识别抖动
            key = round(box.y / 8) * 8
            if key in rejected_rows:
                continue
            row_center_y = int(box.y + box.height / 2)
            # 头像列：MaaEnd 列表里头像在左侧约 x=120（1280 基准）
            avatar = self.box_of_screen_scaled(
                BASE_WIDTH, BASE_HEIGHT, AVATAR_X, 0, width_original=1, height_original=1
            )
            return (int(avatar.x), key, row_center_y)
        return None

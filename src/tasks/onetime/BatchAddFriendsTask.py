"""批量添加好友（陌生人推荐）。

两种模式
--------
**快速模式**（默认，原有实现，保持不变）
    只看列表右侧是否出现「添加好友」按钮，见到就点，不判断对方是谁。

**名片筛选模式**（移植自 MaaEnd ``BatchAddFriends`` 陌生人筛选）
    逐人进名片页读权限等级 / 四号谷地等级 / 武陵等级 / 战争回响增辉，
    全部满足才发送申请。更精确，但每人都要多几次点击与识别，慢得多。

流程（两种模式共用的入口部分）：

1. 大世界左上角菜单按钮做模板匹配，**Alt + 左键**打开菜单；
2. 菜单总列表里 OCR「好友」并点击；
3. 好友页面顶部标签行里 OCR「添加好友」标签并点击；
4. 之后按所选模式走各自的添加流程。

如果用户已经手动停在「添加好友」页或好友列表，任务会直接进入添加流程，**绝不退回大世界**，
避免把用户所在的页面退出去。

坐标
----
所有 ROI 都按 **1280x720** 标定，运行时按 ``screen_width / 1280`` 等比换算 ROI，
模板也按同样比例缩放，因此在项目支持的 16:9 分辨率（1080P/2K 等）下同样可用。
"""

import os
import time

import cv2
from qfluentwidgets import FluentIcon

from src.tasks.mixin.common import Common
from src.tasks.onetime.BatchAddFriendsProfile import BatchAddFriendsProfileMixin

#: 识别失败时保存现场截图的目录（不进 screenshots/，那个目录每次启动会被清空）
DIAGNOSTIC_DIR = "diagnostics/batch_add_friends"

#: ROI 与模板的标定基准分辨率
BASE_WIDTH = 1280
BASE_HEIGHT = 720

# ---- MaaEnd 原始 ROI（1280x720 基准，负值表示从右/下边缘算）----
#: 大世界菜单按钮（MaaEnd 原值 [-200,0,200,200]，右锚 → 1080）
WORLD_MENU_ROI = (1080, 0, 200, 200)
#: 菜单总列表（MaaEnd 原值 [-400,0,400,720]，右锚 → 880），里面有「好友」项
MENU_LIST_ROI = (880, 0, 400, 720)
#: 陌生人列表右侧区域，每个条目「添加好友」按钮所在列
LIST_ROI = (1100, 100, 180, 575)
#: 「换一批」按钮
CHANGE_BATCH_ROI = (1080, 660, 160, 50)
#: 「好友列表已满」提示条
FRIEND_FULL_ROI = (481, 108, 304, 29)
#: 添加好友页左上角标题
ADD_PAGE_TITLE_ROI = (0, 0, 320, 70)
#: 标题兜底区：分辨率/UI 缩放变化时标题会漂移，放宽到左上角更大的范围再找一次
ADD_PAGE_TITLE_WIDE_ROI = (0, 0, 640, 140)
#: 好友列表页左上角识别区（与 FriendVisitAdvanced 一致，用 OnFriendList.png 判定）
ON_FRIEND_LIST_ROI = (0, 0, 191, 136)
#: 好友页面顶部标签行，里面有「添加好友」标签（与 FriendVisitAdvanced 使用同一行）
ADD_TAB_ROI = (350, 0, 620, 80)
#: 顶部标签行里「+」标签被选中时的位置（模板判定，语言无关）
ADD_TAB_SELECTED_ROI = (620, 0, 160, 100)
#: 右下角「換一批 / 换一批」按钮的位置（模板判定，语言无关）
CHANGE_BATCH_BUTTON_ROI = (1000, 630, 270, 85)
#: 陌生人列表区域，用于判断是否已经滑到底
LIST_REGION_ROI = (46, 114, 1052, 498)

#: 模板根目录
TEMPLATE_ROOT = os.path.join("assets", "templates")
#: 大世界菜单按钮模板
WORLD_MENU_TEMPLATES = ("scene_manager/WorldMenu.png",)
#: 已在好友列表页的判定模板（MaaEnd 同款，已验证可靠）
ON_FRIEND_LIST_TEMPLATE = "friend_visit/OnFriendList.png"
#: 添加好友页判定模板：选中的「+」标签（黄色高亮，语言无关）
ADD_TAB_SELECTED_TEMPLATE = "batch_add_friends/AddTabSelected.png"
#: 添加好友页判定模板：右下角「換一批」按钮（语言无关）
CHANGE_BATCH_TEMPLATE = "batch_add_friends/ChangeBatchButton.png"
#: 模板匹配阈值
TEMPLATE_THRESHOLD = 0.8
#: 单批内最多下滑几次；到底后不再滑
MAX_SCROLLS_PER_BATCH = 6
#: 连续多少批一个都没加上就认为没有更多可添加的好友
MAX_EMPTY_BATCHES = 3
#: 列表到底的静帧相似度阈值
LIST_COMPLETE_THRESHOLD = 0.98


class BatchAddFriendsTask(BatchAddFriendsProfileMixin, Common):
    """陌生人推荐批量发送好友申请。"""

    CFG_MAX_COUNT = "最大添加数量"
    CFG_BATCH_LIMIT = "换一批前最大添加数"
    CFG_FAST_MODE = "快速模式"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "批量添加好友"
        self.icon = FluentIcon.PEOPLE
        self.group_name = "日常任务"
        self.group_icon = FluentIcon.CALENDAR
        self.description = "自动批量发送好友申请（陌生人推荐）。注意：过于频繁的添加好友可能会造成游戏风控。"
        self.default_config.update(
            {
                self.CFG_MAX_COUNT: 20,
                self.CFG_BATCH_LIMIT: 10,
                self.CFG_FAST_MODE: True,
                # ---- 名片筛选模式 ----
                self.CFG_AUTHORITY_MIN: 0,
                self.CFG_AUTHORITY_MAX: 60,
                self.CFG_VALLEY_MIN: 0,
                self.CFG_VALLEY_MAX: 99,
                self.CFG_WULING_MIN: 0,
                self.CFG_WULING_MAX: 99,
                self.CFG_REQUIRE_WAR_ECHO: False,
                self.CFG_MAX_ATTEMPTS: 30,
            }
        )
        self.config_type[self.CFG_BATCH_LIMIT] = {"min": 0, "max": 200}
        for key in (self.CFG_AUTHORITY_MIN, self.CFG_AUTHORITY_MAX):
            self.config_type[key] = {"min": 0, "max": 60}
        for key in (self.CFG_VALLEY_MIN, self.CFG_VALLEY_MAX, self.CFG_WULING_MIN, self.CFG_WULING_MAX):
            self.config_type[key] = {"min": 0, "max": 99}
        self.config_type[self.CFG_MAX_ATTEMPTS] = {"min": 0, "max": 999}
        self.config_description.update(
            {
                self.CFG_MAX_COUNT: "达到数量后自动停止。",
                self.CFG_BATCH_LIMIT: (
                    "同一批陌生人最多添加多少个就点「换一批」，默认 10。\n0 表示不加限制，把当前这一批能加的都加完。\n"
                    "仅快速模式使用。"
                ),
                self.CFG_FAST_MODE: (
                    "开：只看列表右侧有没有「添加好友」按钮，见到就点，速度快、不筛选对象。\n"
                    "关：逐人打开个人名片，按权限等级 / 地区建设等级 / 战争回响筛选，精确但慢很多。"
                ),
                self.CFG_AUTHORITY_MIN: "权限等级下限（含）。仅名片筛选模式使用。",
                self.CFG_AUTHORITY_MAX: "权限等级上限（含）。仅名片筛选模式使用。",
                self.CFG_VALLEY_MIN: "四号谷地建设等级下限（含）。地区未解锁时不做该项判定。",
                self.CFG_VALLEY_MAX: "四号谷地建设等级上限（含）。",
                self.CFG_WULING_MIN: "武陵建设等级下限（含）。地区未解锁时不做该项判定。",
                self.CFG_WULING_MAX: "武陵建设等级上限（含）。",
                self.CFG_REQUIRE_WAR_ECHO: "开启后只添加名片上带「战争回响增辉」标识的玩家。",
                self.CFG_MAX_ATTEMPTS: (
                    "判定过多少个陌生人就停止（含添加成功与被拒绝）。\n"
                    "名片筛选比快速模式慢很多，用它避免任务时间无限拖长。0 表示不限制。"
                ),
            }
        )
        self._template_cache = {}
        self._list_snapshot = None

    def run(self):
        self._template_cache = {}
        self._list_snapshot = None
        self.log_info(f"当前分辨率 {self.screen_width}x{self.screen_height}，好友坐标按 1280x720 等比换算")
        # 优先：用户可能已手动停在「添加好友」页。能确认就直接开加，绝不再把页面退出去。
        if self.on_add_page():
            self.log_info(self.tr("检测到已在「添加好友」页面，直接进入添加流程"))
            self._dispatch_add()
            return
        # 已停在好友相关界面（但不是添加页）：尽量在其内部点进「添加好友」，绝不退回大世界。
        if self.on_friend_page() and self.enter_friend_add_page(allow_ensure_main=False):
            self._dispatch_add()
            return
        # 前面都失败：可能只是画面还在切换（进页面有转场/加载），先等一帧重新判一次，
        # 确实不在好友界面附近才退回大世界，避免把用户手动停留的页面退出去。
        self.wait_ui_stable(stable_time=0.5, max_wait=3, refresh_interval=0.3)
        self.sleep(1.0)
        if self.on_add_page():
            self.log_info(self.tr("检测到已在「添加好友」页面，直接进入添加流程"))
            self._dispatch_add()
            return
        if self.on_friend_page() and self.enter_friend_add_page(allow_ensure_main=False):
            self._dispatch_add()
            return
        # 都认不出来：先存现场截图并打印关键区域 OCR（便于定位），再退回大世界。
        self.dump_detection_state("add_page_not_recognized")
        self.ensure_main(time_out=60)
        if not self.enter_friend_add_page(allow_ensure_main=True):
            self.log_error(self.tr("未能进入「好友 → 添加好友」页面，已停止"))
            return
        self._dispatch_add()

    def _dispatch_add(self):
        """按「快速模式」开关选择添加流程。"""
        if bool(self.config.get(self.CFG_FAST_MODE, True)):
            self.log_info(self.tr("快速模式：见到「添加好友」按钮就发送申请"))
            self.add_strangers()
        else:
            self.log_info(self.tr("名片筛选模式：逐人读取名片属性后决定是否发送"))
            self.add_strangers_by_profile()

    # ---------- 场景导航 ----------

    def enter_friend_add_page(self, allow_ensure_main=True):
        """从当前界面一路走到「好友 → 添加好友」。

        界面可能还在切换（加载、剧情、弹窗），单轮什么都匹配不到时不要立刻放弃：
        先等画面稳定，再尝试退回大世界重走一遍。``allow_ensure_main`` 为 False 时
        （例如用户已手动停在好友界面）绝不主动退回大世界，避免把用户所在的页面退出去。

        「添加好友」标签用 OCR 认文字而不是模板匹配：模板是 21x24 的小图标，阈值 0.8
        经常匹配不上（实测 OCR 置信度 0.88~1.00 稳定得多）。
        """
        for attempt in range(6):
            if self.on_add_page():
                return True
            # 已在好友列表页：只需要点顶部「添加好友」标签，别再去动大世界菜单。
            if self.on_friend_list():
                tab = self.find_add_tab()
                if tab is not None:
                    self.log_info(self.tr("点击「添加好友」标签"))
                    self.click_box(tab, after_sleep=1.2)
                    continue
                # 在好友列表里却没找到标签：多半是画面还在切换
                self.log_info(self.tr("未识别到「添加好友」标签，等待界面稳定后重试"))
                self.wait_ui_stable(stable_time=0.5, max_wait=3, refresh_interval=0.3)
                self.sleep(0.8)
                continue
            # 不在好友列表：依次尝试菜单里的「好友」→ 打开大世界菜单
            friend = self.find_friend_menu_item()
            if friend is not None:
                self.log_info(self.tr("点击菜单里的「好友」"))
                self.click_box(friend, after_sleep=1.2)
                continue
            if self.open_world_menu():
                continue
            # 三个候选都没匹配到：界面可能还没就绪，或卡在别的弹窗里
            if attempt >= 2 and allow_ensure_main:
                self.log_info(self.tr("未识别到好友入口，先返回大世界再重试"))
                self.ensure_main(time_out=60)
            else:
                self.log_info(self.tr("未识别到好友入口，等待界面稳定后重试"))
                self.wait_ui_stable(stable_time=0.5, max_wait=3, refresh_interval=0.3)
                self.sleep(0.8)
        return self.on_add_page()

    def on_friend_page(self):
        """粗略判断当前是否停在好友相关界面（好友列表 / 添加好友等子页）。

        命中说明用户已经手动进到了好友界面，此时不应再调用 ``ensure_main`` 退出去。
        好友列表模板偶发不命中（缩放/HDR/画面切换），所以顶部标签行能 OCR 到
        「添加好友」时也算在好友界面里。
        """
        if self.on_friend_list():
            return True
        return self.find_add_tab() is not None

    def on_friend_list(self):
        """是否已在好友列表页：用 MaaEnd 同款 ``OnFriendList.png`` 判定。"""
        return self.find_template(ON_FRIEND_LIST_ROI, (ON_FRIEND_LIST_TEMPLATE,)) is not None

    def find_add_tab(self):
        """在好友页面顶部标签行找「添加好友」标签，返回命中框或 None。"""
        results = self.ocr(box=self._roi(ADD_TAB_ROI), match=self.lang.friend_mixin.friends_add_title, threshold=0.7)
        return results[0] if results else None

    def open_world_menu(self):
        """大世界菜单按钮：Alt + 左键打开菜单。"""
        position = self.find_template(WORLD_MENU_ROI, WORLD_MENU_TEMPLATES)
        if position is None:
            return False
        self.send_key_down("alt")
        try:
            self.click(position[0], position[1])
        finally:
            # Alt 必须抬起，否则后续按键全变成 Alt 组合键
            self.send_key_up("alt")
        self.sleep(1.5)
        return True

    def on_add_page(self):
        """是否已在「添加好友」页。

        先看两个**语言无关**的模板（最可靠）：
        1. 顶部被选中的「+」标签（黄色高亮）；
        2. 右下角「換一批 / 换一批」按钮——它只出现在陌生人推荐列表里。
        再退回 OCR：标题（左上角两档范围）与右侧列表里的「添加好友」按钮。
        """
        if self.find_template(ADD_TAB_SELECTED_ROI, (ADD_TAB_SELECTED_TEMPLATE,)) is not None:
            return True
        if self.find_template(CHANGE_BATCH_BUTTON_ROI, (CHANGE_BATCH_TEMPLATE,)) is not None:
            return True

        title = self.lang.friend_mixin.friends_add_title
        if self.ocr(box=self._roi(ADD_PAGE_TITLE_ROI), match=title, threshold=0.7):
            return True
        if self.ocr(box=self._roi(ADD_PAGE_TITLE_WIDE_ROI), match=title, threshold=0.7):
            return True
        if self.ocr(box=self._roi(CHANGE_BATCH_ROI), match=self.lang.friend_mixin.change_batch, threshold=0.6):
            return True
        # 右侧列表里出现「添加好友」按钮 = 一定在陌生人推荐列表（添加页）上
        return self.find_add_button() is not None

    def dump_detection_state(self, tag):
        """识别失败时保存现场截图并打印关键区域的 OCR 结果，便于定位。"""
        try:
            os.makedirs(DIAGNOSTIC_DIR, exist_ok=True)
            path = os.path.join(DIAGNOSTIC_DIR, f"{time.strftime('%m%d_%H%M%S')}_{tag}.png")
            cv2.imwrite(path, self.frame)
            self.log_warning(f"已保存现场截图：{path}")
        except Exception as exc:
            self.log_warning(f"保存现场截图失败：{exc}")
        for name, roi in (
            ("标题区", ADD_PAGE_TITLE_ROI),
            ("换一批区", CHANGE_BATCH_ROI),
            ("好友按钮列", LIST_ROI),
        ):
            try:
                boxes = self.ocr(box=self._roi(roi), log=True)
            except Exception:
                continue
            self.log_warning(f"{name} 识别到：{[box.name for box in boxes]}")
        for name, roi, template in (
            ("「+」标签", ADD_TAB_SELECTED_ROI, ADD_TAB_SELECTED_TEMPLATE),
            ("「换一批」按钮", CHANGE_BATCH_BUTTON_ROI, CHANGE_BATCH_TEMPLATE),
        ):
            try:
                hit = self.find_template(roi, (template,))
            except Exception as exc:
                self.log_warning(f"{name} 模板匹配异常：{exc}")
                continue
            self.log_warning(f"{name} 模板命中：{hit}")

    def find_friend_menu_item(self):
        results = self.ocr(box=self._roi(MENU_LIST_ROI), match=self.lang.friend_mixin.menu_friend, threshold=0.7)
        return results[0] if results else None

    # ---------- 陌生人批量添加 ----------

    def add_strangers(self):
        max_count = int(self.config.get(self.CFG_MAX_COUNT, 20))
        batch_limit = int(self.config.get(self.CFG_BATCH_LIMIT, 10) or 0)
        added = 0
        added_in_batch = 0
        empty_batches = 0
        scrolls = 0
        while added < max_count and not self.exit_is_set():
            # 同一批加到上限就先换一批，避免把一批陌生人加穿导致风控
            if batch_limit and added_in_batch >= batch_limit and self.change_batch():
                added_in_batch = 0
                scrolls = 0
                self.sleep(1.5)
                continue
            button = self.find_add_button()
            if button is not None:
                self.click_box(button, after_sleep=0.3)
                added += 1
                added_in_batch += 1
                scrolls = 0
                empty_batches = 0
                self.log_info(self.tr("已发送好友申请 {added}/{max}").format(added=added, max=max_count))
                if self.friend_list_full():
                    self.log_info(self.tr("好友列表已满，提前结束"))
                    break
                continue
            # 当前屏没有按钮：继续下滑，滑到底或判定到底后再换一批
            if scrolls < MAX_SCROLLS_PER_BATCH and not self.list_at_bottom():
                scrolls += 1
                self.scroll_list()
                continue
            if not self.change_batch():
                self.log_info(self.tr("陌生人列表里没有更多可添加的好友"))
                break
            # 连续几批都一个没加上，说明确实没人可加了
            empty_batches = empty_batches + 1 if added_in_batch == 0 else 0
            if empty_batches >= MAX_EMPTY_BATCHES:
                self.log_info(self.tr("连续 {count} 批都没有可添加的好友，提前结束").format(count=empty_batches))
                break
            added_in_batch = 0
            scrolls = 0
            self.sleep(1.5)
        if added == 0:
            self.log_info(self.tr("没有发送任何好友申请"))
        else:
            self.log_info(self.tr("批量添加好友结束，共发送 {count} 个好友申请").format(count=added))

    # ---------- 识别与操作 ----------

    def find_add_button(self):
        """在右侧列表区域找「添加好友」按钮；无结果返回 None。"""
        results = self.ocr(box=self._roi(LIST_ROI), match=self.lang.friend_mixin.friends_add_title, threshold=0.7)
        return results[0] if results else None

    def friend_list_full(self):
        return bool(
            self.ocr(box=self._roi(FRIEND_FULL_ROI), match=self.lang.friend_mixin.friend_list_full, threshold=0.7)
        )

    def change_batch(self):
        results = self.ocr(box=self._roi(CHANGE_BATCH_ROI), match=self.lang.friend_mixin.change_batch, threshold=0.7)
        if results:
            self.log_info(self.tr("点击「换一批」"))
            self.click_box(results[0], after_sleep=0)
            return True
        # OCR 认不到（繁体文案 / 缩放偏差）时，用模板定位同一个按钮
        hit = self.find_template(CHANGE_BATCH_BUTTON_ROI, (CHANGE_BATCH_TEMPLATE,))
        if hit is not None:
            self.log_info(self.tr("点击「换一批」"))
            self.click(hit[0], hit[1], after_sleep=0)
            return True
        return False

    def scroll_list(self):
        """滚动陌生人列表：鼠标滚轮比拖拽可靠。"""
        self.scroll_relative(0.5, 0.5, -3)
        self.sleep(0.6)
        self.wait_ui_stable(stable_time=0.4, max_wait=2, refresh_interval=0.3)

    def list_at_bottom(self):
        """与上一次快照比较列表区域，静止即认为到底。"""
        frame = self.frame
        if frame is None:
            return False
        box = self._roi(LIST_REGION_ROI)
        crop = frame[box.y : box.y + box.height, box.x : box.x + box.width]
        if crop.size == 0:
            return False
        gray = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY)
        previous = self._list_snapshot
        self._list_snapshot = gray
        if previous is None or previous.shape != gray.shape:
            return False
        score = float(cv2.matchTemplate(gray, previous, cv2.TM_CCOEFF_NORMED)[0][0])
        return score >= LIST_COMPLETE_THRESHOLD

    # ---------- 模板匹配 ----------

    def find_template(self, roi, relative_paths, threshold=None, return_box=False):
        """在 roi 内做模板匹配。

        默认返回命中中心点 ``(x, y)``；``return_box=True`` 时返回左上角与尺寸
        ``(x, y, w, h)``——名片筛选模式需要拿图标框再按偏移读旁边数字。
        ``threshold`` 为 None 时用默认阈值。
        """
        box = self._roi(roi)
        frame = self.frame
        if frame is None:
            return None
        limit = TEMPLATE_THRESHOLD if threshold is None else threshold
        x0, y0 = max(box.x, 0), max(box.y, 0)
        x1 = min(box.x + box.width, frame.shape[1])
        y1 = min(box.y + box.height, frame.shape[0])
        if x1 <= x0 or y1 <= y0:
            return None
        crop = frame[y0:y1, x0:x1]
        best = None
        for relative_path in relative_paths:
            template = self.load_template(relative_path)
            if template is None:
                continue
            template = self.rescale_template(template)
            height, width = template.shape[:2]
            if height > crop.shape[0] or width > crop.shape[1]:
                continue
            result = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
            _, score, _, location = cv2.minMaxLoc(result)
            if score >= limit and (best is None or score > best[0]):
                bx, by = x0 + location[0], y0 + location[1]
                best = (score, (bx, by, width, height))
        if best is None:
            return None
        bx, by, width, height = best[1]
        if return_box:
            return (bx, by, width, height)
        return bx + width // 2, by + height // 2

    def rescale_template(self, template):
        """模板按 1280x720 截图，运行时按当前宽度等比缩放。"""
        scale = (self.screen_width or BASE_WIDTH) / BASE_WIDTH
        if scale == 1:
            return template
        return cv2.resize(
            template,
            (max(1, round(template.shape[1] * scale)), max(1, round(template.shape[0] * scale))),
            interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA,
        )

    def load_template(self, relative_path):
        if relative_path not in self._template_cache:
            self._template_cache[relative_path] = cv2.imread(os.path.join(TEMPLATE_ROOT, relative_path))
        return self._template_cache[relative_path]

    # ---------- 坐标换算 ----------

    def _roi(self, roi):
        x, y, width, height = roi
        return self.box_of_screen_scaled(BASE_WIDTH, BASE_HEIGHT, x, y, width_original=width, height_original=height)

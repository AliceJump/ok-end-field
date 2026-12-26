"""720p PC two-account switch. Flow and ROIs adapted from MaaEnd/MaaEnd
f6a8445e4371337c98f6aa64e6ce1652d7011a5e/assets/resource/pipeline/AccountSwitch.json.
Only use existing game sessions. Never persist account selector text.
"""

import re
from collections import Counter
from fractions import Fraction as Frac
from types import SimpleNamespace

import cv2
import pywintypes
import win32gui as gui
import win32process
from ok import Box
from ok.device.capture_methods.bitblt import ForegroundBitBltCaptureMethod
from ok.device.interaction_methods.pynput import PynputInteraction
from qfluentwidgets import FluentIcon

from src.core.BaseEfTask import BaseEfTask
from src.data.FeatureList import FeatureList as fL
from src.interaction.Mouse import active_and_send_mouse_delta

# 页面提示只用于定位。账号、UID 和确认操作始终使用更高的门槛。
HINT_CONFIDENCE = 0.80
ACCOUNT_CONFIDENCE = 0.85


class WindowNotReady(RuntimeError):
    """Transient window or OCR failure. Retry observation only, never a click."""


def clean(b):
    return re.sub(r"\s+", "", str(b.name)).replace("＊", "*")


def accounts(words):
    rows = []
    parts = sorted((b for b in words if b.confidence >= ACCOUNT_CONFIDENCE), key=lambda b: b.x)
    for i, b in enumerate(parts):
        text = clean(b).removeprefix("+86")
        if not re.match(r"\d{3}|[^@]*\*{5}[^@]*@", text):
            continue
        right = b.x + b.width
        for part in parts[i + 1 :]:
            if abs(part.y - b.y) > 10 or not 0 <= part.x - right <= 20:
                continue
            if not re.fullmatch(r"[\d*]+", clean(part)):
                break
            text += clean(part)
            right = part.x + part.width
        text = text.rstrip("▼▽∨⌄").removesuffix("最近").rstrip("▼▽∨⌄")
        if re.fullmatch(r"(?:\d{3}\*{4}\d{4}|[^@]*\*{5}[^@]*@[^@]+)", text):
            rows.append((text, b))
    return rows


def other_row(words, current):
    rows = accounts(words)
    recent = [b for b in words if "最近" in clean(b) and b.confidence >= ACCOUNT_CONFIDENCE]
    last = [b for b in words if re.search("次登[录錄入]", clean(b)) and b.confidence >= HINT_CONFIDENCE]
    # 一帧内有冲突就停止。只有信息不足时，才等待下一帧重新识别整张列表。
    keys = {key for key, _ in rows}
    if len(rows) > 2 or len(keys) != len(rows) or len(recent) > 1 or len(last) > 2:
        raise RuntimeError("账号或登录标记重复，已停止")
    if len(rows) < 2:
        raise WindowNotReady("等待两个可识别的账号")
    if current not in keys or abs(rows[0][1].y - rows[1][1].y) < 50:
        raise RuntimeError("当前账号或双账号布局不符")
    if recent and [key for key, b in rows if abs(b.y - recent[0].y) < 18] != [current]:
        raise RuntimeError("最近账号与当前选择不一致")
    if not recent or len(last) < 2:
        raise WindowNotReady("等待最近标记和上次登录提示")
    if not all(any(15 <= label.y - b.y <= 55 for label in last) for _, b in rows):
        raise RuntimeError("上次登录提示与账号行不匹配")
    return next(r for r in rows if r[0] != current)


class SwitchOtherAccountTask(BaseEfTask):
    def _owner_uid(self):
        if (self.screen_width, self.screen_height) != (1280, 720):
            raise RuntimeError(self.tr("账号识别需要 1280×720"))
        # Try alternate crops when a bright background merges the UID with the latency label.
        for x, y, w, h in ((60, 690, 118, 30), (69, 694, 94, 26), (45, 685, 150, 35)):
            self.next_frame()
            region = self.box_of_screen(Frac(x, 1280), Frac(y, 720), width=Frac(w, 1280), height=Frac(h, 720))
            votes = Counter()
            for scale in (3, 5, 6, 8, 4):
                words = self.ocr(
                    box=region,
                    log=False,
                    frame_processor=lambda a, n=scale: cv2.resize(a, None, fx=n, fy=n, interpolation=cv2.INTER_CUBIC),
                )
                values = {re.sub(r"\D", "", str(b.name)) for b in words if b.confidence >= ACCOUNT_CONFIDENCE}
                values = {value for value in values if re.fullmatch(r"[0-9]{10}", value)}
                if len(values) == 1:
                    votes.update(values)
                if votes and max(votes.values()) >= 3:
                    return votes.most_common(1)[0][0]
            self.sleep(0.25)
        raise WindowNotReady(self.tr("未确认当前玩家账号，请核对 UID 后再操作"))

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "一键切换另一个账号"
        self.description = "从游戏主画面启动。在两个已保存账号之间切换一次，登录后核对 UID。"
        if self.runtime_locale == "zh_TW":
            self.name = "一鍵切換另一個帳號"
            self.description = "從遊戲主畫面啟動。在兩個已保存帳號間切換一次，登入後核對 UID。"
        self.group_name = "收尾"
        self.icon = FluentIcon.SYNC
        self.supported_languages = ["zh_CN", "zh_TW"]
        self._switching = False

    def _wait(self, label, fn, seconds=12):
        deadline = self.active_time() + seconds
        while self.active_time() < deadline:
            self.next_frame()
            try:
                value = fn()
            except WindowNotReady:
                value = None
            if value:
                return value
            self.sleep(0.5)
        raise RuntimeError(self.tr("等待{step}超时，请检查游戏窗口和当前账号").format(step=label))

    def _qt(self, title):
        game = self.executor.device_manager.hwnd_window.hwnd
        pid = win32process.GetWindowThreadProcessId(game)[1]
        found = []

        def check(h, _):
            try:
                if (
                    gui.IsWindowVisible(h)
                    and win32process.GetWindowThreadProcessId(h)[1] == pid
                    and gui.GetWindowText(h) == title
                    and re.fullmatch(r"Qt\d+QWindowToolSaveBits", gui.GetClassName(h))
                ):
                    found.append(h)
            except pywintypes.error:
                # The desktop window may have disappeared during enumeration.
                if gui.IsWindow(h):
                    raise

        gui.EnumWindows(check, None)
        return found[0] if len(found) == 1 else None

    def _surface(self, title):
        h = self._qt(title)
        if not h:
            raise WindowNotReady(self.tr("未找到唯一登录窗口"))
        x, y, r, d = gui.GetWindowRect(h)
        if title == "Endfield" and not (480 <= r - x <= 520 and 150 <= d - y <= 180):
            raise WindowNotReady(self.tr("请确认恰好保存了两个账号"))
        if title == "UIPlatform" and not (1280 <= r - x <= 1282 and 720 <= d - y <= 722):
            raise WindowNotReady(self.tr("登录窗口尺寸不符"))

        def active():
            return gui.GetForegroundWindow() in (self._qt("UIPlatform"), self._qt("Endfield")) and gui.GetWindowRect(
                h
            ) == (x, y, r, d)

        return SimpleNamespace(
            hwnd=h,
            x=x,
            y=y,
            real_x_offset=0,
            real_y_offset=0,
            real_width=r - x,
            real_height=d - y,
            is_foreground=active,
            exists=True,
        )

    def _qt_words(self, title):
        try:
            return self._read_panel(title)
        except pywintypes.error as exc:
            raise WindowNotReady(self.tr("登录窗口正在切换")) from exc

    def _read_panel(self, title):
        surface = self._surface(title)
        if not surface.is_foreground():
            active_and_send_mouse_delta(self._qt("UIPlatform"), only_activate=True)
            raise WindowNotReady(self.tr("等待登录窗口置前"))
        capture = ForegroundBitBltCaptureMethod(surface)
        try:
            frame = capture.do_get_frame()
        finally:
            capture.close()
        if frame is None:
            raise WindowNotReady(self.tr("登录窗口不在前景"))
        # 这是独立 Qt 窗口的截图。裁剪和命中检查共用窗口自己的坐标系。
        roi = Box(254, 130, 863, 495) if title == "UIPlatform" else None
        return self.ocr(frame=frame[:, :, :3].copy(), box=roi, log=False)

    def _qt_click(self, title, b):
        surface = self._surface(title)
        point = surface.x + b.x + b.width // 2, surface.y + b.y + b.height // 2
        if not surface.is_foreground() or gui.GetAncestor(gui.WindowFromPoint(point), 2) != surface.hwnd:
            raise RuntimeError(self.tr("账号窗口被遮挡"))
        dm = self.executor.device_manager
        x, y = point[0] - dm.hwnd_window.x, point[1] - dm.hwnd_window.y
        if tuple(dm.capture_method.get_abs_cords(x, y)) != point:
            raise RuntimeError(self.tr("点击坐标不符"))
        PynputInteraction(dm.capture_method, surface).click(x, y, down_time=0.08)
        self.sleep(0.85)

    def _selected(self):
        words = self._qt_words("UIPlatform")
        rows = accounts(words)
        login = [
            b
            for b in words
            if clean(b) in ("登录", "登入", "登錄")
            and b.confidence >= ACCOUNT_CONFIDENCE
            and 471 <= b.x < 799
            and b.y >= 309
        ]
        if len(rows) == len(login) == 1:
            return rows[0][0], rows[0][1], login[0]

    def _pick(self, current):
        title = "Endfield"

        self._wait(self.tr("账号列表展开"), lambda: self._qt(title), 5)
        self.sleep(0.5)
        key, row = self._wait(self.tr("两个已保存账号和最近标记"), lambda: other_row(self._qt_words(title), current), 8)
        self._qt_click(title, row)
        self._wait(self.tr("列表收起"), lambda: not self._qt(title))
        selected, _, login = self._wait(self.tr("选中账号回读"), self._selected)
        if selected != key:
            raise RuntimeError(self.tr("选中账号与目标不同，已停止"))
        return login

    def _confirm(self, prompts):
        region = self.box_of_screen(Frac(300, 1280), Frac(250, 720), width=Frac(680, 1280), height=Frac(250, 720))
        words = self.ocr(box=region, log=False)
        if not any(b.confidence >= ACCOUNT_CONFIDENCE and any(s in clean(b) for s in prompts) for b in words):
            return None
        button_region = self.box_of_screen(
            Frac(655, 1280), Frac(395, 720), Frac(841, 1280), Frac(481, 720)
        )
        buttons = [
            b
            for b in words
            if clean(b) in ("确认", "確認", "確定")
            and b.confidence >= ACCOUNT_CONFIDENCE
            and button_region.x <= b.x < button_region.x + button_region.width
            and button_region.y <= b.y < button_region.y + button_region.height
        ]
        return buttons[0] if len(buttons) == 1 else None

    def _title_ready(self):
        region = self.box_of_screen(Frac(1010, 1280), Frac(310, 720), width=Frac(270, 1280), height=Frac(115, 720))
        return any(
            b.confidence >= HINT_CONFIDENCE and ("点击任意位置继续" in clean(b) or "點擊任意位置繼續" in clean(b))
            for b in self.ocr(box=region, log=False)
        )

    def _logout_button(self):
        region = self.box_of_screen(Frac(1150, 1280), Frac(138, 720), width=Frac(86, 1280), height=Frac(46, 720))
        words = self.ocr(box=region, log=False, frame_processor=lambda a: cv2.resize(a, None, fx=3, fy=3))
        return any(
            b.confidence >= ACCOUNT_CONFIDENCE and clean(b) in ("账户登出", "帳戶登出", "帳號登出", "账号登出")
            for b in words
        )

    def _menu(self):
        region = self.box_of_screen(Frac(1030, 1280), Frac(125, 720), width=Frac(250, 1280), height=Frac(330, 720))
        return any(clean(b) == "好友" and b.confidence >= HINT_CONFIDENCE for b in self.ocr(box=region, log=False))

    def _world_ready(self):
        if self.in_world():
            return True
        region = self.box_of_screen(Frac(850, 1280), 0, width=Frac(430, 1280), height=Frac(90, 720))
        return any(
            clean(b).upper() == "ESC" and b.confidence >= HINT_CONFIDENCE and b.x >= 1200 and b.y < 28
            for b in self.ocr(box=region, log=False)
        )

    def _enter_world(self, original):
        self._wait(self.tr("登录窗口关闭"), lambda: not self._qt("UIPlatform"), 60)
        self._wait(self.tr("游戏置前"), self._activate_game)
        self._wait(self.tr("登录标题画面"), self._title_ready, 180)
        for _ in range(3):
            self.click_relative(Frac(1180, 1280), Frac(376, 720), down_time=0.01, after_sleep=4)
            self.next_frame()
            if not self._title_ready() or self._qt("UIPlatform"):
                break

        def loaded():
            if self._qt("UIPlatform"):
                return None
            # wait_login also clicks claim buttons. Only dismiss a recognized close control here.
            close = self.find_one(fL.check_in_close, horizontal_variance=0.1, vertical_variance=0.1, threshold=0.9)
            if close and (self.find_one(fL.one_click_claim) or self.find_one(fL.login_reward_icon)):
                self.click(close, after_sleep=1)
                return None
            return self._owner_uid() if self._world_ready() else None

        uid = self._wait(self.tr("主界面（如有月卡或奖励弹窗，请手动处理，勿重复切号）"), loaded, 180)
        self.sleep(1)
        # 只重读 UID，不重放登录和弹窗操作。已读到不同的结果时立即停止。
        confirmed = self._wait(self.tr("切换后 UID 复核，请勿重复切号"), self._owner_uid, 8)
        if uid != confirmed or uid == original or self._qt("UIPlatform") or not self._world_ready():
            raise RuntimeError(self.tr("切换后主界面或 UID 未确认，请先核对账号"))
        self.log_info(f"UID {original[-4:]} → {uid[-4:]}", notify=True)
        return uid[-4:]

    def _activate_game(self):
        return self.active_and_send_mouse_delta(0, 0, activate=True, only_activate=True)

    def _switch(self):
        self._wait(self.tr("游戏置前"), self._activate_game)
        original = self._wait(self.tr("切换前 UID 识别"), self._owner_uid, 8)
        if not self._menu():
            if not self._world_ready():
                raise RuntimeError(self.tr("请先回到游戏主画面"))
            self.back()
            self.sleep(1.5)
        self._wait(self.tr("游戏主菜单"), self._menu)
        self.click_relative(Frac(86, 1280), Frac(607, 720), down_time=0.01, after_sleep=0.8)
        confirm = self._wait(
            self.tr("退出至登录界面确认"), lambda: self._confirm(("退出至登录界面", "退出至登入介面", "返回登入畫面"))
        )
        self.click(confirm, after_sleep=1)
        self._wait(self.tr("账户登出按钮"), self._logout_button, 180)
        self.click_relative(Frac(1249, 1280), Frac(161, 720), down_time=0.01, after_sleep=0.8)
        confirm = self._wait(self.tr("确认登出"), lambda: self._confirm(("确认退出当前账号", "確定登出", "確認登出")))
        self.click(confirm, after_sleep=1)
        current, field, _ = self._wait(self.tr("登录面板和当前账号"), self._selected, 60)
        self._qt_click("UIPlatform", field)
        login = self._pick(current)
        self._qt_click("UIPlatform", login)
        return self._enter_world(original)

    def resume_topmost_monitor(self):
        # unpause() 可以恢复任务，但登录窗口交互结束前仍需保持置顶监测暂停。
        with self._topmost_state_lock:
            if not self._switching:
                super().resume_topmost_monitor()

    def run(self):
        with self._topmost_state_lock:
            self.pause_topmost_monitor()
            self._switching = True
        try:
            return self._switch()
        finally:
            with self._topmost_state_lock:
                self._switching = False
                self.resume_topmost_monitor()

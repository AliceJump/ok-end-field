"""720p PC two-account switch. Flow and ROIs adapted from MaaEnd/MaaEnd
f6a8445e4371337c98f6aa64e6ce1652d7011a5e/assets/resource/pipeline/AccountSwitch.json.
Only use existing game sessions. Never persist account selector text.
"""

import re
from collections import Counter
from types import SimpleNamespace

import cv2
import win32gui as gui
import win32process
from ok import Box, TaskDisabledException
from ok.device.capture_methods.bitblt import ForegroundBitBltCaptureMethod
from ok.device.interaction_methods.pynput import PynputInteraction
from qfluentwidgets import FluentIcon

from src.core.BaseEfTask import BaseEfTask


def clean(b):
    return re.sub(r"\s+", "", str(b.name)).replace("＊", "*")


def accounts(words):
    rows = []
    for b in words:
        text = clean(b).replace("最近", "")
        if re.fullmatch(r"(?:\d{3}\*{4}\d{4}|[^@]*\*{5}[^@]*@[^@]+)", text) and b.confidence >= 0.85:
            rows.append((text, b))
    return rows


def other_row(words, current):
    rows = accounts(words)
    recent = [b for b in words if "最近" in clean(b) and b.confidence >= 0.85]
    last = [b for b in words if re.search("次登[录錄入]", clean(b)) and b.confidence >= 0.8]
    if (
        len(rows) != 2
        or len({key for key, _ in rows}) != 2
        or len(recent) != 1
        or len(last) != 2
        or abs(rows[0][1].y - rows[1][1].y) < 50
    ):
        raise RuntimeError("需恰好兩個可辨識的帳號及唯一最近標記")
    marked = [key for key, b in rows if abs(b.y - recent[0].y) < 18]
    if marked != [current] or not all(any(15 <= label.y - b.y <= 55 for label in last) for _, b in rows):
        raise RuntimeError("最近帳號與目前選擇不一致")
    return next(r for r in rows if r[0] != current)


class SwitchOtherAccountTask(BaseEfTask):
    def _owner_uid(self):
        if (self.screen_width, self.screen_height) != (1280, 720):
            raise RuntimeError("帳號辨識需要 1280×720")
        for _ in range(3):
            self.next_frame()
            votes = Counter()
            for scale in (3, 5, 6, 8):
                words = self.ocr(
                    box=Box(60, 690, 118, 30),
                    log=False,
                    frame_processor=lambda a, n=scale: cv2.resize(a, None, fx=n, fy=n, interpolation=cv2.INTER_CUBIC),
                )
                values = {re.sub(r"\D", "", str(b.name)) for b in words if b.confidence >= 0.85}
                values = {value for value in values if re.fullmatch(r"[0-9]{10}", value)}
                if len(values) == 1:
                    votes.update(values)
                if votes and max(votes.values()) >= 3:
                    return votes.most_common(1)[0][0]
            self.sleep(0.25)
        raise RuntimeError("未確認目前玩家帳號，已停止")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "一鍵切換另一個帳號"
        self.description = "從遊戲主畫面啟動。在兩個已保存帳號間切換一次，登入後核對 UID。"
        if getattr(getattr(self._app, "locale", None), "name", lambda: "")() == "zh_CN":
            self.name = "一键切换另一个账号"
            self.description = "从游戏主画面启动。在两个已保存账号之间切换一次，登录后核对 UID。"
        self.icon = FluentIcon.SYNC
        self.group_icon = FluentIcon.CALENDAR
        self.supported_languages = ["zh_CN", "zh_TW"]

    def _wait(self, fn, seconds=12):
        deadline = self.active_time() + seconds
        while self.active_time() < deadline:
            self.next_frame()
            value = fn()
            if value:
                return value
            self.sleep(0.5)
        raise RuntimeError(f"等待 {fn.__name__} 超時，請檢查登入畫面")

    def _qt(self, title):
        game = self.executor.device_manager.hwnd_window.hwnd
        pid = win32process.GetWindowThreadProcessId(game)[1]
        found = []

        def check(h, _):
            if (
                gui.IsWindowVisible(h)
                and win32process.GetWindowThreadProcessId(h)[1] == pid
                and gui.GetWindowText(h) == title
                and re.fullmatch(r"Qt\d+QWindowToolSaveBits", gui.GetClassName(h))
            ):
                found.append(h)

        gui.EnumWindows(check, None)
        return found[0] if len(found) == 1 else None

    def _surface(self, title):
        h = self._qt(title)
        if not h:
            raise RuntimeError("未找到唯一登入視窗")
        x, y, r, d = gui.GetWindowRect(h)
        if title == "Endfield" and not (480 <= r - x <= 520 and 150 <= d - y <= 180):
            raise RuntimeError("帳號列表尺寸不符合雙帳號佈局")
        if title == "UIPlatform" and not (1280 <= r - x <= 1282 and 720 <= d - y <= 722):
            raise RuntimeError("登入視窗尺寸不符")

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
        surface = self._surface(title)
        capture = ForegroundBitBltCaptureMethod(surface)
        try:
            frame = capture.do_get_frame()
        finally:
            capture.close()
        if frame is None:
            raise RuntimeError("登入視窗不在前景")
        roi = Box(254, 130, 863, 495) if title == "UIPlatform" else None
        return self.ocr(frame=frame[:, :, :3].copy(), box=roi, log=False)

    def _qt_click(self, title, b):
        surface = self._surface(title)
        point = surface.x + b.x + b.width // 2, surface.y + b.y + b.height // 2
        if not surface.is_foreground() or gui.GetAncestor(gui.WindowFromPoint(point), 2) != surface.hwnd:
            raise RuntimeError("帳號視窗被遮擋")
        dm = self.executor.device_manager
        x, y = point[0] - dm.hwnd_window.x, point[1] - dm.hwnd_window.y
        if tuple(dm.capture_method.get_abs_cords(x, y)) != point:
            raise RuntimeError("點擊座標不符")
        PynputInteraction(dm.capture_method, surface).click(x, y, down_time=0.08)
        self.sleep(0.85)

    def _selected(self):
        words = self._qt_words("UIPlatform")
        rows = accounts(words)
        login = [
            b
            for b in words
            if clean(b) in ("登录", "登入", "登錄") and b.confidence >= 0.85 and 471 <= b.x < 799 and b.y >= 309
        ]
        if len(rows) == len(login) == 1:
            return rows[0][0], rows[0][1], login[0]

    def _pick(self, current):
        title = "Endfield"
        self._wait(lambda: self._qt(title), 5)
        key, row = other_row(self._qt_words(title), current)
        self._qt_click(title, row)
        self._wait(lambda: not self._qt(title))
        selected, _, login = self._wait(self._selected)
        if selected != key:
            raise RuntimeError("選中帳號與目標不同，已停止")
        return login

    def _confirm(self, prompts):
        words = self.ocr(box=Box(300, 250, 680, 250), log=False)
        if not any(any(s in clean(b) for s in prompts) and b.confidence >= 0.8 for b in words):
            return None
        buttons = [
            b
            for b in words
            if clean(b) in ("确认", "確認", "確定") and b.confidence >= 0.85 and 655 <= b.x <= 840 and 395 <= b.y <= 480
        ]
        return buttons[0] if len(buttons) == 1 else None

    def _title_ready(self):
        return any(
            "点击任意位置继续" in clean(b) or "點擊任意位置繼續" in clean(b)
            for b in self.ocr(box=Box(1010, 310, 270, 115), log=False)
        )

    def _logout_button(self):
        words = self.ocr(
            box=Box(1150, 138, 86, 46), log=False, frame_processor=lambda a: cv2.resize(a, None, fx=3, fy=3)
        )
        return any(clean(b) in ("账户登出", "帳戶登出", "帳號登出", "账号登出") for b in words)

    def _menu(self):
        return any(
            clean(b) == "好友" and b.confidence >= 0.9 for b in self.ocr(box=Box(1030, 125, 250, 330), log=False)
        )

    def _world_ready(self):
        return any(
            clean(b).upper() == "ESC" and b.x >= 1200 and b.y < 28
            for b in self.ocr(box=Box(850, 0, 430, 90), log=False)
        )

    def _enter_world(self, original):
        self._wait(lambda: not self._qt("UIPlatform"), 60)
        self._wait(self._title_ready, 180)
        self.click(1180, 376, after_sleep=4)

        def loaded():
            if not self._qt("UIPlatform") and self._world_ready():
                try:
                    return self._owner_uid()
                except TaskDisabledException:
                    raise
                except RuntimeError:
                    pass

        uid = self._wait(loaded, 180)
        self.sleep(1)
        if uid != self._owner_uid() or uid == original:
            raise RuntimeError("切換後 UID 不穩定或仍是原帳號")
        self.log_info(f"UID {original[-4:]} → {uid[-4:]}", notify=True)
        return uid[-4:]

    def run(self):
        original = self._owner_uid()
        if not self._menu():
            if not self._world_ready():
                raise RuntimeError("請先回到遊戲主畫面")
            self.send_key("esc")
            self.sleep(1.5)
        self._wait(self._menu)
        self.click(86, 607, after_sleep=0.8)
        self.click(
            self._wait(lambda: self._confirm(("退出至登录界面", "退出至登入介面", "返回登入畫面"))), after_sleep=1
        )
        self._wait(self._logout_button, 180)
        self.click(1249, 161, after_sleep=0.8)
        self.click(self._wait(lambda: self._confirm(("确认退出当前账号", "確定登出", "確認登出"))), after_sleep=1)
        self._wait(lambda: self._qt("UIPlatform"), 60)
        current, field, _ = self._wait(self._selected)
        self._qt_click("UIPlatform", field)
        login = self._pick(current)
        self._qt_click("UIPlatform", login)
        self._enter_world(original)

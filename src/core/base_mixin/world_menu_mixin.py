"""720p 万能跳转。场景识别参考 MaaEnd v3.8.0，出处见 assets/templates/scene_manager。"""

from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np
from ok import Box

from src.cloud.device import browser_selected
from src.data.FeatureList import FeatureList as fL

_TEMPLATE_ROOT = Path(__file__).resolve().parents[3] / "assets" / "templates" / "scene_manager"


@lru_cache(maxsize=8)
def _scene_template(name):
    image = cv2.imdecode(np.fromfile(_TEMPLATE_ROOT / f"{name}.png", np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise RuntimeError(f"Invalid scene template: {name}")
    # 只有 WorldMenu 带绿幕。其他模板保留去均值相关匹配，避免纯色区域误报。
    mask = None
    if name == "WorldMenu":
        mask = cv2.bitwise_not(cv2.inRange(image, (0, 240, 0), (15, 255, 15)))
    return image, mask


def _scene_match(frame, name, roi, threshold=0.9):
    x, y, width, height = roi
    crop = frame[y : y + height, x : x + width, :3]
    image, mask = _scene_template(name)
    if mask is None:
        scores = cv2.matchTemplate(crop, image, cv2.TM_CCOEFF_NORMED)
    else:
        scores = cv2.matchTemplate(crop, image, cv2.TM_CCORR_NORMED, mask=mask)
        scores[~np.isfinite(scores)] = 0
    _, score, _, (dx, dy) = cv2.minMaxLoc(scores)
    if score >= threshold:
        return Box(x + dx, y + dy, image.shape[1], image.shape[0], score, name)
    return None


def supports_world_menu(task):
    if browser_selected(getattr(task, "executor", None)):
        return False
    frame = getattr(task, "frame", None)
    return isinstance(frame, np.ndarray) and frame.shape in ((720, 1280, 3), (720, 1280, 4))


class WorldMenuMixin:
    def _scene_words(self, roi, threshold=0.85):
        return [("".join(b.name.split()), b) for b in self.ocr(box=Box(*roi), log=False) if b.confidence >= threshold]

    def _menu(self):
        # 菜单加载时先出现左侧等级，再出现右侧功能入口或底部文字。
        if any(text == self.lang.world_menu_mixin.friends for text, _ in self._scene_words((1030, 125, 250, 330), 0.9)):
            return True
        if not any(
            self.lang.world_menu_mixin.level.search(text) for text, _ in self._scene_words((220, 460, 280, 220))
        ):
            return False
        return any("FIELD" in text.upper() for text, _ in self._scene_words((420, 620, 450, 100))) or any(
            self.lang.world_menu_mixin.industry.search(text) for text, _ in self._scene_words((480, 480, 420, 200))
        )

    def _world_ready(self):
        return bool(self.in_world() or _scene_match(self.frame, "WorldMenu", (1080, 0, 200, 200), 0.985)) or any(
            _scene_match(self.frame, name, (164, 3, 232, 84), 0.8)
            for name in ("RegionalDevelopmentButton", "RegionalDevelopmentButton1")
        )

    def _jump_login_state(self):
        if _scene_match(self.frame, "LoadingIcon", (0, 0, 200, 200)):
            return "loading"
        if _scene_match(self.frame, "LoginExit", (0, 570, 150, 150)):
            return "login"
        text = "".join(word for word, _ in self._scene_words((350, 250, 550, 202), 0.9))
        if self.lang.world_menu_mixin.logout.fullmatch(text):
            return "logout"
        return None

    def _logout_button(self):
        roi = (530, 450, 220, 60)
        words = [box for text, box in self._scene_words(roi, 0.9) if text == self.lang.world_menu_mixin.confirm]
        if len(words) > 1:
            return None
        hsv = cv2.cvtColor(self.frame[450:510, 530:750, :3], cv2.COLOR_BGR2HSV)
        if cv2.countNonZero(cv2.inRange(hsv, (28, 100, 100), (29, 255, 255))) >= 3000:
            for name in ("YellowConfirmButtonType1", "YellowConfirmButtonType1Hover"):
                if button := _scene_match(self.frame, name, roi):
                    return button
        return words[0] if words else None

    def _handle_login_scene(self):
        """命中登录场景时消费本帧，避免同时触发通用确认或返回键。"""
        state = self._jump_login_state()
        if not state:
            return False
        if state == "loading":
            return True
        self._logged_in = False
        if state == "logout":
            if button := self._logout_button():
                self.click(button, down_time=0.1, after_sleep=1)
            return True
        if close := _scene_match(self.frame, "LoginAnnouncementClose", (1178, 59, 26, 28)):
            if any(
                self.lang.world_menu_mixin.announcement in text for text, _ in self._scene_words((252, 18, 817, 179))
            ):
                self.click(close, after_sleep=0.5)
            return True
        for roi, label in (
            ((471, 309, 328, 400), self.lang.world_menu_mixin.login),
            ((1030, 200, 250, 400), self.lang.world_menu_mixin.continue_login),
        ):
            buttons = [box for text, box in self._scene_words(roi) if label.fullmatch(text)]
            if buttons:
                if len(buttons) == 1:
                    self.click(buttons[0], down_time=0.1, after_sleep=1)
                break
        return True

    def _jump_scene(self):
        if not supports_world_menu(self):
            raise RuntimeError("Universal jump requires a 1280x720 desktop frame")
        if state := self._jump_login_state():
            return state
        if self._menu():
            return "menu"
        if self._world_ready():
            return "world"
        if self.find_one(
            [fL.close, fL.close_white], threshold=0.89, vertical_variance=0.015, horizontal_variance=0.015
        ):
            return "page"
        return "unknown"

    def universal_jump(self, target="menu", *, time_out=180):
        """万能跳转。默认回主菜单，target='world' 回大世界。仅支持 720p 桌面端。"""
        if target not in ("menu", "world"):
            raise ValueError(target)
        deadline = self.active_time() + time_out
        self.log_info(f"万能跳转 -> {target}")
        previous = None
        backs = 0
        while self.active_time() < deadline:
            self.next_frame()
            state = self._jump_scene()
            remaining = deadline - self.active_time()
            if remaining <= 0:
                break
            if state == "loading" or state != previous:
                previous = state
                self.sleep(min(0.35, remaining))
                continue
            if state == target:
                self._logged_in = True
                return state
            previous = None
            if state in ("login", "logout", "unknown"):
                # 复用登录、月卡和一般子页面处理。登录期间不按 Esc。
                self.ensure_main(esc=state == "unknown", time_out=remaining)
                continue
            if backs >= 4:
                raise RuntimeError("Universal jump reached the navigation limit")
            backs += 1
            self.send_key("esc")
            self.sleep(min(1.5 if state == "world" else 1, remaining))
        raise RuntimeError(f"Universal jump timed out waiting for {target}")

"""720p navigation from the Dijiang map to the visitor terminal."""

from pathlib import Path

import cv2
from ok import Box


class VisitorRoute:
    def _route_words(self, roi):
        return ["".join(str(b.name).split()) for b in self.ocr(box=Box(*roi), log=False) if b.confidence >= 0.7]

    def _route_match(self, name, roi, minimum):
        x, y, w, h = roi
        template = cv2.imread(str(Path("assets/visitor_route") / (name + ".png")))
        if template is None:
            raise RuntimeError("訪客導航模板缺失")
        area = self.frame[y : y + h, x : x + w, :3]
        _, score, _, pos = cv2.minMaxLoc(cv2.matchTemplate(area, template, cv2.TM_CCOEFF_NORMED))
        if score >= minimum:
            return x + pos[0] + template.shape[1] // 2, y + pos[1] + template.shape[0] // 2

    def _route_prompt(self, names):
        words = self._route_words((862, 455, 163, 60))
        return any(word in names for word in words) and bool(
            self._route_match("visitor_interact_f", (805, 460, 38, 48), 0.72)
        )

    def _entry_prompt(self):
        return self._route_prompt(("访客记录", "訪客記錄", "訪客紀錄")) or super()._entry_prompt()

    def _route_hud(self):
        return "ESC" in [w.upper() for w in self._route_words((850, 0, 430, 90))]

    def _ship_map(self):
        return any("帝江" in w for w in self._route_words((5, 5, 230, 46)))

    def _platform_panel(self):
        text = "".join(self._route_words((930, 35, 340, 120)))
        return ("传送台" in text or "傳送台" in text) and "帝江" in text

    def _route_state(self):
        self.next_frame()
        if self._in_visitor():
            return "records"
        if self._entry_prompt():
            return "prompt"
        if self._ship_map():
            return "platform" if self._platform_panel() else "map"
        if self._route_hud():
            return "world"
        if self._in_exchange():
            return "progress"
        if self._marker("details_button", (770, 510, 254, 110)):
            return "reception"
        if any(s in "".join(self._route_words((10, 10, 200, 100))) for s in ("运转报告", "運轉報告")):
            return "rooms"
        return "unknown"

    def _at_platform(self):
        # Bright holograms obscure the F key here. This only gates walking,
        # never the actual F interaction, which requires the visitor prompt.
        return self._route_hud() and any(w in ("拜访好友", "拜訪好友") for w in self._route_words((862, 455, 163, 60)))

    def _walk_west(self):
        # Turning the camera alone does not rotate the stationary character.
        # Synchronize with a short tap and check the minimap before each step.
        self.next_frame()
        a, score = self.get_arrow_angle(target_image=self.frame)
        if score < 0.82 or abs(a - 270) > 12 or not self._at_platform():
            raise RuntimeError("未確認傳送台落點與初始朝向")
        gain = next((t.yaw_per_pixel() for t in self.executor.get_all_tasks() if hasattr(t, "yaw_per_pixel")), 0.12656)
        if not 0.025 < gain < 0.6:
            raise RuntimeError("視角靈敏度無效")
        if not self.active_and_send_mouse_delta(round(180 / gain), 0, activate=True):
            raise RuntimeError("視角轉動失敗")
        self.sleep(0.55)
        self.send_key("w", down_time=0.14)
        self.sleep(0.55)
        for i in range(11):
            self.next_frame()
            if self._entry_prompt():
                return
            angle, score = self.get_arrow_angle(target_image=self.frame)
            self._audit("west_step", step=i, angle=float(angle), confidence=float(score))
            if score < 0.8 or abs(angle - 90) > 12 or not self._route_hud():
                break
            self.send_key("w", down_time=0.3)
            self.sleep(0.35)
        if not self._wait_for(self._entry_prompt, timeout=2):
            raise RuntimeError("未確認訪客記錄提示，已停止前進")

    def _open_visitor(self):
        for _ in range(9):
            state = self._route_state()
            self._audit("visitor_route", state=state)
            if state in ("records", "prompt"):
                return super()._open_visitor()
            if state in ("progress", "reception", "rooms"):
                self.send_key("esc")
                self.sleep(1.5)
            elif state == "world":
                self.press_key("m")
                self.sleep(1.5)
                if not self._wait_for(self._ship_map, timeout=4):
                    raise RuntimeError("請先進入帝江號")
            elif state == "map":
                pin = self._route_match("dijiang_platform", (35, 55, 1150, 590), 0.86)
                if not pin:
                    raise RuntimeError("未定位會客室下方傳送台")
                self.click(*pin, down_time=0.1, after_sleep=1)
                if not self._wait_for(self._platform_panel, timeout=4):
                    raise RuntimeError("未確認帝江號傳送台")
            elif state == "platform":
                if not any("传送" in w or "傳送" in w for w in self._route_words((1030, 625, 235, 75))):
                    raise RuntimeError("未確認傳送按鈕")
                self.click(1180, 661, down_time=0.1, after_sleep=3)
                if not self._wait_for(self._route_hud, timeout=60):
                    raise RuntimeError("傳送未結束")
                self.sleep(1.5)
                self._check_owner()
                self._walk_west()
            else:
                raise RuntimeError("畫面未辨識，停止導航")
        return False

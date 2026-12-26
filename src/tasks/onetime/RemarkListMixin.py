"""Friend list controls and template matching for remark tasks."""

import contextlib
import os
import re

import cv2
import numpy as np
from ok import Box

from src.data.FeatureList import FeatureList as fL

BASE_WIDTH = 1280
BASE_HEIGHT = 720
TEMPLATE_ROOT = os.path.join("assets", "templates")
VISIT_TEMPLATE_DIR = "exchange_remark"
SCENE_TEMPLATE_DIR = "exchange_remark"
THRESHOLD = 0.9
WORLD_MENU_ROI = (1080, 0, 200, 200)
MENU_LIST_ROI = (880, 0, 400, 720)
ON_FRIEND_LIST_ROI = (0, 0, 191, 136)
LIST_REGION_ROI = (46, 114, 1052, 498)
ENTER_BUTTON_ROI = (1100, 135, 180, 460)
NAME_OFFSET = (-1069, -29, 218, 5)
TEXT_FRIEND_NAME = re.compile(r"#")
ROW_KEY_PATTERN = re.compile(r"(?:[（(])?([^（（）)]*#\d+)")
REMARK_PATTERN = re.compile(r"[（(]")
REMARK_TEXT_PATTERN = re.compile(r"[（(]([^（）()]*)[）)]")
LIST_COMPLETE_THRESHOLD = 0.98


class RemarkListMixin:
    def adv_enter_friend_list(self):
        """Open the friend list from the main screen."""
        self.ensure_main()
        if self.adv_in_friend_list() and self.adv_wait_list_loaded():
            return True
        for _ in range(4):
            if self.adv_in_friend_list() and self.adv_wait_list_loaded():
                return True
            menu = self.adv_find_one(f"{SCENE_TEMPLATE_DIR}/WorldMenu.png", self.adv_box(WORLD_MENU_ROI))
            if menu is not None:
                self.log_info("打开大世界菜单")
                self.adv_click_alt(menu)
                self.sleep(1.5)
                continue
            friend_item = self.adv_find_text(self.adv_box(MENU_LIST_ROI), self.lang.friend_remarks.menu_friend)
            if friend_item is not None:
                self.log_info("点击菜单里的「好友」")
                self.click(friend_item, after_sleep=1.2)
                continue
            entry = self.adv_find_one(
                f"{SCENE_TEMPLATE_DIR}/FriendsList1.png", self.adv_box((450, 0, 400, 70))
            ) or self.adv_find_one(f"{SCENE_TEMPLATE_DIR}/FriendsList2.png", self.adv_box((450, 0, 400, 70)))
            if entry is not None:
                self.log_info("进入好友列表")
                self.click(entry, after_sleep=1.2)
                continue
            if not self.safe_back(feature=fL.friend_page, time_out=5):
                break
        return self.adv_in_friend_list() and self.adv_wait_list_loaded()

    def adv_in_friend_list(self):
        return self.adv_find_one(f"{VISIT_TEMPLATE_DIR}/OnFriendList.png", self.adv_box(ON_FRIEND_LIST_ROI)) is not None

    def adv_wait_list_loaded(self, time_out=10):
        """Wait until the list contains identifiable rows."""
        start = self.active_time()
        while self.active_time() - start < time_out:
            if self.adv_scan_rows():
                return True
            self.sleep(0.5)
        return False

    def adv_scan_rows(self):
        """Read the visible friend rows."""
        rows = []
        buttons = self.adv_find(
            f"{VISIT_TEMPLATE_DIR}/EnterButton.png", self.adv_box(ENTER_BUTTON_ROI), threshold=THRESHOLD
        )
        for button in buttons:
            name_box = self.adv_offset_box(button, NAME_OFFSET)
            texts = self.adv_find_text(name_box, TEXT_FRIEND_NAME, threshold=0.55)
            if texts is None:
                continue
            text = str(texts.name).strip()
            key = self.adv_row_key(text)
            if not key:
                continue
            remark_matches = REMARK_TEXT_PATTERN.findall(text)
            rows.append(
                {
                    "text": text,
                    "key": key,
                    "remark": bool(REMARK_PATTERN.search(text)),
                    "remark_text": remark_matches[-1].strip() if remark_matches else "",
                    "enter": button,
                    "name_box": name_box,
                }
            )
        return rows

    @staticmethod
    def adv_row_key(text):
        match = ROW_KEY_PATTERN.search(text)
        return match.group(1).strip() if match else None

    def adv_scroll_list(self):
        """Let the view settle after scrolling."""
        self.scroll_relative(0.5, 0.6, -3)
        self.sleep(0.6)
        self.wait_ui_stable(stable_time=0.4, max_wait=2, refresh_interval=0.3)

    def adv_list_at_bottom(self):
        """Compare the list against its previous snapshot."""
        frame = self.frame
        if frame is None:
            return False
        box = self.adv_box(LIST_REGION_ROI)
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

    def adv_box(self, roi):
        """Scale a region from the reference resolution."""
        x, y, width, height = roi
        return self.box_of_screen_scaled(BASE_WIDTH, BASE_HEIGHT, x, y, width_original=width, height_original=height)

    def adv_scale(self):
        return (self.screen_width or BASE_WIDTH) / BASE_WIDTH

    def adv_offset_box(self, box, offset):
        """Apply reference offsets to a screen box."""
        dx, dy, dw, dh = offset
        scale = self.adv_scale()
        return Box(
            box.x + round(dx * scale),
            box.y + round(dy * scale),
            max(1, box.width + round(dw * scale)),
            max(1, box.height + round(dh * scale)),
            name=box.name,
        )

    def adv_load_template(self, relative_path):
        cache = getattr(self, "_visit_templates", None)
        if cache is None:
            cache = self._visit_templates = {}
        if relative_path not in cache:
            cache[relative_path] = cv2.imread(os.path.join(TEMPLATE_ROOT, relative_path))
        return cache[relative_path]

    def adv_match(self, relative_path, box, threshold=THRESHOLD):
        """Mask green backgrounds and suppress weaker overlapping matches."""
        frame = self.frame
        template = self.adv_load_template(relative_path)
        if frame is None or template is None:
            return []
        scale = self.adv_scale()
        if scale != 1:
            template = cv2.resize(
                template,
                (max(1, round(template.shape[1] * scale)), max(1, round(template.shape[0] * scale))),
                interpolation=cv2.INTER_CUBIC if scale > 1 else cv2.INTER_AREA,
            )
        x0, y0 = max(box.x, 0), max(box.y, 0)
        x1 = min(box.x + box.width, frame.shape[1])
        y1 = min(box.y + box.height, frame.shape[0])
        if x1 - x0 < template.shape[1] or y1 - y0 < template.shape[0]:
            return []
        crop = frame[y0:y1, x0:x1]

        result = None
        mask = self._adv_green_mask(template)
        if mask is not None:
            with contextlib.suppress(cv2.error):
                result = cv2.matchTemplate(crop, template, cv2.TM_CCORR_NORMED, mask=mask)
                result = np.nan_to_num(result, nan=0.0, posinf=0.0, neginf=0.0)
        if result is None:
            result = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)

        ys, xs = np.where(result >= threshold)
        found = []
        if xs.size:
            confidences = result[ys, xs]
            order = np.argsort(-confidences, kind="stable")
            for index in order:
                x, y = int(xs[index]), int(ys[index])
                if any(
                    abs((x + x0) - existing.x) < template.shape[1] * 0.6
                    and abs((y + y0) - existing.y) < template.shape[0] * 0.6
                    for existing in found
                ):
                    continue
                found.append(
                    Box(x + x0, y + y0, template.shape[1], template.shape[0], float(confidences[index]), relative_path)
                )
        return found

    def _adv_green_mask(self, template):
        if self.frame.shape[:2] != (720, 1280):
            return None
        green = cv2.inRange(template, (0, 250, 0), (5, 255, 5))
        return cv2.bitwise_not(green) if cv2.countNonZero(green) else None

    def adv_find(self, relative_path, box, threshold=THRESHOLD):
        return self.adv_match(relative_path, box, threshold)

    def adv_find_one(self, relative_path, box, threshold=THRESHOLD):
        found = self.adv_match(relative_path, box, threshold)
        return found[0] if found else None

    def adv_find_text(self, box, pattern, threshold=0.6):
        results = self.ocr(box=box, match=pattern, threshold=threshold)
        return results[0] if results else None

    def adv_click_alt(self, box):
        """Release Alt even when the click fails."""
        self.send_key_down("alt")
        try:
            self.click(box)
        finally:
            self.send_key_up("alt")
        self.sleep(0.5)

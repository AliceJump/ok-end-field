"""MaaEnd v3.7.0 陌生人分支，按 1280×720 简繁中文资源移植。

依据 MaaEnd/MaaEnd@ea5d455e 的 assets/resource/pipeline/BatchAddFriends、
assets/tasks/BatchAddFriends.json 和 agent/go-service/batchaddfriends。
"""

from __future__ import annotations

import re
from typing import ClassVar

import cv2
import numpy as np
from ok import Box

from src.core.config_migration import _NO_MIGRATION

ADD_ICON_ROI = (650, 0, 90, 60)
PROFILE_MENU_ROI = (2, 50, 434, 639)
PROFILE_READY_ROI = (150, 280, 120, 60)
PROFILE_MORE_ROI = (88, 199, 221, 162)
PROFILE_AUTHORITY_ROI = (335, 304, 34, 22)
PROFILE_REGION_ICON_ROI = (100, 500, 400, 120)
PROFILE_VALLEY_OFFSET = (89, -19, 41, 36)
PROFILE_WULING_OFFSET = (86, -19, 45, 38)
PROFILE_ADD_FRIEND_ROI = (860, 600, 320, 80)
PROFILE_CLOSE_ROI = (1180, 0, 100, 60)
PROFILE_WAR_ECHO_ROI = (292, 102, 336, 123)
LIST_BUTTON_COLUMN_ROI = (992, 10, 284, 706)
TOAST_ROI = (481, 108, 304, 29)
REFRESH_ROI = (1000, 640, 270, 60)
AVATAR_X = 89

TPL_ADD = "batch_add_friends/addFriend.png"
TPL_SELECTED = "batch_add_friends/addFriend2.png"
TPL_LOADING = "batch_add_friends/HighLatencyLoadingOverlay.png"
TPL_AUTHORITY = "batch_add_friends/authorityLevel.png"
TPL_MORE = "batch_add_friends/ProfilePageMoreButton.png"
TPL_VALLEY = "batch_add_friends/valleyIV.png"
TPL_WULING = "batch_add_friends/wuling.png"
TPL_WAR_ECHO = "batch_add_friends/echoesOfWarLustrous.png"
TPL_CLOSE = "batch_add_friends/CloseButtonType5.png"
TPL_WORLD = "scene_manager/WorldMenu.png"


def _existing_range(lower, upper, maximum):
    """旧版只有区间。仅在开关缺失且区间已收窄时，为该任务或账号启用筛选。"""

    def migrate(config, switch):
        if switch not in config and (config.get(lower, 0) != 0 or config.get(upper, maximum) != maximum):
            return True
        return _NO_MIGRATION

    return migrate


def _positive_count(value, default):
    # batchaddfriends.go::parseMaxCount 同时用于 max_count 和 max_attempts。
    try:
        count = int(value)
    except (ValueError, TypeError):
        return default
    return count if count > 0 else default


class BatchAddFriendsProfileMixin:
    CFG_AUTHORITY_LIMIT = "限制权限等级"
    CFG_AUTHORITY_MIN = "权限等级下限"
    CFG_AUTHORITY_MAX = "权限等级上限"
    CFG_VALLEY_LIMIT = "限制四号谷地等级"
    CFG_VALLEY_MIN = "四号谷地等级下限"
    CFG_VALLEY_MAX = "四号谷地等级上限"
    CFG_WULING_LIMIT = "限制武陵等级"
    CFG_WULING_MIN = "武陵等级下限"
    CFG_WULING_MAX = "武陵等级上限"
    CFG_REQUIRE_WAR_ECHO = "要求战争回响增辉"
    CFG_MAX_ATTEMPTS = "最多判定人数"
    PROFILE_LEVEL_FILTERS = (
        (CFG_AUTHORITY_LIMIT, CFG_AUTHORITY_MIN, CFG_AUTHORITY_MAX),
        (CFG_VALLEY_LIMIT, CFG_VALLEY_MIN, CFG_VALLEY_MAX),
        (CFG_WULING_LIMIT, CFG_WULING_MIN, CFG_WULING_MAX),
    )
    config_value_migrations: ClassVar[dict] = {
        CFG_AUTHORITY_LIMIT: _existing_range(CFG_AUTHORITY_MIN, CFG_AUTHORITY_MAX, 60),
        CFG_VALLEY_LIMIT: _existing_range(CFG_VALLEY_MIN, CFG_VALLEY_MAX, 99),
        CFG_WULING_LIMIT: _existing_range(CFG_WULING_MIN, CFG_WULING_MAX, 99),
    }

    def _profile_template(self, roi, template, *, box=False):
        if template not in (TPL_MORE, TPL_WORLD):
            return self.find_template(roi, (template,), threshold=0.7, return_box=box)
        # 两个上游节点使用 green_mask。只在名片分支应用，沿用 MaaFramework 默认方法 5。
        image = self.load_template(template)
        if image is None:
            return None
        region = self._roi(roi)
        crop = self.frame[region.y : region.y + region.height, region.x : region.x + region.width]
        mask = cv2.bitwise_not(cv2.inRange(image, (0, 255, 0), (0, 255, 0)))
        image = self.rescale_template(image)
        h, w = image.shape[:2]
        if h > crop.shape[0] or w > crop.shape[1]:
            return None
        mask = cv2.resize(mask, (w, h), interpolation=cv2.INTER_NEAREST)
        scores = cv2.matchTemplate(crop, image, cv2.TM_CCOEFF_NORMED, mask=mask)
        scores[~np.isfinite(scores)] = -1
        _, score, _, (x, y) = cv2.minMaxLoc(scores)
        if score < 0.7:
            return None
        return region.x + x + w // 2, region.y + y + h // 2

    def _offset_box(self, icon, offset):
        # 图标框已是屏幕坐标，只有偏移和区域尺寸需要换算。
        dx, dy, w, h = offset
        sx, sy = self.screen_width / 1280, self.screen_height / 720
        return Box(icon[0] + round(dx * sx), icon[1] + round(dy * sy), round(w * sx), round(h * sy))

    def _loading(self):
        icon = self._profile_template((0, 0, 1280, 720), TPL_LOADING, box=True)
        if not icon:
            return False
        box = self._offset_box(icon, (-64, 40, 330, 30))
        return bool(self.ocr(box=box, match=self.lang.friend_mixin.network_loading, threshold=0.3))

    def _observe(self, condition):
        # [JumpBack]HighLatencyLoadingOverlayWait 结束后重新识别当前节点。
        return self.wait_until(lambda: not self._loading() and condition(), time_out=20, settle_time=0)

    def _stable(self, seconds, target):
        # MaaFramework ActionHelper::wait_freezes 默认比较命中框，指定 target 时比较指定区域。
        def crop():
            frame = self.next_frame()
            return frame[target.y : target.y + target.height, target.x : target.x + target.width].copy()

        start = self.active_time()
        previous = crop()
        while not self.exit_is_set():
            self.sleep(seconds)
            if self.active_time() - start > 20 or self.exit_is_set():
                return False
            current = crop()
            if not current.size or current.shape != previous.shape:
                return False
            if cv2.matchTemplate(current, previous, cv2.TM_CCOEFF_NORMED)[0, 0] >= 0.95:
                return True
            previous = current
        return False

    def _world_ready(self):
        # ProtosyncMenuButton 和 WorldMenu 是同一个上游图像对象。
        return self._profile_template((1080, 0, 200, 200), TPL_WORLD) or self.find_template(
            (164, 3, 232, 84),
            ("batch_add_friends/RegionalDevelopmentButton.png", "batch_add_friends/RegionalDevelopmentButton1.png"),
            threshold=0.8,
        )

    def _in_menu_list(self):
        lang = self.lang.friend_mixin
        return self._profile_text((220, 460, 280, 220), lang.menu_level) and (
            self._profile_text((420, 620, 450, 100), lang.menu_field)
            or self._profile_text((480, 480, 420, 200), lang.menu_industry)
        )

    def _profile_text(self, roi, pattern, *, threshold=0.3):
        hits = self.ocr(box=self._roi(roi), match=pattern, threshold=threshold)
        return hits[0] if hits else None

    def _add_selected(self):
        return self._profile_template(ADD_ICON_ROI, TPL_SELECTED)

    def _open_profile_world_menu(self, point):
        # SceneMenu.json 的 interval_ms=6000，repeataction/action.go 默认 3 次，每 500ms 检查菜单。
        self.sleep(0.2)
        for _ in range(3):
            if self.exit_is_set():
                return False
            self.send_key_down("alt")
            try:
                self.click(*point, after_sleep=0)
            finally:
                self.send_key_up("alt")
            deadline = self.active_time() + 6
            while (remaining := deadline - self.active_time()) > 0:
                self.sleep(min(0.5, remaining))
                if self.exit_is_set():
                    return False
                self.next_frame()
                if self._in_menu_list():
                    return True
        return False

    def _enter_profile_list(self):
        # Main.json 按顺序尝试选中标签、未选中标签、SceneEnterMenuFriendsAdd。
        if not self._observe(lambda: True):
            return False
        if self._add_selected():
            return True
        tab = self._profile_template(ADD_ICON_ROI, TPL_ADD)
        if tab:
            self.sleep(0.2)
            self.click(*tab, after_sleep=0.2)
            return bool(self._observe(self._add_selected))

        # SceneAnyEnterWorld 由 ok-script 的世界恢复入口承接。
        if not self._world_ready():
            self.ensure_main(time_out=60)
            if not self._observe(self._world_ready):
                return False
        point = self._observe(lambda: self._profile_template((1080, 0, 200, 200), TPL_WORLD))
        if not point or not self._open_profile_world_menu(point):
            return False
        friend = self._observe(
            lambda: self._in_menu_list() and self._profile_text((880, 0, 400, 720), self.lang.friend_mixin.menu_friend)
        )
        if not friend or not self._stable(0.1, self._roi((0, 320, 200, 400))):
            return False
        # scenemanager/action.go::SceneManagerMenuListClickItemAction
        self.sleep(0.2)
        self.click(friend.x + friend.width // 2, friend.y - round(15 * self.screen_height / 720), after_sleep=0)
        if not self._observe(lambda: self._profile_text((0, 0, 230, 60), self.lang.friend_mixin.menu_friend)):
            return False
        tab = self._observe(lambda: self.find_template((620, 0, 200, 120), (TPL_ADD, TPL_SELECTED), threshold=0.8))
        if not tab:
            return False
        self.sleep(0.2)
        self.click(*tab, after_sleep=0)
        title = self._observe(lambda: self._profile_text((0, 0, 280, 60), self.lang.friend_mixin.friends_add_title))
        return bool(title and self._stable(0.1, self._roi((0, 320, 200, 400))) and self._observe(self._add_selected))

    def run_profile(self):
        if not self._enter_profile_list():
            self.log_error(self.tr("未能进入「好友 → 添加好友」页面，已停止"))
            return
        if not self._clear_profile_menu():
            self.log_warning("未能从残留菜单返回添加好友列表，已停止")
            return
        self.add_strangers_by_profile()

    def _profile_menu_item(self):
        return self._profile_text(PROFILE_MENU_ROI, self.lang.friend_mixin.view_profile)

    def _clear_profile_menu(self):
        # ResetMenuProbe → ResetMenuOpen → ResetMenuClose，不消耗次数。
        if not self._profile_menu_item():
            return True
        menu = self._observe(self._profile_menu_item)
        if not menu:
            return False
        self.click_box(menu, after_sleep=0)
        return self._stable(0.15, self._roi((93, 262, 486, 430))) and self.close_profile()

    def _profile_button(self):
        return self._profile_text(PROFILE_ADD_FRIEND_ROI, self.lang.friend_mixin.profile_request)

    def _profile_ready(self):
        return self._profile_template(PROFILE_READY_ROI, TPL_AUTHORITY)

    def _profile_opened(self):
        return self._profile_button() and self._profile_ready()

    def _profile_visible(self):
        return self._profile_ready() or self._profile_template(PROFILE_MORE_ROI, TPL_MORE)

    def _profile_close_target(self, fallback=False):
        # ProfilePage = 权限图标或更多按钮。FallbackClose 另要求申请按钮和更多按钮同时出现。
        if fallback:
            if not (self._profile_button() and self._profile_template(PROFILE_MORE_ROI, TPL_MORE)):
                return None
        elif not self._profile_visible():
            return None
        return self._profile_template(PROFILE_CLOSE_ROI, TPL_CLOSE, box=True)

    def close_profile(self, *, fallback=False, point=None):
        if point is None:
            point = self._observe(lambda: self._profile_close_target(fallback))
        if not point or (not fallback and not self._stable(0.1, Box(*point))):
            return False
        self.click_box(Box(*point), after_sleep=0)
        return bool(self._observe(lambda: not self._profile_visible() and self._add_selected()))

    def _read_number(self, box, *, authority=False):
        # 仅对本项目 OCR 的小字输入放大，仍按上游的原始 ROI 取图。
        hits = self.ocr(
            box=box,
            threshold=0.3,
            frame_processor=lambda crop: cv2.resize(crop, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC),
        )
        for hit in hits:
            text = hit.name.strip()
            match = re.fullmatch(r"\d{1,2}", text) if authority else re.search(r"\d+", text)
            if match:
                return int(match.group())
        return None

    def _read_level_near_icon(self, template, offset):
        icon = self._profile_template(PROFILE_REGION_ICON_ROI, template, box=True)
        return self._read_number(self._offset_box(icon, offset)) if icon else None

    def profile_matches_filters(self):
        # ProfileQualified 的四个独立开关。关闭对应 DirectHit，开启时同帧读取并判断闭区间。
        for switch, low, high in self.PROFILE_LEVEL_FILTERS:
            if not self.config.get(switch, False):
                continue
            if switch == self.CFG_AUTHORITY_LIMIT:
                level = self._read_number(self._roi(PROFILE_AUTHORITY_ROI), authority=True)
            elif switch == self.CFG_VALLEY_LIMIT:
                level = self._read_level_near_icon(TPL_VALLEY, PROFILE_VALLEY_OFFSET)
            else:
                level = self._read_level_near_icon(TPL_WULING, PROFILE_WULING_OFFSET)
            maximum = 60 if switch == self.CFG_AUTHORITY_LIMIT else 99
            if level is None or not int(self.config.get(low, 0)) <= level <= int(self.config.get(high, maximum)):
                return False
        return not self.config.get(self.CFG_REQUIRE_WAR_ECHO, False) or bool(
            self._profile_template(PROFILE_WAR_ECHO_ROI, TPL_WAR_ECHO)
        )

    def _request_status(self):
        if self._profile_text(TOAST_ROI, self.lang.friend_mixin.profile_full, threshold=0.7):
            return "full"
        if self._profile_text(TOAST_ROI, self.lang.friend_mixin.request_sent):
            return "sent"
        return None

    def _profile_decision(self):
        # ProfileCardOpened.next 依次匹配 ProfileQualified、ProfileReject，均未命中才等待下一帧。
        if self.profile_matches_filters():
            return "qualified"
        return self._profile_close_target()

    def _judge_profile(self, center_y):
        # StrangersPickRow → MenuViewProfile → ProfileCardOpened。
        x = round(AVATAR_X * self.screen_width / 1280)
        if not self._stable(0.1, Box(x, center_y, 1, 1)):
            return "reject"
        self.click(x, center_y, after_sleep=0)
        menu = self._observe(self._profile_menu_item)
        if not menu or not self._stable(0.1, menu):
            return "reject"
        self.click_box(menu, after_sleep=0)
        if not self._observe(self._profile_opened):
            # 打开超时后只尝试 ProfileReject，直接回 Scan 会反复选中同一行。
            point = self._profile_close_target()
            if not point:
                return "stop"
            return "reject" if self.close_profile(point=point) else "stop"
        stable = self._stable(0.15, self._roi((39, 52, 601, 633)))
        decision = self._observe(self._profile_decision) if stable else None
        if not decision:
            return "reject" if self.close_profile(fallback=True) else "stop"
        if decision != "qualified":
            return "reject" if self.close_profile(point=decision) else "stop"
        button = self._observe(self._profile_button)
        if not button or not self._stable(0.1, button):
            return "stop"
        self.click_box(button, after_sleep=0)
        # 发出申请后的关闭交给调用方，先记录已收到的发送提示。
        return self._observe(self._request_status) or "unconfirmed"

    def _pick_profile_row(self, rejected):
        # rejectedrows.go::pickNextRowLocked，每次扫描重新排序，只以当前序号判定黑名单。
        hits = self.ocr(
            box=self._roi(LIST_BUTTON_COLUMN_ROI), match=self.lang.friend_mixin.friends_add_title, threshold=0.3
        )
        for index, box in enumerate(sorted(hits, key=lambda b: b.y)):
            if index not in rejected:
                return index, box.y + box.height // 2
        return None

    def _profile_scan(self, rejected):
        row = self._pick_profile_row(rejected)
        if row is not None:
            return "row", row
        refresh = self._profile_text(REFRESH_ROI, self.lang.friend_mixin.profile_refresh, threshold=0.7)
        return ("refresh", refresh) if refresh else None

    def add_strangers_by_profile(self):
        limit = _positive_count(self.config.get(self.CFG_MAX_COUNT), 20)
        budget = _positive_count(self.config.get(self.CFG_MAX_ATTEMPTS), 30)
        added = attempts = empty_batches = 0
        rejected = set()
        while added < limit and attempts < budget and not self.exit_is_set():
            step = self._observe(lambda: self._profile_scan(rejected))
            if not step:
                break
            action, target = step
            if action == "refresh":
                self.sleep(0.2)
                self.click_box(target, after_sleep=0)
                if not self._stable(0.8, target):
                    break
                self.sleep(0.2)
                rejected.clear()
                empty_batches += 1
                if empty_batches > 3:
                    break
                continue
            empty_batches = 0
            index, center = target
            result = self._judge_profile(center)
            if result == "full":
                self.log_info(self.tr("好友列表已满，提前结束"))
                break
            if result == "stop":
                self.log_warning("名片流程未能完成，已停止")
                break
            attempts += 1
            if result == "sent":
                added += 1
                self.log_info(f"已确认好友申请 {added}/{limit}（判定 {attempts} 人）")
            if result in ("sent", "unconfirmed") and not self.close_profile():
                self.log_warning("申请后未能确认已返回添加好友列表，已停止")
                break
            if result != "sent":
                rejected.add(index)
        self.log_info(f"名片筛选结束，共确认 {added} 个好友申请，判定 {attempts} 人")
        return added

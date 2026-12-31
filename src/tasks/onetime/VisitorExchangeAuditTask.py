"""Read-only audit of visitor activity from the visitor record screen."""

from __future__ import annotations

import re
import uuid
from datetime import date
from pathlib import Path

import cv2
from ok import Box, TaskDisabledException

from src.tasks.onetime.ExchangeRemarkFriendsTask import (
    BASE_HEIGHT,
    BASE_WIDTH,
    IDENTITY,
    ExchangeRemarkFriendsTask,
    normalize_ui_text,
    uid_consensus,
)
from src.tasks.onetime.visitor_grid import (
    check_visitor_card_boundaries,
    detect_visitor_rows,
    exchange_icon_match,
    expanded_detail_bottom,
    match_visitor_page_overlap,
    safe_work_rows,
    suspicious_visitor_row_gaps,
    visitor_scrollbar,
)

VISITOR_TITLES = ("访客记录", "訪客記錄", "訪客紀錄")
PROFILE_ACTIONS = ("查看个人名片", "查看個人名片")
REMARK_ACTIONS = ("修改备注", "修改備註")
REMOVE_ACTIONS = ("移除好友", "删除好友", "刪除好友")
EXCHANGE_WORDS = ("情报交流", "情報交流")
EXCHANGE_PHRASES = ("在会客室参与情报交流", "在會客室參與情報交流")


def safe_remark_menu_item(words):
    """Find the exact remark label immediately above the remove-friend label."""
    eligible = [
        b
        for b in words
        if b.confidence >= 0.90 and 182 <= b.x <= 250 and b.x + b.width <= 320 and b.y >= 275 and b.y + b.height <= 445
    ]
    remarks = [b for b in eligible if normalize_ui_text(b.name) in REMARK_ACTIONS]
    removes = [b for b in eligible if normalize_ui_text(b.name) in REMOVE_ACTIONS]
    if len(remarks) != 1 or len(removes) != 1:
        return None
    remark, remove = remarks[0], removes[0]
    if not (
        24 <= remove.y - remark.y <= 45 and remark.y + remark.height + 5 <= remove.y and abs(remark.x - remove.x) <= 12
    ):
        return None
    return remark


def classify_activity(icon_score, texts, aligned_exchange_text=False):
    clue_text = any(any(word in text for word in EXCHANGE_WORDS) for text in texts)
    if icon_score is not None and icon_score >= 0.93:
        return "valid", "exchange_icon"
    if icon_score is not None and icon_score >= 0.80 and aligned_exchange_text and clue_text:
        return "valid", "exchange_icon_and_text"
    if icon_score is not None and icon_score < 0.65 and texts and not clue_text:
        return "invalid", "visible_detail_without_exchange_icon"
    return "unknown", "ambiguous_activity"


def account_observation(counts, seen, activities, tab, result):
    """Count unique visitors while retaining errors in repeated observations."""
    profile = result.get("profile", {})
    uid = profile.get("uid")
    validity = result["validity"]
    if validity == "unknown":
        counts["unknown"] += 1
    if not uid or profile.get("error") or profile.get("identity_matches_list") is not True:
        counts["errors"] += 1
        if validity != "unknown":
            counts["unknown"] += 1
        return "identity_unconfirmed"
    key = (tab, uid)
    if key and key in seen:
        previous = activities.get(key)
        if previous in ("valid", "invalid") and validity in ("valid", "invalid") and previous != validity:
            counts["errors"] += 1
            return "conflicting_duplicate"
        return "duplicate"
    if key:
        seen.add(key)
        activities[key] = validity
    if validity != "unknown":
        counts[validity] += 1
    return "new"


class VisitorTraversalError(RuntimeError):
    """The list position cannot be safely reconciled; stop this traversal."""

    def __init__(self, message, partial_profile=None):
        super().__init__(message)
        self.partial_profile = partial_profile


class VisitorExchangeAuditTask(ExchangeRemarkFriendsTask):
    """Inspect today's and yesterday's visitor activities without editing remarks."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "訪客記錄情報交流核對（唯讀）"
        self.description = "在訪客記錄逐人展開活動，記錄是否參與情報交流；不移動角色、不修改備註。"
        locale = getattr(getattr(self._app, "locale", None), "name", None)
        if callable(locale) and locale() == "zh_CN":
            self.name = "访客记录情报交流核对（只读）"
            self.description = "在访客记录逐人展开活动，记录是否参与情报交流；不移动角色、不修改备注。"
        self.supported_languages = ["zh_CN", "zh_TW"]

    def _in_visitor(self):
        words = self.ocr(box=Box(20, 5, 180, 40), log=False)
        return any(normalize_ui_text(b.name) in VISITOR_TITLES for b in words if b.confidence >= 0.8)

    def _entry_prompt(self):
        words = self.ocr(box=Box(805, 450, 200, 70), log=False)
        text = [normalize_ui_text(b.name) for b in words if b.confidence >= 0.7]
        return any(any(value.endswith(title) for title in VISITOR_TITLES) for value in text) and any(
            value.upper() == "F" for value in text
        )

    def _open_visitor(self):
        self.next_frame()
        if self._in_visitor():
            self._audit("entry", state="already_open")
            return True
        if not self._wait_for(self._entry_prompt, timeout=6):
            self._audit("entry", state="prompt_missing")
            return False
        self._audit("entry", state="press_f")
        self.send_key("f")
        return self._wait_for(self._in_visitor, timeout=10)

    def _guard_visitor(self, tab=None):
        self.next_frame()
        if not self._in_visitor() or (tab is not None and self._selected_tab() != tab):
            raise VisitorTraversalError("訪客視窗或頁籤狀態無法確認，已停止輸入")
        words = self.ocr(box=Box(130, 102, 300, 520), log=False)
        overlays = PROFILE_ACTIONS + REMARK_ACTIONS + REMOVE_ACTIONS
        if any(b.confidence >= 0.85 and normalize_ui_text(b.name) in overlays for b in words):
            raise VisitorTraversalError("訪客視窗有未確認選單，已停止輸入")

    def _return_visitor(self):
        self.next_frame()
        if not self._wait_for(self._in_profile, timeout=3):
            raise VisitorTraversalError("返回前無法確認個人名片狀態")
        self.send_key("esc")
        self.sleep(0.5)
        return self._wait_for(self._in_visitor, timeout=6)

    def _templates(self):
        names = ("arrow_collapsed.png", "arrow_expanded.png", "exchange_icon.png")
        result = [self.adv_load_template(f"visitor_exchange/{name}") for name in names]
        if any(image is None for image in result):
            raise RuntimeError("訪客記錄圖示模板缺失")
        return result

    def _rows(self):
        collapsed, expanded, _ = self._templates()
        return detect_visitor_rows(self.frame, collapsed, expanded)

    def _selected_tab(self):
        if self.frame is None or self.frame.shape[:2] != (720, 1280):
            return None
        gray = cv2.cvtColor(self.frame, cv2.COLOR_BGR2GRAY)
        left = float(gray[55:85, 195:215].mean())
        right = float(gray[55:85, 390:410].mean())
        if left >= 170 and right < 150:
            return "yesterday"
        if right >= 170 and left < 150:
            return "today"
        return None

    def _select_tab(self, tab):
        self._guard_visitor()
        if self._selected_tab() != tab:
            self._audit("select_tab", tab=tab)
            self.click(100 if tab == "yesterday" else 320, 70, after_sleep=1, down_time=0.08)
            self.next_frame()
        return self._selected_tab() == tab

    def _scroll_top(self):
        for attempt in range(12):
            self._guard_visitor(getattr(self, "_active_tab", None))
            bar = visitor_scrollbar(self.frame)
            self._audit("scroll_top", attempt=attempt + 1, scrollbar=bar)
            if bar is None:
                self._audit("scroll_top_unconfirmed", reason="scrollbar_missing")
                return False
            if bar["at_top"]:
                rows = self._rows()
                if rows and 112 <= rows[0]["top"] <= 122:
                    first_y = rows[0]["arrow_y"]
                    self.sleep(0.8)
                    self._guard_visitor(getattr(self, "_active_tab", None))
                    current_bar = visitor_scrollbar(self.frame)
                    current_rows = self._rows()
                    if (
                        current_bar
                        and current_bar["at_top"]
                        and current_rows
                        and abs(current_rows[0]["arrow_y"] - first_y) <= 1
                    ):
                        return True
                else:
                    self.sleep(0.8)
                continue
            self.scroll_relative(0.55, 0.55, 30)
            self.sleep(0.65)
        return False

    def _viewport_signature(self):
        rows = self._rows()
        return [
            (row["arrow_y"], row["state"], self._row_identity(row)["keys"])
            for row in rows
            if row["top"] >= 102 and row["top"] + 39 <= 622
        ]

    @staticmethod
    def _same_geometry(first, second):
        return (
            len(first) >= 2
            and len(first) == len(second)
            and all(abs(a[0] - b[0]) <= 2 and a[1] == b[1] for a, b in zip(first, second, strict=False))
        )

    @classmethod
    def _same_view(cls, first, second):
        return cls._same_geometry(first, second) and all(
            bool(set(a[2]) & set(b[2])) for a, b in zip(first, second, strict=False)
        )

    def _row_identity(self, row):
        top = row["top"]
        roi = Box(134, top + 4, 400, 35)
        normal = self.ocr(box=roi, log=False)
        zoomed = self.ocr(
            box=roi,
            log=False,
            frame_processor=lambda im: cv2.resize(im, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
        )
        samples = []
        keys = []
        labels = []
        for mode, boxes in (("normal", normal), ("zoom2", zoomed)):
            label = "".join(str(b.name).strip() for b in sorted(boxes, key=lambda b: b.x) if b.confidence >= 0.65)
            labels.append(label)
            match = IDENTITY.search(label)
            key = re.sub(r"\s+", "", match.group(1)).replace("＃", "#") if match else None
            if key and key not in keys:
                keys.append(key)
            samples.append({"mode": mode, "text": label, "identity": key})
        if len(keys) > 1:
            keys = []
        times = self.ocr(box=Box(135, top + 60, 285, 25), log=False) if top + 85 <= 622 else []
        return {
            "keys": keys,
            "label": next((value for value in reversed(labels) if value), ""),
            "has_remark": any("(" in value or "（" in value for value in labels),
            "list_ocr_samples": samples,
            "visit_time_text": [b.name for b in times if b.confidence >= 0.65],
        }

    def _find_row(self, keys, expected_state=None):
        if not keys:
            return None
        self._guard_visitor(getattr(self, "_active_tab", None))
        found = []
        for row in self._rows():
            if not row["fully_visible"] or (expected_state and row["state"] != expected_state):
                continue
            identity = self._row_identity(row)
            if set(identity["keys"]) & set(keys):
                found.append((row, identity))
        return found[0] if len(found) == 1 else None

    def _detail(self, row, keys):
        initial_bar = visitor_scrollbar(self.frame)
        may_reveal_bottom = bool(getattr(self, "_bottom_verified", False)) and initial_bar is not None
        if row["state"] == "collapsed":
            located = self._find_row(keys, "collapsed")
            if not located:
                raise VisitorTraversalError("展開前無法確認訪客行")
            row, _ = located
            self._audit("expand", keys=keys, x=row["arrow_x"], y=row["arrow_y"])
            self.click(row["arrow_x"], row["arrow_y"], after_sleep=0.8, down_time=0.08)
        for attempt in range(4):
            located = self._find_row(keys, "expanded")
            if not located:
                return {"validity": "unknown", "reason": "expanded_row_not_found"}, None
            current, _ = located
            rows = self._rows()
            later = [r["top"] for r in rows if r["top"] > current["top"]]
            next_top = min(later) if later else None
            bar = visitor_scrollbar(self.frame)
            bottom = expanded_detail_bottom(self.frame, current["bottom"], next_top, bar)
            if bottom is not None:
                _, _, icon = self._templates()
                icon_match = exchange_icon_match(self.frame, current["bottom"], bottom, icon)
                score = icon_match["score"] if icon_match else None
                detail = self.ocr(box=Box(70, current["bottom"], 800, bottom - current["bottom"]), log=False)
                accepted = [b for b in detail if b.confidence >= 0.65]
                texts = [str(b.name) for b in accepted]
                aligned = bool(
                    icon_match
                    and score is not None
                    and score >= 0.80
                    and any(
                        any(phrase in normalize_ui_text(b.name) for phrase in EXCHANGE_PHRASES)
                        and icon_match["x"] - 8 <= b.x <= icon_match["x"] + 120
                        and b.x + b.width >= icon_match["x"] + 35
                        and abs((b.y + b.height / 2) - (icon_match["y"] + icon.shape[0] / 2)) <= 12
                        for b in accepted
                    )
                )
                validity, reason = classify_activity(score, texts, aligned)
                return {
                    "validity": validity,
                    "reason": reason,
                    "icon_score": score,
                    "icon_match": icon_match,
                    "aligned_exchange_text": aligned,
                    "activity_text": texts,
                    "detail_top": current["bottom"],
                    "detail_bottom": bottom,
                }, current
            if not may_reveal_bottom:
                return {"validity": "unknown", "reason": "detail_not_fully_visible"}, current
            self._audit("detail_scroll", keys=keys, attempt=attempt + 1, scrollbar=bar)
            self._guard_visitor(getattr(self, "_active_tab", None))
            self.scroll_relative(0.55, 0.55, -1)
            self.sleep(0.8)
        return {"validity": "unknown", "reason": "detail_clipped"}, None

    def _collapse(self, keys):
        located = self._find_row(keys, "expanded")
        if not located:
            return False
        row, _ = located
        self._audit("collapse", keys=keys, x=row["arrow_x"], y=row["arrow_y"])
        self.click(row["arrow_x"], row["arrow_y"], after_sleep=0.8, down_time=0.08)
        return self._find_row(keys, "collapsed") is not None

    def _open_editor(self, expected_uid=None):
        # Menu variants place the remark action on different rows. Require both
        # exact labels and their safe vertical relationship before clicking.
        self.next_frame()
        item = safe_remark_menu_item(self.ocr(box=Box(182, 270, 246, 175), log=False))
        if not item:
            if not self._wait_for(self._in_profile, timeout=3):
                return False
            self._audit("profile_menu_click", x=197, y=278)
            self.click(197, 278, name="profile_actions", after_sleep=1.0, down_time=0.08)
            self.next_frame()
            words = self.ocr(box=Box(182, 270, 246, 175), log=False)
            item = safe_remark_menu_item(words)
            if not item:
                self._audit("profile_menu_unavailable", ocr=[str(b.name) for b in words])
                return False
        # The menu obscures the usual profile marker; the UID remains visible
        # immediately above it. Verify the same profile in this menu frame.
        if not expected_uid:
            return False
        uid_samples = []
        for factor in (2, 3, 4):
            uid_words = self.ocr(
                box=Box(295, 241, 87, 25),
                log=False,
                frame_processor=lambda im, n=factor: cv2.resize(im, None, fx=n, fy=n, interpolation=cv2.INTER_CUBIC),
            )
            for word in uid_words:
                match = re.search(r"(?<!\d)(\d{8,12})(?!\d)", str(word.name)) if word.confidence >= 0.8 else None
                uid_samples.append({"scale": factor, "uid": match.group(1) if match else None})
        if uid_consensus(uid_samples) != expected_uid:
            self._audit("remark_menu_uid_unconfirmed", uid_samples=uid_samples)
            return False
        self._audit("remark_menu_found", box=[item.x, item.y, item.width, item.height], uid=expected_uid)
        self.click(item, after_sleep=0.7)
        return self._wait_for(self._in_editor, timeout=4)

    def _profile_identity(self, expected=None):
        identity, uid = super()._profile_identity(expected)
        expected_keys = [expected] if isinstance(expected, str) else list(expected or [])
        if not expected_keys or identity in expected_keys:
            return identity, uid

        def improve_contrast(image):
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            gray = cv2.createCLAHE(clipLimit=3, tileGridSize=(8, 8)).apply(gray)
            gray = cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            return cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR)

        words = self.ocr(box=Box(292, 181, 220, 23), log=False, frame_processor=improve_contrast)
        samples = getattr(self, "_last_identity_samples", [])
        for box in words:
            text = str(box.name).strip()
            match = IDENTITY.search(text) if box.confidence >= 0.80 else None
            key = re.sub(r"\s+", "", match.group(1)).replace("＃", "#") if match else None
            samples.append(
                {"mode": "line_clahe", "text": text, "identity": key, "confidence": round(box.confidence, 3)}
            )
            if key in expected_keys:
                uid = uid or uid_consensus(getattr(self, "_last_uid_samples", []))
                if uid:
                    return key, uid
        return identity, uid

    def _profile_and_remark(self, keys, seen, tab, has_remark):
        located = self._find_row(keys, "collapsed")
        if not located:
            return {"identity": None, "uid": None, "remark": None, "error": "row_not_found"}
        row, _ = located
        self._audit("open_visitor_menu", keys=keys, x=90, y=row["top"] + 48)
        self.click(90, row["top"] + 48, after_sleep=0.6, down_time=0.08)
        self.next_frame()
        if not self._in_visitor() or self._selected_tab() != tab:
            raise VisitorTraversalError("訪客選單所在頁面無法確認，已停止輸入")
        words = self.ocr(box=Box(130, 102, 270, 520), log=False)
        actions = [
            b
            for b in words
            if b.confidence >= 0.8
            and normalize_ui_text(b.name) in PROFILE_ACTIONS
            and 130 <= b.x <= 250
            and b.y >= 102
            and b.y + b.height <= 622
            and abs((b.y + b.height / 2) - (row["top"] + 48)) <= 180
        ]
        if len(actions) != 1:
            self._audit("profile_menu_missing", keys=keys, ocr=[b.name for b in words])
            raise VisitorTraversalError("訪客選單狀態不明，已停止輸入")
        action = actions[0]
        self._audit("open_profile", keys=keys, box=[action.x, action.y, action.width, action.height])
        self.click(action, after_sleep=1)
        if not self._wait_for(self._in_profile, timeout=6):
            raise VisitorTraversalError("無法確認訪客個人名片，已停止輸入")
        identity, uid = self._wait_profile_identity(keys)
        result = {
            "identity": identity,
            "uid": uid,
            "identity_matches_list": identity in keys if identity else None,
            "identity_ocr_samples": getattr(self, "_last_identity_samples", []),
            "uid_ocr_samples": getattr(self, "_last_uid_samples", []),
            "remark": None,
        }
        if not identity or not uid:
            result["error"] = "profile_identity_unrecognized"
        elif identity not in keys:
            result["error"] = "profile_identity_mismatch"
        elif (tab, uid) in seen:
            result["duplicate"] = True
        elif not self._open_editor(uid):
            result["error"] = "remark_menu_unconfirmed"
            raise VisitorTraversalError("備註視窗狀態不明，已停止輸入", result)
        else:
            result["remark"] = self._read_editor({"has_remark": has_remark})
            if result["remark"] is None:
                result["error"] = "remark_unrecognized"
            self.next_frame()
            if not self._in_editor():
                raise VisitorTraversalError("無法確認備註視窗，已停止輸入", result)
            self.send_key("esc")
            self.sleep(0.5)
            if not self._wait_for(self._in_profile, timeout=5):
                raise VisitorTraversalError("無法退出備註視窗，已停止輸入", result)
        if result.get("error"):
            name = f"visitor_profile_uncertain_{uuid.uuid4().hex[:8]}"
            self.screenshot(name)
            result["screenshot_name"] = name
        try:
            if not self._return_visitor():
                raise VisitorTraversalError("無法返回訪客記錄", result)
        except VisitorTraversalError as exc:
            if exc.partial_profile is None:
                exc.partial_profile = result
            raise
        return result

    def _process_visitor(self, row, identity, tab, seen):
        keys = identity["keys"]
        self._audit("visitor_row_start", tab=tab, row=row, **identity)
        if not keys:
            self.screenshot(f"visitor_unrecognized_{uuid.uuid4().hex[:8]}")
            result = {"validity": "unknown", "reason": "list_identity_unrecognized"}
            self._audit("visitor_record", tab=tab, row=row, **identity, **result)
            return result
        activity, current = self._detail(row, keys)
        if activity["validity"] == "unknown":
            name = f"visitor_activity_unknown_{uuid.uuid4().hex[:8]}"
            self.screenshot(name)
            activity["screenshot_name"] = name
        if current is None:
            self._audit(
                "visitor_record",
                tab=tab,
                row=row,
                **identity,
                **activity,
                profile={"identity": None, "uid": None, "remark": None},
            )
            if not self._collapse(keys):
                raise VisitorTraversalError("展開行無法定位，停止避免漏掉其他訪客")
            return activity
        if not self._collapse(keys):
            raise VisitorTraversalError("無法安全收起訪客活動明細")
        try:
            profile = self._profile_and_remark(keys, seen, tab, identity["has_remark"])
        except VisitorTraversalError as exc:
            self._audit(
                "visitor_record",
                tab=tab,
                row=row,
                **identity,
                **activity,
                profile=exc.partial_profile or {"identity": None, "uid": None, "remark": None},
                error=str(exc),
            )
            raise
        self._audit("visitor_record", tab=tab, row=row, **identity, **activity, profile=profile)
        return {**activity, "profile": profile}

    def run(self):
        self._visit_templates = {}
        folder = Path("logs") / "visitor_exchange_audit"
        self._begin_account_log(folder)
        self._audit(
            "run_start", mode="read_only", source="visitor_records", screen=[self.screen_width, self.screen_height]
        )
        try:
            if (self.screen_width, self.screen_height) != (BASE_WIDTH, BASE_HEIGHT):
                raise RuntimeError("訪客記錄路線目前僅支援 1280×720")
            if not self._open_visitor():
                raise RuntimeError("請站在訪客記錄的 F 互動提示處，或先開啟訪客記錄")
            seen = set()
            activities = {}
            counts = {"valid": 0, "invalid": 0, "unknown": 0, "errors": 0}
            completed_tabs = []
            for tab in ("today", "yesterday"):
                self._active_tab = None
                if not self._select_tab(tab):
                    raise RuntimeError(f"無法開啟訪客記錄：{tab}")
                self._active_tab = tab
                if not self._scroll_top():
                    raise RuntimeError(f"無法開啟或定位訪客記錄：{tab}")
                self._audit("tab_start", tab=tab, observed_date=date.today().isoformat(), visit_date=None)
                still_count = 0
                self._bottom_verified = False
                previous_keys = None
                pending_rows = []
                top_anchor = None
                for page in range(100):
                    self._guard_visitor(tab)
                    rows = self._rows()
                    page_bar = visitor_scrollbar(self.frame)
                    self._audit("page", tab=tab, page=page + 1, rows=rows, scrollbar=page_bar)
                    if not rows or page_bar is None:
                        raise RuntimeError(f"未找到訪客記錄行或滾動條：{tab}")
                    boundaries = check_visitor_card_boundaries(self.frame, rows)
                    if boundaries is None or boundaries["mismatches"]:
                        self._audit("coverage_gap", tab=tab, page=page + 1, boundaries=boundaries)
                        counts["errors"] += 1
                        break
                    if page == 0 and (
                        not boundaries["segments"]
                        or boundaries["segments"][0]["kind"] != "complete"
                        or not 112 <= boundaries["segments"][0]["top"] <= 122
                    ):
                        self._audit(
                            "coverage_gap", tab=tab, page=page + 1, reason="top_edge_unconfirmed", boundaries=boundaries
                        )
                        counts["errors"] += 1
                        break
                    gaps = suspicious_visitor_row_gaps(rows)
                    if gaps:
                        self._audit("coverage_gap", tab=tab, page=page + 1, gaps=gaps)
                        counts["errors"] += 1
                        break
                    readable = [
                        (row, self._row_identity(row)) for row in rows if row["top"] >= 102 and row["top"] + 39 <= 622
                    ]
                    visible = [(row, item) for row, item in readable if row["fully_visible"]]
                    candidates = [item["keys"] for _, item in readable]
                    if pending_rows:
                        overlap = match_visitor_page_overlap(pending_rows, candidates)
                        self._audit("deferred_coverage", tab=tab, page=page + 1, result=overlap, pending=pending_rows)
                        if overlap["status"] != "matched":
                            counts["errors"] += 1
                            break
                    if page == 0 and visible:
                        top_anchor = visible[0][1]["keys"]
                    page_keys = {key for _, item in readable for key in item["keys"]}
                    if previous_keys is not None and not (previous_keys & page_keys):
                        self._audit(
                            "coverage_gap",
                            tab=tab,
                            page=page + 1,
                            previous_keys=sorted(previous_keys),
                            current_keys=sorted(page_keys),
                        )
                        counts["errors"] += 1
                        break
                    previous_keys = page_keys
                    # Keep at least one full, unprocessed row below the current
                    # work area so expanding a record cannot skip the next one.
                    if not page_bar["at_bottom"]:
                        self._bottom_verified = False
                        still_count = 0
                    work_rows = safe_work_rows(rows, self._bottom_verified)
                    identities = [(row, item) for row, item in visible if row in work_rows]
                    pending_rows = [item["keys"] for row, item in readable if row not in work_rows]
                    if any(not keys for keys in pending_rows):
                        self._audit(
                            "coverage_gap",
                            tab=tab,
                            page=page + 1,
                            reason="deferred_identity_unreadable",
                            pending=pending_rows,
                        )
                        counts["errors"] += 1
                        break
                    seen_before_page = len(seen)
                    if not identities:
                        raise RuntimeError(f"沒有可安全展開的訪客行：{tab}")
                    for initial_row, identity in identities:
                        try:
                            located = self._find_row(identity["keys"]) if identity["keys"] else None
                            if not located:
                                screenshot_name = f"visitor_row_unknown_{uuid.uuid4().hex[:8]}"
                                self.screenshot(screenshot_name)
                                self._audit(
                                    "visitor_skipped",
                                    tab=tab,
                                    row=initial_row,
                                    **identity,
                                    reason="row_not_uniquely_located",
                                    screenshot_name=screenshot_name,
                                )
                                counts["unknown"] += 1
                                continue
                            row, fresh_identity = located
                            result = self._process_visitor(row, fresh_identity, tab, seen)
                            observation = account_observation(counts, seen, activities, tab, result)
                            if observation == "conflicting_duplicate":
                                self._audit(
                                    "visitor_conflict",
                                    tab=tab,
                                    row=row,
                                    **fresh_identity,
                                    profile=result.get("profile"),
                                    validity=result["validity"],
                                )
                        except (TaskDisabledException, VisitorTraversalError):
                            raise
                        except Exception as exc:
                            counts["errors"] += 1
                            screenshot_name = f"visitor_error_{uuid.uuid4().hex[:8]}"
                            self.screenshot(screenshot_name)
                            self._audit(
                                "visitor_error",
                                tab=tab,
                                row=initial_row,
                                error=str(exc),
                                screenshot_name=screenshot_name,
                            )
                            raise VisitorTraversalError("遇到未預期狀態，已停止輸入") from exc
                    self._guard_visitor(tab)
                    bar = visitor_scrollbar(self.frame)
                    self._audit("page_end", tab=tab, page=page + 1, scrollbar=bar)
                    if bar is None:
                        raise VisitorTraversalError("滾動條狀態不明，已停止輸入")
                    # The handle can touch the footer before the list has reached
                    # its end. Confirm with two actual down-scrolls and stable row
                    # identities/positions, retaining all deferred rows meanwhile.
                    if len(seen) > seen_before_page:
                        still_count = 0
                    before = self._viewport_signature()
                    self._guard_visitor(tab)
                    self.scroll_relative(0.55, 0.55, -1)
                    self.sleep(1.2)
                    self._guard_visitor(tab)
                    after = self._viewport_signature()
                    after_boundaries = check_visitor_card_boundaries(self.frame, self._rows())
                    if after_boundaries is None or after_boundaries["mismatches"]:
                        self._audit("coverage_gap", tab=tab, page=page + 1, boundaries=after_boundaries)
                        counts["errors"] += 1
                        break
                    stationary = self._same_view(before, after)
                    next_bar = visitor_scrollbar(self.frame)
                    self._audit(
                        "scroll",
                        tab=tab,
                        page=page + 1,
                        stationary=stationary,
                        before=before,
                        after=after,
                        scrollbar=next_bar,
                    )
                    if not stationary:
                        if self._same_geometry(before, after):
                            self._audit("tab_end_unconfirmed", tab=tab, reason="stationary_identity_unconfirmed")
                            counts["errors"] += 1
                            break
                        still_count = 0
                        self._bottom_verified = False
                        continue
                    still_count += 1
                    if not (next_bar and next_bar["at_bottom"]):
                        if still_count >= 2:
                            self._audit("tab_end_unconfirmed", tab=tab, reason="scroll_did_not_move")
                            counts["errors"] += 1
                            break
                        continue
                    if still_count < 2:
                        continue
                    if not self._bottom_verified:
                        self._bottom_verified = True
                        self._audit("bottom_verified", tab=tab, page=page + 1)
                        continue
                    bottom_segments = after_boundaries["segments"]
                    bottom_clipped = bool(
                        bottom_segments
                        and bottom_segments[-1]["kind"] == "clipped"
                        and bottom_segments[-1]["bottom"] >= 620
                    )
                    if pending_rows or bottom_clipped:
                        self._audit(
                            "tab_end_unconfirmed",
                            tab=tab,
                            reason="bottom_row_clipped",
                            pending=pending_rows,
                            boundaries=after_boundaries,
                        )
                        counts["errors"] += 1
                        break
                    if len(seen) != seen_before_page:
                        continue
                    if not top_anchor or not self._scroll_top():
                        self._audit("tab_end_unconfirmed", tab=tab, reason="top_recheck_failed")
                        counts["errors"] += 1
                        break
                    self._guard_visitor(tab)
                    top_rows = [r for r in self._rows() if r["fully_visible"]]
                    current_top = self._row_identity(top_rows[0])["keys"] if top_rows else []
                    if not set(top_anchor) & set(current_top):
                        self._audit(
                            "tab_end_unconfirmed",
                            tab=tab,
                            reason="top_changed",
                            initial=top_anchor,
                            current=current_top,
                        )
                        counts["errors"] += 1
                        break
                    completed_tabs.append(tab)
                    break
                else:
                    self._audit("tab_end_unconfirmed", tab=tab, reason="page_limit")
            complete = len(completed_tabs) == 2 and counts["unknown"] == 0 and counts["errors"] == 0
            self._audit("run_finished", completed_tabs=completed_tabs, counts=counts, complete=complete)
            self.log_info(f"訪客記錄唯讀核對：{counts}；完整={complete}；記錄 {self._audit_path}")
            if not complete:
                raise VisitorTraversalError(f"訪客記錄尚有未確認項目，請查看記錄 {self._audit_path}")
        except TaskDisabledException:
            self._audit("run_cancelled")
            raise
        except Exception as exc:
            screenshot_name = f"visitor_run_error_{uuid.uuid4().hex[:8]}"
            try:
                self.screenshot(screenshot_name)
            except Exception:
                screenshot_name = None
            self._audit("run_error", error=str(exc), screenshot_name=screenshot_name)
            raise

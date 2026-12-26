"""Inspect the current exchange roster and read friend remarks."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import ClassVar

import cv2
from ok import Box, TaskDisabledException
from qfluentwidgets import FluentIcon

from src.data.FeatureList import FeatureList as fL
from src.tasks.onetime.BatchRemarkFriendsTask import BatchRemarkFriendsTask
from src.tasks.onetime.BoatHarvestTask import BoatHarvestTask
from src.tasks.onetime.exchange_grid import detect_exchange_grid, scrollbar_at_bottom

BASE_WIDTH = 1280
BASE_HEIGHT = 720
TEMPLATE_DIR = "exchange_remark"
PROFILE_TEMPLATE = "exchange_remark/authorityLevel.png"
IDENTITY = re.compile(r"([^()（）\[\]【】]*[#＃]\s*\d{3,6})")
UID = re.compile(r"(?<!\d)(\d{8,12})(?!\d)")
UI_MARKER_TEXT = {
    "progress_title": ("交流进展", "交流進展"),
    "details_button": ("查看详情", "查看詳情"),
    "remark_action": ("修改备注", "修改備註"),
    "editor_title": ("请输入好友的备注名", "請輸入好友的備註名"),
    "editor_placeholder": ("请输入好友的备注名", "請輸入好友的備註名"),
}


def normalize_ui_text(text):
    return re.sub(r"[\s/：:，,。.!！?？]", "", str(text))


def choose_remark(current, add_text, update_text):
    """Select a remark for a preview."""
    current = (current or "").strip()
    add_text = (add_text or "").strip()
    update_text = (update_text or "").strip()
    if not current:
        return add_text
    if current in (add_text, update_text):
        return ""
    return update_text


def uid_consensus(samples):
    """Require repeated UID readings to agree."""
    by_scale = {}
    for sample in samples:
        if sample.get("uid"):
            by_scale.setdefault(sample.get("scale"), set()).add(sample["uid"])
    votes = Counter(next(iter(values)) for values in by_scale.values() if len(values) == 1)
    ranked = votes.most_common()
    if not ranked or ranked[0][1] < 2 or (len(ranked) > 1 and ranked[0][1] == ranked[1][1]):
        return None
    return ranked[0][0]


def parse_exchange_rows(boxes, frame_width=BASE_WIDTH):
    """Group OCR boxes into exchange cards."""
    scale = frame_width / BASE_WIDTH
    if scale <= 0:
        return []
    groups = []
    for box in sorted(boxes or (), key=lambda b: (b.y, b.x)):
        x, y = box.x / scale, box.y / scale
        if not 198 <= y < 490:
            continue
        col = 0 if 395 <= x < 635 else 1 if 710 <= x < 950 else None
        if col is None:
            continue
        text = str(getattr(box, "name", "") or "").strip()
        if not text:
            continue
        group = next((g for g in groups if g["col"] == col and abs(g["y"] - y) <= 10), None)
        if group is None:
            group = {"col": col, "y": y, "parts": []}
            groups.append(group)
        if not any(abs(px - x) <= 2 and value == text for px, value in group["parts"]):
            group["parts"].append((x, text))

    rows = []
    seen = set()
    for group in sorted(groups, key=lambda g: (g["y"], g["col"])):
        label = "".join(text for _, text in sorted(group["parts"]))
        match = IDENTITY.search(label)
        if not match:
            continue
        key = re.sub(r"\s+", "", match.group(1)).replace("＃", "#")
        if not key or key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "key": key,
                "label": label,
                "x": round((370 if group["col"] == 0 else 684) * scale),
                "y": round((group["y"] + 22) * scale),
                "has_remark": "(" in label or "（" in label,
            }
        )
    return rows


class ExchangeRemarkFriendsTask(BatchRemarkFriendsTask):
    """Read the current participant list without changing friend data."""

    CFG_REMARK_ADD = "未有備註時寫入"
    CFG_REMARK_UPDATE = "已有備註時改為"
    CFG_MAX_COUNT = "最多處理人數"
    CFG_CLUE_ONLY = "_unused_clue_filter"
    CFG_DIAGNOSE = "_unused_diagnose"
    config_key_migrations: ClassVar[dict[str, str]] = {}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "情報交流參與者備註（唯讀驗證）"
        self.icon = FluentIcon.PEOPLE
        # Reuse the parent task's existing group so the current workspace displays it.
        self.group_icon = FluentIcon.CALENDAR
        self.description = "逐位打開本次情報交流參與者的備註並記錄結果；不輸入、不保存、不移除好友。"
        locale = getattr(getattr(self._app, "locale", None), "name", None)
        if callable(locale) and locale() == "zh_CN":
            self.name = "情报交流参与者备注（只读验证）"
            self.description = "逐位打开本次情报交流参与者的备注并记录结果；不输入、不保存、不移除好友。"
        self.supported_languages = ["zh_CN", "zh_TW"]
        self.default_config.clear()
        self.config_description.clear()
        self.config_type.clear()

    def _match_ui(self, relative_path, roi, threshold=0.92):
        """Match a UI element in a bounded region."""
        template = self.adv_load_template(relative_path)
        frame = self.frame
        if template is None or frame is None:
            return None
        scale = self.screen_width / BASE_WIDTH
        if scale != 1:
            template = cv2.resize(
                template, (max(1, round(template.shape[1] * scale)), max(1, round(template.shape[0] * scale)))
            )
        box = self.adv_box(roi)
        x1, y1 = max(0, box.x), max(0, box.y)
        x2, y2 = min(frame.shape[1], box.x + box.width), min(frame.shape[0], box.y + box.height)
        crop = frame[y1:y2, x1:x2]
        if crop.shape[0] < template.shape[0] or crop.shape[1] < template.shape[1]:
            return None
        result = cv2.matchTemplate(crop, template, cv2.TM_CCOEFF_NORMED)
        _, confidence, _, loc = cv2.minMaxLoc(result)
        if confidence < threshold:
            return None
        return Box(x1 + loc[0], y1 + loc[1], template.shape[1], template.shape[0], confidence, relative_path)

    def _marker(self, name, roi, threshold=0.92):
        matched = self._match_ui(f"{TEMPLATE_DIR}/{name}.png", roi, threshold)
        if matched:
            return matched
        expected = UI_MARKER_TEXT.get(name)
        if not expected:
            return None
        # The stored images are from the simplified UI. Recognize either Chinese
        # script in the same bounded area when the image itself does not match.
        words = [b for b in self.ocr(box=self.adv_box(roi), log=False) if b.confidence >= 0.8]
        words.sort(key=lambda b: b.x)
        for start, word in enumerate(words):
            parts = [word]
            for candidate in words[start : start + 4]:
                if candidate is not word:
                    previous = parts[-1]
                    if abs(candidate.y - word.y) > 8 or not 0 <= candidate.x - (previous.x + previous.width) <= 12:
                        break
                    parts.append(candidate)
                text = normalize_ui_text("".join(str(part.name) for part in parts))
                if name == "progress_title":
                    text = re.sub(r"^[1lI|]+", "", text)
                if text in expected:
                    left = min(part.x for part in parts)
                    top = min(part.y for part in parts)
                    right = max(part.x + part.width for part in parts)
                    bottom = max(part.y + part.height for part in parts)
                    return Box(left, top, right - left, bottom - top, min(part.confidence for part in parts), text)
        return None

    def _in_exchange(self):
        return self._marker("progress_title", (155, 104, 145, 56)) is not None

    def _in_profile(self):
        return self._match_ui(PROFILE_TEMPLATE, (150, 280, 120, 60), 0.90) is not None

    def _in_editor(self):
        return self._marker("editor_title", (480, 280, 320, 50)) is not None

    def _wait_for(self, condition, timeout=5):
        return bool(self.wait_until(condition, time_out=timeout, raise_if_not_found=False))

    def _open_exchange(self):
        self.next_frame()
        if self._in_exchange():
            return True
        boat = self.get_task_by_class(BoatHarvestTask)
        if not boat.enter_home_room_list():
            self.log_error("無法進入帝江號房間總覽")
            return False
        room_box = self.box_of_screen(0.1, 561 / 861, 0.9, 0.9)
        if not self.wait_click_feature(
            feature=fL.exchange_room, time_out=6, box=room_box, raise_if_not_found=False, after_sleep=1
        ):
            self.log_error("找不到會客室入口")
            return False
        if not self._wait_for(lambda: self._marker("details_button", (770, 510, 254, 110)), timeout=6):
            self.log_error("沒有找到本次情報交流的詳情入口")
            return False
        button = self._marker("details_button", (770, 510, 254, 110))
        self.click(button, after_sleep=1)
        if not self._wait_for(self._in_exchange, timeout=6):
            self.log_error("沒有進入交流參與者名單")
            return False
        return True

    def _read_count(self):
        boxes = self.ocr(box=self.adv_box((515, 165, 250, 38)), log=False)
        for box in boxes:
            match = re.search(r"[（(](\d+)[）)]", box.name)
            if match:
                return int(match.group(1))
        return None

    def _visible_rows(self):
        cards = detect_exchange_grid(self.frame)
        rows = []
        for card in cards:
            x1, y1, x2, y2 = (card[k] for k in ("x1", "y1", "x2", "y2"))
            scale = self.screen_width / BASE_WIDTH
            text_x = x1 + round(65 * scale)
            text_height = min(y2 - y1, round(38 * scale))
            ocr_box = Box(text_x, y1, max(1, x2 - text_x), max(1, text_height))
            words = self.ocr(box=ocr_box, log=False)
            zoomed = self.ocr(
                box=ocr_box,
                log=False,
                frame_processor=lambda im: cv2.resize(im, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC),
            )
            # frame_processor scales after the framework's coordinate mapping;
            # convert the resulting boxes back before associating them with cards.
            zoom_words = [
                Box(
                    ocr_box.x + round((b.x - ocr_box.x) / 2),
                    ocr_box.y + round((b.y - ocr_box.y) / 2),
                    max(1, round(b.width / 2)),
                    max(1, round(b.height / 2)),
                    b.confidence,
                    b.name,
                )
                for b in zoomed
            ]
            normal_rows = parse_exchange_rows(words, self.screen_width)
            zoom_rows = parse_exchange_rows(zoom_words, self.screen_width)
            candidates = [r for group in (zoom_rows, normal_rows) if len(group) == 1 for r in group]
            row = (
                dict(candidates[0])
                if candidates
                else {
                    "key": "",
                    "label": "".join(str(b.name) for b in words),
                    "has_remark": False,
                }
            )
            row["candidate_keys"] = list(dict.fromkeys(r["key"] for r in candidates if r["key"]))
            row["list_ocr_samples"] = [
                {"mode": "normal", "texts": [str(b.name) for b in words]},
                {"mode": "zoom2", "texts": [str(b.name) for b in zoomed]},
            ]
            row["x"] = x1 + round(40 * scale)
            row["y"] = min(y2 - round(8 * scale), y1 + round(36 * scale))
            row["card"] = card
            row["ocr_status"] = "ok" if candidates else "unrecognized"
            rows.append(row)
        return rows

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

    @staticmethod
    def _owner_fields(uid):
        return {"account_tail": uid[-4:], "account_key": hashlib.sha256(uid.encode("ascii")).hexdigest()}

    def _begin_account_log(self, folder):
        self._owner = None
        self._audit_path = None
        self._owner = self._owner_fields(self._owner_uid())
        directory = folder / self._owner["account_tail"] / self._owner["account_key"]
        directory.mkdir(parents=True, exist_ok=True)
        self._audit_path = (
            directory / f"{self._owner['account_tail']}_{datetime.now():%Y%m%d_%H%M%S}_{uuid.uuid4().hex[:8]}.jsonl"
        )

    def _check_owner(self):
        if self._owner_fields(self._owner_uid()) != self._owner:
            raise RuntimeError("當前帳號已變更，停止處理")

    def _audit(self, event, **fields):
        entry = {**self._owner, "time": datetime.now().isoformat(timespec="milliseconds"), "event": event, **fields}
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        with self._audit_path.open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
            stream.flush()
        self.log_info(f"交流驗證 {line}")

    def _profile_identity(self, expected=None):
        """Read profile identity and UID samples."""
        color = self.ocr(
            box=self.adv_box((282, 151, 218, 123)),
            log=False,
            frame_processor=lambda im: cv2.resize(im, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC),
        )

        def threshold_name(image, value=100):
            gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
            enlarged = cv2.resize(gray, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC)
            binary = cv2.threshold(enlarged, value, 255, cv2.THRESH_BINARY)[1]
            return cv2.cvtColor(binary, cv2.COLOR_GRAY2BGR)

        identity_samples = []

        def add_name_samples(mode, boxes):
            for box in boxes:
                text = str(box.name).strip()
                match = IDENTITY.search(text) if box.confidence >= 0.75 else None
                if match:
                    identity_samples.append(
                        {
                            "mode": mode,
                            "text": text,
                            "identity": re.sub(r"\s+", "", match.group(1)).replace("＃", "#"),
                            "confidence": round(box.confidence, 3),
                        }
                    )

        add_name_samples("color", color)
        binary = self.ocr(box=self.adv_box((292, 154, 220, 52)), log=False, frame_processor=threshold_name)
        add_name_samples("binary100", binary)
        expected_keys = [expected] if isinstance(expected, str) else list(expected or [])
        if expected_keys and not any(sample["identity"] in expected_keys for sample in identity_samples):
            binary120 = self.ocr(
                box=self.adv_box((292, 154, 220, 52)), log=False, frame_processor=lambda im: threshold_name(im, 120)
            )
            add_name_samples("binary120", binary120)
        self._last_identity_samples = identity_samples
        identities = [sample["identity"] for sample in identity_samples]
        identity = next((key for key in expected_keys if key in identities), identities[0] if identities else None)

        # UID has its own fixed 720P region. Multiple enlargement factors prevent
        # a missed leading digit from producing a false second participant.
        samples = []
        for factor in (2, 3, 4):
            uid_boxes = self.ocr(
                box=self.adv_box((295, 241, 87, 25)),
                log=False,
                frame_processor=lambda im, n=factor: cv2.resize(im, None, fx=n, fy=n, interpolation=cv2.INTER_CUBIC),
            )
            for box in uid_boxes:
                text = str(box.name).strip()
                match = UID.search(text) if box.confidence >= 0.8 else None
                samples.append(
                    {
                        "scale": factor,
                        "text": text,
                        "confidence": round(box.confidence, 3),
                        "uid": match.group(1) if match else None,
                    }
                )
        self._last_uid_samples = samples
        uid = uid_consensus(samples)
        if not identity or uid is None:
            return None, None
        return identity, uid

    def _wait_profile_identity(self, expected=None):
        # The profile marker can appear before its small identity text finishes
        # rendering. Refresh and retry rather than trusting an animation frame.
        expected_keys = [expected] if isinstance(expected, str) else list(expected or [])
        last = (None, None)
        for _ in range(4):
            self.next_frame()
            identity, uid = self._profile_identity(expected_keys)
            if identity and uid:
                last = (identity, uid)
                if not expected_keys or identity in expected_keys:
                    return last
            self.sleep(0.6)
        return last

    def _open_editor(self):
        # Only the proven remark row can be clicked; the next row removes a friend.
        for attempt in range(4):
            self.next_frame()
            item = self._marker("remark_action", (182, 338, 245, 34), 0.95)
            if item:
                safe_top = round(338 * self.screen_height / BASE_HEIGHT)
                safe_bottom = round(372 * self.screen_height / BASE_HEIGHT)
                if item.y < safe_top or item.y + item.height > safe_bottom:
                    self._audit("remark_menu_outside_safe_row", box=[item.x, item.y, item.width, item.height])
                    return False
                self._audit("remark_menu_found", attempt=attempt + 1, box=[item.x, item.y, item.width, item.height])
                self.click(item, after_sleep=0.7)
                return self._wait_for(self._in_editor, timeout=4)
            if attempt == 3 or not self._in_profile():
                self._audit("profile_menu_unavailable", attempt=attempt + 1)
                return False
            # In the verified 720P profile layout the three-dot button is fixed;
            # scaling preserves the same position at other 16:9 resolutions.
            x = round(197 * self.screen_width / BASE_WIDTH)
            y = round(278 * self.screen_height / BASE_HEIGHT)
            self._audit("profile_menu_click", attempt=attempt + 1, x=x, y=y)
            self.click(x, y, name="profile_actions", after_sleep=1.0, down_time=0.08)
        return False

    def _read_editor(self, row):
        if self._marker("editor_placeholder", (500, 345, 280, 50), 0.95):
            return "" if not row["has_remark"] else None
        boxes = self.ocr(
            box=self.adv_box((420, 345, 440, 46)),
            log=False,
            frame_processor=lambda im: cv2.resize(im, None, fx=3, fy=3, interpolation=cv2.INTER_CUBIC),
        )
        values = [str(b.name).strip() for b in boxes if b.confidence >= 0.8 and str(b.name).strip()]
        if len(values) == 1 and normalize_ui_text(values[0]) in UI_MARKER_TEXT["editor_placeholder"]:
            return "" if not row["has_remark"] else None
        return values[0] if len(values) == 1 else None

    def _return_to_exchange(self):
        self.send_key("esc")
        self.sleep(0.6)
        return self._wait_for(self._in_exchange, timeout=4)

    def _recover_to_exchange(self):
        for _ in range(3):
            self.next_frame()
            if self._in_exchange():
                return True
            self.send_key("esc")
            self.sleep(0.7)
        self.next_frame()
        return self._in_exchange()

    def _process_row(self, row, seen_uids):
        """Inspect one participant and return to the roster."""
        candidates = row.get("candidate_keys") or ([row["key"]] if row["key"] else [])
        self._audit(
            "row_start",
            page=row.get("page"),
            index=row.get("index"),
            label=row["label"],
            list_identity=row["key"],
            list_candidates=candidates,
            list_ocr_samples=row.get("list_ocr_samples", []),
            ocr_status=row["ocr_status"],
            card=row["card"],
            click=[row["x"], row["y"]],
        )
        self.click(row["x"], row["y"], after_sleep=1.0)
        if not self._wait_for(self._in_profile, timeout=5):
            raise RuntimeError("未能確認好友名片")
        identity, uid = self._wait_profile_identity(candidates)
        matches_list = (identity in candidates) if identity and candidates else None
        self._audit(
            "profile",
            list_identity=row["key"],
            list_candidates=candidates,
            identity=identity,
            uid=uid,
            matches_list=matches_list,
            identity_ocr_samples=getattr(self, "_last_identity_samples", []),
            uid_ocr_samples=getattr(self, "_last_uid_samples", []),
        )
        if not identity or not uid:
            raise RuntimeError("名片身份辨識不完整")
        if uid in seen_uids:
            self._audit("duplicate", identity=identity, uid=uid)
            if not self._return_to_exchange():
                raise RuntimeError("無法返回交流名單")
            return uid, "duplicate"
        if not self._open_editor():
            raise RuntimeError("未能安全定位修改備註入口")
        current = self._read_editor(row)
        self._audit(
            "remark_read",
            identity=identity,
            uid=uid,
            remark=current,
            result="ok" if current is not None else "unrecognized",
        )
        self.send_key("esc")
        self.sleep(0.5)
        if not self._wait_for(self._in_profile, timeout=4) or not self._return_to_exchange():
            raise RuntimeError("無法退出備註視窗並返回名單")
        result = "unrecognized" if current is None else "identity_mismatch" if matches_list is False else "ok"
        self._audit("row_finished", identity=identity, uid=uid, result=result, mode="read_only")
        return uid, result

    def run(self):
        self._visit_templates = {}
        audit_dir = Path("logs") / "exchange_remark_audit"
        self._begin_account_log(audit_dir)
        self._audit("run_start", mode="read_only", screen=[self.screen_width, self.screen_height])
        try:
            if not self._open_exchange():
                raise RuntimeError("無法進入本次情報交流名單")
            self.scroll_relative(0.55, 0.55, 10)
            self.sleep(0.7)
            self.next_frame()
            expected = self._read_count()
            seen_uids = set()
            failures = 0
            no_movement = 0
            end_reason = None
            for page in range(10):
                self.next_frame()
                rows = self._visible_rows()
                self._audit("page_detected", page=page + 1, count=len(rows), cards=[r["card"] for r in rows])
                if not rows:
                    raise RuntimeError("未能辨識名單卡片邊線")
                for index, row in enumerate(rows, 1):
                    row["page"], row["index"] = page + 1, index
                    try:
                        # The list OCR name is not a stable deduplication key;
                        # open the profile and deduplicate only by confirmed UID.
                        uid, result = self._process_row(row, seen_uids)
                        if uid:
                            seen_uids.add(uid)
                        if result in ("unrecognized", "identity_mismatch"):
                            failures += 1
                    except TaskDisabledException:
                        raise
                    except Exception as exc:
                        failures += 1
                        screenshot_name = f"exchange_audit_page{page + 1}_row{index}"
                        self.screenshot(screenshot_name)
                        self._audit(
                            "row_error",
                            page=page + 1,
                            index=index,
                            label=row["label"],
                            error=str(exc),
                            screenshot_name=screenshot_name,
                        )
                        if not self._recover_to_exchange():
                            raise RuntimeError("出錯後無法返回交流名單") from exc
                self.next_frame()
                bottom = scrollbar_at_bottom(self.frame)
                self._audit("scrollbar_status", page=page + 1, at_bottom=bottom)
                if bottom is True:
                    end_reason = "scrollbar_bottom"
                    break
                if bottom is None and expected is not None and len(seen_uids) == expected:
                    end_reason = "all_visible_no_scrollbar"
                    break
                before = self.frame.copy()
                # Keep an overlap between pages; a three-notch scroll can skip a row.
                self.scroll_relative(0.55, 0.55, -1)
                self.sleep(0.8)
                self.next_frame()
                region = self.adv_box((330, 200, 620, 320))
                old = before[region.y : region.y + region.height, region.x : region.x + region.width]
                new = self.frame[region.y : region.y + region.height, region.x : region.x + region.width]
                delta = float(cv2.absdiff(old, new).mean()) if old.shape == new.shape else None
                self._audit("scroll", page=page + 1, mean_difference=delta, at_bottom=scrollbar_at_bottom(self.frame))
                no_movement = no_movement + 1 if delta is not None and delta < 1.0 else 0
                if no_movement >= 2:
                    raise RuntimeError("滾動兩次未移動，且未確認已到底")
            else:
                raise RuntimeError("名單翻頁次數過多")
            self.next_frame()
            final_count = self._read_count()
            complete = (
                expected is not None
                and expected == final_count == len(seen_uids)
                and failures == 0
                and end_reason is not None
            )
            self._audit(
                "run_finished",
                expected_start=expected,
                expected_final=final_count,
                identified=len(seen_uids),
                failures=failures,
                end_reason=end_reason,
                complete=complete,
            )
            status = "完成" if complete else "未完整"
            self.log_info(
                f"唯讀驗證{status}：名單 {expected}→{final_count} 人，辨識 {len(seen_uids)} 人，異常 {failures} 項；記錄 {self._audit_path}"
            )
        except TaskDisabledException:
            self._audit("run_cancelled")
            raise
        except Exception as exc:
            self._audit("run_error", error=str(exc))
            raise

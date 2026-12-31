"""Write remarks directly from validated visitor exchange records at 720P."""

from __future__ import annotations

import json
import re
import uuid
from datetime import date
from pathlib import Path

import cv2
from ok import Box, TaskDisabledException

from src.tasks.onetime.ExchangeRemarkFriendsTask import BASE_HEIGHT, BASE_WIDTH, normalize_ui_text, uid_consensus
from src.tasks.onetime.remark_values import remark_values, skip_remark
from src.tasks.onetime.visitor_grid import (
    check_visitor_card_boundaries,
    detect_disconnected_visitor_rows,
    match_visitor_page_overlap,
    safe_work_rows,
    unexplained_visitor_row_gaps,
    visitor_scrollbar,
)
from src.tasks.onetime.visitor_route import VisitorRoute
from src.tasks.onetime.VisitorExchangeAuditTask import (
    EXCHANGE_PHRASES,
    PROFILE_ACTIONS,
    VisitorExchangeAuditTask,
    VisitorTraversalError,
    account_observation,
    safe_remark_menu_item,
)


def exchange_confirmed(activity):
    score = activity.get("icon_score")
    return (
        activity.get("validity") == "valid"
        and isinstance(score, (float, int))
        and 0.80 <= score <= 1
        and activity.get("aligned_exchange_text") is True
        and any(
            phrase in normalize_ui_text(text)
            for text in activity.get("activity_text", [])
            for phrase in EXCHANGE_PHRASES
        )
    )


class VisitorExchangeRemarkTask(VisitorRoute, VisitorExchangeAuditTask):
    """Process each visitor in place; never search the friends list."""

    CFG_TODAY_ONLY = "只处理今日"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "訪客記錄情報交流備註（寫入）"
        self.description = "逐行核對訪客情報交流，確認身份後寫入備註。備註文字使用批量備註任務配置。"
        self.default_config[self.CFG_TODAY_ONLY] = True
        self.config_description[self.CFG_TODAY_ONLY] = "開啟後只處理今日訪客；關閉後會處理今日和昨日。"
        locale = getattr(getattr(self._app, "locale", None), "name", None)
        if callable(locale) and locale() == "zh_CN":
            self.name = "访客记录情报交流备注（写入）"
            self.description = "逐行核对访客情报交流，确认身份后写入备注。备注使用批量备注任务配置。"
            self.config_description[self.CFG_TODAY_ONLY] = "开启后只处理今日访客；关闭后会处理今日和昨日。"
        self.supported_languages = ["zh_CN", "zh_TW"]

    def _selected_tabs(self):
        config = getattr(self, "config", None)
        today_only = config.get(self.CFG_TODAY_ONLY, True) if config is not None else True
        return ("today",) if today_only else ("today", "yesterday")

    def _load_remark_targets(self):
        path = Path("configs") / "BatchRemarkFriendsTask.json"
        if not path.exists():
            return {"add": "", "update": ""}
        with path.open(encoding="utf-8") as stream:
            config = json.load(stream)
        targets = {"add": config.get("未备注时写入的备注", ""), "update": config.get("已有备注时更新为", "")}
        for value in targets.values():
            if not isinstance(value, str) or any(not ch.isprintable() for ch in value) or value != value.strip():
                raise ValueError("備註配置須為單行文字且首尾不可有空白")
        return targets

    def _scroll_top(self):
        # The visitor title can render while the list still shows its temporary
        # empty placeholder. Wait for the actual list before judging the bar.
        for attempt in range(16):
            self._guard_visitor(getattr(self, "_active_tab", None))
            if visitor_scrollbar(self.frame) is not None:
                return super()._scroll_top()
            self._audit("visitor_loading", attempt=attempt + 1)
            self.sleep(0.75)
        self._audit("scroll_top_unconfirmed", reason="list_not_loaded")
        return False

    def _confirm_button(self):
        words = self.ocr(box=Box(650, 440, 210, 50), log=False)
        buttons = [
            b
            for b in words
            if b.confidence >= 0.9
            and normalize_ui_text(b.name) in ("确认", "確認")
            and b.x >= 650
            and b.y >= 440
            and b.x + b.width <= 860
            and b.y + b.height <= 490
        ]
        return buttons[0] if len(buttons) == 1 else None

    def _write_remark(self, result, has_remark):
        old = self._read_editor({"has_remark": has_remark})
        result.update(old_remark=old, new_remark=None, remark=old)
        if skip_remark(old, *self._remark_targets.values()):
            result.update(new_remark=old, remark_status="already_target")
            return
        if old is None or (bool(old) != bool(has_remark)):
            result["error"] = "remark_unrecognized"
            raise VisitorTraversalError("備註內容或列表狀態不明，已停止輸入", result)
        target = remark_values(self._remark_targets["update" if old else "add"])[0]
        if not target:
            result.update(new_remark=None, remark_status="branch_disabled")
            return
        self._check_owner()
        result["new_remark"] = target
        self._audit("remark_decision", uid=result["uid"], old_remark=old, new_remark=target)
        self.next_frame()
        if not self._in_editor():
            raise VisitorTraversalError("輸入前備註視窗不明", result)
        self.click(640, 368, after_sleep=0.2)
        self.send_key_down("ctrl")
        try:
            self.send_key("a")
        finally:
            self.send_key_up("ctrl")
        self.input_text(target)
        self.sleep(0.5)
        self.next_frame()
        if not self._in_editor() or self._read_editor({"has_remark": True}) != target:
            result["error"] = "input_unconfirmed"
            raise VisitorTraversalError("輸入後備註辨識不一致，已停止", result)
        button = self._confirm_button()
        if not button:
            result["error"] = "confirm_unrecognized"
            raise VisitorTraversalError("確認按鈕辨識不明，已停止", result)
        self._audit(
            "remark_confirm",
            uid=result["uid"],
            old_remark=old,
            new_remark=target,
            box=[button.x, button.y, button.width, button.height],
        )
        self.click(button, after_sleep=0.8)
        if not self._wait_for(self._in_profile, timeout=5):
            result["error"] = "save_state_unconfirmed"
            raise VisitorTraversalError("保存後名片狀態不明，已停止", result)
        identity, _ = self._wait_profile_identity([result["identity"]])
        uid = uid_consensus(getattr(self, "_last_uid_samples", []))
        # The name was matched before saving. The saved profile remains open;
        # verify its unique UID again and let _open_editor check it once more.
        if uid != result["uid"]:
            result["error"] = "verify_identity_unconfirmed"
            raise VisitorTraversalError("保存後 UID 不明，已停止", result)
        self._audit("remark_verify_identity", uid=uid, observed_identity=identity)
        if not self._open_editor(uid):
            result["error"] = "verify_editor_unconfirmed"
            raise VisitorTraversalError("保存後備註視窗不明，已停止", result)
        self.next_frame()
        if not self._in_editor() or self._read_editor({"has_remark": True}) != target:
            result["error"] = "save_verification_failed"
            raise VisitorTraversalError("保存後備註驗證失敗，已停止", result)
        result["remark_status"] = "saved_verified"
        self._audit("remark_verified", uid=uid, old_remark=old, new_remark=target)

    def _retry_editor_after_uid_mismatch(self, result, seen, tab):
        self.next_frame()
        words = self.ocr(box=Box(182, 270, 246, 175), log=False)
        if not safe_remark_menu_item(words):
            return False
        samples = []
        for factor in (2, 3, 4):
            boxes = self.ocr(
                box=Box(295, 241, 87, 25),
                log=False,
                frame_processor=lambda im, n=factor: cv2.resize(im, None, fx=n, fy=n, interpolation=cv2.INTER_CUBIC),
            )
            for box in boxes:
                match = re.search(r"(?<!\d)(\d{8,12})(?!\d)", str(box.name)) if box.confidence >= 0.8 else None
                samples.append({"scale": factor, "uid": match.group(1) if match else None})
        candidate = uid_consensus(samples)
        if not candidate or (tab, candidate) in seen:
            return False
        self._audit("remark_uid_retry", initial_uid=result["uid"], retry_uid=candidate, samples=samples)
        if not self._open_editor(candidate):
            return False
        result["initial_uid"] = result["uid"]
        result["initial_uid_ocr_samples"] = result["uid_ocr_samples"]
        result["uid"] = candidate
        result["uid_ocr_samples"] = samples
        return True

    def _profile_and_remark(self, keys, seen, tab, has_remark):
        located = self._find_row(keys, "collapsed")
        if not located:
            raise VisitorTraversalError("找不到訪客行，已停止")
        row, _ = located
        self._audit("open_visitor_menu", keys=keys, x=90, y=row["top"] + 48)
        self.click(90, row["top"] + 48, after_sleep=0.6, down_time=0.08)
        self.next_frame()
        if not self._in_visitor() or self._selected_tab() != tab:
            raise VisitorTraversalError("訪客選單頁面不明，已停止")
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
            raise VisitorTraversalError("訪客名片選單不明，已停止")
        self.click(actions[0], after_sleep=1)
        if not self._wait_for(self._in_profile, timeout=6):
            raise VisitorTraversalError("訪客名片不明，已停止")
        result = self._remark_open_profile(keys, seen, tab, has_remark)
        try:
            if not self._return_visitor():
                raise VisitorTraversalError("返回訪客記錄失敗", result)
        except VisitorTraversalError as exc:
            if exc.partial_profile is None:
                exc.partial_profile = result
            raise
        return result

    def _wait_profile_identity(self, expected=None):
        identity, uid = super()._wait_profile_identity(expected)
        if not expected or identity in expected or not uid:
            return identity, uid

        # A bracketed nickname on the second line may OCR as I...1. Read the
        # interior again rather than stripping digits from the recognized name.
        def read_line(width):
            return self.ocr(
                box=Box(305, 184, width, 17),
                log=False,
                frame_processor=lambda a: cv2.resize(a, None, fx=4, fy=4, interpolation=cv2.INTER_CUBIC),
            )

        for b in read_line(230):
            text = normalize_ui_text(b.name)
            if not any(text == k + "1" and identity in ("I" + text, "L" + text, text) for k in expected):
                continue
            width = round((b.x - 305 + b.width) / 4) - 6
            if not 35 <= width < 230:
                continue
            for cropped in read_line(width):
                key = normalize_ui_text(cropped.name)
                if cropped.confidence >= 0.85 and key in expected and text == key + "1":
                    self._last_identity_samples.append(
                        {"mode": "inside_brackets", "identity": key, "text": cropped.name}
                    )
                    return key, uid
        return identity, uid

    def _remark_open_profile(self, keys, seen, tab, has_remark, expected_uid=None):
        identity, uid = self._wait_profile_identity(keys)
        result = {
            "identity": identity,
            "uid": uid,
            "identity_matches_list": identity in keys if identity else None,
            "identity_ocr_samples": getattr(self, "_last_identity_samples", []),
            "uid_ocr_samples": getattr(self, "_last_uid_samples", []),
            "remark": None,
        }
        if not uid or identity not in keys or uid_consensus(result["uid_ocr_samples"]) != uid:
            result["error"] = "profile_identity_unconfirmed"
            raise VisitorTraversalError("訪客身份或 UID 不明，已停止", result)
        if expected_uid is not None and uid != expected_uid:
            raise VisitorTraversalError("參與記錄與名片 UID 不一致", result)
        if (tab, uid) in seen:
            result["duplicate"] = True
        else:
            if not self._open_editor(uid) and (
                expected_uid is not None or not self._retry_editor_after_uid_mismatch(result, seen, tab)
            ):
                result["error"] = "remark_menu_unconfirmed"
                raise VisitorTraversalError("備註選單不明，已停止", result)
            self._write_remark(result, has_remark)
            self.next_frame()
            if not self._in_editor():
                raise VisitorTraversalError("退出前備註視窗不明", result)
            self.send_key("esc")
            self.sleep(0.5)
            if not self._wait_for(self._in_profile, timeout=5):
                raise VisitorTraversalError("退出後名片狀態不明", result)
        return result

    def _skip_label(self, identity):
        values = [identity.get("label", "")]
        values.extend(x["text"] for x in identity.get("list_ocr_samples", ()))
        for value in values:
            prefix, opening, _ = normalize_ui_text(value).replace("（", "(").partition("(")
            if opening and skip_remark(prefix, *self._remark_targets.values()):
                return True
        return False

    def _row_identity(self, row):
        identity = super()._row_identity(row)
        if not identity["keys"] and self._skip_label(identity):
            # A skip-only identity is never used to open or edit a card.
            identity["keys"] = ["skip:" + normalize_ui_text(identity["label"])]
        return identity

    def _skip_record(self, row, identity, tab):
        self._audit(
            "visitor_record",
            tab=tab,
            row=row,
            **identity,
            action="already_target",
            validity="not_checked",
            reason="list_remark_match",
        )
        return {"validity": "not_checked", "already_target": True, "list_keys": identity["keys"]}

    def _process_visitor(self, row, identity, tab, seen):
        keys = identity["keys"]
        if self._skip_label(identity):
            return self._skip_record(row, identity, tab)
        self._audit("visitor_row_start", tab=tab, row=row, **identity)
        if not keys:
            raise VisitorTraversalError("訪客行身份不明，已停止")
        activity, current = self._detail(row, keys)
        if not self._collapse(keys):
            self._audit("visitor_record", tab=tab, row=row, **identity, **activity, error="collapse_unconfirmed")
            raise VisitorTraversalError("訪客明細無法安全收起，已停止")
        if current is None:
            activity = {**activity, "validity": "unknown", "reason": "detail_position_unconfirmed"}
        if activity["validity"] == "valid" and not exchange_confirmed(activity):
            activity = {**activity, "validity": "unknown", "reason": "exchange_text_not_confirmed"}
        if activity["validity"] == "valid":
            self._audit("exchange_confirmed", tab=tab, keys=keys, **activity)
        if activity["validity"] != "valid":
            if activity["validity"] == "unknown":
                screenshot_name = f"visitor_activity_unknown_{uuid.uuid4().hex[:8]}"
                self.screenshot(screenshot_name)
                activity["screenshot_name"] = screenshot_name
            self._audit("visitor_record", tab=tab, row=row, **identity, **activity, action="skipped")
            return {**activity, "list_keys": keys}
        try:
            profile = self._profile_and_remark(keys, seen, tab, identity["has_remark"])
        except VisitorTraversalError as exc:
            self._audit(
                "visitor_record", tab=tab, row=row, **identity, **activity, profile=exc.partial_profile, error=str(exc)
            )
            raise
        self._audit("visitor_record", tab=tab, row=row, **identity, **activity, profile=profile)
        return {**activity, "profile": profile}

    def run(self):
        self._remark_targets = self._load_remark_targets()
        self._visit_templates = {}
        folder = Path("logs") / "visitor_exchange_remark"
        self._begin_account_log(folder)
        selected_tabs = self._selected_tabs()
        self._audit(
            "run_start",
            mode="write_remark",
            source="visitor_records",
            screen=[self.screen_width, self.screen_height],
            selected_tabs=selected_tabs,
        )
        try:
            if (self.screen_width, self.screen_height) != (BASE_WIDTH, BASE_HEIGHT):
                raise RuntimeError("訪客記錄路線目前僅支援 1280×720")
            if not self._open_visitor():
                raise RuntimeError("請站在訪客記錄的 F 互動提示處，或先開啟訪客記錄")
            seen = set()
            activities = {}
            checkpoint = getattr(self, "_resume_checkpoint", None)
            if checkpoint and (
                checkpoint.get("account_key") != self._owner["account_key"]
                or Path(checkpoint["source"]).resolve().parent != self._audit_path.resolve().parent
            ):
                raise RuntimeError("續跑記錄與當前帳號不符")
            if checkpoint and checkpoint.get("tab") not in selected_tabs:
                raise RuntimeError("續跑頁籤不在目前選擇的處理範圍內")
            counts = {"valid": 0, "invalid": 0, "unknown": int(bool(checkpoint)), "errors": 0}
            completed_tabs = (
                [tab for tab in checkpoint.get("completed_tabs", ()) if tab in selected_tabs] if checkpoint else []
            )
            for tab in selected_tabs:
                if tab in completed_tabs:
                    self._audit("resume_tab_already_completed", tab=tab, source=checkpoint["source"])
                    continue
                self._active_tab = None
                if not self._select_tab(tab):
                    raise RuntimeError(f"無法開啟訪客記錄：{tab}")
                self._active_tab = tab
                resuming = bool(checkpoint and checkpoint.get("tab") == tab)
                if resuming:
                    self._guard_visitor(tab)
                    bar = visitor_scrollbar(self.frame)
                    current_keys = [self._row_identity(r)["keys"] for r in self._rows() if r["fully_visible"]]
                    expected = checkpoint["visible_keys"]
                    if (
                        not bar
                        or abs(bar["top"] - checkpoint["scrollbar_top"]) > 2
                        or not all(any(key in keys for keys in current_keys) for key in expected)
                    ):
                        raise RuntimeError("續跑位置與已核對的訪客記錄不一致")
                    self._audit(
                        "resume_checkpoint",
                        tab=tab,
                        scrollbar=bar,
                        visible=current_keys,
                        source=checkpoint["source"],
                        top_anchor=checkpoint["top_anchor"],
                    )
                elif not self._scroll_top():
                    raise RuntimeError(f"無法開啟或定位訪客記錄：{tab}")
                self._audit("tab_start", tab=tab, observed_date=date.today().isoformat(), visit_date=None)
                still_count = 0
                self._bottom_verified = False
                previous_keys = None
                pending_rows = []
                top_anchor = checkpoint["top_anchor"] if resuming else None
                disconnected_reported = bool(resuming)
                handled_valid = set(checkpoint.get("already_verified", ())) if resuming else set()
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
                    unavailable_words = self.ocr(box=Box(130, 102, 200, 520), log=False)
                    disconnected = detect_disconnected_visitor_rows(unavailable_words, rows)
                    if disconnected:
                        self._audit(
                            "visitor_unavailable", tab=tab, page=page + 1, rows=disconnected, action="skipped_unknown"
                        )
                        if not disconnected_reported:
                            counts["unknown"] += 1
                            disconnected_reported = True
                    top_visible = (
                        boundaries["segments"]
                        and boundaries["segments"][0]["kind"] == "complete"
                        and 112 <= boundaries["segments"][0]["top"] <= 122
                    )
                    unavailable_at_top = any(r["fully_visible"] and 112 <= r["top"] <= 122 for r in disconnected)
                    if page == 0 and not resuming and not (top_visible or unavailable_at_top):
                        self._audit(
                            "coverage_gap",
                            tab=tab,
                            page=page + 1,
                            reason="top_edge_unconfirmed",
                            boundaries=boundaries,
                            disconnected=disconnected,
                        )
                        counts["errors"] += 1
                        break
                    gaps = unexplained_visitor_row_gaps(rows, disconnected)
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
                    if page == 0 and visible and not resuming:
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
                            if len(identity["keys"]) == 1 and identity["keys"][0] in handled_valid:
                                self._audit(
                                    "visitor_overlap_skipped",
                                    tab=tab,
                                    keys=identity["keys"],
                                    reason="already_processed_on_tab",
                                )
                                continue
                            if self._skip_label(identity):
                                fresh_identity = identity
                                result = self._skip_record(initial_row, identity, tab)
                            else:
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
                            observation = account_remark_observation(counts, seen, activities, tab, result)
                            if len(fresh_identity["keys"]) == 1 and (
                                result.get("already_target")
                                or result["validity"] == "invalid"
                                or (
                                    result["validity"] == "valid"
                                    and result.get("profile", {}).get("uid")
                                    and not result["profile"].get("error")
                                )
                            ):
                                handled_valid.add(fresh_identity["keys"][0])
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
                    before = (
                        [(r["arrow_y"], r["state"], item["keys"]) for r, item in readable]
                        if all(self._skip_label(item) for _, item in identities)
                        else self._viewport_signature()
                    )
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
            complete = set(completed_tabs) == set(selected_tabs) and counts["unknown"] == 0 and counts["errors"] == 0
            self._audit("run_finished", completed_tabs=completed_tabs, counts=counts, complete=complete)
            self.log_info(f"訪客記錄備註處理：{counts}；完整={complete}；記錄 {self._audit_path}")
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


def account_remark_observation(counts, seen, activities, tab, result):
    """Account skipped rows by list identity without pretending it is a UID."""
    if result["validity"] == "valid" and not result.get("already_target"):
        return account_observation(counts, seen, activities, tab, result)
    key = (tab, "list:", tuple(result["list_keys"]))
    if key in seen:
        return "duplicate"
    seen.add(key)
    bucket = "already_target" if result.get("already_target") else result["validity"]
    counts[bucket] = counts.get(bucket, 0) + 1
    return "new"

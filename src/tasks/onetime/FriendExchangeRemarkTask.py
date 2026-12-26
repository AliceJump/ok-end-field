"""Use the same verified visitor observations when starting on a friends page."""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path

from ok import Box, TaskDisabledException

from src.tasks.onetime.exchange_grid import scrollbar_at_bottom
from src.tasks.onetime.ExchangeRemarkFriendsTask import IDENTITY, normalize_ui_text, uid_consensus
from src.tasks.onetime.VisitorExchangeAuditTask import PROFILE_ACTIONS, VisitorTraversalError, classify_activity
from src.tasks.onetime.VisitorExchangeRemarkTask import VisitorExchangeRemarkTask, exchange_confirmed


def game_day(now):
    return (now - timedelta(hours=4)).date()


def confirmed_visits(root, now, tabs, owner):
    """Use only observations from this game day. Never infer a visit from availability."""
    confirmed = {}
    for folder in ("visitor_exchange_audit", "visitor_exchange_remark"):
        directory = root / folder / owner["account_tail"] / owner["account_key"]
        for path in directory.glob("*.jsonl"):
            with path.open(encoding="utf-8") as stream:
                for line in stream:
                    try:
                        event = json.loads(line)
                        if any(event.get(k) != owner[k] for k in ("account_tail", "account_key")):
                            continue
                        if event.get("event") != "visitor_record" or event.get("tab") not in tabs:
                            continue
                        stamp = datetime.fromisoformat(event["time"])
                        if stamp > now or game_day(stamp) != game_day(now):
                            continue
                        p = event.get("profile") or {}
                        name, uid = p.get("identity"), p.get("uid")
                        if (
                            event.get("error")
                            or p.get("error")
                            or not name
                            or not uid
                            or p.get("identity_matches_list") is not True
                            or event.get("keys") != [name]
                            or uid_consensus(p.get("uid_ocr_samples", [])) != uid
                            or not exchange_confirmed(event)
                            or classify_activity(
                                event.get("icon_score"),
                                event.get("activity_text", []),
                                event.get("aligned_exchange_text") is True,
                            )[0]
                            != "valid"
                        ):
                            continue
                        confirmed.setdefault(name, set()).add(uid)
                    except (ValueError, KeyError, TypeError, AttributeError):
                        continue
    return {name: next(iter(ids)) for name, ids in confirmed.items() if len(ids) == 1}


class FriendExchangeRemarkTask(VisitorExchangeRemarkTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "好友列表情報交流備註（寫入）"
        self.description = (
            "依畫面自動接續。只有訪客活動明確顯示在會客室參與情報交流的好友才寫入。缺少記錄時從帝江號前往訪客終端。"
        )
        if getattr(getattr(self._app, "locale", None), "name", lambda: "")() == "zh_CN":
            self.name = "好友列表情报交流备注（写入）"
            self.description = (
                "按画面自动接续。仅当访客活动明确显示在会客室参与情报交流时写入。缺少记录时从帝江号前往访客终端。"
            )

    def _friend_menu_item(self):
        labels = self.ocr(box=Box(1030, 125, 250, 330), log=False)
        items = [b for b in labels if b.confidence >= 0.9 and normalize_ui_text(b.name) == "好友"]
        return items[0] if len(items) == 1 else None

    def _on_friend_page(self):
        words = self.ocr(box=Box(20, 5, 240, 43), log=False)
        title = "".join(normalize_ui_text(b.name) for b in words if b.confidence >= 0.8)
        return "好友列表" in title and self.adv_in_friend_list()

    def _enter_friends(self):
        item = self._friend_menu_item()
        if not item:
            self.send_key("esc")
            self.sleep(1.5)
            self.next_frame()
            item = self._friend_menu_item()
        if not item:
            return False
        self.click(item, after_sleep=1.5, down_time=0.1)
        self.next_frame()
        if not self._on_friend_page():
            words = self.ocr(box=Box(20, 5, 240, 43), log=False)
            title = "".join(normalize_ui_text(b.name) for b in words if b.confidence >= 0.8)
            if not any(s in title for s in ("个人名片", "個人名片", "添加好友", "新增好友")):
                return False
            self.click(640, 27, after_sleep=1, down_time=0.1)
        return self._wait_for(self._on_friend_page, timeout=5)

    def _friend_rows(self):
        rows = []
        for row in self.adv_scan_rows():
            y = round(row["enter"].y + row["enter"].height / 2)
            match = IDENTITY.search(row["text"])
            if not match or not 150 <= y <= 583:
                continue
            name = re.sub(r"\s+", "", match[1]).replace("＃", "#")
            rows.append({"key": name, "x": 90, "y": y, "has_remark": any(c in row["text"] for c in "(（")})
        return sorted(rows, key=lambda row: row["y"])

    def _open_card(self, row, progress):
        self.click(row["x"], row["y"], down_time=0.1, after_sleep=1)
        if not progress:
            self.next_frame()
            words = self.ocr(box=Box(130, 102, 270, 584), log=False)
            actions = [
                b
                for b in words
                if b.confidence >= 0.8
                and normalize_ui_text(b.name) in PROFILE_ACTIONS
                and 130 <= b.x <= 250
                and abs(b.y + b.height / 2 - row["y"]) <= 200
            ]
            if len(actions) != 1:
                raise VisitorTraversalError("好友名片選單不明")
            self.click(actions[0], after_sleep=1)
        if not self._wait_for(self._in_profile, timeout=6):
            raise VisitorTraversalError("好友名片不明")

    def _return_list(self, progress):
        self.send_key("esc")
        self.sleep(0.7)
        if not self._wait_for(self._in_exchange if progress else self._on_friend_page, timeout=5):
            raise VisitorTraversalError("未返回原名單")

    def _baseline(self, now):
        # A complete earlier roster today proves that a newly appearing UID
        # joined after that observation. Partial scans cannot establish absence.
        for path in sorted(self._audit_path.parent.glob("*.jsonl"), reverse=True):
            if path == self._audit_path:
                continue
            try:
                events = [json.loads(line) for line in path.read_text(encoding="utf8").splitlines()]
                if not events or any(e["account_key"] != self._owner["account_key"] for e in events):
                    continue
                stamp = datetime.fromisoformat(events[-1]["time"])
                if stamp >= now or game_day(stamp) != game_day(now):
                    continue
                last = events[-1]
                ids = {e["profile"]["uid"] for e in events if e["event"] == "friend_record"}
                if (
                    last["event"] == "run_finished"
                    and last.get("roster_complete") is True
                    and len(ids) == last["expected"]
                    and None not in ids
                ):
                    return ids
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
        return None

    def _write_remark(self, result, has_remark):
        if getattr(self, "_date_check", False):
            old = self._read_editor({"has_remark": has_remark})
            if old is None or bool(old) != bool(has_remark):
                raise VisitorTraversalError("備註狀態未確認", result)
            result.update(remark=old, old_remark=old, new_remark=None, remark_status="exchange_record_required")
            self._undated.add(result["uid"])
            return
        super()._write_remark(result, has_remark)

    def _handle_row(self, row, progress, evidence, seen):
        key = row["key"]
        uid = evidence.get(key)
        keys = row.get("candidate_keys") or [key]
        if not key or (not progress and (not uid or keys != [key])):
            self._audit("friend_skipped", identity=key, reason="no_unique_verified_visit")
            return
        if ("friends", uid) in seen:
            return
        self._open_card(row, progress)
        if game_day(datetime.now()) != self._day:
            raise VisitorTraversalError("遊戲日已變更，請重新核對記錄")
        self._date_check = not uid
        result = self._remark_open_profile(keys, seen, "friends", row["has_remark"], expected_uid=uid)
        if result.get("duplicate"):
            self._return_list(progress)
            return
        seen.add(("friends", result["uid"]))
        self._audit("friend_record", identity=key, profile=result)
        self._return_list(progress)

    def run(self):
        self._visit_templates = {}
        self._date_check = False
        state = self._route_state()
        if state in ("records", "prompt", "world", "map", "platform", "rooms"):
            return super().run()
        self._remark_targets = self._load_remark_targets()
        now = datetime.now()
        self._day = game_day(now)
        folder = Path("logs/friend_exchange_remark")
        self._begin_account_log(folder)
        tabs = self._selected_tabs()
        self._audit("run_start", selected_tabs=tabs, targets=self._remark_targets)
        try:
            if (self.screen_width, self.screen_height) != (1280, 720):
                raise VisitorTraversalError("僅支援 1280×720")
            self.next_frame()
            progress = self._in_exchange()
            if not progress and not self._on_friend_page():
                details = self._marker("details_button", (770, 510, 254, 110))
                if details:
                    self.click(details, after_sleep=1)
                    if not self._wait_for(self._in_exchange, timeout=6):
                        raise VisitorTraversalError("未確認交流進展頁面")
                    progress = True
                elif not self._enter_friends():
                    raise VisitorTraversalError("未進入好友列表")
            expected = self._read_count() if progress else None
            if progress and (expected is None or not self._in_exchange()):
                raise VisitorTraversalError("未確認本次情報交流參與好友人數")
            evidence = confirmed_visits(Path("logs"), now, tabs, self._owner)
            self._audit("entry", progress=progress, verified_visits=len(evidence), expected=expected)
            if progress and not evidence:
                self._audit("route_to_visitor", reason="exchange_record_required")
                return super().run()
            self._undated = set()
            if not evidence and not progress:
                self.log_info("本遊戲日尚無可核對的有效訪客記錄，未修改備註。")
                self._audit("run_finished", reason="no_verified_visits", handled=0, complete=False)
                return
            read_rows = self._visible_rows if progress else self._friend_rows
            on_page = self._in_exchange if progress else self._on_friend_page
            if progress and expected == 0 and self._read_count() == 0:
                self._check_owner()
                self._audit(
                    "run_finished",
                    handled=0,
                    inspected=0,
                    expected=0,
                    roster_complete=True,
                    date_unknown=0,
                    complete=True,
                )
                return
            self.scroll_relative(0.55, 0.55, 100)
            self.sleep(1)
            previous = None
            stationary = 0
            seen = set()
            for _page in range(100):
                self.next_frame()
                if not on_page():
                    raise VisitorTraversalError("名單頁面已改變")
                rows = read_rows()
                if not rows:
                    raise VisitorTraversalError("名單辨識失敗")
                signature = [(r["key"], r["y"]) for r in rows]
                stationary = stationary + 1 if signature == previous else 0
                if previous and not ({k for k, _ in previous if k} & {k for k, _ in signature if k}):
                    raise VisitorTraversalError("翻頁後未確認重疊行")
                previous = signature
                for row in rows:
                    self._handle_row(row, progress, evidence, seen)
                if (
                    len(seen) == (expected if progress else len(evidence))
                    or stationary >= 2
                    or (progress and scrollbar_at_bottom(self.frame))
                ):
                    break
                self.scroll_relative(0.55, 0.55, -1)
                self.sleep(0.9)
            missing = set(evidence.values()) - {uid for _, uid in seen} if not progress else set()
            complete = (len(seen) == expected == self._read_count()) if progress else not missing
            self._check_owner()
            if game_day(datetime.now()) != self._day:
                raise VisitorTraversalError("遊戲日已變更")
            self._audit(
                "run_finished",
                handled=len(seen) - len(self._undated),
                inspected=len(seen),
                missing=sorted(missing),
                expected=expected,
                roster_complete=progress and complete,
                date_unknown=len(self._undated),
                complete=complete and not self._undated,
            )
            if self._undated:
                self.log_info(f"核對 {len(seen)} 位，{len(self._undated)} 位參與日期未確認，保留原備註。", notify=True)
            if not complete:
                raise VisitorTraversalError(f"已核對 {len(seen)} 位，仍有未確認項目，請查閱 {self._audit_path}")
        except TaskDisabledException:
            self._audit("run_cancelled")
            raise
        except Exception as exc:
            self._audit("run_error", error=str(exc), profile=getattr(exc, "partial_profile", None))
            raise

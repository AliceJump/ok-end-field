"""Manage friend remarks using separate settings for new and existing entries."""

from typing import ClassVar

from qfluentwidgets import FluentIcon

from src.tasks.mixin.common import Common
from src.tasks.onetime.remark_values import remark_values, skip_remark
from src.tasks.onetime.RemarkListMixin import RemarkListMixin

VISIT_TEMPLATE_DIR = "exchange_remark"


PROFILE_REMARK_ROI = (360, 260, 560, 280)

REMARK_INPUT_ROI = (380, 240, 520, 200)

REMARK_CONFIRM_ROI = (380, 460, 520, 180)

MAX_ROUNDS = 300


DIAGNOSTIC_DIR = "diagnostics/remark_capture"


class BatchRemarkFriendsTask(RemarkListMixin, Common):
    """Apply the configured remark to eligible friends."""

    CFG_REMARK_ADD = "未备注时写入的备注"
    CFG_REMARK_UPDATE = "已有备注时更新为"
    CFG_MAX_COUNT = "最大处理数量"
    CFG_CLUE_ONLY = "只处理可交流情报的好友"
    CFG_DIAGNOSE = "自检模式（只采图，不写备注）"

    config_key_migrations: ClassVar[dict[str, str]] = {"备注内容": CFG_REMARK_ADD}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "好友批量备注"
        self.icon = FluentIcon.PEOPLE
        self.group_name = "日常任务"
        self.group_icon = FluentIcon.CALENDAR
        self.description = "批量写好友备注：未备注的写成 A，已有备注的更新为 B，已等于 A 或 B 的跳过。"
        self.default_config.update(
            {
                self.CFG_REMARK_ADD: "",
                self.CFG_REMARK_UPDATE: "",
                self.CFG_MAX_COUNT: 0,
                self.CFG_CLUE_ONLY: False,
                self.CFG_DIAGNOSE: False,
            }
        )
        self.config_type[self.CFG_MAX_COUNT] = {"min": 0, "max": 200}
        self.config_description.update(
            {
                self.CFG_REMARK_ADD: "还没有备注的好友写成这个备注（A）。留空表示不处理这一类。",
                self.CFG_REMARK_UPDATE: (
                    "已有备注的好友更新为这个备注（B）；当前备注等于 A 或 B 的会跳过。留空表示不处理这一类。"
                ),
                self.CFG_MAX_COUNT: "本次最多处理多少个好友，0 表示不限制。",
                self.CFG_CLUE_ONLY: (
                    "开启后只处理列表里带「可情报交流」标记的好友，其它好友跳过。\n上面两条逻辑都受这个开关约束。"
                ),
                self.CFG_DIAGNOSE: (
                    "开启后只走一遍界面并截图 + 打印 OCR 结果，不写入任何备注。\n"
                    "用于校准「备注按钮 / 输入框 / 确认按钮」的位置，平时保持关闭。"
                ),
            }
        )

    def run(self):
        self._visit_templates = {}
        self._list_snapshot = None
        self.log_info(f"当前分辨率 {self.screen_width}x{self.screen_height}，备注坐标按 1280x720 等比换算")

        if bool(self.config.get(self.CFG_DIAGNOSE, False)):
            self.run_diagnosis()
            return

        add_text = self.remark_setting(self.CFG_REMARK_ADD)
        update_text = self.remark_setting(self.CFG_REMARK_UPDATE)
        if not add_text and not update_text:
            self.log_error("「未备注时写入的备注」与「已有备注时更新为」至少要填一项，任务已停止")
            return
        if add_text and add_text == update_text:
            self.log_warning("两项备注内容相同：已有备注的好友会被全部跳过，只处理未备注的好友")

        if not self.adv_enter_friend_list():
            self.log_error("未能进入好友列表，好友批量备注结束")
            return

        max_count = int(self.config.get(self.CFG_MAX_COUNT, 0) or 0)
        clue_only = bool(self.config.get(self.CFG_CLUE_ONLY, False))

        handled = 0
        visited = set()
        rounds = 0
        while not self.exit_is_set():
            rounds += 1
            if rounds > MAX_ROUNDS:
                self.log_warning("处理轮次过多，提前结束")
                break
            action = self.pick_row_to_remark(visited, clue_only, add_text, update_text)
            if action is None:
                if self.adv_list_at_bottom():
                    self.log_info("好友列表已扫到底")
                    break
                self.adv_scroll_list()
                continue
            row, target = action
            visited.add(row["key"])
            if self.remark_one(row, target):
                handled += 1
                verb = "添加备注" if not row.get("remark") else "更新备注"
                self.log_info(f"已为好友 {row['text']} {verb}：{target}")
            else:
                self.log_warning(f"好友 {row['text']} 备注失败，跳过", images=[self.frame])
            if max_count and handled >= max_count:
                self.log_info(f"已达到最大处理数量 {max_count}，结束")
                break
        self.log_info(f"好友批量备注结束，本次处理 {handled} 位好友")

    def remark_setting(self, key):
        """Read a single remark setting."""
        return str(self.config.get(key, "") or "").strip()

    def run_diagnosis(self):
        """Capture the UI for calibration without saving changes."""
        shots = []
        if not self.adv_enter_friend_list():
            self.log_error("未能进入好友列表，自检结束")
            return

        shots.append(self._save_frame("1_friend_list"))
        rows = self.adv_scan_rows()
        self.log_info(f"好友列表可见 {len(rows)} 行")
        for row in rows[:5]:
            self.log_info(
                f"  行 text={row['text']!r} key={row['key']!r} "
                f"remark={row['remark']} remark_text={row.get('remark_text')!r}"
            )
        if not rows:
            self.log_warning("没有扫到好友行，无法继续自检（先确认 EnterButton 模板与名字 OCR）")
            return

        row = rows[0]
        self.log_info(f"点击第一位好友的名字框：{row['text']!r}")
        self.click(row["name_box"], after_sleep=1.5)
        shots.append(self._save_frame("2_after_click_name"))
        self.log_info("=== 点击名字框之后的整屏 OCR（用来判断进的是资料页还是私聊）===")
        self._dump_ocr("整屏", None, limit=30)
        self.log_info("=== 资料页按钮区 PROFILE_REMARK_ROI ===")
        self._dump_ocr("PROFILE_REMARK_ROI", self.adv_box(PROFILE_REMARK_ROI), limit=15)

        button = self.adv_find_text(self.adv_box(PROFILE_REMARK_ROI), self.lang.friend_remarks.remark_entry, 0.6)
        if button is None:
            self.log_warning("PROFILE_REMARK_ROI 里没有找到「备注」按钮，请按截图调整该 ROI")
            return
        self.log_info(f"找到「备注」按钮：{button.name!r} @ ({button.x},{button.y},{button.width},{button.height})")
        self.click(button, after_sleep=1.5)
        shots.append(self._save_frame("3_remark_popup"))
        self.log_info("=== 备注弹窗输入框区 REMARK_INPUT_ROI ===")
        self._dump_ocr("REMARK_INPUT_ROI", self.adv_box(REMARK_INPUT_ROI), limit=15)
        self.log_info("=== 备注弹窗确认按钮区 REMARK_CONFIRM_ROI ===")
        self._dump_ocr("REMARK_CONFIRM_ROI", self.adv_box(REMARK_CONFIRM_ROI), limit=15)

        for _ in range(2):
            self.back()
            self.sleep(0.8)
            if self.adv_in_friend_list():
                break
        self.log_info("自检完成（未写入任何备注）。截图：" + ", ".join(shots))

    def _save_frame(self, tag):
        """Save a diagnostic frame locally."""
        import os
        import time

        import cv2

        os.makedirs(DIAGNOSTIC_DIR, exist_ok=True)
        path = os.path.join(DIAGNOSTIC_DIR, f"{time.strftime('%m%d_%H%M%S')}_{tag}.png")
        cv2.imwrite(path, self.frame)
        self.log_info(f"已保存截图：{path}")
        return path

    def _dump_ocr(self, tag, box, limit=20):
        """Log OCR results for the requested region."""
        try:
            boxes = self.ocr(box=box, log=True) if box is not None else self.ocr(log=True)
        except Exception as exc:
            self.log_warning(f"{tag} OCR 失败：{exc}")
            return
        if not boxes:
            self.log_warning(f"{tag}：没有识别到文字")
            return
        self.log_info(f"{tag}：识别到 {len(boxes)} 条")
        for found in boxes[:limit]:
            confidence = getattr(found, "confidence", 0) or 0
            self.log_info(
                f"    {found.name!r} conf={confidence:.2f} @ ({found.x},{found.y},{found.width},{found.height})"
            )

    def pick_row_to_remark(self, visited, clue_only, add_text="", update_text=""):
        """Find the next eligible friend and the text to apply."""
        for row in self.adv_scan_rows():
            if row["key"] in visited:
                continue
            if clue_only and not self.row_clue_available(row):
                continue
            target = self.remark_target(row, add_text, update_text)
            if target:
                return row, target
        return None

    @staticmethod
    def remark_target(row, add_text="", update_text=""):
        """Return an empty target when the row should be skipped."""
        current = (row.get("remark_text") or "").strip()
        if skip_remark(current, add_text, update_text):
            return ""
        return remark_values(update_text if row.get("remark") else add_text)[0]

    def row_clue_available(self, row):
        """Check whether the row indicates an available exchange."""
        region = self.adv_offset_box(row["enter"], self.CLUE_AVAILABLE_OFFSET)
        return self.adv_find_one(f"{VISIT_TEMPLATE_DIR}/ClueExchangeAvailable.png", region) is not None

    def remark_one(self, row, remark):
        self.click(row["name_box"], after_sleep=1.0)
        if not self.open_remark_editor():
            return False
        try:
            self.input_remark_text(remark)
            if not self.confirm_remark():
                return False
        finally:
            self.back_to_friend_list()
        if not self.remark_visible_in_list(row["key"]):
            self.log_warning("返回列表后没有看到新备注，界面可能已经变化，请检查截图", images=[self.frame])
        return True

    def remark_visible_in_list(self, key):
        """Check the updated list for a visible remark."""
        for row in self.adv_scan_rows():
            if row["key"] == key:
                return bool(row["remark"])
        return False

    def open_remark_editor(self):
        """Locate and open the remark editor."""
        for _ in range(2):
            button = self.adv_find_text(self.adv_box(PROFILE_REMARK_ROI), self.lang.friend_remarks.remark_entry, 0.6)
            if button is not None:
                self.click(button, after_sleep=1.0)
                return True

            profile = self.adv_find_one(
                f"{VISIT_TEMPLATE_DIR}/FriendsProfile1.png", self.adv_box((450, 0, 400, 70))
            ) or self.adv_find_one(f"{VISIT_TEMPLATE_DIR}/FriendsProfile2.png", self.adv_box((450, 0, 400, 70)))
            if profile is None:
                break
            self.click(profile, after_sleep=1.2)
        self.log_warning("没有找到好友资料里的「备注」入口")
        return False

    def input_remark_text(self, remark):
        """Enter the selected text into the active editor."""
        import pyautogui
        import pyperclip

        self.click(self.adv_box(REMARK_INPUT_ROI), after_sleep=0.6)
        pyautogui.hotkey("ctrl", "a")
        self.sleep(0.2)
        pyautogui.press("delete")
        self.sleep(0.2)
        pyperclip.copy(remark)
        pyautogui.hotkey("ctrl", "v")
        self.sleep(0.6)

    def confirm_remark(self):
        button = self.adv_find_text(self.adv_box(REMARK_CONFIRM_ROI), self.lang.friend_remarks.remark_confirm, 0.6)
        if button is not None:
            self.click(button, after_sleep=0.8)
            return True
        if self.click_confirm(time_out=3, recheck_time=0):
            return True
        self.log_warning("没有找到备注确认按钮")
        return False

    def back_to_friend_list(self):
        for _ in range(3):
            self.back()
            self.sleep(0.8)
            if self.adv_in_friend_list() and self.adv_wait_list_loaded(time_out=5):
                return True
        return False

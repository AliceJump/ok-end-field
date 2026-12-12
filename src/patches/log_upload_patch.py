from __future__ import annotations

import calendar
import contextlib
import io
import json
import os
import subprocess
import tempfile
import threading
import time
import zipfile
from pathlib import Path

import requests
from PIL import Image
from PySide6.QtCore import QCoreApplication, QTimer
from PySide6.QtWidgets import QHBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    FluentIcon,
    FluentStyleSheet,
    MessageBoxBase,
    PushButton,
    SubtitleLabel,
)

from src.patches.log_zip_dedup import (
    DEDUP_INFO_FILENAME,
    build_dedup_info,
    collect_image_duplicates,
)

_PATCH_INSTALLED = False
_log_worker: threading.Thread | None = None


def _build_logs_zip(note_text: str = ""):
    from ok import Logger, og
    from ok.util.file import get_downloads_folder

    app_name = og.config.get("gui_title")
    downloads_path = Path(get_downloads_folder())
    zip_path = downloads_path / f"{app_name}-log.zip"
    logger = Logger.get_logger(__name__)

    def _is_image_file(file_path: Path) -> bool:
        return file_path.suffix.lower() in {".png", ".jpg", ".jpeg", ".bmp", ".webp", ".gif"}

    def _wait_file_settled(file_path: Path, settle_seconds: float = 0.8) -> bool:
        try:
            first = file_path.stat()
        except Exception:
            return False

        if first.st_size <= 0:
            return False

        if (time.time() - first.st_mtime) < settle_seconds:
            time.sleep(settle_seconds)
            try:
                second = file_path.stat()
            except Exception:
                return False
            if second.st_size != first.st_size or second.st_mtime_ns != first.st_mtime_ns:
                return False

        return True

    def _read_snapshot_file(file_path: Path, *, live_log: bool = False) -> bytes | None:
        if live_log:
            try:
                with file_path.open("rb") as log_file:
                    return log_file.read(os.fstat(log_file.fileno()).st_size)
            except FileNotFoundError:
                logger.debug(f"skip rotated live log: {file_path}")
                return None
        if not _wait_file_settled(file_path):
            logger.debug(f"skip unstable file: {file_path}")
            return None

        data = file_path.read_bytes()

        if _is_image_file(file_path):
            try:
                with Image.open(io.BytesIO(data)) as img:
                    img.verify()
            except Exception as exc:
                logger.warning(f"skip invalid image file: {file_path} ({exc})")
                return None

        return data

    downloads_path.mkdir(parents=True, exist_ok=True)
    # Keep the last valid export intact if the snapshot or integrity check fails.
    with tempfile.TemporaryDirectory(dir=downloads_path) as staging:
        staged_path = Path(staging) / zip_path.name
        with zipfile.ZipFile(staged_path, "w", zipfile.ZIP_DEFLATED) as zipf:
            zipf.writestr("info.txt", note_text or "")

            image_entries = []
            screenshots_dir_name = og.config.get("screenshots_folder") or "screenshots"
            for folder in (screenshots_dir_name, "logs"):
                source_dir = Path.cwd() / folder
                if not source_dir.is_dir():
                    continue
                for file_path in source_dir.rglob("*"):
                    if not file_path.is_file():
                        continue
                    data = _read_snapshot_file(file_path, live_log=folder == "logs" and file_path.suffix == ".log")
                    if data is None:
                        continue
                    arcname = str(file_path.relative_to(Path.cwd())).replace("\\", "/")
                    if _is_image_file(file_path):
                        image_entries.append((arcname, data))
                    else:
                        zipf.writestr(arcname, data)

            unique_entries, duplicates = collect_image_duplicates(image_entries)
            for arcname, data in unique_entries:
                zipf.writestr(arcname, data)
            if duplicates:
                zipf.writestr(
                    DEDUP_INFO_FILENAME,
                    json.dumps(build_dedup_info(duplicates), ensure_ascii=False, indent=2),
                )
                logger.info(f"deduplicated {len(duplicates)} identical images, details in {DEDUP_INFO_FILENAME}")

        with zipfile.ZipFile(staged_path, "r") as zipf:
            bad_name = zipf.testzip()
            if bad_name is not None:
                raise RuntimeError(f"zip integrity check failed: {bad_name}")
        staged_path.replace(zip_path)

    return zip_path


def _notify_log_result(message: str, *, error: bool = False, detail: str = ""):
    def notify():
        from ok import og
        from ok.gui.util.Alert import alert_error, alert_info

        alert = alert_error if error else alert_info
        title = og.app.tr(message)
        alert(f"{title}: {detail}" if detail else title, tray=True)

    app = QCoreApplication.instance()
    if app is not None and not QCoreApplication.closingDown():
        QTimer.singleShot(0, app, notify)


def _start_log_job(*, upload: bool = False):
    # All three entry points are GUI slots. Upload retries reopen the same ZIP,
    # so keep it reserved until the last attempt (not just until compression).
    global _log_worker
    from ok import Logger
    from ok.gui.util.Alert import alert_info

    def busy():
        if _log_worker is None or not _log_worker.is_alive():
            return False
        alert_info(f"{_log_worker.name}…")
        return True

    if busy():
        return

    # The modal prompt runs a nested event loop; recheck before reserving the ZIP.
    note = _prompt_upload_note() if upload else ""
    if upload and (not note or busy()):
        return

    failure = "Upload failed" if upload else "Export failed"

    def run():
        try:
            if upload:
                _upload_logs_bg(note)
            else:
                zip_path = _build_logs_zip()
                subprocess.run(["explorer", f"/select,{zip_path}"])
        except Exception as exc:
            Logger.get_logger(__name__).error("log job failed", exc)
            _notify_log_result(failure, error=True, detail=str(exc))

    label = _upload_label() if upload else QCoreApplication.translate("StartTab", "Export Logs")
    _log_worker = threading.Thread(target=run, name=label, daemon=True)
    try:
        _log_worker.start()
    except RuntimeError as exc:
        _notify_log_result(failure, error=True, detail=str(exc))
        return
    alert_info(f"{label}…")


def _export_logs():
    _start_log_job()


def _upload_logs_bg(note_text: str = ""):
    from ok import Logger, og

    upload_api = (og.config.get("log_upload_api") or "").strip()
    if not upload_api:
        _notify_log_result("Please configure log upload api in config", error=True)
        return

    zip_path = _build_logs_zip(note_text)
    logger = Logger.get_logger(__name__)
    file_size_mb = zip_path.stat().st_size / (1024 * 1024)

    last_exc = None
    for attempt in range(1, 4):
        try:
            with open(zip_path, "rb") as file_handle:
                response = requests.post(
                    upload_api,
                    files={"file": (zip_path.name, file_handle, "application/zip")},
                    data={
                        "app_name": og.config.get("gui_title"),
                        "note_text": note_text,
                    },
                    timeout=(10, 900),
                )
            response.raise_for_status()
            _notify_log_result("Upload succeeded")
            return
        except Exception as exc:
            last_exc = exc
            logger.warning(f"upload attempt {attempt}/3 failed ({file_size_mb:.1f} MB): {exc}")
            if attempt < 3:
                time.sleep(2 ** (attempt - 1))

    _notify_log_result("Upload failed", error=True, detail=str(last_exc))
    logger.error("upload_logs exception", last_exc)


def _prompt_upload_note() -> str:
    from ok import og

    try:
        from ok import Logger

        Logger.get_logger(__name__).debug("prompt_upload_note called")
    except Exception:
        pass

    try:
        from datetime import datetime

        from ok.gui.tasks.ConfigCard import ConfigCard
        from PySide6.QtWidgets import QApplication

        parent = QApplication.activeWindow()
        dlg = MessageBoxBase(parent)
        dlg.setWindowTitle(og.app.tr("日志上传"))

        with contextlib.suppress(Exception):
            FluentStyleSheet.DIALOG.apply(dlg)

        title = SubtitleLabel(og.app.tr("日志上传"), dlg)
        tip = BodyLabel(og.app.tr("请填写如下信息以便排查（错误描述为必填）"))
        tip.setWordWrap(True)
        dlg.viewLayout.addWidget(title)
        dlg.viewLayout.addWidget(tip)

        class _LocalInMemoryConfig(dict):
            def __init__(self, initial, defaults):
                super().__init__(initial)
                self.default = defaults
                self.on_reset = None

            def get_default(self, key):
                return self.default.get(key)

            def has_user_config(self):
                return any(not str(k).startswith("_") for k in self.keys())

            def reset_to_default(self):
                from datetime import datetime

                now_local = datetime.now()
                self["出错的任务"] = ""
                self["错误描述"] = ""
                self["复现步骤"] = ""
                self["time_month"] = f"{now_local.month:02d}"
                self["time_day"] = f"{now_local.day:02d}"
                self["time_hour"] = f"{now_local.hour:02d}"
                self["time_minute"] = f"{now_local.minute:02d}"

                if callable(self.on_reset):
                    self.on_reset(now_local)

        now = datetime.now()
        keys = [
            "出错的任务",
            "错误描述",
            "复现步骤",
        ]

        defaults = dict.fromkeys(keys, "")
        initial = dict(defaults)

        task_options = []
        try:
            executor = getattr(og, "executor", None)
            tasks = getattr(executor, "tasks", None) or (
                executor.get_all_tasks() if executor is not None and hasattr(executor, "get_all_tasks") else None
            )
            if tasks:
                task_options = [t.name for t in tasks if getattr(t, "name", None)]
        except Exception:
            task_options = []

        config_type = {
            "复现步骤": {"type": "text_edit"},
        }
        if task_options:
            config_type["出错的任务"] = {"type": "drop_down", "options": task_options}

        config_description = {
            "出错的任务": og.app.tr("发生错误的任务名（可选）"),
            "错误描述": og.app.tr("简要描述错误（必填）"),
            "复现步骤": og.app.tr("复现步骤（可选）"),
        }

        virtual_config = _LocalInMemoryConfig(initial, defaults)
        card = ConfigCard(
            None,
            og.app.tr("错误信息"),
            virtual_config,
            og.app.tr("请填写错误相关信息"),
            defaults,
            config_description,
            config_type,
            None,
        )
        dlg.viewLayout.addWidget(card)

        time_row_label = BodyLabel(og.app.tr("大致发生时间（月/日/时/分）"), dlg)
        dlg.viewLayout.addWidget(time_row_label)

        time_row_widget = QWidget(dlg)
        time_row_layout = QHBoxLayout(time_row_widget)
        time_row_layout.setContentsMargins(0, 0, 0, 0)
        time_row_layout.setSpacing(8)

        month_cb = ComboBox(time_row_widget)
        month_cb.addItems([f"{m:02d}" for m in range(1, now.month + 1)])
        month_cb.setCurrentText(f"{now.month:02d}")
        month_cb.setFixedWidth(82)
        time_row_layout.addWidget(month_cb)

        day_cb = ComboBox(time_row_widget)
        day_cb.setFixedWidth(82)
        time_row_layout.addWidget(day_cb)

        hour_cb = ComboBox(time_row_widget)
        hour_cb.addItems([f"{h:02d}" for h in range(0, 24)])
        hour_cb.setCurrentText(f"{now.hour:02d}")
        hour_cb.setFixedWidth(82)
        time_row_layout.addWidget(hour_cb)

        minute_cb = ComboBox(time_row_widget)
        minute_cb.addItems([f"{mi:02d}" for mi in range(0, 60)])
        minute_cb.setCurrentText(f"{now.minute:02d}")
        minute_cb.setFixedWidth(82)
        time_row_layout.addWidget(minute_cb)
        time_row_layout.addStretch(1)

        dlg.viewLayout.addWidget(time_row_widget)

        def _rebuild_day_options(preferred_day: str | None = None):
            try:
                selected_month = int(month_cb.currentText())
            except Exception:
                selected_month = now.month

            max_day = now.day if selected_month == now.month else calendar.monthrange(now.year, selected_month)[1]

            previous_day = preferred_day or day_cb.currentText() or f"{max_day:02d}"
            day_cb.clear()
            day_cb.addItems([f"{d:02d}" for d in range(1, max_day + 1)])

            if previous_day in [f"{d:02d}" for d in range(1, max_day + 1)]:
                day_cb.setCurrentText(previous_day)
            else:
                day_cb.setCurrentText(f"{max_day:02d}")

        _rebuild_day_options(preferred_day=f"{now.day:02d}")
        month_cb.currentTextChanged.connect(lambda _: _rebuild_day_options())

        def _sync_time_controls(dt):
            month_cb.setCurrentText(f"{dt.month:02d}")
            _rebuild_day_options(preferred_day=f"{dt.day:02d}")
            hour_cb.setCurrentText(f"{dt.hour:02d}")
            minute_cb.setCurrentText(f"{dt.minute:02d}")

        virtual_config.on_reset = _sync_time_controls

        dlg.yesButton.setText(og.app.tr("上传"))
        dlg.cancelButton.setText(og.app.tr("取消"))
        dlg.yesButton.setEnabled(False)

        def _adjust_dialog_width():
            try:
                content_width = max(
                    dlg.widget.sizeHint().width(),
                    card.sizeHint().width(),
                    time_row_widget.sizeHint().width() + 40,
                )
                desired_width = max(680, int(content_width + 96))
                if desired_width > dlg.minimumWidth():
                    dlg.setMinimumWidth(desired_width)
                    dlg.widget.setMinimumWidth(max(620, desired_width - 32))
                if desired_width > dlg.width():
                    dlg.resize(desired_width, dlg.height())
            except Exception:
                pass

        def _timer_check():
            try:
                has = bool((virtual_config.get("错误描述") or "").strip())
                dlg.yesButton.setEnabled(has)
                _adjust_dialog_width()
            except Exception:
                dlg.yesButton.setEnabled(False)

        timer = QTimer(dlg)
        timer.setInterval(200)
        timer.timeout.connect(_timer_check)
        timer.start()
        _timer_check()

        dlg.yesButton.clicked.connect(dlg.accept)
        dlg.cancelButton.clicked.connect(dlg.reject)
        dlg.widget.setMinimumHeight(420)

        accepted = dlg.exec()
        with contextlib.suppress(Exception):
            timer.stop()
        if not accepted:
            return ""

        data = {
            "task": (virtual_config.get("出错的任务") or "").strip(),
            "error_description": (virtual_config.get("错误描述") or "").strip(),
            "reproduction_steps": (virtual_config.get("复现步骤") or "").strip(),
            "time": (
                f"{now.year}-{month_cb.currentText()}-{day_cb.currentText()} "
                f"{hour_cb.currentText()}:{minute_cb.currentText()}"
            ),
        }
        return json.dumps(data, ensure_ascii=False, indent=2)
    except Exception as exc:
        try:
            from ok import Logger

            Logger.get_logger(__name__).exception("prompt_upload_note exception")
            from ok.gui.util.Alert import alert_error

            alert_error(f"{og.app.tr('打开日志上传窗口失败')}: {exc}", tray=True)
        except Exception:
            pass
        return ""


def _upload_logs():
    _start_log_job(upload=True)


def _upload_label() -> str:
    try:
        from ok import og

        app = getattr(og, "app", None)
        if app is not None:
            return app.tr("Upload Logs")
    except Exception:
        pass
    return "Upload Logs"


def install_log_upload_patch():
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from ok.gui.start.StartTab import StartTab
    from ok.ui.qt.kit.buttons import Button
    from ok.ui.qt.shell import diagnostics
    from ok.ui.qt.shell.connection import ConnectionPopover
    from ok.ui.qt.shell.log_page import LogPage

    # Route ok-script 3.x built-in Export Logs actions through our snapshot + dedup exporter.
    diagnostics.export_logs = _export_logs

    original_init = StartTab.__init__

    def patched_init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        self.upload_log_button = PushButton(FluentIcon.SEND, _upload_label())
        self.upload_log_button.clicked.connect(_upload_logs)

        try:
            self.debug_layout.insertWidget(1, self.upload_log_button)
        except Exception:
            self.debug_layout.addWidget(self.upload_log_button)

    StartTab.__init__ = patched_init
    StartTab.export_logs = staticmethod(_export_logs)
    StartTab.upload_logs = staticmethod(_upload_logs)
    StartTab._build_logs_zip = staticmethod(_build_logs_zip)

    if not getattr(ConnectionPopover.__init__, "_log_upload_patched", False):
        original_popover_init = ConnectionPopover.__init__

        def patched_popover_init(self, *args, **kwargs):
            original_popover_init(self, *args, **kwargs)
            self.upload_log_button = Button(_upload_label(), "share", "subtle", "small")
            self.upload_log_button.clicked.connect(_upload_logs)
            root_layout = self.layout()
            if root_layout is not None and root_layout.count() > 0:
                last_item = root_layout.itemAt(root_layout.count() - 1)
                tools_row = last_item.layout() if last_item is not None else None
                if tools_row is not None:
                    tools_row.setSpacing(6)
            extra_tools = getattr(self, "_endfield_extra_tools_layout", None)
            if extra_tools is None:
                extra_tools = QHBoxLayout()
                extra_tools.setSpacing(6)
                extra_tools.addStretch(1)
                self._endfield_extra_tools_layout = extra_tools
                self.layout().addLayout(extra_tools)
            insert_pos = max(0, extra_tools.count() - 1)
            extra_tools.insertWidget(insert_pos, self.upload_log_button)

        patched_popover_init._log_upload_patched = True  # type: ignore[attr-defined]
        ConnectionPopover.__init__ = patched_popover_init

    if not getattr(LogPage.__init__, "_log_upload_patched", False):
        original_log_init = LogPage.__init__

        def patched_log_init(self, *args, **kwargs):
            original_log_init(self, *args, **kwargs)
            self.upload_log_button = Button(_upload_label(), "share", "subtle")
            self.upload_log_button.clicked.connect(_upload_logs)
            with contextlib.suppress(Exception):
                self.export_button.clicked.disconnect()
                self.export_button.clicked.connect(_export_logs)
            root_layout = self.layout()
            if root_layout is not None and root_layout.count() > 0:
                toolbar = root_layout.itemAt(0).layout()
                if toolbar is not None:
                    toolbar.addWidget(self.upload_log_button)

        patched_log_init._log_upload_patched = True  # type: ignore[attr-defined]
        LogPage.__init__ = patched_log_init

    _PATCH_INSTALLED = True

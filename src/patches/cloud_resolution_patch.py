"""Expose the cloud browser viewport in the connection settings."""

import asyncio
from functools import wraps

from src.cloud.resolution import (
    RESOLUTIONS,
    VIEWPORT_TIMEOUT_MESSAGE,
    apply_cloud_resolution,
    load_resolution,
    saved_resolution,
)

_installed = False
VIEWPORT_TIMEOUT = 10


def cloud_browser_open(manager):
    from ok.device.capture_methods.browser import BrowserCaptureMethod

    capture = getattr(manager, "capture_method", None)
    return isinstance(capture, BrowserCaptureMethod) and capture.connected()


def resize_cloud_browser(manager, size, *, expected_page=None):
    """Resize an existing page without starting or closing a browser."""
    from src.cloud.device import browser_selected

    if not browser_selected(manager) or not cloud_browser_open(manager):
        return False
    capture = manager.capture_method
    page = capture.page
    if expected_page is not None and page is not expected_page:
        return False

    async def resize():
        if capture.page is not page or page.is_closed():
            return False
        try:
            await asyncio.wait_for(page.set_viewport_size({"width": size[0], "height": size[1]}), VIEWPORT_TIMEOUT)
        except TimeoutError:
            if capture.page is page and not page.is_closed():
                capture._ef_viewport_unknown_page = page
            return "timeout"
        if capture.page is not page or page.is_closed():
            return False
        capture._ef_viewport_unknown_page = None
        capture._size = size
        capture._next_tap_check = 0.0
        return True

    result = capture.run_in_loop(resize()) if capture.loop.is_running() else False
    if result == "timeout":
        raise TimeoutError(VIEWPORT_TIMEOUT_MESSAGE)
    if not result:
        raise RuntimeError("Could not resize the existing cloud browser")
    return True


def install_cloud_resolution_settings():
    global _installed
    if _installed:
        return

    from ok.task.TaskExecutor import TaskExecutor
    from ok.ui.qt.kit.inputs import ComboBox
    from ok.ui.qt.kit.labels import Label
    from ok.ui.qt.shell.connection import ConnectionPopover
    from PySide6.QtCore import QObject, Signal, Slot
    from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QWidget

    from src.cloud.device import browser_selected
    from src.config import config
    from src.gui.EndfieldPrimitives import ui_tr

    saved = load_resolution()
    config["browser"]["resolution"] = saved_resolution(saved)

    original_init = ConnectionPopover.__init__
    original_refresh = ConnectionPopover._refresh_device_state

    def apply_resolution(owner, size):
        from ok import og

        error = apply_cloud_resolution(saved, size, config["browser"], og.device_manager)
        if error is not None:
            QMessageBox.warning(owner.window(), ui_tr("云游戏分辨率"), ui_tr("当前分辨率已生效，但设置保存失败"))

    class ResizeNotifier(QObject):
        finished = Signal(object)

        def __init__(self, owner, combo):
            super().__init__(owner)
            self.owner = owner
            self.combo = combo
            self.finished.connect(self.on_finished)

        @Slot(object)
        def on_finished(self, error):
            from ok import og

            size, page = self.owner._cloud_resize_pending
            self.owner._cloud_resize_pending = None
            # The browser may have changed while the worker's signal was queued.
            capture = getattr(og.device_manager, "capture_method", None)
            if error is None and (
                getattr(capture, "page", None) is not page or page.is_closed() or capture._size != size
            ):
                error = RuntimeError("Cloud browser changed during resize")
            if error:
                self.combo.setCurrentIndex(RESOLUTIONS.index(config["browser"]["resolution"]))
            else:
                apply_resolution(self.owner, size)
            self.owner._refresh_device_state()
            self.owner.changed.emit()
            if error:
                message = ui_tr(VIEWPORT_TIMEOUT_MESSAGE) if isinstance(error, TimeoutError) else str(error)
                QMessageBox.warning(self.owner.window(), ui_tr("云游戏分辨率"), message)

    @wraps(original_init)
    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(Label(ui_tr("云游戏分辨率"), "secondary"))
        combo = ComboBox([f"{w}×{h}" for w, h in RESOLUTIONS], row)
        combo.setCurrentIndex(RESOLUTIONS.index(config["browser"]["resolution"]))
        layout.addWidget(combo, 1)
        self._cloud_resize_pending = None
        self._cloud_resize_notifier = ResizeNotifier(self, combo)

        def save(index):
            from ok import og

            if self._cloud_resize_pending or not 0 <= index < len(RESOLUTIONS):
                return
            size = RESOLUTIONS[index]
            manager = og.device_manager
            connected = browser_selected(manager) and cloud_browser_open(manager)
            capture = manager.capture_method if connected else None
            viewport_unknown = (
                capture is not None and getattr(capture, "_ef_viewport_unknown_page", None) is capture.page
            )
            if connected and (capture._size != size or viewport_unknown):
                page = manager.capture_method.page
                self._cloud_resize_pending = (size, page)
                notifier = self._cloud_resize_notifier

                def resize():
                    error = None
                    try:
                        if not resize_cloud_browser(manager, size, expected_page=page):
                            error = RuntimeError("Cloud browser changed during resize")
                    except Exception as exc:
                        error = exc
                    notifier.finished.emit(error)

                if not manager.handler.post(resize):
                    notifier.finished.emit(RuntimeError("Device manager is unavailable"))
            else:
                # Selecting the same size again also retries a failed save.
                apply_resolution(self, size)
                self.changed.emit()
            self._refresh_device_state()

        combo.activated.connect(save)
        self._cloud_resolution_row = row
        layout_index = self.layout().indexOf(self.capture_group)
        self.layout().insertWidget(layout_index + 1, row)
        row.hide()

    @wraps(original_refresh)
    def refresh(self, *args, **kwargs):
        result = original_refresh(self, *args, **kwargs)
        row = getattr(self, "_cloud_resolution_row", None)
        if row is not None:
            from ok import og

            row.setVisible(browser_selected(og.device_manager))
            row.setEnabled(og.executor.paused and not getattr(self, "_cloud_resize_pending", False))
            if self.isVisible():
                self.reposition()
        return result

    # The native client keeps its minimum size. Browser viewports may be 720p.
    check_resolution = TaskExecutor.check_frame_and_resolution

    @wraps(check_resolution)
    def check_browser_resolution(self, supported_ratio, min_size, *args, **kwargs):
        if min_size and browser_selected(self):
            width, height = config["browser"]["resolution"]
            min_size = (min(min_size[0], width), min(min_size[1], height))
        return check_resolution(self, supported_ratio, min_size, *args, **kwargs)

    ConnectionPopover.__init__ = init
    ConnectionPopover._refresh_device_state = refresh
    TaskExecutor.check_frame_and_resolution = check_browser_resolution
    _installed = True

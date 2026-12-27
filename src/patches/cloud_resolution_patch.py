"""Expose the cloud browser viewport in the connection settings."""

from functools import wraps

from src.cloud.resolution import RESOLUTIONS, load_resolution, resolution_key, saved_resolution

_installed = False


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
        await page.set_viewport_size({"width": size[0], "height": size[1]})
        if capture.page is not page or page.is_closed():
            return False
        capture._size = size
        capture._next_tap_check = 0.0
        return True

    if not capture.loop.is_running() or not capture.run_in_loop(resize()):
        raise RuntimeError("Could not resize the existing cloud browser")
    return True


def install_cloud_resolution_settings():
    global _installed
    if _installed:
        return

    from src.config import config
    from ok.ui.qt.shell.connection import ConnectionPopover
    from ok.task.TaskExecutor import TaskExecutor
    from src.cloud.device import browser_selected
    from src.gui.EndfieldPrimitives import ui_tr
    from ok.ui.qt.kit.inputs import ComboBox
    from ok.ui.qt.kit.labels import Label
    from PySide6.QtCore import QObject, Signal, Slot
    from PySide6.QtWidgets import QMessageBox
    from PySide6.QtWidgets import QHBoxLayout, QWidget

    saved = load_resolution()
    config["browser"]["resolution"] = saved_resolution(saved)

    original_init = ConnectionPopover.__init__
    original_refresh = ConnectionPopover._refresh_device_state

    def save_resolution(size):
        from ok import og

        # A new browser must see the applied size even while preferences are written.
        config["browser"]["resolution"] = size
        manager = og.device_manager
        if manager is not None:
            manager.browser_config["resolution"] = size
            manager.update_browser_device()
        saved["resolution"] = resolution_key(size)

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
                self.combo.setCurrentIndex(RESOLUTIONS.index(saved_resolution(saved)))
            else:
                save_resolution(size)
            self.owner._refresh_device_state()
            self.owner.changed.emit()
            if error:
                QMessageBox.warning(self.owner.window(), ui_tr("云游戏分辨率"), str(error))

    @wraps(original_init)
    def init(self, *args, **kwargs):
        original_init(self, *args, **kwargs)
        row = QWidget(self)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(Label(ui_tr("云游戏分辨率"), "secondary"))
        combo = ComboBox([f"{w}×{h}" for w, h in RESOLUTIONS], row)
        combo.setCurrentIndex(RESOLUTIONS.index(saved_resolution(saved)))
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
            if connected and manager.capture_method._size != size:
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
            elif size != saved_resolution(saved):
                save_resolution(size)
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

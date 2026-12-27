"""Expose the cloud browser viewport in the connection settings."""

from functools import wraps

from src.cloud.resolution import RESOLUTIONS, load_resolution, resolution_key, saved_resolution

_installed = False


def restart_cloud_browser(manager, size):
    """Recreate the capture and interaction with the new viewport on the device worker."""
    from src.cloud.device import browser_selected

    if not browser_selected(manager):
        return
    capture = manager.capture_method
    manager.capture_method = None
    manager.interaction = None
    if capture is not None:
        capture.close()
    manager.do_start()
    capture = manager.capture_method
    if capture is None or not capture.connected() or capture._size != size:
        raise RuntimeError("Cloud browser did not start with the selected resolution")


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

    class RestartNotifier(QObject):
        finished = Signal(object)

        def __init__(self, owner):
            super().__init__(owner)
            self.owner = owner
            self.finished.connect(self.on_finished)

        @Slot(object)
        def on_finished(self, error):
            self.owner._cloud_restart_pending = False
            self.owner._refresh_device_state()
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
        combo.setToolTip(ui_tr("切换后自动重启浏览器"))
        layout.addWidget(combo, 1)
        self._cloud_restart_pending = False
        self._cloud_restart_notifier = RestartNotifier(self)

        def save(index):
            if not 0 <= index < len(RESOLUTIONS):
                return
            size = RESOLUTIONS[index]
            if size == saved_resolution(saved):
                return
            saved["resolution"] = resolution_key(size)
            config["browser"]["resolution"] = size
            from ok import og

            manager = og.device_manager
            if manager is not None:
                manager.browser_config["resolution"] = size
                manager.update_browser_device()
            if manager is not None and browser_selected(manager):
                self._cloud_restart_pending = True
                notifier = self._cloud_restart_notifier

                def restart():
                    error = None
                    try:
                        restart_cloud_browser(manager, size)
                    except Exception as exc:
                        error = exc
                    notifier.finished.emit(error)

                if not manager.handler.post(restart):
                    notifier.finished.emit(RuntimeError("Device manager is unavailable"))
            self._refresh_device_state()
            self.changed.emit()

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
            row.setEnabled(og.executor.paused and not getattr(self, "_cloud_restart_pending", False))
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

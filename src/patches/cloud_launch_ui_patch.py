"""Show the cloud queue in the existing run bar while startup is waiting."""

from functools import wraps


def install_cloud_launch_ui():
    from ok import og
    from ok.ui.qt.shell.run_bar import RunBar

    from src.cloud.device import browser_selected

    refresh = RunBar.refresh
    if getattr(refresh, "_ef_cloud_launch_ui", False):
        return

    @wraps(refresh)
    def refresh_with_cloud_queue(self):
        refresh(self)
        manager = getattr(og, "device_manager", None)
        capture = getattr(manager, "capture_method", None)
        launch = getattr(capture, "_ef_cloud_launch_state", None)
        if self._starting and browser_selected(manager) and launch is not None and launch.phase == "queue":
            self.elapsed_label.hide()
            self.message_label.setText(og.app.tr("排队中") if og.app is not None else "排队中")
            self.message_label.show()

    refresh_with_cloud_queue._ef_cloud_launch_ui = True
    RunBar.refresh = refresh_with_cloud_queue

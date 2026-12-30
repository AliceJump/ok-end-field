"""Keep browser shutdown from terminating a native game process."""

from functools import wraps

from src.cloud.device import browser_selected, close_cloud_browser

_installed = False


def install_cloud_device_label_patch():
    from ok.ui.qt.shell import connection

    original = connection.device_label
    if getattr(original, "_ef_cloud_label", False) is True:
        return

    @wraps(original)
    def device_label(device):
        if device.get("device") == "browser":
            return " ".join(str(part) for part in (device.get("nick"), device.get("address")) if part)
        return original(device)

    device_label._ef_cloud_label = True
    connection.device_label = device_label


def install_cloud_device_patch():
    global _installed
    if _installed:
        return

    from ok.device.DeviceManager import DeviceManager

    from src.cloud.session import install_cloud_session_wait
    from src.cloud.start_game import install_cloud_start_game
    from src.cloud.startup import install_cloud_launch_gate
    from src.patches.cloud_launch_ui_patch import install_cloud_launch_ui
    from src.patches.cloud_resolution_patch import install_cloud_resolution_settings

    install_cloud_device_label_patch()
    install_cloud_resolution_settings()
    install_cloud_launch_gate()
    install_cloud_session_wait()
    install_cloud_start_game()
    install_cloud_launch_ui()

    stop = DeviceManager.stop_hwnd

    @wraps(stop)
    def guarded_stop(self):
        if browser_selected(self):
            close_cloud_browser(self)
            return
        return stop(self)

    DeviceManager.stop_hwnd = guarded_stop
    _installed = True

"""Resolve the selected device at the time of an operation."""


def browser_selected(executor) -> bool:
    manager = executor if hasattr(executor, "get_preferred_device") else getattr(executor, "device_manager", None)
    preferred = manager.get_preferred_device() if manager is not None else None
    return bool(preferred and preferred.get("device") == "browser")


def close_cloud_browser(manager):
    """Release the managed browser so the next launch gets a fresh event loop."""
    from ok.core.events import communicate
    from ok.device.capture_methods.browser import BrowserCaptureMethod

    capture = manager.capture_method
    if not isinstance(capture, BrowserCaptureMethod):
        return
    capture.close()
    if manager.capture_method is capture:
        manager.capture_method = None
        manager.interaction = None
        manager.update_browser_device()
        communicate.adb_devices.emit(True)

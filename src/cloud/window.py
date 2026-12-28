"""Fit the native cloud browser window to its configured video viewport on Windows."""

import threading
from functools import lru_cache

from ok import Logger, og

logger = Logger.get_logger(__name__)
MAX_MEASUREMENT_FAILURES = 3
MAX_WINDOW_ADJUSTMENTS = 3


class InvalidWindowMeasurement(Exception):
    """The window geometry is temporarily unavailable or inconsistent."""


@lru_cache(maxsize=32)
def warn_window_too_large(viewport, monitor_rect):
    logger.warning(f"Cloud viewport {viewport} cannot fit on monitor {monitor_rect}; select a smaller cloud resolution")


def window_adjustment(
    window_rect, client_origin, client_size, renderer_origin, viewport, monitor_rect, renderer_size=None
):
    """Return a window position and size using measured client and toolbar dimensions."""
    left, top, right, bottom = window_rect
    cx, cy = client_origin
    cw, ch = client_size
    rx, ry = renderer_origin
    vw, vh = viewport
    ml, mt, mr, mb = monitor_rect
    if (
        min(cw, ch, vw, vh, right - left, bottom - top, mr - ml, mb - mt) <= 0
        or not left <= cx <= rx < cx + cw <= right
        or not top <= cy <= ry < cy + ch <= bottom
    ):
        raise InvalidWindowMeasurement("Invalid window, client, renderer or monitor geometry")
    available_w, available_h = cx + cw - rx, cy + ch - ry
    if renderer_size is None:
        # Without a measurement, only grow to avoid clipping.
        available_w, available_h = min(vw, available_w), min(vh, available_h)
    else:
        rw, rh = renderer_size
        if min(rw, rh) <= 0:
            raise InvalidWindowMeasurement("Invalid renderer size")
        # CDP can already have shrunk the renderer. Include the blank space
        # around it unless the renderer itself is still short of the target.
        if rw < vw:
            available_w = min(rw, available_w)
        if rh < vh:
            available_h = min(rh, available_h)
    width = right - left + vw - available_w
    height = bottom - top + vh - available_h
    if vw > mr - ml or vh > mb - mt:
        warn_window_too_large(tuple(viewport), tuple(monitor_rect))
        return (ml, mt, right - left, bottom - top) if (left, top) != (ml, mt) else None
    # Prefer the monitor's top-left. If the browser is larger than the
    # monitor, keep the renderer visible and let the browser chrome overhang.
    x = ml if width <= mr - ml else ml - (rx - left)
    y = mt if height <= mb - mt else mt - (ry - top)
    if (x, y, width, height) == (left, top, right - left, bottom - top):
        return None
    return x, y, width, height


def ready_window(capture, process, hwnd):
    """Only operate on the framework's live, restored browser window."""
    import win32con
    import win32gui
    import win32process

    return (
        capture.hwnd == hwnd
        and getattr(capture.browser, "_process", None) is process
        and process.poll() is None
        and capture.connected()
        and win32gui.IsWindow(hwnd)
        and win32gui.IsWindowVisible(hwnd)
        and win32process.GetWindowThreadProcessId(hwnd)[1] == process.pid
        and win32gui.GetClassName(hwnd) == "Chrome_WidgetWin_1"
        and not win32gui.IsIconic(hwnd)
        and win32gui.GetWindowPlacement(hwnd)[1] != win32con.SW_SHOWMAXIMIZED
    )


def measure_cloud_window(capture, hwnd):
    import win32api
    import win32con
    import win32gui

    # ok-script exposes the visible renderer in screen coordinates. Chromium
    # runs at device scale 1, so do not rescale the configured viewport by DPI.
    renderer = capture.get_viewport_rect()
    if not renderer:
        raise InvalidWindowMeasurement("Browser renderer not ready")
    _, _, cw, ch = win32gui.GetClientRect(hwnd)
    monitor = win32api.GetMonitorInfo(win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST))
    return window_adjustment(
        win32gui.GetWindowRect(hwnd),
        win32gui.ClientToScreen(hwnd, (0, 0)),
        (cw, ch),
        renderer[:2],
        capture._size,
        monitor["Monitor"],
        (renderer[2] - renderer[0], renderer[3] - renderer[1]),
    )


def adjust_cloud_window(capture, process, hwnd):
    import win32con
    import win32gui

    adjustment = measure_cloud_window(capture, hwnd)
    if not adjustment:
        return False
    if not ready_window(capture, process, hwnd):
        raise InvalidWindowMeasurement("Cloud window changed during measurement")
    x, y, width, height = adjustment
    # Chromium can clamp the width to the monitor's maximum tracking size,
    # leaving a few renderer pixels clipped. Keep the measured size.
    flags = win32con.SWP_NOZORDER | win32con.SWP_NOACTIVATE | win32con.SWP_NOSENDCHANGING
    win32gui.SetWindowPos(hwnd, 0, x, y, width, height, flags)
    logger.info(f"Adjusted cloud browser window to {width}x{height}")
    return True


class CloudWindowFitter:
    """Adjust and verify each window once per browser process lifetime."""

    def __init__(self):
        self.process = None
        self.viewport = None
        self.completed = set()
        self.pending = set()
        self.failures = {}
        self.adjustments = {}

    def check(self, capture):
        process = getattr(getattr(capture, "browser", None), "_process", None)
        if process is not self.process:
            self.process = process
            self.completed.clear()
            self.pending.clear()
            self.failures.clear()
            self.adjustments.clear()
        viewport = getattr(capture, "_size", None)
        if viewport != self.viewport:
            self.viewport = viewport
            self.completed.clear()
            self.pending.clear()
            self.failures.clear()
            self.adjustments.clear()
        hwnd = capture.hwnd
        if not hwnd or process is None:
            return
        key = (process.pid, hwnd)
        if key in self.completed or self.failures.get(key, 0) >= MAX_MEASUREMENT_FAILURES:
            return
        import pywintypes

        try:
            if not ready_window(capture, process, hwnd):
                return
            if key in self.pending:
                if not measure_cloud_window(capture, hwnd):
                    self.pending.remove(key)
                    self.completed.add(key)
                elif self.adjustments.get(key, 0) >= MAX_WINDOW_ADJUSTMENTS:
                    logger.warning("Cloud browser window still does not fit after adjustment")
                    self.pending.remove(key)
                    self.completed.add(key)
                elif adjust_cloud_window(capture, process, hwnd):
                    self.adjustments[key] = self.adjustments.get(key, 0) + 1
            elif adjust_cloud_window(capture, process, hwnd):
                self.pending.add(key)
                self.adjustments[key] = 1
            else:
                self.completed.add(key)
            self.failures.pop(key, None)
        except (InvalidWindowMeasurement, OSError, pywintypes.error) as error:
            count = self.failures.get(key, 0) + 1
            self.failures[key] = count
            if count == MAX_MEASUREMENT_FAILURES:
                logger.warning(f"Could not measure cloud window after {count} attempts: {error}")
                self.pending.discard(key)


def monitor_cloud_window(exit_event):
    """Watch for new browser windows until the application exits."""
    if exit_event is None:
        return

    def monitor():
        from ok.device.capture_methods.browser import BrowserCaptureMethod

        from src.cloud.device import browser_selected

        fitter = CloudWindowFitter()
        while not exit_event.wait(2):
            try:
                manager = getattr(og, "device_manager", None)
                capture = getattr(manager, "capture_method", None)
                if browser_selected(manager) and isinstance(capture, BrowserCaptureMethod):
                    fitter.check(capture)
            except Exception as error:
                logger.debug(f"Could not measure cloud browser window: {error}")

    threading.Thread(target=monitor, name="CloudWindowGeometry", daemon=True).start()

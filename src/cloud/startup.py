"""Allow the cloud browser to open when an explicit run is started."""

from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps

_launch_allowed = ContextVar("cloud_launch_allowed", default=False)


@contextmanager
def allow_cloud_launch():
    token = _launch_allowed.set(True)
    try:
        yield
    finally:
        _launch_allowed.reset(token)


def install_cloud_launch_gate():
    from ok.core.start_controller import StartController
    from ok.device.capture_methods.browser import BrowserCaptureMethod

    start = StartController._do_start
    browser_start = BrowserCaptureMethod.start_browser
    if getattr(start, "_ef_cloud_launch_gate", False):
        return

    @wraps(start)
    def start_run(self, *args, **kwargs):
        with allow_cloud_launch():
            return start(self, *args, **kwargs)

    @wraps(browser_start)
    def start_browser(self, *args, **kwargs):
        if not _launch_allowed.get():
            return None
        # Device selection can create the capture before the browser is opened.
        # Refresh its cached viewport from the latest settings at launch time.
        if not self.connected():
            self._size = tuple(self.config.get("resolution", self._size))
        return browser_start(self, *args, **kwargs)

    start_run._ef_cloud_launch_gate = True
    StartController._do_start = start_run
    BrowserCaptureMethod.start_browser = start_browser

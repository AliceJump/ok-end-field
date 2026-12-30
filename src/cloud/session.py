"""Wait for the cloud stream before starting game tasks."""

import asyncio
import time
from functools import wraps

from ok import Logger, og

from src.cloud.start_game import _has_live_stream
from src.cloud.resolution import VIEWPORT_TIMEOUT_MESSAGE

logger = Logger.get_logger(__name__)


def suspend_cloud_launch(manager):
    from ok.device.capture_methods.browser import BrowserCaptureMethod
    from src.cloud.device import browser_selected

    capture = getattr(manager, "capture_method", None)
    if browser_selected(manager) and isinstance(capture, BrowserCaptureMethod):
        launch = getattr(capture, "_ef_cloud_launch_state", None)
        if launch is not None:
            launch.suspended = True


_PAGE_STATE = r"""() => {
  const text = document.body?.innerText || '';
  if (text.includes('排队中') || text.includes('预计等待时间') ||
      /^\s*退出排队\s*$/m.test(text)) return 'queue';
  if (text.includes('游戏启动中') || text.includes('正在检测网络环境') ||
      text.includes('游戏正在重连中')) return 'starting';
  if (text.includes('请输入手机号') || text.includes('请输入验证码') ||
      text.includes('密码登录')) return 'login';
  return 'unknown';
}"""


async def cloud_page_state(page):
    if await _has_live_stream(page):
        return "stream"
    for frame in page.frames:
        try:
            state = await frame.evaluate(_PAGE_STATE)
            if state in ("queue", "starting", "login"):
                return state
        except Exception:
            continue
    return "unknown"


def wait_for_cloud_stream(controller, capture):
    """Wait for video; an acknowledged launch can queue indefinitely until cancelled."""
    launch = getattr(capture, "_ef_cloud_launch_state", None)
    if controller.exit_event.is_set() or controller._cancelled():
        if launch is not None:
            launch.suspended = True
        return False
    if launch is not None:
        launch.resume()
    deadline = time.monotonic() + controller.start_timeout
    previous = None
    previous_phase = "launching"
    while not controller.exit_event.is_set() and not controller._cancelled():
        if not capture.connected() or not capture.loop.is_running():
            if launch is not None:
                launch.suspended = True
            return False
        state = capture.run_in_loop(asyncio.wait_for(cloud_page_state(capture.page), timeout=8))
        now = time.monotonic()
        if state == "stream":
            if controller.exit_event.is_set() or controller._cancelled():
                if launch is not None:
                    launch.suspended = True
                return False
            return True
        if state != previous:
            logger.info(f"Cloud game page state: {state}")
            previous = state
        if launch is not None:
            if state == "queue":
                launch.observe(None, queue_visible=True)
            elif state == "starting":
                launch.starting()
        phase = launch.phase if launch is not None else ("queue" if state == "queue" else "launching")
        if state in ("login", "starting"):
            phase = "launching"
        if phase != previous_phase:
            logger.info(f"Cloud launch phase: {phase}")
            if phase == "launching":
                deadline = now + controller.start_timeout
            if getattr(controller, "starting", False):
                from ok.core.events import communicate

                seconds = 0 if phase == "queue" else int(controller.start_timeout)
                communicate.starting_emulator.emit(False, None, seconds)
            previous_phase = phase
        if phase == "queue":
            deadline = now + controller.start_timeout
        elif now >= deadline:
            logger.warning("Timed out waiting for cloud game stream")
            if launch is not None:
                launch.suspended = True
            return False
        time.sleep(2)
    if launch is not None:
        launch.suspended = True
    return False


def install_cloud_session_wait():
    from ok.core.start_controller import StartController
    from ok.core.events import communicate
    from ok.device.capture_methods.browser import BrowserCaptureMethod
    from src.cloud.device import browser_selected

    original = StartController._wait_until_device_ready
    cancel_start = StartController.cancel_start
    cancel_task = StartController.cancel_task
    if getattr(original, "_ef_cloud_session_wait", False):
        return

    @wraps(original)
    def wait_ready(self, *args, **kwargs):
        ready = False
        try:
            ready = original(self, *args, **kwargs)
        finally:
            if not ready:
                suspend_cloud_launch(og.device_manager)
        if not ready:
            return False
        manager = og.device_manager
        capture = getattr(manager, "capture_method", None)
        if browser_selected(manager) and isinstance(capture, BrowserCaptureMethod):
            if capture.page is not None and getattr(capture, "_ef_viewport_unknown_page", None) is capture.page:
                suspend_cloud_launch(manager)
                communicate.starting_emulator.emit(
                    True, self.tr(VIEWPORT_TIMEOUT_MESSAGE), 0
                )
                return False
            if wait_for_cloud_stream(self, capture):
                return True
            if self.exit_event.is_set() or self._cancelled():
                return False
            communicate.starting_emulator.emit(True, self.tr("Start game timeout!"), 0)
            return False
        return True

    @wraps(cancel_start)
    def cancel_cloud_start(self, *args, **kwargs):
        result = cancel_start(self, *args, **kwargs)
        suspend_cloud_launch(og.device_manager)
        return result

    @wraps(cancel_task)
    def cancel_cloud_task(self, task, *args, **kwargs):
        result = cancel_task(self, task, *args, **kwargs)
        if result and self.__dict__.get("_active_task") is task and self._cancel_requested.is_set():
            suspend_cloud_launch(og.device_manager)
        return result

    wait_ready._ef_cloud_session_wait = True
    StartController._wait_until_device_ready = wait_ready
    StartController.cancel_start = cancel_cloud_start
    StartController.cancel_task = cancel_cloud_task

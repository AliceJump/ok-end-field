"""Start the cloud stream when the website displays its launch button."""

import asyncio
import os
import time
from functools import wraps
from urllib.parse import urlsplit

import cv2
import numpy as np
from ok import Logger
from ok.feature.FeatureSet import FeatureSet

from src.data.FeatureList import FeatureList as fL

logger = Logger.get_logger(__name__)


class CloudLaunchState:
    """Track the launch request and the same two-frame button stability check used for clicks."""

    def __init__(self):
        self.phase = "launching"
        self.requested = False
        self.attempts = 0
        self.last_click = float("-inf")
        self.previous = None
        self.samples = 0
        self.suspended = False
        self.starting_seen = False

    def resume(self):
        if self.suspended:
            # A failed launch needs a fresh click before inferring queue again.
            # Keep the request when the existing browser may still be queued.
            if self.starting_seen and self.phase == "launching":
                self.requested = False
            self.starting_seen = False
            self.suspended = False
            self.attempts = 0
            self.last_click = float("-inf")
            self.previous = None
            self.samples = 0

    def observe(self, center, *, queue_visible=False):
        if queue_visible:
            self.requested = True
            self.starting_seen = False
            self.phase = "queue"
            self.previous = None
            self.samples = 0
            return False
        if self.starting_seen:
            # Unknown pages after starting must not imply another queue.
            return False
        stable = (
            center is not None
            and self.previous is not None
            and max(abs(a - b) for a, b in zip(center, self.previous)) <= 4
        )
        self.previous = center
        self.samples += 1
        if self.requested and self.samples >= 2:
            self.phase = "launching" if stable else "queue"
        return stable

    def clicked(self, now):
        self.requested = True
        self.starting_seen = False
        self.attempts += 1
        self.last_click = now
        self.phase = "launching"
        # Evaluate two new observations after the click.
        self.previous = None
        self.samples = 0

    def waiting_for_login(self):
        self.starting_seen = False
        self.phase = "launching"
        self.previous = None
        self.samples = 0

    def starting(self):
        self.starting_seen = self.requested
        self.phase = "launching"
        self.previous = None
        self.samples = 0

_LIVE_STREAM = """() => {
  const live = t => t && t.kind === 'video' && t.readyState === 'live' && !t.muted;
  if ([...document.querySelectorAll('video')].some(v =>
      v.srcObject instanceof MediaStream && v.srcObject.getVideoTracks().some(live))) return true;
  return (window.__okPeerConnections || []).some(ref => {
    const pc = ref.deref();
    return pc && pc.signalingState !== 'closed' && pc.getReceivers().some(r => live(r.track));
  });
}"""


def _same_page(current, target):
    current, target = urlsplit(current or ""), urlsplit(target or "")
    return (current.scheme, current.netloc, current.path.rstrip("/")) == (
        target.scheme, target.netloc, target.path.rstrip("/")
    ) and bool(target.netloc)


def _make_features():
    from src.config import config

    settings = config["template_matching"]
    return FeatureSet(
        False,
        settings["coco_feature_json"],
        settings.get("default_horizontal_variance", 0.002),
        settings.get("default_vertical_variance", 0.002),
        settings.get("default_threshold", 0.8),
        hcenter_features=settings.get("hcenter_features"),
        vcenter_features=settings.get("vcenter_features"),
        template_folder=settings.get("template_folder", os.path.join("assets", "templates")),
    )


async def _has_live_stream(page):
    # The framework can receive WebRTC video from a child frame as well.
    for frame in page.frames:
        try:
            if await frame.evaluate(_LIVE_STREAM):
                return True
        except Exception:
            # A frame may be detached while the page is loading.
            continue
    return False


async def _watch_start_button(capture):
    """Wait for manual sign-in if needed, then click the website's launch button."""
    from src.cloud.session import cloud_page_state

    page = capture.page
    target = capture.config.get("url")
    features = None
    launch = capture._ef_cloud_launch_state
    reported_error = False
    while page is capture.page and page is not None and not page.is_closed() and not capture.exit_event.is_set():
        try:
            if launch.suspended:
                await asyncio.sleep(2)
                continue
            if _same_page(page.url, target):
                # A reused page may already have a stream. Never click inside it.
                state = await cloud_page_state(page)
                if state == "stream":
                    logger.info("Cloud game stream is already active")
                    return
                if state == "login":
                    launch.waiting_for_login()
                    await asyncio.sleep(2)
                    continue
                if state == "starting":
                    launch.starting()
                    await asyncio.sleep(2)
                    continue
                if state == "queue":
                    launch.observe(None, queue_visible=True)
                    await asyncio.sleep(2)
                    continue
                data = await page.screenshot(type="png", timeout=10000)
                frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR) if data else None
                if frame is not None:
                    if features is None:
                        features = _make_features()
                    matches = features.find_one_feature(frame, fL.cloud_start_game, threshold=0.88, limit=1)
                    match = matches[0] if matches else None
                    now = time.monotonic()
                    center = (match.x + match.width / 2, match.y + match.height / 2) if match is not None else None
                    stable = launch.observe(center)
                    if stable and launch.attempts < 2 and now - launch.last_click >= 15:
                        # The page can navigate or start streaming while the screenshot is in flight.
                        state = await cloud_page_state(page)
                        if state == "stream" or page is not capture.page or page.is_closed():
                            return
                        if capture.exit_event.is_set():
                            return
                        if launch.suspended or state != "unknown" or not _same_page(page.url, target):
                            await asyncio.sleep(2)
                            continue
                        # Screenshot coordinates are CSS viewport pixels at device scale 1.
                        await page.mouse.click(*center, delay=50)
                        launch.clicked(now)
                        logger.info(f"Clicked cloud start game button at {center}")
                reported_error = False
            else:
                launch.waiting_for_login()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            # A failed capture is not evidence that the button disappeared.
            launch.previous = None
            launch.samples = 0
            if not reported_error:
                logger.warning(f"Cloud start button check failed: {exc}")
                reported_error = True
        await asyncio.sleep(2)


def install_cloud_start_game():
    """Attach the watcher to browser startup without blocking device initialization."""
    from ok.device.capture_methods.browser import BrowserCaptureMethod

    launch = BrowserCaptureMethod._launch_browser_async
    if getattr(launch, "_ef_cloud_start", False):
        return
    close = BrowserCaptureMethod.close

    @wraps(launch)
    async def launch_with_start(self, *args, **kwargs):
        result = await launch(self, *args, **kwargs)
        from src.config import config

        if self.capture_mode == "webrtc" and _same_page(self.config.get("url"), config["browser"]["url"]):
            old = getattr(self, "_ef_cloud_start_task", None)
            if old is not None:
                old.cancel()
            self._ef_cloud_launch_state = CloudLaunchState()
            # The readiness check must succeed before the watcher can click.
            self._ef_cloud_launch_state.suspended = True
            self._ef_cloud_start_task = asyncio.create_task(_watch_start_button(self))
        return result

    @wraps(close)
    def close_with_start(self, *args, **kwargs):
        task = getattr(self, "_ef_cloud_start_task", None)
        if task is not None and not task.done() and self.loop.is_running():
            self.loop.call_soon_threadsafe(task.cancel)
        self._ef_cloud_start_task = None
        self._ef_cloud_launch_state = None
        return close(self, *args, **kwargs)

    launch_with_start._ef_cloud_start = True
    BrowserCaptureMethod._launch_browser_async = launch_with_start
    BrowserCaptureMethod.close = close_with_start

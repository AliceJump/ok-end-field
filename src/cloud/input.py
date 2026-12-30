"""Small adapters for operations shared by browser and native tasks."""

import asyncio
import logging
from contextlib import contextmanager
from dataclasses import dataclass
from functools import partial
from math import ceil, hypot
from time import sleep

from ok import TaskDisabledException

logger = logging.getLogger(__name__)

_MOUSE_RETURN_DELAY = 0.1

_INSTALL_WARP = """([x, y]) => {
    if (window.__efCloudWarp) return false;
    const stop = e => {
        if (document.pointerLockElement || (Math.abs(e.clientX - x) <= 1 && Math.abs(e.clientY - y) <= 1)) {
            e.stopImmediatePropagation();
        }
    };
    const types = ['pointerrawupdate', 'pointermove', 'mousemove'];
    for (const type of types) window.addEventListener(type, stop, true);
    window.__efCloudWarp = () => {
        for (const type of types) window.removeEventListener(type, stop, true);
        delete window.__efCloudWarp;
    };
    return true;
}"""
_REMOVE_WARP = "() => { window.__efCloudWarp?.(); }"


@dataclass(frozen=True)
class InputTarget:
    executor: object
    interaction: object
    device: str
    page: object = None

    @classmethod
    def bind(cls, executor):
        from ok.device.interaction_methods.browser import BrowserInteraction

        preferred = executor.device_manager.get_preferred_device()
        device = (preferred or {}).get("device")
        interaction = executor.interaction
        if interaction is None:
            raise TaskDisabledException("Input interaction unavailable")
        if device == "browser":
            if not isinstance(interaction, BrowserInteraction):
                raise TaskDisabledException("Browser interaction unavailable")
            capture = interaction.capture
            page = capture.page
            if page is None or page.is_closed() or not capture.loop.is_running():
                raise TaskDisabledException("Browser page unavailable")
        elif device == "windows" and not isinstance(interaction, BrowserInteraction):
            page = None
        else:
            raise TaskDisabledException("Input device unavailable")
        return cls(executor, interaction, device, page)

    def check(self):
        preferred = self.executor.device_manager.get_preferred_device()
        if (not preferred or preferred.get("device") != self.device
                or self.executor.interaction is not self.interaction):
            raise TaskDisabledException("Input device changed")
        if self.page is not None:
            capture = self.interaction.capture
            if capture.page is not self.page or self.page.is_closed() or not capture.loop.is_running():
                raise TaskDisabledException("Browser page changed or closed")

    def run(self, action, *, cleanup=False):
        """Run on the captured page and propagate errors swallowed by the framework runner."""
        capture = self.interaction.capture
        if not capture.loop.is_running() or self.page.is_closed():
            raise TaskDisabledException("Browser page unavailable")

        async def execute():
            try:
                if not cleanup:
                    self.check()
                return True, await action(self.page)
            except Exception as exc:
                return False, exc

        result = capture.run_in_loop(execute())
        if result is None:
            raise TaskDisabledException("Browser event loop unavailable")
        success, value = result
        if not success:
            raise value
        return value


def browser_scroll_at_cursor(target, delta):
    # Windows wheel data uses 120 units per detent. BrowserInteraction uses 100 pixels per unit.
    amount = delta / 120.0
    target.run(lambda page: page.mouse.wheel(0, -100 * amount))


def browser_click_bound(target, x, y, down_time):
    async def click(page):
        await page.mouse.move(x, y)
        target.check()
        # The CDP client records the button before dispatching the press.
        try:
            await page.mouse.down(button="left")
            await asyncio.sleep(down_time)
        except BaseException:
            try:
                await page.mouse.up(button="left")
            except (Exception, asyncio.CancelledError):
                logger.exception("Failed to release left mouse button")
            raise
        else:
            await page.mouse.up(button="left")

    target.run(click)


@contextmanager
def held_key(task, key, *, target=None):
    executor = task.executor
    interaction = target.interaction if target is not None else executor.interaction
    key = task.validate_key(key)
    executor.reset_scene()
    if target is None:
        interaction.send_key_down(key)
        release = partial(interaction.send_key_up, key)
    else:
        target.check()
        mapped = interaction._map_key(key)
        press_started = False

        async def press(page):
            nonlocal press_started
            # Only arm cleanup after the in-loop target check, before CDP mutates its modifiers.
            press_started = True
            await page.keyboard.down(mapped)

        def release():
            if press_started:
                target.run(lambda page: page.keyboard.up(mapped), cleanup=True)

    try:
        if target is not None:
            target.run(press)
        yield
    except BaseException:
        try:
            release()
        except (Exception, asyncio.CancelledError):
            logger.exception("Failed to release held key")
        raise
    else:
        release()


def browser_move_path(interaction, start, end, duration, *, check_enabled):
    """Move along the native smooth-drag path without changing button state."""
    check_enabled(check_pause=False)
    interaction.move(*start)
    steps = max(1, round(max(hypot(end[0] - start[0], end[1] - start[1]) / 5, duration / 0.02)))
    for step in range(1, steps + 1):
        check_enabled(check_pause=False)
        ratio = step / steps
        interaction.move(round(start[0] + (end[0] - start[0]) * ratio), round(start[1] + (end[1] - start[1]) * ratio))
        if duration > 0:
            sleep(duration / steps)


async def _warp_browser_mouse(page, x, y):
    """Move the CDP cursor without sending a reverse camera movement to the page."""
    if not await page.evaluate(_INSTALL_WARP, [x, y]):
        return False
    try:
        await page.mouse.move(x, y)
    finally:
        await page.evaluate(_REMOVE_WARP)
    return True


async def _restore_browser_mouse(page, x, y):
    if page.is_closed():
        return False
    if await page.evaluate("() => Boolean(document.pointerLockElement)"):
        return await _warp_browser_mouse(page, x, y)
    await page.mouse.move(x, y)
    return True


@contextmanager
def browser_mouse_return(interaction):
    """Restore the browser cursor after an operation, including on cancellation."""
    from ok.device.interaction_methods.browser import BrowserInteraction

    if not isinstance(interaction, BrowserInteraction):
        yield
        return
    capture = interaction.capture
    page = capture.page
    if page is None or not capture.loop.is_running():
        yield
        return
    position = (page.mouse._x, page.mouse._y)
    try:
        yield
    finally:
        try:
            should_restore = (
                capture.page is page and capture.loop.is_running() and (page.mouse._x, page.mouse._y) != position
            )
            if should_restore:
                # Let the streamed game process the release before moving away.
                sleep(_MOUSE_RETURN_DELAY)
                if not capture.run_in_loop(_restore_browser_mouse(page, *position)):
                    logger.warning("Failed to restore browser mouse position")
        except Exception:
            logger.exception("Failed to restore browser mouse position")


async def _browser_mouse_delta(page, width, height, dx, dy, delay, steps):
    if page.is_closed() or width < 8 or height < 8:
        return False
    mouse = page.mouse
    # The framework's mouse tracks all clicks, drags and moves on this page.
    x, y = round(mouse._x), round(mouse._y)
    margin = 2
    steps = max(1, int(steps), ceil(abs(dx) / (width / 4)), ceil(abs(dy) / (height / 4)))
    previous_x = previous_y = 0
    for step in range(1, steps + 1):
        total_x, total_y = round(dx * step / steps), round(dy * step / steps)
        move_x, move_y = total_x - previous_x, total_y - previous_y
        previous_x, previous_y = total_x, total_y
        if not (move_x or move_y):
            continue
        if not (
            margin <= x <= width - 1 - margin
            and margin <= y <= height - 1 - margin
            and margin <= x + move_x <= width - 1 - margin
            and margin <= y + move_y <= height - 1 - margin
        ):
            x, y = width // 2, height // 2
            if not await _warp_browser_mouse(page, x, y):
                return False
        x, y = x + move_x, y + move_y
        await mouse.move(x, y)
        if delay > 0:
            await asyncio.sleep(delay)
    return True


def send_browser_mouse_delta(interaction, dx, dy, delay=0.02, steps=3):
    """Send relative camera motion through the selected framework browser."""
    from ok.device.interaction_methods.browser import BrowserInteraction

    if not isinstance(interaction, BrowserInteraction):
        return False
    capture = interaction.capture
    if capture.page is None or not capture.loop.is_running():
        return False
    width, height = capture.config.get("resolution", (1280, 720))
    return bool(capture.run_in_loop(_browser_mouse_delta(capture.page, width, height, dx, dy, delay, steps)))

"""Small adapters for operations shared by browser and native tasks."""

import asyncio
import logging
from contextlib import contextmanager
from functools import partial
from math import ceil, hypot
from time import sleep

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


@contextmanager
def held_key(task, key):
    executor = task.executor
    interaction = executor.interaction
    key = task.validate_key(key)
    executor.reset_scene()
    interaction.send_key_down(key)
    release = partial(interaction.send_key_up, key)
    try:
        yield
    except BaseException:
        try:
            release()
        except Exception:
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

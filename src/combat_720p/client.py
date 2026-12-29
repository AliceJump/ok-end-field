"""Serialize combat requests and keep the task executor responsive to cancellation."""

import atexit
import json
import queue
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

from .config import KEY_COMBAT_720P

ROOT = Path(__file__).resolve().parents[2]
WORKER = Path(__file__).with_name("worker.py")
LOG = ROOT / "logs/combat_720p/client.log"
# Resource load (45 s), controller connection (15 s), capture (8 s), imports and agent handshake.
STARTUP_TIMEOUT = 120


class CombatError(RuntimeError):
    pass


class FocusLost(CombatError):
    pass


class Paused(Exception):
    pass


def check_task(task, deadline):
    executor = task.executor
    executor.check_enabled(check_pause=False)
    if executor.exit_event.is_set():
        from ok import FinishedException

        raise FinishedException()
    if task.paused or executor.blocked_by_pause() or getattr(executor.current_task, "paused", False):
        raise Paused()
    if task.get_battle_config(KEY_COMBAT_720P, False) is not True:
        raise CombatError("720P 自动战斗已关闭，本轮已停止")
    if deadline is not None and task.active_time() >= deadline:
        raise CombatError("720P 自动战斗超时")


def target(task, background):
    import win32gui
    import win32process

    hwnd = task.hwnd.hwnd
    if not hwnd or not win32gui.IsWindow(hwnd):
        raise CombatError("未找到当前游戏窗口")
    if (task.width, task.height) != (1280, 720) or win32gui.GetClientRect(hwnd) != (0, 0, 1280, 720):
        raise CombatError("720P 自动战斗仅支持原生 1280×720，请检查游戏客户区尺寸")
    if win32gui.GetForegroundWindow() != hwnd:
        if background:
            return None
        if (
            not task.active_and_send_mouse_delta(activate=True, only_activate=True)
            or win32gui.GetForegroundWindow() != hwnd
        ):
            raise CombatError("720P 自动战斗需要游戏窗口在前台")
    language = "zh_tw" if task.lang.locale == "zh_TW" else "zh_cn"
    return hwnd, win32process.GetWindowThreadProcessId(hwnd)[1], language


def _read_responses(stream, messages):
    try:
        for line in stream:
            messages.put(json.loads(line))
    except (ValueError, OSError) as exc:
        messages.put({"error": str(exc)})
    finally:
        stream.close()
        messages.put(None)  # EOF is expected on shutdown, but not while awaiting a reply.


class Client:
    def __init__(self, owner, window):
        self.owner = owner
        self.window = window
        self.messages = queue.Queue()
        self.last_used = time.monotonic()
        LOG.parent.mkdir(parents=True, exist_ok=True)
        with LOG.open("ab") as log:
            self.process = subprocess.Popen(
                [sys.executable, "-I", "-X", "utf8", "-u", str(WORKER), *map(str, window)],
                cwd=ROOT,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=log,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        self.reader = threading.Thread(target=_read_responses, args=(self.process.stdout, self.messages), daemon=True)
        self.reader.start()

    def receive(self, task, deadline, timeout, *, starting=False):
        until = time.monotonic() + timeout if timeout else None
        while True:
            check_task(task, deadline)
            if task.hwnd.hwnd != self.window[0]:
                raise CombatError("游戏窗口已切换")
            if until and time.monotonic() >= until:
                if starting:
                    raise CombatError(f"720P 战斗服务启动超时，等待就绪已达 {timeout} 秒")
                raise CombatError("720P 客户端响应超时")
            try:
                message = self.messages.get(timeout=0.05)
            except queue.Empty:
                continue
            if message is None:
                raise CombatError("720P 客户端连接中断，请查看 logs/combat_720p/client.log")
            if "error" in message:
                if message.get("code") == "focus_lost":
                    raise FocusLost(message["error"])
                raise CombatError(message["error"])
            self.last_used = time.monotonic()
            return message["result"]

    def close(self):
        # EOF is also delivered when the host exits unexpectedly. The worker calls post_stop before disconnect.
        with suppress(BrokenPipeError):
            self.process.stdin.close()
        try:
            code = self.process.wait(timeout=12)
        except subprocess.TimeoutExpired as exc:
            self.process.kill()
            with suppress(subprocess.TimeoutExpired):
                self.process.wait(timeout=3)
            raise CombatError("720P 停止超时，请检查按键释放状态") from exc
        if code:
            # The last reply can arrive after pause interrupted receive(), including a failed post_stop.
            self.reader.join(timeout=1)
            detail = f"退出码 {code}"
            with suppress(queue.Empty):
                while (reply := self.messages.get_nowait()) is not None:
                    if "error" in reply:
                        detail = reply["error"]
            raise CombatError(f"720P 战斗服务异常退出，按键释放状态未确认。{detail}")


_lock = threading.Lock()
_client = None


def _close():
    global _client
    old, _client = _client, None
    if old is not None:
        old.close()


@atexit.register
def shutdown():
    with _lock:
        _close()


def request(task, operation, *, attach=None, deadline=None, background=False):
    global _client
    if not _lock.acquire(blocking=False):
        raise CombatError("已有 720P 战斗正在执行")
    try:
        check_task(task, deadline)
        window = target(task, background)
        if window is None:
            return "idle"
        if _client and (
            _client.owner is not task
            or _client.window != window
            or _client.process.poll() is not None
            or time.monotonic() - _client.last_used > 60
        ):
            _close()
        if _client is None:
            for attempt in range(3):
                _client = Client(task, window)
                try:
                    if _client.receive(task, deadline, STARTUP_TIMEOUT, starting=True) != "ready":
                        raise CombatError("720P 战斗服务未就绪")
                    break
                except FocusLost:
                    # The worker reports this only after its session has closed.
                    # Never start another controller if shutdown failed.
                    _close()
                    check_task(task, deadline)
                    if background:
                        return "idle"
                    if attempt == 2:
                        raise CombatError("720P 战斗服务启动时游戏窗口反复失焦")
                    task.log_info("720P 启动时游戏失焦，重新激活后继续")
                    task.sleep(0.2)
                    if target(task, False) != window:
                        raise CombatError("720P 战斗服务启动时游戏窗口已切换")
            task.log_info("720P 战斗服务已连接")
        check_task(task, deadline)
        if operation == "ready":
            return "ready"  # Only establish the session. No task, screenshot request or input is submitted here.
        payload = json.dumps({"operation": operation, "attach": attach}).encode("ascii")
        _client.process.stdin.write(payload + b"\n")
        _client.process.stdin.flush()
        long_running = operation in {"fight", "trial_guarded_fight", "space_fight"} or operation.startswith("approach")
        result = _client.receive(task, deadline, None if long_running else 55)
        check_task(task, deadline)
        return result
    except BaseException as original:
        try:
            _close()
        except (CombatError, OSError) as stop_error:
            # Only a clean pause may resume this round. Preserve task cancellation and prior worker errors.
            if isinstance(original, Paused):
                raise CombatError(f"720P 暂停时停止失败，本轮已结束。{stop_error}") from stop_error
            original.add_note(f"720P 清理时另有异常。{stop_error}")
        raise
    finally:
        _lock.release()

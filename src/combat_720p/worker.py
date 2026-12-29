"""Private stdin / stdout client. Closing the parent pipe cancels the current native task."""

import ctypes
import json
import logging
import os
import queue
import sys
import threading
import traceback
from pathlib import Path


def _pipe_chunks():
    # A blocking read on the inherited Windows stdin handle can stall DLL loading
    # (including NumPy). This is the only reader, so the peeked bytes stay available.
    import msvcrt
    import time

    import pywintypes
    import win32pipe

    fd = sys.stdin.fileno()
    handle = msvcrt.get_osfhandle(fd)
    while True:
        try:
            _, available, _ = win32pipe.PeekNamedPipe(handle, 0)
        except pywintypes.error as exc:
            if exc.winerror in (109, 232):  # ERROR_BROKEN_PIPE, ERROR_NO_DATA
                return
            raise
        if not available:
            time.sleep(0.01)
            continue
        chunk = os.read(fd, min(available, 65536))
        if not chunk:
            return
        yield chunk


def read_requests(requests, closed):
    # This reader must stay responsive during long combat callbacks and startup.
    try:
        pending = b""
        for chunk in _pipe_chunks():
            *lines, pending = (pending + chunk).split(b"\n")
            for line in lines:
                requests.put(json.loads(line))
    finally:
        closed.set()
        requests.put(None)


class FocusLost(RuntimeError):
    """The worker must stop before the host can restore the game window."""


def make_guard(hwnd, pid, closed):
    import psutil
    import win32gui
    import win32process

    if not hwnd or psutil.Process(pid).name().casefold() != "endfield.exe":
        raise RuntimeError("720P 目标进程不符")

    def guard():
        if closed.is_set():
            raise InterruptedError("720P 客户端已停止")
        if (
            win32gui.IsIconic(hwnd)
            or win32gui.GetClassName(hwnd) != "UnityWndClass"
            or win32process.GetWindowThreadProcessId(hwnd)[1] != pid
            or win32gui.GetClientRect(hwnd) != (0, 0, 1280, 720)
        ):
            raise RuntimeError("游戏窗口或 1280×720 客户区发生变化，已停止 720P 自动战斗")
        if win32gui.GetForegroundWindow() != hwnd:
            raise FocusLost("游戏窗口失去前台")

    return guard


def serve(session, requests, closed, send):
    try:
        session.start()
        send({"result": "ready"})
        while not closed.is_set():
            try:
                request = requests.get(timeout=90)
            except queue.Empty:
                return
            if request is None:
                return
            result = session.run(request["operation"], request.get("attach"))
            send({"result": result})
    finally:
        session.close()


def selected_engine():
    return os.environ.get("OKEF_COMBAT_720P_ENGINE", "python").strip().lower()


def main(engine=None):
    # Reserve a separate pipe for JSON. Native DLLs sometimes write to the stdout file descriptor.
    output = os.fdopen(os.dup(sys.stdout.fileno()), "wb", buffering=0)
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

    def send(message):
        output.write(json.dumps(message).encode("ascii") + b"\n")

    closed = threading.Event()
    requests = queue.Queue()
    threading.Thread(target=read_requests, args=(requests, closed), daemon=True).start()
    try:
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
        hwnd, pid, language = sys.argv[1:]
        guard = make_guard(int(hwnd), int(pid), closed)
        guard()
        # Load only the combat package. Importing the GUI application's src package installs Qt hooks.
        sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
        from combat_720p import native

        if engine is None:
            engine = selected_engine()
        native.load_bindings()
        session = native.Session(native.win32_controller(int(hwnd)), guard, language, engine=engine)
        serve(session, requests, closed, send)
    except InterruptedError:
        if not closed.is_set():
            raise
    except FocusLost as exc:
        # serve() has closed the session, including post_stop when bound.
        send({"error": str(exc), "code": "focus_lost"})
        return 0
    except Exception as exc:
        traceback.print_exc()
        send({"error": str(exc) or type(exc).__name__})
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

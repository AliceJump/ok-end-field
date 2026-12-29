"""WGC presentation timestamps shared by runtime positioning and validation.

SystemRelativeTime is QPC in 100 ns units. This instrumentation leaves the
capture dependency untouched and never substitutes arrival time for frame time.
"""

from __future__ import annotations

import ctypes
import math
import os
import threading
import time
import weakref
from contextvars import ContextVar
from dataclasses import asdict, dataclass
from functools import wraps

import numpy as np

_FRAME_TIMINGS = {}
_TIMING_LOCK = threading.RLock()
_WAIT_TIMING = ContextVar("wgc_wait_timing", default=None)
# Real WGC callbacks on this system can precede the reported frame timestamp
# by a few milliseconds. Retain that timestamp; this is a validity bound, not
# a fitted correction or a substitution of callback time for presentation time.
MAX_FRAME_LEAD_S = 0.020


def _remember_timing(capture, image, timing):
    root = _image_root(image)
    key = (id(capture), id(root))
    if timing is None:
        with _TIMING_LOCK:
            _FRAME_TIMINGS.pop(key, None)
        return

    def released(reference):
        with _TIMING_LOCK:
            previous = _FRAME_TIMINGS.get(key)
            if previous is not None and previous[0] is reference:
                _FRAME_TIMINGS.pop(key, None)

    with _TIMING_LOCK:
        _FRAME_TIMINGS[key] = (weakref.ref(root, released), weakref.ref(capture), timing)


def _image_root(image):
    # BaseCaptureMethod.get_frame strips BGRA alpha using a NumPy view.
    # That view can bypass intermediate crop views in its .base chain.
    while isinstance(getattr(image, "base", None), np.ndarray):
        image = image.base
    return image


@dataclass(frozen=True)
class FrameTiming:
    frame_time: float
    system_relative_100ns: int
    callback_time: float
    clock_uncertainty_s: float
    source: str = "wgc_system_relative_time"

    def to_dict(self):
        return asdict(self)


def map_frame_time(ticks: int, qpc_before: int, qpc_after: int, frequency: int, wall_ns: int) -> FrameTiming:
    """Map QPC to UTC using a bracketed clock observation, without a fitted lag."""
    if ticks <= 0 or frequency <= 0 or qpc_after < qpc_before:
        raise ValueError("invalid QPC observation")
    qpc_mid = (qpc_before + qpc_after) / (2 * frequency)
    wall = wall_ns / 1e9
    frame_qpc = ticks / 1e7
    age = qpc_mid - frame_qpc
    if not math.isfinite(age) or not -MAX_FRAME_LEAD_S <= age <= 2:
        raise ValueError(f"frame timestamp outside the capture clock window ({age:.6f}s)")
    return FrameTiming(wall - age, ticks, wall, (qpc_after - qpc_before) / (2 * frequency) + 1e-7)


def observe_frame_time(ticks: int) -> FrameTiming:
    kernel = ctypes.windll.kernel32
    frequency = ctypes.c_longlong()
    before, after = ctypes.c_longlong(), ctypes.c_longlong()
    if not kernel.QueryPerformanceFrequency(ctypes.byref(frequency)):
        raise OSError("QueryPerformanceFrequency failed")
    if not kernel.QueryPerformanceCounter(ctypes.byref(before)):
        raise OSError("QueryPerformanceCounter failed")
    wall = time.time_ns()
    if not kernel.QueryPerformanceCounter(ctypes.byref(after)):
        raise OSError("QueryPerformanceCounter failed")
    return map_frame_time(ticks, before.value, after.value, frequency.value, wall)


def install_wgc_frame_timing(capture_class=None, session_class=None, observer=observe_frame_time):
    """Carry the timestamp of the frame actually returned by a WGC session."""
    if capture_class is None:
        from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod

        capture_class = WindowsGraphicsCaptureMethod
    if session_class is None:
        from ok.capture.windows.python_wgc import PythonWGCSession

        session_class = PythonWGCSession
    if capture_class.__dict__.get("_localization_timing_installed", False):
        return

    def remember_native(self, image, ticks):
        try:
            timing = observer(ticks)
        except (TypeError, ValueError, OSError):
            timing = None
        _remember_timing(self, image, timing)

    # Leave ok-script in auto mode only when both the adapter and native
    # extension can deliver presentation timestamps. Keep explicit overrides.
    supports_timestamps = getattr(capture_class, "supports_native_timestamps", None)
    if supports_timestamps and supports_timestamps():
        capture_class.on_frame_timestamp = remember_native
    else:
        os.environ.setdefault("OK_WGC_BACKEND", "python")

    original_convert = session_class.convert_dx_frame
    original_wait = session_class.wait
    original_get = capture_class._do_get_frame

    @wraps(original_convert)
    def convert(self, frame):
        timing = None
        try:
            ticks = frame.SystemRelativeTime
            timing = observer(int(getattr(ticks, "value", ticks)))
        except (AttributeError, TypeError, ValueError, OSError):
            pass
        image = original_convert(self, frame)
        if isinstance(image, np.ndarray):
            _remember_timing(self, image, timing)
        return image

    @wraps(original_wait)
    def wait(self, *args, **kwargs):
        image = original_wait(self, *args, **kwargs)
        request = _WAIT_TIMING.get()
        if request is not None:
            request[:] = [(self, timing_for_frame(self, image))] if isinstance(image, np.ndarray) else []
        return image

    @wraps(original_get)
    def get_frame(self, *args, **kwargs):
        request = []
        token = _WAIT_TIMING.set(request)
        try:
            image = original_get(self, *args, **kwargs)
        finally:
            _WAIT_TIMING.reset(token)
        # Cropping and composition may copy the pixels. Associate the final
        # output with the session's actual wait result, only for this request.
        if isinstance(image, np.ndarray) and request:
            session, timing = request[-1]
            if getattr(self, "session", None) is session:
                _remember_timing(self, image, timing)
        return image

    session_class.convert_dx_frame = convert
    session_class.wait = wait
    capture_class._do_get_frame = get_frame
    capture_class._localization_timing_installed = True


def timing_for_frame(capture, image) -> FrameTiming | None:
    """Read image-associated metadata, including retained frames after a refresh."""
    if not isinstance(image, np.ndarray):
        return None
    root = _image_root(image)
    with _TIMING_LOCK:
        entry = _FRAME_TIMINGS.get((id(capture), id(root)))
        if entry is not None and entry[0]() is root and entry[1]() is capture:
            return entry[2]
    return None

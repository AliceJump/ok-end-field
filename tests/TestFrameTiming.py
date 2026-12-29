import ctypes
import gc
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import numpy as np

from scripts.analyze_minimap_timing import Trajectory, _inference_fingerprint, _validate_reused_rows, speed_bin
from src.localization.wgc_frame_timing import _FRAME_TIMINGS, install_wgc_frame_timing, map_frame_time, timing_for_frame


class TestPositionTimeInterpolation(unittest.TestCase):
    def test_reused_inference_rejects_changed_map_mapping_source_or_missing_fingerprint(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image, mapping = root / "map.png", root / "mapping.json"
            image.write_bytes(b"original image")
            mapping.write_text("original mapping")
            samples = [{"map_image": str(image), "mapping": str(mapping)}]
            original = _inference_fingerprint(samples)
            rows = [{"sample": samples[0], "fingerprint": original}]
            _validate_reused_rows(rows, samples, original)
            for path in (image, mapping):
                before = path.read_bytes()
                path.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "fingerprint"):
                    _validate_reused_rows(rows, samples, _inference_fingerprint(samples))
                path.write_bytes(before)
            with self.assertRaisesRegex(ValueError, "fingerprint"):
                _validate_reused_rows([{"sample": samples[0]}], samples, original)
            changed_source = {**original, "source": "new-version"}
            with self.assertRaisesRegex(ValueError, "fingerprint"):
                _validate_reused_rows(rows, samples, changed_source)

    def setUp(self):
        self.sample = {"flow": 1, "scene": 228}
        self.left = {"time": 10.0, "flow": 1, "scene": 228, "x": 0.0, "z": 2.0}
        self.right = dict(self.left, time=10.2, x=2.0, z=4.0)

    def test_linear_bracket_and_velocity(self):
        position, velocity = Trajectory([self.right, self.left]).at(10.1, self.sample)
        np.testing.assert_allclose(position, [1.0, 3.0])
        np.testing.assert_allclose(velocity, [10.0, 10.0])

    def test_no_extrapolation_or_interpolation_over_gaps(self):
        trajectory = Trajectory([self.left, self.right])
        self.assertIsNone(trajectory.at(9.9, self.sample))
        self.assertIsNone(trajectory.at(10.3, self.sample))
        self.assertIsNone(Trajectory([self.left, dict(self.right, time=11.0)]).at(10.1, self.sample))

    def test_no_interpolation_across_reconnections_or_scenes(self):
        for right in (dict(self.right, flow=2), dict(self.right, scene=999)):
            self.assertIsNone(Trajectory([self.left, right]).at(10.1, self.sample))
        self.assertIsNone(Trajectory([self.left, self.right]).at(10.1, {"flow": 2, "scene": 228}))

    def test_speed_groups_are_explicit(self):
        self.assertEqual(speed_bin(0), "stationary")
        self.assertEqual(speed_bin(1.5), "slow_0.5_to_3_m_s")
        self.assertEqual(speed_bin(5), "normal_3_to_6_m_s")
        self.assertEqual(speed_bin(7), "fast_6_plus_m_s")


class TestFrameClockMapping(unittest.TestCase):
    def test_small_observed_wgc_frame_lead_keeps_the_actual_timestamp(self):
        result = map_frame_time(100_050_000, 100_000_000, 100_000_020, 10_000_000, 1_000_000_000_000)
        self.assertAlmostEqual(result.frame_time, 1000.004999)
        with self.assertRaises(ValueError):
            map_frame_time(100_300_000, 100_000_000, 100_000_020, 10_000_000, 1_000_000_000_000)

    def test_100ns_timestamp_maps_to_bracketed_wall_clock(self):
        result = map_frame_time(99_900_000, 100_000_000, 100_000_020, 10_000_000, 1_000_000_000_000)
        self.assertAlmostEqual(result.frame_time, 999.989999, places=8)
        self.assertAlmostEqual(result.clock_uncertainty_s, 0.0000011)
        self.assertEqual(result.system_relative_100ns, 99_900_000)

    def test_qpc_frequency_is_independent_of_timespan_units(self):
        result = map_frame_time(99_900_000, 30_000_000, 30_000_006, 3_000_000, 1_000_000_000_000)
        self.assertAlmostEqual(result.frame_time, 999.989999, places=8)

    def test_invalid_stale_and_future_timestamps_are_not_arrival_times(self):
        for ticks in (0, -1, 70_000_000, 110_000_000):
            with self.subTest(ticks=ticks), self.assertRaises(ValueError):
                map_frame_time(ticks, 100_000_000, 100_000_020, 10_000_000, 1_000_000_000_000)
        with self.assertRaises(ValueError):
            map_frame_time(99_900_000, 100, 99, 10_000_000, 1_000_000_000_000)


class TestWgcImageTimingPairing(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("OK_WGC_BACKEND", None)

        class Session:
            def __init__(self):
                self.lock = threading.RLock()
                self.ticks = 99_900_000
                self.fail = False
                self.image = None

            def convert_dx_frame(self, frame):
                return np.zeros((3, 3), dtype=np.uint8)

            def wait(self, timeout):
                image, self.image = self.image, None
                return image

        class Capture:
            def __init__(self):
                self.session = Session()

            @property
            def ticks(self):
                return self.session.ticks

            @ticks.setter
            def ticks(self, value):
                self.session.ticks = value

            @property
            def fail(self):
                return self.session.fail

            @fail.setter
            def fail(self, value):
                self.session.fail = value

            def _do_get_frame(self, frame_deadline=None, recognition=None, region=None):
                self.frame_deadline = frame_deadline
                self.recognition = recognition
                self.region = region
                if self.fail:
                    return None
                self.session.image = self.session.convert_dx_frame(SimpleNamespace(SystemRelativeTime=self.ticks))
                return self.session.wait(0).copy()

        self.cls = Capture
        self.session_cls = Session
        self.observer = lambda ticks: map_frame_time(ticks, 100_000_000, 100_000_020, 10_000_000, 1_000_000_000_000)
        install_wgc_frame_timing(Capture, Session, self.observer)
        self.capture = Capture()

    def test_legacy_wgc_defaults_to_python_and_honors_explicit_backend(self):
        self.assertEqual(os.environ["OK_WGC_BACKEND"], "python")
        os.environ["OK_WGC_BACKEND"] = "native"

        class LegacyCapture(self.cls):
            supports_native_timestamps = staticmethod(lambda: False)

        install_wgc_frame_timing(LegacyCapture, self.session_cls, self.observer)
        self.assertEqual(os.environ["OK_WGC_BACKEND"], "native")

    def test_timed_native_wgc_keeps_auto_and_pairs_the_returned_pixels(self):
        os.environ.pop("OK_WGC_BACKEND")

        class NativeCapture(self.cls):
            supports_native_timestamps = staticmethod(lambda: True)

            def _do_get_frame(self):
                pixels = np.zeros((3, 3, 3), dtype=np.uint8)
                self.on_frame_timestamp(pixels, self.ticks)
                return pixels

        install_wgc_frame_timing(NativeCapture, self.session_cls, self.observer)
        self.assertNotIn("OK_WGC_BACKEND", os.environ)
        capture = NativeCapture()
        old = capture._do_get_frame()[:, 1:]
        capture.ticks = 0
        self.assertIsNone(timing_for_frame(capture, capture._do_get_frame()))
        self.assertEqual(timing_for_frame(capture, old).system_relative_100ns, 99_900_000)

    def test_metadata_matches_returned_image_after_crop_or_copy(self):
        image = self.capture._do_get_frame()
        self.assertEqual(timing_for_frame(self.capture, image).system_relative_100ns, self.capture.ticks)
        self.assertIsNone(timing_for_frame(self.capture, image.copy()))

    def test_probe_frame_deadline_is_forwarded_to_updated_capture_api(self):
        image = self.capture._do_get_frame(frame_deadline=123.5, recognition="test", region="region")
        self.assertEqual(self.capture.frame_deadline, 123.5)
        self.assertEqual(self.capture.recognition, "test")
        self.assertEqual(self.capture.region, "region")
        self.assertIsNotNone(timing_for_frame(self.capture, image))

    def test_framework_bgra_slice_keeps_timestamp_without_intermediate_view(self):
        image = self.capture._do_get_frame()
        view = image[:, :2]
        del image
        self.assertIsNotNone(timing_for_frame(self.capture, view))

    def test_timeout_clears_previous_metadata(self):
        image = self.capture._do_get_frame()
        self.capture.fail = True
        self.assertIsNone(self.capture._do_get_frame())
        self.assertIsNotNone(timing_for_frame(self.capture, image))
        self.assertIsNone(timing_for_frame(self.capture, None))

    def test_none_is_never_paired_with_a_collected_image(self):
        image = self.capture._do_get_frame()
        del image
        self.assertIsNone(timing_for_frame(self.capture, None))

    def test_missing_timestamp_does_not_fail_capture_or_reuse_previous_time(self):
        old = self.capture._do_get_frame()
        self.capture.ticks = 0
        new = self.capture._do_get_frame()
        self.assertIsNotNone(new)
        self.assertIsNone(timing_for_frame(self.capture, new))
        self.assertIsNotNone(timing_for_frame(self.capture, old))

    def test_install_is_idempotent(self):
        wrapper = self.cls._do_get_frame
        install_wgc_frame_timing(self.cls, self.session_cls, self.observer)
        self.assertIs(self.cls._do_get_frame, wrapper)

    def test_retained_frame_uses_its_own_time_after_refresh(self):
        old = self.capture._do_get_frame()
        ticks = self.capture.ticks
        self.capture.ticks += 1000
        new = self.capture._do_get_frame()
        self.assertEqual(timing_for_frame(self.capture, old).system_relative_100ns, ticks)
        self.assertEqual(timing_for_frame(self.capture, new).system_relative_100ns, ticks + 1000)

    def test_registry_follows_image_lifetime_and_never_crosses_capture_owners(self):
        images = [self.capture._do_get_frame() for _ in range(40)]
        self.assertIsNotNone(timing_for_frame(self.capture, images[0]))
        self.assertIsNotNone(timing_for_frame(self.capture, images[-1]))
        self.assertIsNone(timing_for_frame(self.cls(), images[-1]))
        owner = id(self.capture)
        del images
        gc.collect()
        self.assertFalse(any(key[0] == owner for key in _FRAME_TIMINGS))

    def test_session_change_and_non_image_results_do_not_receive_timing(self):
        original = self.cls._do_get_frame.__wrapped__

        def changed_session(capture, **kwargs):
            image = original(capture, **kwargs)
            capture.session = self.session_cls()
            return image

        # Install a separate capture wrapper around a session-changing request.
        class ChangingCapture(self.cls):
            _localization_timing_installed = False
            _do_get_frame = changed_session

        # Reuse the already wrapped session methods without wrapping them twice.
        class SessionProxy:
            convert_dx_frame = self.session_cls.convert_dx_frame.__wrapped__
            wait = self.session_cls.wait.__wrapped__

        install_wgc_frame_timing(ChangingCapture, SessionProxy, self.observer)
        changing = ChangingCapture()
        image = changing._do_get_frame()
        self.assertIsNone(timing_for_frame(changing, image))

    def test_real_framework_session_timestamps_survive_crop_and_copy(self):
        from ok.capture.windows.python_wgc import PythonWGCSession
        from ok.device.capture_methods.windows_graphics import WindowsGraphicsCaptureMethod

        install_wgc_frame_timing()
        self.assertTrue(WindowsGraphicsCaptureMethod.__dict__["_localization_timing_installed"])
        session = PythonWGCSession()
        ticks, frequency = ctypes.c_longlong(), ctypes.c_longlong()
        ctypes.windll.kernel32.QueryPerformanceCounter(ctypes.byref(ticks))
        ctypes.windll.kernel32.QueryPerformanceFrequency(ctypes.byref(frequency))
        frame = Mock()
        frame.SystemRelativeTime = int(ticks.value * 10_000_000 / frequency.value)
        frame.ContentSize = SimpleNamespace(Width=20, Height=20)
        session.last_size = frame.ContentSize
        session.dxdevice = object()
        session.immediatedc = Mock()
        session.cputex = object()
        session.IDirect3DDxgiInterfaceAccess = object()
        session.d3d11 = SimpleNamespace(ID3D11Texture2D=SimpleNamespace(GUID=0), D3D11_MAP_READ=0)
        session.read_mapped_frame = Mock(return_value=np.zeros((20, 20, 4), dtype=np.uint8))
        session.frame_pool = Mock()
        session.frame_pool.TryGetNextFrame.return_value = frame
        request = session.request

        def request_frame():
            request()
            session.frame_arrived_callback()

        session.request = request_frame
        capture = WindowsGraphicsCaptureMethod.__new__(WindowsGraphicsCaptureMethod)
        capture.lock = threading.RLock()
        capture.exit_event = threading.Event()
        capture._frame_cancel_generation = 0
        capture.session = session
        capture.start_or_stop = lambda: True
        capture.crop_image = lambda image: image[1:-1, 1:-1]
        capture._hwnd_window = None
        capture.contexts = {}
        with patch(
            "ok.device.capture_methods.windows_graphics.composite_hwnds", side_effect=lambda image, *a: image.copy()
        ):
            image = capture._do_get_frame()
        self.assertEqual(image.shape, (18, 18, 4))
        self.assertEqual(timing_for_frame(capture, image[:, :, :3]).system_relative_100ns, frame.SystemRelativeTime)
        frame.Close.assert_called_once()
        session.request = request
        self.assertIsNone(capture._do_get_frame(frame_deadline=time.monotonic()))
        self.assertIs(capture._do_get_frame(region=(20, 20, 1, 1, 4, 4)), NotImplemented)
        self.assertIsNotNone(timing_for_frame(capture, image))

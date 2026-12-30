import unittest
from types import SimpleNamespace
from unittest.mock import patch

from src.cloud.window import MAX_MEASUREMENT_FAILURES, CloudWindowFitter, InvalidWindowMeasurement, window_adjustment


class TestCloudWindow(unittest.TestCase):
    def test_shrink_when_chrome_already_resized_the_renderer(self):
        # CDP shrinks the renderer before the native window, leaving blank client space.
        for viewport in ((1600, 900), (1280, 720)):
            with self.subTest(viewport=viewport):
                result = window_adjustment(
                    (-8, 0, 1928, 1175),
                    (0, 0),
                    (1920, 1167),
                    (0, 87),
                    viewport,
                    (0, 0, 1920, 1200),
                    viewport,
                )
                self.assertEqual(result, (0, 0, viewport[0] + 16, viewport[1] + 95))

    def test_resolution_round_trip_keeps_only_browser_chrome(self):
        width, height = 1296, 815
        for viewport in ((1920, 1080), (1600, 900), (1280, 720)):
            result = window_adjustment(
                (0, 0, width, height),
                (8, 0),
                (width - 16, height - 8),
                (8, 87),
                viewport,
                (0, 0, 2560, 1440),
                (width - 16, height - 95),
            )
            width, height = viewport[0] + 16, viewport[1] + 95
            self.assertEqual(result, (0, 0, width, height))

    def test_renderer_smaller_than_client_area(self):
        result = window_adjustment(
            (0, 0, 1940, 1168),
            (0, 0),
            (1924, 1160),
            (0, 90),
            (1920, 1080),
            (0, 0, 1920, 1200),
            (1916, 1076),
        )
        self.assertEqual(result, (0, 0, 1944, 1178))

    def test_measured_browser_chrome(self):
        result = window_adjustment((-8, 0, 1912, 1080), (0, 0), (1904, 1072), (0, 87), (1920, 1080), (0, 0, 1920, 1200))
        self.assertEqual(result, (-8, 0, 1936, 1175))

    def test_browser_chrome_can_extend_above_screen(self):
        result = window_adjustment((-8, 0, 1912, 1080), (0, 0), (1904, 1072), (0, 87), (1920, 1080), (0, 0, 1920, 1080))
        self.assertEqual(result, (-8, -87, 1936, 1175))

    def test_different_chrome_dimensions_and_secondary_monitor(self):
        result = window_adjustment(
            (-1800, 100, -100, 1100), (-1792, 130), (1684, 962), (-1792, 240), (1600, 900), (-1920, 0, 0, 1440)
        )
        self.assertEqual(result, (-1920, 0, 1700, 1048))

    def test_already_fits(self):
        self.assertIsNone(
            window_adjustment((0, 0, 1800, 1100), (8, 30), (1784, 1062), (8, 120), (1600, 900), (0, 0, 1920, 1200))
        )

    def test_fitting_window_moves_to_monitor_top_left(self):
        self.assertEqual(
            window_adjustment(
                (100, 80, 1900, 1180), (108, 110), (1784, 1062), (108, 200), (1600, 900), (0, 0, 1920, 1200)
            ),
            (0, 0, 1800, 1100),
        )

    def test_oversized_viewport_still_positions_window(self):
        self.assertEqual(
            window_adjustment((50, 60, 1330, 780), (58, 60), (1264, 712), (58, 147), (1920, 1080), (0, 0, 1366, 768)),
            (0, 0, 1280, 720),
        )

    def test_invalid_measurement_and_oversized_viewport(self):
        with self.assertRaises(InvalidWindowMeasurement):
            window_adjustment((0, 0, 100, 100), (0, 0), (0, 100), (0, 10), (1280, 720), (0, 0, 1920, 1080))
        self.assertIsNone(
            window_adjustment((0, 0, 1280, 720), (0, 0), (1264, 712), (0, 87), (1920, 1080), (0, 0, 1366, 768))
        )

    def test_fits_and_verifies_once_without_overriding_manual_resize(self):
        capture = SimpleNamespace(hwnd=20, browser=SimpleNamespace(_process=SimpleNamespace(pid=10)))
        fitter = CloudWindowFitter()
        with (
            patch("src.cloud.window.ready_window", return_value=True),
            patch("src.cloud.window.adjust_cloud_window", return_value=True) as adjust,
            patch("src.cloud.window.measure_cloud_window", return_value=None) as measure,
        ):
            for _ in range(5):
                fitter.check(capture)
            adjust.assert_called_once()
            measure.assert_called_once()
            capture.browser._process = SimpleNamespace(pid=10)
            fitter.check(capture)
            self.assertEqual(adjust.call_count, 2)

    def test_viewport_change_refits_existing_window(self):
        capture = SimpleNamespace(
            hwnd=20, _size=(1920, 1080), browser=SimpleNamespace(_process=SimpleNamespace(pid=10))
        )
        fitter = CloudWindowFitter()
        with (
            patch("src.cloud.window.ready_window", return_value=True),
            patch("src.cloud.window.adjust_cloud_window", return_value=False) as adjust,
        ):
            fitter.check(capture)
            fitter.check(capture)
            capture._size = (1280, 720)
            fitter.check(capture)
            self.assertEqual(adjust.call_count, 2)

    def test_already_fitted_window_is_left_alone(self):
        capture = SimpleNamespace(hwnd=20, browser=SimpleNamespace(_process=SimpleNamespace(pid=10)))
        fitter = CloudWindowFitter()
        with (
            patch("src.cloud.window.ready_window", return_value=True),
            patch("src.cloud.window.adjust_cloud_window", return_value=False) as adjust,
        ):
            fitter.check(capture)
            fitter.check(capture)
            adjust.assert_called_once()

    def test_invalid_first_measurement_retries_then_verifies_without_overriding_resize(self):
        capture = SimpleNamespace(hwnd=20, browser=SimpleNamespace(_process=SimpleNamespace(pid=10)))
        fitter = CloudWindowFitter()
        sizes = iter([(0, 100), (1904, 1072)])

        def adjust_window(*args):
            adjustment = window_adjustment(
                (-8, 0, 1912, 1080), (0, 0), next(sizes), (0, 87), (1920, 1080), (0, 0, 1920, 1200)
            )
            return adjustment is not None

        with (
            patch("src.cloud.window.ready_window", return_value=True),
            patch("src.cloud.window.adjust_cloud_window", side_effect=adjust_window) as adjust,
            patch("src.cloud.window.measure_cloud_window", return_value=None) as verify,
        ):
            fitter.check(capture)
            self.assertFalse(fitter.completed)
            fitter.check(capture)
            fitter.check(capture)
            fitter.check(capture)
            self.assertEqual(adjust.call_count, 2)
            verify.assert_called_once()
            self.assertIn((10, 20), fitter.completed)

    def test_measurement_failures_are_bounded_including_verification(self):
        capture = SimpleNamespace(hwnd=20, browser=SimpleNamespace(_process=SimpleNamespace(pid=10)))
        fitter = CloudWindowFitter()
        with (
            patch("src.cloud.window.ready_window", return_value=True),
            patch("src.cloud.window.adjust_cloud_window", return_value=True) as adjust,
            patch("src.cloud.window.measure_cloud_window", side_effect=InvalidWindowMeasurement) as verify,
        ):
            for _ in range(MAX_MEASUREMENT_FAILURES + 3):
                fitter.check(capture)
            adjust.assert_called_once()
            self.assertEqual(verify.call_count, MAX_MEASUREMENT_FAILURES)
            self.assertFalse(fitter.completed)

    def test_renderer_clip_gets_one_more_resize_and_fitting_stops(self):
        capture = SimpleNamespace(hwnd=20, browser=SimpleNamespace(_process=SimpleNamespace(pid=10)))
        fitter = CloudWindowFitter()
        with (
            patch("src.cloud.window.ready_window", return_value=True),
            patch("src.cloud.window.adjust_cloud_window", return_value=True) as adjust,
            patch("src.cloud.window.measure_cloud_window", side_effect=[(4, 4), None]) as measure,
        ):
            fitter.check(capture)
            fitter.check(capture)
            self.assertEqual(adjust.call_count, 2)
            self.assertEqual(measure.call_count, 1)
            fitter.check(capture)
            self.assertEqual(adjust.call_count, 2)
            self.assertIn((10, 20), fitter.completed)

    def test_adjustment_attempts_are_bounded(self):
        capture = SimpleNamespace(hwnd=20, browser=SimpleNamespace(_process=SimpleNamespace(pid=10)))
        fitter = CloudWindowFitter()
        with (
            patch("src.cloud.window.ready_window", return_value=True),
            patch("src.cloud.window.adjust_cloud_window", return_value=True) as adjust,
            patch("src.cloud.window.measure_cloud_window", return_value=(4, 4)) as measure,
        ):
            for _ in range(10):
                fitter.check(capture)
            self.assertEqual(adjust.call_count, 3)
            self.assertEqual(measure.call_count, 3)
            self.assertIn((10, 20), fitter.completed)

    def test_inconsistent_measurements_are_retried(self):
        for origin in ((2000, 87), (0, 1080), (0, -1)):
            with self.assertRaises(InvalidWindowMeasurement):
                window_adjustment((-8, 0, 1912, 1080), (0, 0), (1904, 1072), origin, (1920, 1080), (0, 0, 1920, 1200))

    def test_scaled_chrome_on_left_monitor(self):
        # 125% chrome, CDP viewport in physical pixels at device_scale_factor=1.
        self.assertEqual(
            window_adjustment(
                (-1930, 0, -10, 1080), (-1920, 0), (1900, 1070), (-1920, 109), (1920, 1080), (-1920, 0, 0, 1080)
            ),
            (-1930, -109, 1940, 1199),
        )

    def test_only_live_capture_handle_can_resize(self):
        from unittest.mock import Mock

        process = SimpleNamespace(pid=10, poll=lambda: None)
        capture = SimpleNamespace(
            browser=SimpleNamespace(_process=process),
            hwnd=1,
            connected=lambda: True,
            config={"resolution": (1920, 1080)},
            _size=(1920, 1080),
            get_viewport_rect=Mock(),
        )
        gui = Mock()
        gui.IsIconic.return_value = False
        gui.GetWindowPlacement.return_value = (0, 1)
        gui.GetClassName.return_value = "Chrome_WidgetWin_1"
        gui.GetClientRect.return_value = (0, 0, 1904, 1072)
        gui.GetWindowRect.return_value = (-8, 0, 1912, 1080)
        gui.ClientToScreen.return_value = (0, 0)
        api = Mock()
        api.GetMonitorInfo.return_value = {"Monitor": (0, 0, 1920, 1200)}
        owner = Mock()
        owner.GetWindowThreadProcessId.return_value = (0, 99)
        fitter = CloudWindowFitter()
        with patch.dict("sys.modules", win32gui=gui, win32process=owner, win32api=api):
            fitter.check(capture)
            capture.get_viewport_rect.assert_not_called()
            owner.GetWindowThreadProcessId.return_value = (0, 10)
            capture.get_viewport_rect.side_effect = [None, (0, 87, 1904, 1072)]
            fitter.check(capture)
            gui.SetWindowPos.assert_not_called()
            fitter.check(capture)
            gui.SetWindowPos.assert_called_once()
            self.assertEqual(gui.SetWindowPos.call_args.args[:6], (1, 0, -8, 0, 1936, 1175))
            fitter = CloudWindowFitter()

            def disconnect():
                capture.browser = None
                return 0, 87, 1904, 1072

            capture.get_viewport_rect.side_effect = disconnect
            fitter.check(capture)
            gui.SetWindowPos.assert_called_once()

    def test_native_errors_stop_after_retry_budget(self):
        capture = SimpleNamespace(hwnd=20, browser=SimpleNamespace(_process=SimpleNamespace(pid=10)))
        fitter = CloudWindowFitter()
        with patch("src.cloud.window.ready_window", side_effect=OSError) as ready:
            for _ in range(8):
                fitter.check(capture)
            self.assertEqual(ready.call_count, MAX_MEASUREMENT_FAILURES)

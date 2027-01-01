import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, call, patch

from src.cloud.device import browser_selected
from src.cloud.input import browser_move_path, held_key


def make_executor(device):
    manager = SimpleNamespace(get_preferred_device=lambda: {"device": device})
    return SimpleNamespace(device_manager=manager, interaction=Mock(), reset_scene=Mock())


class DesktopSelectionTest(unittest.TestCase):
    def setUp(self):
        from ok.device.DeviceManager import DeviceManager

        from src.patches.cloud_device_patch import _keep_desktop_selection

        self.manager = object.__new__(DeviceManager)
        self.manager.start = Mock()
        self.manager.select_hwnd = Mock()
        self.manager.windows_capture_config = {"exe": ["Endfield.exe"]}
        self.manager.config = {"preferred": "pc_77"}
        self.manager.device_dict = {
            "pc": {"imei": "pc", "device": "windows", "connected": False},
            "browser": {"imei": "browser", "device": "browser", "connected": True},
        }
        self.select = _keep_desktop_selection(DeviceManager.set_preferred_device)

    def test_window_refresh_keeps_local_device_even_when_browser_is_connected(self):
        for preference in ("", "pc_77"):
            with self.subTest(preference=preference):
                self.manager.config["preferred"] = preference
                self.select(self.manager)
                self.assertEqual(self.manager.config["preferred"], "pc")

        self.manager.device_dict["pc_88"] = {
            "imei": "pc_88",
            "device": "windows",
            "connected": True,
            "real_hwnd": 88,
            "exe": "Endfield.exe",
        }
        del self.manager.device_dict["pc"]
        self.select(self.manager)
        self.assertEqual(self.manager.config["preferred"], "pc_88")
        self.manager.select_hwnd.assert_called_once_with("Endfield.exe", 88)

    def test_missing_pc_waits_instead_of_opening_browser(self):
        del self.manager.device_dict["pc"]
        self.select(self.manager)
        self.assertEqual(self.manager.config["preferred"], "pc_77")
        self.manager.start.assert_not_called()

    def test_explicit_browser_selection_and_saved_choice_still_work(self):
        self.select(self.manager, index=1)
        self.assertEqual(self.manager.config["preferred"], "browser")
        self.select(self.manager)
        self.manager.start.assert_called_once_with()
        self.select(self.manager, imei="pc")
        self.assertEqual(self.manager.config["preferred"], "pc")
        self.select(self.manager, imei="browser")
        self.assertEqual(self.manager.config["preferred"], "browser")


class CloudInputRoutingTest(unittest.TestCase):
    def make_task(self):
        import asyncio

        from ok.device.interaction_methods.browser import BrowserInteraction

        from src.core.BaseEfTask import BaseEfTask

        mouse = SimpleNamespace(_x=120, _y=240, move=AsyncMock(), down=AsyncMock(), up=AsyncMock(), wheel=AsyncMock())
        page = SimpleNamespace(
            mouse=mouse,
            keyboard=SimpleNamespace(down=AsyncMock(), up=AsyncMock()),
            is_closed=lambda: False,
            evaluate=AsyncMock(return_value=False),
        )
        capture = SimpleNamespace(page=page, loop=SimpleNamespace(is_running=lambda: True), run_in_loop=asyncio.run)
        interaction = BrowserInteraction(capture)
        task = object.__new__(BaseEfTask)
        task._executor = make_executor("browser")
        task._executor.interaction = interaction
        task._executor.nullable_frame = Mock(return_value=None)
        task.sleep = Mock()
        task.find_danger = Mock(return_value=False)
        task.kill_game = Mock()
        return task, page

    def test_ctrl_click_uses_bound_page_and_restores_key(self):
        from ok import Box

        task, page = self.make_task()
        with (
            patch("src.core.base_mixin.runtime_mixin.hold_native_ctrl", side_effect=AssertionError("native")),
            patch("src.cloud.input.sleep"),
            patch("ok.core.events.communicate.emit_draw_box"),
        ):
            task.click_with_ctrl(Box(100, 200, 20, 20, name="item"))
        page.keyboard.down.assert_awaited_once_with("Control")
        page.keyboard.up.assert_awaited_once_with("Control")
        page.mouse.down.assert_awaited_once_with(button="left")
        page.mouse.up.assert_awaited_once_with(button="left")
        self.assertEqual(task.sleep.call_args_list, [call(0.03), call(0.1), call(0.03), call(0.15)])

    def test_ctrl_click_restores_browser_cursor_before_releasing_key(self):
        from ok import Box

        task, page = self.make_task()
        events = []

        async def move(x, y):
            events.append(("move", x, y))
            page.mouse._x, page.mouse._y = x, y

        page.mouse.move.side_effect = move
        page.mouse.down.side_effect = lambda **_: events.append("mouse down")
        page.mouse.up.side_effect = lambda **_: events.append("mouse up")
        page.keyboard.down.side_effect = lambda key: events.append(("key down", key))
        page.keyboard.up.side_effect = lambda key: events.append(("key up", key))
        task.sleep.side_effect = lambda duration: events.append(("sleep", duration))
        task.find_danger.side_effect = lambda: events.append("danger") or False
        with patch("src.cloud.input.sleep"), patch("ok.core.events.communicate.emit_draw_box"):
            task.click_with_ctrl(Box(100, 200, 20, 20))
        self.assertEqual(events[0:4], [("key down", "Control"), ("sleep", 0.03), ("sleep", 0.1), "danger"])
        self.assertEqual(events[4][0], "move")
        self.assertEqual(
            events[5:],
            ["mouse down", "mouse up", ("move", 120, 240), ("sleep", 0.03), ("key up", "Control"), ("sleep", 0.15)],
        )
        task.executor.reset_scene.assert_called()

    def test_scroll_at_cursor_only_wheels_bound_page(self):
        task, page = self.make_task()
        with patch("src.core.base_mixin.runtime_mixin.scroll_native_at_cursor", side_effect=AssertionError("native")):
            for delta in (266, -333, 1, 0, 400):
                task.scroll_at_cursor(delta)
        self.assertEqual(page.mouse.wheel.await_args_list, [call(0, -d / 120 * 100) for d in (266, -333, 1, 0, 400)])
        page.mouse.move.assert_not_awaited()

    def test_switch_during_danger_check_releases_original_page(self):
        from ok import Box, TaskDisabledException

        task, page = self.make_task()

        def switch():
            task._executor.device_manager.get_preferred_device = lambda: {"device": "windows"}
            task._executor.interaction = Mock()
            return False

        task.find_danger.side_effect = switch
        with (
            patch("src.core.base_mixin.runtime_mixin.hold_native_ctrl", side_effect=AssertionError("native")),
            self.assertRaises(TaskDisabledException),
        ):
            task.click_with_ctrl(Box(100, 200, 20, 20))
        page.keyboard.up.assert_awaited_once_with("Control")
        page.mouse.down.assert_not_awaited()
        self.assertEqual(task._executor.interaction.method_calls, [])

    def test_switch_at_each_wait_never_clicks_new_target(self):
        from ok import Box, TaskDisabledException

        for switch_at in (0.03, 0.1):
            for change in ("device", "interaction", "page"):
                with self.subTest(switch_at=switch_at, change=change):
                    task, page = self.make_task()
                    original = task.executor.interaction
                    new = Mock()

                    def wait(duration, switch_at=switch_at, change=change, task=task, new=new, original=original):
                        if duration != switch_at:
                            return
                        if change == "device":
                            task.executor.device_manager.get_preferred_device = lambda: {"device": "windows"}
                            task.executor.interaction = new
                        elif change == "interaction":
                            task.executor.interaction = new
                        else:
                            original.capture.page = new

                    task.sleep.side_effect = wait
                    with (
                        patch(
                            "src.core.base_mixin.runtime_mixin.hold_native_ctrl", side_effect=AssertionError("native")
                        ),
                        self.assertRaises(TaskDisabledException),
                    ):
                        task.click_with_ctrl(Box(100, 200, 20, 20))
                    page.keyboard.down.assert_awaited_once_with("Control")
                    page.keyboard.up.assert_awaited_once_with("Control")
                    page.mouse.down.assert_not_awaited()
                    self.assertEqual(new.method_calls, [])

    def test_cancel_and_release_failure_preserve_original_error(self):
        from ok import Box, TaskDisabledException

        task, page = self.make_task()
        page.keyboard.up.side_effect = RuntimeError("release failed")
        task.sleep.side_effect = TaskDisabledException("cancelled")
        with (
            self.assertLogs("src.cloud.input", level="ERROR"),
            self.assertRaisesRegex(TaskDisabledException, "cancelled"),
        ):
            task.click_with_ctrl(Box(100, 200, 20, 20))
        page.keyboard.up.assert_awaited_once_with("Control")
        page.mouse.down.assert_not_awaited()

    def test_click_failure_releases_ctrl(self):
        from ok import Box

        task, page = self.make_task()
        page.mouse.down.side_effect = RuntimeError("click failed")
        with patch("ok.core.events.communicate.emit_draw_box"), self.assertRaisesRegex(RuntimeError, "click failed"):
            task.click_with_ctrl(Box(100, 200, 20, 20))
        page.mouse.up.assert_awaited_once_with(button="left")
        page.keyboard.up.assert_awaited_once_with("Control")

    def test_failed_cdp_press_does_not_leak_into_next_wheel(self):
        from ok import Box
        from ok.device.browser_cdp import Keyboard, Mouse

        for failed_press, expected_releases in (
            ("rawKeyDown", ["keyUp"]),
            ("mousePressed", ["mouseReleased", "keyUp"]),
        ):
            with self.subTest(failed_press=failed_press):
                task, page = self.make_task()
                events = []

                async def send(_method, params):
                    events.append(params)
                    if params["type"] == failed_press:
                        raise RuntimeError("press failed")

                page._session = SimpleNamespace(send=send)
                page.keyboard = Keyboard(page)
                page.mouse = Mouse(page, page.keyboard)
                with (
                    patch("src.cloud.input.sleep"),
                    patch("ok.core.events.communicate.emit_draw_box"),
                    self.assertRaisesRegex(RuntimeError, "press failed"),
                ):
                    task.click_with_ctrl(Box(100, 200, 20, 20))
                task.scroll_at_cursor(400)
                releases = [e["type"] for e in events if e["type"] in ("keyUp", "mouseReleased")]
                self.assertEqual(releases, expected_releases)
                self.assertEqual(events[-1]["type"], "mouseWheel")
                self.assertEqual((events[-1]["modifiers"], events[-1]["buttons"]), (0, 0))

    def test_failed_release_preserves_press_error(self):
        from ok import Box

        for device in ("keyboard", "mouse"):
            with self.subTest(device=device):
                task, page = self.make_task()
                control = getattr(page, device)
                error = RuntimeError("press failed")
                control.down.side_effect = error
                control.up.side_effect = RuntimeError("release failed")
                with (
                    patch("ok.core.events.communicate.emit_draw_box"),
                    self.assertLogs("src.cloud.input", level="ERROR"),
                    self.assertRaises(RuntimeError) as raised,
                ):
                    task.click_with_ctrl(Box(100, 200, 20, 20))
                self.assertIs(raised.exception, error)
                page.keyboard.up.assert_awaited_once_with("Control")
                if device == "keyboard":
                    page.mouse.down.assert_not_awaited()
                else:
                    page.mouse.up.assert_awaited_once_with(button="left")

    def test_page_switch_before_press_sends_no_release(self):
        import asyncio

        from ok import Box, TaskDisabledException

        task, page = self.make_task()
        capture = task.executor.interaction.capture
        replacement = Mock()

        def switch_before_dispatch(coro):
            capture.page = replacement
            return asyncio.run(coro)

        capture.run_in_loop = switch_before_dispatch
        with self.assertRaises(TaskDisabledException):
            task.click_with_ctrl(Box(100, 200, 20, 20))
        page.keyboard.down.assert_not_awaited()
        page.keyboard.up.assert_not_awaited()
        self.assertEqual(replacement.mock_calls, [])

    def test_native_switch_during_danger_check_aborts(self):
        from ok import Box, TaskDisabledException

        from src.core.BaseEfTask import BaseEfTask

        browser_task, page = self.make_task()
        task = object.__new__(BaseEfTask)
        task._executor = make_executor("windows")
        original = task.executor.interaction
        task.sleep = Mock()
        task.kill_game = Mock()

        def switch():
            task.executor.device_manager.get_preferred_device = lambda: {"device": "browser"}
            task.executor.interaction = browser_task.executor.interaction
            return False

        task.find_danger = Mock(side_effect=switch)
        with (
            patch("src.core.base_mixin.runtime_mixin.hold_native_ctrl") as ctrl,
            self.assertRaises(TaskDisabledException),
        ):
            task.click_with_ctrl(Box(100, 200, 20, 20))
        ctrl.return_value.__exit__.assert_called_once()
        self.assertEqual(original.method_calls, [])
        page.keyboard.down.assert_not_awaited()
        page.mouse.down.assert_not_awaited()

    def test_unavailable_browser_never_uses_native(self):
        from ok import Box, TaskDisabledException

        for state in ("closed", "no_page", "loop_stopped", "wrong_interaction"):
            with self.subTest(state=state):
                task, page = self.make_task()
                capture = task.executor.interaction.capture
                if state == "closed":
                    page.is_closed = lambda: True
                elif state == "no_page":
                    capture.page = None
                elif state == "loop_stopped":
                    capture.loop.is_running = lambda: False
                else:
                    task.executor.interaction = Mock()
                with (
                    patch("src.core.base_mixin.runtime_mixin.hold_native_ctrl", side_effect=AssertionError("native")),
                    patch(
                        "src.core.base_mixin.runtime_mixin.scroll_native_at_cursor",
                        side_effect=AssertionError("native"),
                    ),
                ):
                    with self.assertRaises(TaskDisabledException):
                        task.click_with_ctrl(Box(100, 200, 20, 20))
                    with self.assertRaises(TaskDisabledException):
                        task.scroll_at_cursor(400)

    def test_scroll_matches_framework_units_without_moving(self):
        task, page = self.make_task()
        interaction = task.executor.interaction
        with patch("ok.device.interaction_methods.browser.time.sleep"):
            for delta in (266, -333, 1, 0, 400):
                interaction.scroll(-1, -1, delta / 120)
        expected = page.mouse.wheel.await_args_list[:]
        page.mouse.wheel.reset_mock()
        for delta in (266, -333, 1, 0, 400):
            task.scroll_at_cursor(delta)
        self.assertEqual(page.mouse.wheel.await_args_list, expected)
        page.mouse.move.assert_not_awaited()

    def test_scroll_failure_propagates_without_native_fallback(self):
        task, page = self.make_task()
        page.mouse.wheel.side_effect = RuntimeError("wheel failed")
        with (
            patch("src.core.base_mixin.runtime_mixin.scroll_native_at_cursor", side_effect=AssertionError("native")),
            self.assertRaisesRegex(RuntimeError, "wheel failed"),
        ):
            task.scroll_at_cursor(400)
        page.mouse.wheel.assert_awaited_once()


class CloudStartupTest(unittest.TestCase):
    def test_browser_launch_requires_explicit_start(self):
        from ok.core.start_controller import StartController
        from ok.device.capture_methods.browser import BrowserCaptureMethod

        from src.cloud.startup import install_cloud_launch_gate

        launches = []
        browser = object.__new__(BrowserCaptureMethod)
        browser.page = None
        browser._size = (1920, 1080)
        browser.config = {"resolution": (1280, 720)}

        def start_run(controller):
            browser.start_browser()
            return True

        with (
            patch.object(StartController, "_do_start", start_run),
            patch.object(BrowserCaptureMethod, "start_browser", lambda capture: launches.append(capture)),
        ):
            install_cloud_launch_gate()
            browser.start_browser()
            self.assertEqual(launches, [])
            self.assertTrue(StartController._do_start(object()))
            self.assertEqual(launches, [browser])
            self.assertEqual(browser._size, (1280, 720))
            browser.start_browser()
            self.assertEqual(launches, [browser])

    def test_launch_permission_is_restored_on_error(self):
        from src.cloud.startup import _launch_allowed, allow_cloud_launch

        with self.assertRaises(RuntimeError), allow_cloud_launch():
            self.assertTrue(_launch_allowed.get())
            raise RuntimeError()
        self.assertFalse(_launch_allowed.get())


class CloudSessionTest(unittest.TestCase):
    def test_unknown_viewport_blocks_cloud_start_until_reselected(self):
        from ok import og
        from ok.device.capture_methods.browser import BrowserCaptureMethod

        from src.cloud.session import install_cloud_session_wait

        class Controller:
            def _wait_until_device_ready(self):
                return True

            def cancel_start(self):
                pass

            def cancel_task(self, task):
                pass

            def tr(self, message):
                return message

        capture = Mock(spec=BrowserCaptureMethod)
        capture.page = object()
        capture._ef_viewport_unknown_page = capture.page
        manager = SimpleNamespace(get_preferred_device=lambda: {"device": "browser"}, capture_method=capture)
        with (
            patch("ok.core.start_controller.StartController", Controller),
            patch.object(og, "device_manager", manager, create=True),
            patch("ok.core.events.communicate.starting_emulator") as signal,
            patch("src.cloud.session.wait_for_cloud_stream") as wait,
        ):
            install_cloud_session_wait()
            self.assertFalse(Controller()._wait_until_device_ready())
            wait.assert_not_called()
            signal.emit.assert_called_once()

    def test_cancel_during_stream_check_does_not_accept_stream(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream
        from src.cloud.start_game import CloudLaunchState

        cancelled = [False]
        launch = CloudLaunchState()
        controller = SimpleNamespace(
            start_timeout=120, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: cancelled[0]
        )
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
            _ef_cloud_launch_state=launch,
        )

        async def stream_after_cancel(_page):
            cancelled[0] = True
            return "stream"

        with patch("src.cloud.session.cloud_page_state", stream_after_cancel):
            self.assertFalse(wait_for_cloud_stream(controller, capture))
        self.assertTrue(launch.suspended)

    def test_cancel_or_failed_readiness_suspends_managed_cloud_launch(self):
        import threading

        from ok import og
        from ok.device.capture_methods.browser import BrowserCaptureMethod

        from src.cloud.session import install_cloud_session_wait
        from src.cloud.start_game import CloudLaunchState

        class Controller:
            def _wait_until_device_ready(self):
                return False

            def cancel_start(self):
                self._cancel_requested.set()

            def cancel_task(self, task):
                self._cancel_requested.set()
                return True

        launch = CloudLaunchState()
        capture = Mock(spec=BrowserCaptureMethod)
        capture._ef_cloud_launch_state = launch
        manager = SimpleNamespace(get_preferred_device=lambda: {"device": "browser"}, capture_method=capture)
        controller = Controller()
        controller._cancel_requested = threading.Event()
        controller._active_task = object()
        with (
            patch("ok.core.start_controller.StartController", Controller),
            patch.object(og, "device_manager", manager, create=True),
        ):
            install_cloud_session_wait()
            self.assertFalse(controller._wait_until_device_ready())
            self.assertTrue(launch.suspended)
            launch.resume()
            controller.cancel_start()
            self.assertTrue(launch.suspended)
            launch.resume()
            controller._cancel_requested.clear()
            controller.cancel_task(controller._active_task)
            self.assertTrue(launch.suspended)

    def test_queue_label_hides_countdown_only_while_starting_cloud(self):
        from ok import og
        from ok.ui.qt.shell.run_bar import RunBar

        from src.cloud.start_game import CloudLaunchState
        from src.patches.cloud_launch_ui_patch import install_cloud_launch_ui

        launch = CloudLaunchState()
        launch.phase = "queue"
        manager = SimpleNamespace(
            get_preferred_device=lambda: {"device": "browser"},
            capture_method=SimpleNamespace(_ef_cloud_launch_state=launch),
        )
        bar = SimpleNamespace(_starting=True, elapsed_label=Mock(), message_label=Mock())
        app = SimpleNamespace(tr=lambda text: "translated:" + text)
        with (
            patch.object(og, "device_manager", manager, create=True),
            patch.object(og, "app", app, create=True),
            patch.object(RunBar, "refresh", lambda self: None),
        ):
            install_cloud_launch_ui()
            RunBar.refresh(bar)
            bar.elapsed_label.hide.assert_called_once()
            bar.message_label.setText.assert_called_once_with("translated:排队中")
            launch.phase = "launching"
            RunBar.refresh(bar)
            self.assertEqual(bar.elapsed_label.hide.call_count, 1)

    def test_launch_queue_uses_failed_stable_pair_after_click(self):
        from src.cloud.start_game import CloudLaunchState

        launch = CloudLaunchState()
        self.assertFalse(launch.observe((100, 100)))
        self.assertTrue(launch.observe((102, 100)))
        launch.clicked(10)
        self.assertFalse(launch.observe((100, 100)))
        self.assertEqual(launch.phase, "launching")
        self.assertFalse(launch.observe(None))
        self.assertEqual(launch.phase, "queue")
        self.assertFalse(launch.observe((100, 100)))
        self.assertTrue(launch.observe((102, 100)))
        self.assertEqual(launch.phase, "launching")
        self.assertFalse(launch.observe((120, 100)))
        self.assertEqual(launch.phase, "queue")

    def test_unknown_without_launch_request_is_not_queue(self):
        from src.cloud.start_game import CloudLaunchState

        launch = CloudLaunchState()
        launch.observe(None)
        launch.observe(None)
        self.assertEqual(launch.phase, "launching")

    def test_resume_preserves_existing_queue(self):
        from src.cloud.start_game import CloudLaunchState

        launch = CloudLaunchState()
        launch.clicked(10)
        launch.observe(None)
        launch.observe(None)
        self.assertEqual(launch.phase, "queue")
        launch.suspended = True
        launch.resume()
        self.assertEqual(launch.phase, "queue")
        self.assertTrue(launch.requested)
        self.assertFalse(launch.suspended)
        self.assertEqual(launch.attempts, 0)
        self.assertEqual(launch.last_click, float("-inf"))
        self.assertEqual(launch.samples, 0)
        self.assertIsNone(launch.previous)

    def test_starting_after_long_queue_gets_full_timeout(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream
        from src.cloud.start_game import CloudLaunchState

        clock = [0.0]
        launch = CloudLaunchState()
        launch.clicked(0)
        launch.observe(None)
        launch.observe(None)

        async def page_state(_page):
            if clock[0] < 150:
                return "queue"
            return "starting"

        controller = SimpleNamespace(start_timeout=120, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: False)
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
            _ef_cloud_launch_state=launch,
        )
        with (
            patch("src.cloud.session.cloud_page_state", page_state),
            patch("src.cloud.session.time.monotonic", side_effect=lambda: clock[0]),
            patch("src.cloud.session.time.sleep", side_effect=lambda n: clock.__setitem__(0, clock[0] + n)),
        ):
            self.assertFalse(wait_for_cloud_stream(controller, capture))
        self.assertEqual(clock[0], 270)
        self.assertTrue(launch.suspended)
        self.assertTrue(launch.requested)
        self.assertEqual(launch.attempts, 1)

    def test_starting_does_not_infer_queue_from_unknown(self):
        from src.cloud.start_game import CloudLaunchState

        launch = CloudLaunchState()
        launch.clicked(0)
        launch.observe(None, queue_visible=True)
        self.assertEqual(launch.phase, "queue")
        launch.starting()
        self.assertFalse(launch.observe(None))
        self.assertFalse(launch.observe(None))
        self.assertFalse(launch.observe((100, 100)))
        self.assertEqual(launch.phase, "launching")
        launch.observe(None, queue_visible=True)
        self.assertEqual(launch.phase, "queue")
        self.assertFalse(launch.starting_seen)

    def test_stable_button_after_starting_allows_retry_without_inferring_queue(self):
        from src.cloud.start_game import CloudLaunchState

        launch = CloudLaunchState()
        launch.clicked(0)
        launch.starting()
        self.assertFalse(launch.observe((100, 100)))
        self.assertFalse(launch.observe((120, 100)))
        self.assertEqual(launch.phase, "launching")
        self.assertTrue(launch.observe((122, 100)))

        launch.clicked(15)
        self.assertFalse(launch.observe(None))
        self.assertFalse(launch.observe(None))
        self.assertEqual(launch.phase, "launching")
        launch.observe(None, queue_visible=True)
        self.assertEqual(launch.phase, "queue")

    def test_resume_failed_start_requires_a_fresh_request(self):
        from src.cloud.start_game import CloudLaunchState

        launch = CloudLaunchState()
        launch.clicked(0)
        launch.starting()
        launch.suspended = True
        launch.resume()
        self.assertFalse(launch.starting_seen)
        self.assertFalse(launch.requested)
        launch.observe(None)
        launch.observe(None)
        self.assertEqual(launch.phase, "launching")
        launch.observe((100, 100))
        self.assertTrue(launch.observe((100, 100)))
        launch.clicked(1)
        launch.observe(None)
        launch.observe(None)
        self.assertEqual(launch.phase, "queue")

    def test_explicit_queue_and_starting_control_timeout(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream
        from src.cloud.start_game import CloudLaunchState

        clock = [0.0]
        launch = CloudLaunchState()
        launch.clicked(0)

        async def page_state(_page):
            if clock[0] < 4:
                return "unknown"
            if clock[0] < 8:
                return "queue"
            if clock[0] == 8:
                return "starting"
            return "unknown"

        controller = SimpleNamespace(start_timeout=4, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: False)
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
            _ef_cloud_launch_state=launch,
        )
        with (
            patch("src.cloud.session.cloud_page_state", page_state),
            patch("src.cloud.session.time.monotonic", side_effect=lambda: clock[0]),
            patch("src.cloud.session.time.sleep", side_effect=lambda n: clock.__setitem__(0, clock[0] + n)),
        ):
            self.assertFalse(wait_for_cloud_stream(controller, capture))
        self.assertEqual(clock[0], 12)
        self.assertEqual(launch.phase, "launching")
        self.assertTrue(launch.starting_seen)

    def test_cancel_suspends_launch_until_next_wait(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream
        from src.cloud.start_game import CloudLaunchState

        launch = CloudLaunchState()
        launch.clicked(0)
        controller = SimpleNamespace(start_timeout=3, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: True)
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
            _ef_cloud_launch_state=launch,
        )
        self.assertFalse(wait_for_cloud_stream(controller, capture))
        self.assertTrue(launch.suspended)
        launch.resume()
        self.assertFalse(launch.suspended)
        self.assertTrue(launch.requested)
        self.assertEqual(launch.attempts, 0)

    def test_acknowledged_unknown_queue_does_not_consume_timeout(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream
        from src.cloud.start_game import CloudLaunchState

        clock = [0.0]
        launch = CloudLaunchState()
        launch.clicked(0)
        launch.observe(None)
        launch.observe(None)
        states = AsyncMock(side_effect=["unknown"] * 5 + ["stream"])
        controller = SimpleNamespace(start_timeout=3, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: False)
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
            _ef_cloud_launch_state=launch,
        )
        with (
            patch("src.cloud.session.cloud_page_state", states),
            patch("src.cloud.session.time.monotonic", side_effect=lambda: clock[0]),
            patch("src.cloud.session.time.sleep", side_effect=lambda n: clock.__setitem__(0, clock[0] + n)),
        ):
            self.assertTrue(wait_for_cloud_stream(controller, capture))
        self.assertGreater(clock[0], controller.start_timeout)

    def test_start_timeout_resumes_when_button_returns(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream
        from src.cloud.start_game import CloudLaunchState

        clock = [0.0]
        launch = CloudLaunchState()
        launch.clicked(0)
        launch.observe(None)
        launch.observe(None)

        async def page_state(_page):
            if clock[0] == 8:
                launch.observe((100, 100))
                launch.observe((100, 100))
            return "unknown"

        controller = SimpleNamespace(start_timeout=3, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: False)
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
            _ef_cloud_launch_state=launch,
        )
        with (
            patch("src.cloud.session.cloud_page_state", page_state),
            patch("src.cloud.session.time.monotonic", side_effect=lambda: clock[0]),
            patch("src.cloud.session.time.sleep", side_effect=lambda n: clock.__setitem__(0, clock[0] + n)),
        ):
            self.assertFalse(wait_for_cloud_stream(controller, capture))
        self.assertGreaterEqual(clock[0], 11)

    def test_queue_does_not_consume_start_timeout(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream

        clock = [0.0]
        states = AsyncMock(side_effect=["queue"] * 5 + ["starting", "stream"])
        controller = SimpleNamespace(start_timeout=3, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: False)
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
        )
        with (
            patch("src.cloud.session.cloud_page_state", states),
            patch("src.cloud.session.time.monotonic", side_effect=lambda: clock[0]),
            patch("src.cloud.session.time.sleep", side_effect=lambda n: clock.__setitem__(0, clock[0] + n)),
        ):
            self.assertTrue(wait_for_cloud_stream(controller, capture))
        self.assertGreater(clock[0], controller.start_timeout)

    def test_unknown_page_times_out(self):
        import asyncio

        from src.cloud.session import wait_for_cloud_stream

        clock = [0.0]
        controller = SimpleNamespace(start_timeout=3, exit_event=Mock(is_set=lambda: False), _cancelled=lambda: False)
        capture = SimpleNamespace(
            connected=lambda: True,
            loop=SimpleNamespace(is_running=lambda: True),
            page=object(),
            run_in_loop=asyncio.run,
        )
        with (
            patch("src.cloud.session.cloud_page_state", AsyncMock(return_value="unknown")),
            patch("src.cloud.session.time.monotonic", side_effect=lambda: clock[0]),
            patch("src.cloud.session.time.sleep", side_effect=lambda n: clock.__setitem__(0, clock[0] + n)),
        ):
            self.assertFalse(wait_for_cloud_stream(controller, capture))


class CloudResolutionTest(unittest.TestCase):
    def test_partial_write_and_replace_failure_preserve_original_config(self):
        import tempfile
        from pathlib import Path

        from ok import Config

        from src.cloud.resolution import save_resolution

        def partial_write(path, values):
            Path(path).write_text('{"resolution":', encoding="utf-8")
            raise OSError("disk full")

        for failure in ("write", "replace"):
            with self.subTest(failure=failure), tempfile.TemporaryDirectory() as folder:
                saved = Config("Cloud Browser", {"resolution": "1920x1080"}, folder=folder)
                path = Path(saved.config_file)
                original = path.read_bytes()
                failure_patch = (
                    patch("src.cloud.resolution.write_json_file", side_effect=partial_write)
                    if failure == "write"
                    else patch("src.cloud.resolution.os.replace", side_effect=OSError("replace"))
                )
                with failure_patch, self.assertRaises(OSError):
                    save_resolution(saved, (1600, 900))
                self.assertEqual(path.read_bytes(), original)
                self.assertEqual(saved["resolution"], "1920x1080")
                self.assertEqual(list(path.parent.glob(path.name + ".*.tmp")), [])

    def test_save_failure_keeps_applied_size_and_can_retry(self):
        import json
        import tempfile
        from pathlib import Path

        from ok import Config

        from src.cloud.resolution import apply_cloud_resolution

        with tempfile.TemporaryDirectory() as folder:
            saved = Config("Cloud Browser", {"resolution": "1920x1080"}, folder=folder)
            browser_config = {"resolution": (1920, 1080)}
            manager = SimpleNamespace(browser_config={}, update_browser_device=Mock())
            size = (1280, 720)
            with patch("src.cloud.resolution.write_json_file", side_effect=OSError("disk full")):
                self.assertIsInstance(apply_cloud_resolution(saved, size, browser_config, manager), OSError)
            self.assertEqual(browser_config["resolution"], size)
            self.assertEqual(manager.browser_config["resolution"], size)
            self.assertEqual(saved["resolution"], "1920x1080")
            self.assertEqual(json.loads(Path(saved.config_file).read_text(encoding="utf-8"))["resolution"], "1920x1080")
            self.assertIsNone(apply_cloud_resolution(saved, size, browser_config, manager))
            self.assertEqual(saved["resolution"], "1280x720")
            self.assertEqual(json.loads(Path(saved.config_file).read_text(encoding="utf-8"))["resolution"], "1280x720")

    def test_device_refresh_failure_does_not_block_persistence(self):
        import json
        import tempfile
        from pathlib import Path

        from ok import Config

        from src.cloud.resolution import apply_cloud_resolution

        with tempfile.TemporaryDirectory() as folder:
            saved = Config("Cloud Browser", {"resolution": "1920x1080"}, folder=folder)
            browser_config = {"resolution": (1920, 1080)}
            manager = SimpleNamespace(
                browser_config={}, update_browser_device=Mock(side_effect=RuntimeError("refresh"))
            )
            self.assertIsNone(apply_cloud_resolution(saved, (1600, 900), browser_config, manager))
            self.assertEqual(browser_config["resolution"], (1600, 900))
            self.assertEqual(manager.browser_config["resolution"], (1600, 900))
            self.assertEqual(saved["resolution"], "1600x900")
            self.assertEqual(json.loads(Path(saved.config_file).read_text(encoding="utf-8"))["resolution"], "1600x900")
            manager.update_browser_device.assert_called_once()

    def test_failed_viewport_change_can_retry_the_same_size(self):
        import asyncio

        from src.patches.cloud_resolution_patch import resize_cloud_browser

        page = SimpleNamespace(is_closed=lambda: False, set_viewport_size=AsyncMock(side_effect=[RuntimeError(), None]))
        capture = SimpleNamespace(
            page=page, _size=(1920, 1080), loop=SimpleNamespace(is_running=lambda: True), run_in_loop=asyncio.run
        )
        manager = SimpleNamespace(get_preferred_device=lambda: {"device": "browser"}, capture_method=capture)
        with patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True):
            with self.assertRaises(RuntimeError):
                resize_cloud_browser(manager, (1600, 900), expected_page=page)
            self.assertEqual(capture._size, (1920, 1080))
            self.assertTrue(resize_cloud_browser(manager, (1600, 900), expected_page=page))
            self.assertEqual(capture._size, (1600, 900))
            self.assertFalse(resize_cloud_browser(manager, (1280, 720), expected_page=object()))
        self.assertEqual(page.set_viewport_size.await_count, 2)

    def test_unresponsive_viewport_request_times_out(self):
        import asyncio

        from src.patches.cloud_resolution_patch import resize_cloud_browser

        cancelled = []
        applied = []

        async def stalled_resize(size):
            applied.append(size)
            try:
                if len(applied) == 1:
                    await asyncio.Event().wait()
            finally:
                cancelled.append(True)

        page = SimpleNamespace(is_closed=lambda: False, set_viewport_size=stalled_resize)
        capture = SimpleNamespace(
            page=page, _size=(1920, 1080), loop=SimpleNamespace(is_running=lambda: True), run_in_loop=asyncio.run
        )
        manager = SimpleNamespace(get_preferred_device=lambda: {"device": "browser"}, capture_method=capture)
        with (
            patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True),
            patch("src.patches.cloud_resolution_patch.VIEWPORT_TIMEOUT", 0.01),
            self.assertRaises(TimeoutError),
        ):
            resize_cloud_browser(manager, (1600, 900))
        self.assertEqual(cancelled, [True])
        self.assertEqual(capture._size, (1920, 1080))
        self.assertIs(capture._ef_viewport_unknown_page, page)
        with patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True):
            self.assertTrue(resize_cloud_browser(manager, (1920, 1080)))
        self.assertIsNone(capture._ef_viewport_unknown_page)
        self.assertEqual(applied[-1], {"width": 1920, "height": 1080})

    def test_resize_existing_page_never_starts_or_closes_browser(self):
        import asyncio

        from src.patches.cloud_resolution_patch import resize_cloud_browser

        page = SimpleNamespace(is_closed=lambda: False, set_viewport_size=AsyncMock())
        capture = SimpleNamespace(
            page=page,
            _size=(1920, 1080),
            _next_tap_check=10,
            loop=SimpleNamespace(is_running=lambda: True),
            run_in_loop=asyncio.run,
            close=Mock(),
        )
        manager = SimpleNamespace(
            get_preferred_device=lambda: {"device": "browser"}, capture_method=capture, do_start=Mock()
        )
        with patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True):
            resize_cloud_browser(manager, (1280, 720))
        page.set_viewport_size.assert_awaited_once_with({"width": 1280, "height": 720})
        self.assertEqual(capture._size, (1280, 720))
        capture.close.assert_not_called()
        manager.do_start.assert_not_called()

    def test_closed_browser_is_never_started_by_resize(self):
        from src.patches.cloud_resolution_patch import resize_cloud_browser

        manager = SimpleNamespace(
            get_preferred_device=lambda: {"device": "browser"}, capture_method=None, do_start=Mock()
        )
        with patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=False):
            resize_cloud_browser(manager, (1280, 720))
        manager.do_start.assert_not_called()


class CloudEntryTest(unittest.TestCase):
    def test_framework_stability_restarts_after_a_miss(self):
        from src.cloud.entry import wait_entry_button
        from src.core.BaseEfTask import BaseEfTask

        clock = [0.0]
        button = SimpleNamespace(x=1824, y=988, width=17, height=13)
        task = Mock(frame=object())
        task.executor.exit_event.is_set.return_value = False
        task.wait_until = BaseEfTask.wait_until.__get__(task)
        task.active_time.side_effect = lambda: clock[0]

        def next_frame():
            clock[0] += 0.2
            return task.frame

        task.next_frame.side_effect = next_frame
        task.find_one.side_effect = lambda *a, **kw: None if 0.75 < clock[0] < 1 else button
        self.assertIs(wait_entry_button(task, "give_gift", "region", time_out=3), button)
        self.assertGreater(clock[0], 2)
        self.assertLess(clock[0], 2.6)
        task.find_one.assert_called_with("give_gift", box="region", threshold=0.72, frame=task.frame)

    def test_wait_times_out_without_a_match(self):
        from src.cloud.entry import wait_entry_button
        from src.core.BaseEfTask import BaseEfTask

        clock = [0.0]
        task = Mock(frame=object())
        task.executor.exit_event.is_set.return_value = False
        task.wait_until = BaseEfTask.wait_until.__get__(task)
        task.active_time.side_effect = lambda: clock[0]

        def next_frame():
            clock[0] += 0.3
            return task.frame

        task.next_frame.side_effect = next_frame
        task.find_one.return_value = None
        self.assertIsNone(wait_entry_button(task, "give_gift", "region", time_out=3))
        self.assertGreater(clock[0], 3)
        self.assertLess(clock[0], 3.4)


class BrowserInputTest(unittest.IsolatedAsyncioTestCase):
    async def test_new_browser_watcher_waits_for_readiness(self):

        from src.cloud.start_game import install_cloud_start_game
        from src.config import config as app_config

        class Capture:
            capture_mode = "webrtc"
            config = {"url": app_config["browser"]["url"]}

            async def _launch_browser_async(self):
                return True

            def close(self):
                pass

        states = []

        async def watch(capture):
            states.append(capture._ef_cloud_launch_state.suspended)

        with (
            patch("ok.device.capture_methods.browser.BrowserCaptureMethod", Capture),
            patch("src.cloud.start_game._watch_start_button", watch),
        ):
            install_cloud_start_game()
            capture = Capture()
            await capture._launch_browser_async()
            await capture._ef_cloud_start_task
        self.assertEqual(states, [True])

    async def test_starting_does_not_click_or_capture_button(self):
        import asyncio

        from src.cloud import start_game

        url = "https://example.com/cloud"
        page = SimpleNamespace(
            url=url, is_closed=lambda: False, screenshot=AsyncMock(), mouse=SimpleNamespace(click=AsyncMock())
        )
        launch = start_game.CloudLaunchState()
        launch.clicked(10)
        launch.observe(None)
        launch.observe(None)
        capture = SimpleNamespace(
            page=page, config={"url": url}, exit_event=asyncio.Event(), _ef_cloud_launch_state=launch
        )
        sleeps = []

        async def sleep(seconds):
            sleeps.append(seconds)
            if len(sleeps) == 2:
                capture.exit_event.set()

        with (
            patch("src.cloud.session.cloud_page_state", AsyncMock(return_value="starting")),
            patch.object(start_game, "asyncio", SimpleNamespace(sleep=sleep, CancelledError=asyncio.CancelledError)),
        ):
            await start_game._watch_start_button(capture)
        self.assertEqual(launch.phase, "launching")
        self.assertEqual(launch.samples, 0)
        self.assertIsNone(launch.previous)
        self.assertEqual((launch.requested, launch.attempts, launch.last_click), (True, 1, 10))
        page.screenshot.assert_not_awaited()
        page.mouse.click.assert_not_awaited()

    async def test_start_button_does_not_click_if_suspended_during_recheck(self):
        import asyncio

        from src.cloud import start_game

        url = "https://example.com/cloud"
        page = SimpleNamespace(
            url=url,
            is_closed=lambda: False,
            screenshot=AsyncMock(return_value=b"png"),
            mouse=SimpleNamespace(click=AsyncMock()),
        )
        launch = start_game.CloudLaunchState()
        capture = SimpleNamespace(
            page=page, config={"url": url}, exit_event=asyncio.Event(), _ef_cloud_launch_state=launch
        )
        features = Mock()
        features.find_one_feature.return_value = [SimpleNamespace(x=10, y=30, width=20, height=20)]
        calls = 0

        async def page_state(_page):
            nonlocal calls
            calls += 1
            if calls == 3:
                launch.suspended = True
            return "unknown"

        async def sleep(_seconds):
            if launch.suspended:
                capture.exit_event.set()

        with (
            patch("src.cloud.session.cloud_page_state", page_state),
            patch.object(start_game, "_make_features", return_value=features),
            patch.object(start_game.cv2, "imdecode", return_value=object()),
            patch.object(start_game, "asyncio", SimpleNamespace(sleep=sleep, CancelledError=asyncio.CancelledError)),
        ):
            await start_game._watch_start_button(capture)
        page.mouse.click.assert_not_awaited()

    async def test_start_button_rechecks_page_after_screenshot(self):
        import asyncio

        from src.cloud import start_game

        url = "https://example.com/cloud"
        button = SimpleNamespace(x=10, y=30, width=20, height=20)
        features = Mock()
        features.find_one_feature.return_value = [button]
        for state in ("stream", "queue", "starting", "login", "unknown"):
            page = SimpleNamespace(
                url=url,
                is_closed=lambda: False,
                screenshot=AsyncMock(return_value=b"png"),
                mouse=SimpleNamespace(click=AsyncMock()),
            )
            capture = SimpleNamespace(
                page=page,
                config={"url": url},
                exit_event=asyncio.Event(),
                _ef_cloud_launch_state=start_game.CloudLaunchState(),
            )

            async def sleep(_, page=page, capture=capture):
                if page.screenshot.await_count >= 2:
                    capture.exit_event.set()

            with (
                self.subTest(state=state),
                patch("src.cloud.session.cloud_page_state", side_effect=["unknown", "unknown", state]),
                patch.object(start_game, "_make_features", return_value=features),
                patch.object(start_game.cv2, "imdecode", return_value=object()),
                patch.object(
                    start_game, "asyncio", SimpleNamespace(sleep=sleep, CancelledError=asyncio.CancelledError)
                ),
            ):
                await start_game._watch_start_button(capture)
                self.assertEqual(page.mouse.click.await_count, int(state == "unknown"))

    async def test_relative_motion_wraps_without_a_reverse_event(self):
        from src.cloud.input import _INSTALL_WARP, _REMOVE_WARP, _browser_mouse_delta

        mouse = SimpleNamespace(_x=98, _y=50)
        moves = []

        async def move(x, y):
            moves.append((x, y))
            mouse._x, mouse._y = x, y

        mouse.move = move
        page = SimpleNamespace(is_closed=lambda: False, mouse=mouse, evaluate=AsyncMock(return_value=True))
        self.assertTrue(await _browser_mouse_delta(page, 100, 100, 12, 0, 0, 2))
        self.assertEqual(moves, [(50, 50), (56, 50), (62, 50)])
        self.assertEqual(page.evaluate.await_args_list, [call(_INSTALL_WARP, [50, 50]), call(_REMOVE_WARP)])

    async def test_relative_motion_does_not_warp_without_guard(self):
        from src.cloud.input import _browser_mouse_delta

        mouse = SimpleNamespace(_x=98, _y=50, move=AsyncMock())
        page = SimpleNamespace(is_closed=lambda: False, mouse=mouse, evaluate=AsyncMock(return_value=False))
        self.assertFalse(await _browser_mouse_delta(page, 100, 100, 12, 0, 0, 1))
        mouse.move.assert_not_awaited()

    async def test_relative_motion_releases_guard_when_move_fails(self):
        from src.cloud.input import _INSTALL_WARP, _REMOVE_WARP, _browser_mouse_delta

        mouse = SimpleNamespace(_x=98, _y=50, move=AsyncMock(side_effect=RuntimeError("closed")))
        page = SimpleNamespace(is_closed=lambda: False, mouse=mouse, evaluate=AsyncMock(return_value=True))
        with self.assertRaisesRegex(RuntimeError, "closed"):
            await _browser_mouse_delta(page, 100, 100, 12, 0, 0, 1)
        self.assertEqual(page.evaluate.await_args_list, [call(_INSTALL_WARP, [50, 50]), call(_REMOVE_WARP)])

    async def test_framework_cdp_keys(self):
        from ok.device.browser_cdp import Keyboard

        session = AsyncMock()
        keyboard = Keyboard(SimpleNamespace(_session=session))
        for key in ("k", "F8", "Escape", "Shift", "Alt"):
            await keyboard.press(key)
        events = [entry.args[1] for entry in session.send.await_args_list]
        self.assertEqual([event["type"] for event in events], ["keyDown", "keyUp"] + ["rawKeyDown", "keyUp"] * 4)
        self.assertEqual([event["key"] for event in events[::2]], ["k", "F8", "Escape", "Shift", "Alt"])
        self.assertEqual(events[2]["windowsVirtualKeyCode"], 119)


class CloudGameTest(unittest.TestCase):
    def test_alt_click_restores_mouse_before_releasing_alt(self):
        from contextlib import contextmanager

        from src.core.BaseEfTask import BaseEfTask

        events = []

        @contextmanager
        def restore(_interaction):
            try:
                yield
            finally:
                events.append("restore")

        task = object.__new__(BaseEfTask)
        task._executor = make_executor("browser")
        task._executor.nullable_frame = Mock(return_value=None)
        task.sleep = Mock()
        task.find_danger = Mock(return_value=False)
        task._executor.interaction.send_key_down.side_effect = lambda _: events.append("alt_down")
        task._executor.interaction.click.side_effect = lambda *a, **k: events.append("click")
        task._executor.interaction.send_key_up.side_effect = lambda _: events.append("alt_up")
        with patch("src.cloud.input.browser_mouse_return", restore), patch("ok.task.task.communicate.emit_draw_box"):
            task.click_with_alt(100, 200)
        self.assertEqual(events, ["alt_down", "click", "restore", "alt_up"])

    def test_cloud_device_label_omits_browser_prefix(self):
        from ok.ui.qt.shell import connection

        from src.patches.cloud_device_patch import install_cloud_device_label_patch

        with patch.object(connection, "device_label", return_value="other"):
            install_cloud_device_label_patch()
            self.assertEqual(
                connection.device_label(
                    {"device": "browser", "nick": "云·终末地（持续优化中）", "address": "https://example.com"}
                ),
                "云·终末地（持续优化中） https://example.com",
            )
            self.assertEqual(connection.device_label({"device": "windows"}), "other")

    def test_cloud_battle_and_zipline_gate_use_vision_strategy(self):
        import numpy as np
        from ok import Box

        from src.tasks.mixin.battle_mixin import BattleMixin
        from src.tasks.navigation.mixin.zip_line_mixin import ZipLineMixin

        task = SimpleNamespace(
            _executor=make_executor("browser"),
            frame=np.zeros((1080, 1920, 3), dtype=np.uint8),
            height=1080,
            width=1920,
            screen_center=lambda: (960, 540),
            scale_distance=lambda n: n,
            _zip_line_distance_pattern=ZipLineMixin._zip_line_distance_pattern,
            make_hsv_isolator=Mock(),
            ocr=Mock(return_value=[]),
        )
        target = Box(940, 569, 40, 20, name="95m")
        with patch("src.cloud.vision.skill_bar_progress", return_value=2.7) as progress:
            self.assertEqual(BattleMixin.get_skill_bar_progress(task), 2.7)
            progress.assert_called_once_with(task)
        with (
            patch("src.cloud.vision.zip_line_distance_boxes", return_value=[target]),
            patch("src.cloud.vision.zip_line_gold_text", return_value=False) as gold,
        ):
            self.assertFalse(ZipLineMixin._zip_line_target_is_gold_and_centered(task, 95, frame=task.frame))
            gold.return_value = True
            self.assertTrue(ZipLineMixin._zip_line_target_is_gold_and_centered(task, 95, frame=task.frame))

    def test_cloud_empty_slots_require_a_visible_skill_bar(self):
        import numpy as np

        from src.cloud.vision import skill_bar_progress

        frame = np.zeros((2160, 3840, 3), dtype=np.uint8)

        def box(width, height, x1, y1, x2, y2):
            return SimpleNamespace(crop_frame=lambda image: image[y1:y2, x1:x2])

        task = SimpleNamespace(frame=frame, box_of_screen_scaled=box)
        self.assertEqual(skill_bar_progress(task), -1.0)
        # A visible grey slot has neither white nor yellow fill.
        frame[1958:1970, 1604:1796] = 100
        self.assertEqual(skill_bar_progress(task), 0.0)

    def test_cloud_skill_progress_requires_consistent_bars(self):
        import numpy as np

        from src.cloud.vision import skill_bar_progress
        from src.image.skill_bar_expected_probe import SkillBarProbe, SkillBarState

        task = SimpleNamespace(frame=np.zeros((10, 10, 3), dtype=np.uint8))
        full = SkillBarProbe(SkillBarState.FULL, 1.0)
        empty = SkillBarProbe(SkillBarState.EMPTY)
        partial = SkillBarProbe(SkillBarState.PARTIAL, 0.6)
        unknown = SkillBarProbe(SkillBarState.UNKNOWN)
        for bars, expected in (
            ([full, full, full], 3.0),
            ([full, full, partial], 2.6),
            ([full, empty, empty], 1.0),
            ([full, unknown, empty], -1.0),
            ([full, empty, full], -1.0),
        ):
            with self.subTest(bars=bars), patch("src.cloud.vision.probe_skill_bar_slot", side_effect=bars):
                self.assertAlmostEqual(skill_bar_progress(task), expected)

    def test_cloud_zipline_ocr_coordinates_and_gold(self):
        import numpy as np
        from ok import Box

        from src.cloud.vision import zip_line_distance_boxes, zip_line_gold_text

        frame = np.zeros((1080, 1920, 3), dtype=np.uint8)
        frame[530:550, 940:980] = (160, 220, 250)
        target = Box(940, 530, 40, 20, name="95m")
        task = SimpleNamespace(fix_match_regex=lambda pattern: pattern, onnx_ocr=Mock(return_value=([target], [])))
        self.assertEqual(zip_line_distance_boxes(task, frame, "95"), [target])
        self.assertEqual(task.onnx_ocr.call_args.args[1].shape[:2], (1000, 1600))
        self.assertTrue(zip_line_gold_text(frame, target))
        frame[530:550, 940:980] = (240, 240, 240)
        self.assertFalse(zip_line_gold_text(frame, target))
        target.name = "95"
        self.assertEqual(zip_line_distance_boxes(task, frame, "95", centered=True), [])

    def test_relative_click_waits_after_mouse_return_only_when_clicked(self):
        from contextlib import contextmanager

        from src.core.BaseEfTask import BaseEfTask

        for device in ("browser", "windows"):
            for accepted in (True, False):
                with self.subTest(device=device, accepted=accepted):
                    events = []
                    task = object.__new__(BaseEfTask)
                    task._executor = make_executor(device)
                    task._executor.method = SimpleNamespace(width=1920, height=1080)
                    task._executor.interaction.click.side_effect = lambda *a, **kw: events.append("click")
                    task.logger = Mock()
                    task.sleep = Mock(side_effect=lambda seconds: events.append(seconds))
                    task.find_danger = Mock(return_value=False)
                    task.out_of_ratio = Mock(return_value=False)
                    task.check_interval = Mock(return_value=accepted)

                    @contextmanager
                    def restore(_interaction):
                        yield
                        events.append("restore")

                    with (
                        patch("src.cloud.input.browser_mouse_return", restore),
                        patch("ok.task.task.communicate.emit_draw_box"),
                    ):
                        task.click(0.5, 0.5, interval=3, after_sleep=2)
                    task.check_interval.assert_called_once_with(3)
                    self.assertEqual(events.count(2), int(accepted))
                    self.assertEqual(events.count("click"), int(accepted))
                    if device == "browser" and accepted:
                        self.assertLess(events.index("click"), events.index("restore"))
                        self.assertLess(events.index("restore"), events.index(2))

    def test_click_return_defaults_for_browser_and_windows(self):
        from contextlib import nullcontext

        from ok import Box

        from src.core.BaseEfTask import BaseEfTask

        for device in ("browser", "windows"):
            for entry in ("click", "box", "relative", "feature", "opt_out"):
                with self.subTest(device=device, entry=entry):
                    task = object.__new__(BaseEfTask)
                    task._executor = make_executor(device)
                    task._executor.method = SimpleNamespace(width=1920, height=1080)
                    task._executor.nullable_frame = Mock(return_value=None)
                    task.logger = Mock()
                    task.sleep = Mock()
                    task.find_danger = Mock(return_value=False)
                    task.out_of_ratio = Mock(return_value=False)
                    task.wait_until = Mock(return_value=Box(100, 200, 20, 20, name="filter"))
                    with (
                        patch("src.cloud.input.browser_mouse_return", return_value=nullcontext()) as restore,
                        patch("ok.task.task.communicate.emit_draw_box"),
                    ):
                        if entry == "click":
                            task.click(100, 200)
                        elif entry == "box":
                            task.click_box(Box(100, 200, 20, 20, name="filter"), after_sleep=0)
                        elif entry == "relative":
                            task.click_relative(0.5, 0.5)
                        elif entry == "feature":
                            task.wait_click_feature("filter")
                        else:
                            task.click(100, 200, move_back=False)
                    expected = device == "browser" and entry != "opt_out"
                    self.assertEqual(restore.call_count, int(expected))
                    self.assertFalse(task.executor.interaction.click.call_args.kwargs["move_back"])

    def test_browser_click_returns_mouse_to_original_position(self):
        import asyncio

        from ok.device.interaction_methods.browser import BrowserInteraction

        from src.cloud.input import browser_mouse_return

        mouse = SimpleNamespace(_x=120, _y=240, move=AsyncMock())
        page = SimpleNamespace(is_closed=lambda: False, mouse=mouse, evaluate=AsyncMock(return_value=False))
        capture = SimpleNamespace(page=page, loop=SimpleNamespace(is_running=lambda: True), run_in_loop=asyncio.run)
        interaction = object.__new__(BrowserInteraction)
        interaction.capture = capture
        with patch("src.cloud.input.sleep", side_effect=lambda _: mouse.move.assert_not_awaited()) as wait:
            with browser_mouse_return(interaction):
                mouse._x, mouse._y = 400, 500
        wait.assert_called_once_with(0.1)
        mouse.move.assert_awaited_once_with(120, 240)

    def test_browser_mouse_return_on_cancel_uses_pointer_lock_guard(self):
        import asyncio

        from ok.device.interaction_methods.browser import BrowserInteraction

        from src.cloud.input import _INSTALL_WARP, _REMOVE_WARP, browser_mouse_return

        mouse = SimpleNamespace(_x=120, _y=240, move=AsyncMock())
        page = SimpleNamespace(is_closed=lambda: False, mouse=mouse, evaluate=AsyncMock(return_value=True))
        capture = SimpleNamespace(page=page, loop=SimpleNamespace(is_running=lambda: True), run_in_loop=asyncio.run)
        interaction = object.__new__(BrowserInteraction)
        interaction.capture = capture
        with self.assertRaisesRegex(ValueError, "cancelled"), browser_mouse_return(interaction):
            mouse._x, mouse._y = 400, 500
            raise ValueError("cancelled")
        mouse.move.assert_awaited_once_with(120, 240)
        self.assertEqual(page.evaluate.await_args_list[1:], [call(_INSTALL_WARP, [120, 240]), call(_REMOVE_WARP)])

    def test_device_selection_is_dynamic(self):
        executor = make_executor("browser")
        self.assertTrue(browser_selected(executor))
        executor.device_manager.get_preferred_device = lambda: {"device": "windows"}
        self.assertFalse(browser_selected(executor))
        self.assertFalse(browser_selected(None))

    def test_smooth_drag_preserves_button_state(self):
        interaction = Mock()
        with patch("src.cloud.input.sleep"):
            browser_move_path(interaction, (0, 0), (10, 5), 0.03, check_enabled=Mock())
        self.assertEqual(interaction.move.call_args.args, (10, 5))
        interaction.mouse_up.assert_not_called()
        interaction.mouse_down.assert_not_called()
        interaction.swipe.assert_not_called()

    def test_cancelled_browser_drag_skips_initial_move(self):
        from ok import TaskDisabledException

        from src.core.BaseEfTask import BaseEfTask

        task = object.__new__(BaseEfTask)
        task._executor = make_executor("browser")
        task._executor.method = SimpleNamespace(width=1920, height=1080)
        task._executor.check_enabled = Mock(side_effect=TaskDisabledException)
        with self.assertRaises(TaskDisabledException):
            task.smooth_drag((0.2, 0.2), (0.5, 0.5))
        task._executor.interaction.move.assert_not_called()

    def test_cancelled_browser_scan_releases_mouse_without_more_moves(self):
        from ok import TaskDisabledException

        from src.tasks.mixin.mouse_scan_mixin import MouseScanMixin

        task = object.__new__(MouseScanMixin)
        task._executor = make_executor("browser")
        task._executor.method = SimpleNamespace(width=1920, height=1080)
        task._executor.check_enabled = Mock()
        task.log_info = Mock()
        task.active_and_send_mouse_delta = Mock()
        interaction = task._executor.interaction

        def cancel_on_move(*_args):
            task._executor.check_enabled.side_effect = TaskDisabledException

        interaction.move.side_effect = cancel_on_move
        with patch("src.cloud.input.sleep"), self.assertRaises(TaskDisabledException):
            task.drag_scan_area((0.25, 0.25), (0.5, 0.5))
        self.assertEqual(
            interaction.method_calls,
            [
                call.mouse_down(480, 270, key="left"),
                call.move(480, 270),
                call.mouse_up(key="left"),
            ],
        )

    def test_held_key_releases_original_interaction_after_switch(self):
        for device, target in (("browser", "windows"), ("windows", "browser")):
            with self.subTest(device=device):
                executor = make_executor(device)
                original = executor.interaction
                task = SimpleNamespace(executor=executor, validate_key=lambda key: key)
                with held_key(task, "alt"):
                    executor.interaction = Mock()
                    executor.device_manager.get_preferred_device = lambda target=target: {"device": target}
                self.assertEqual(original.method_calls, [call.send_key_down("alt"), call.send_key_up("alt")])
                self.assertEqual(executor.interaction.method_calls, [])

    def test_key_released_on_click_error_without_masking_error(self):
        executor = make_executor("browser")
        executor.interaction.send_key_up.side_effect = RuntimeError("release failed")
        task = SimpleNamespace(executor=executor, validate_key=lambda key: key)
        with (
            self.assertLogs("src.cloud.input", level="ERROR"),
            self.assertRaisesRegex(ValueError, "click failed"),
            held_key(task, "alt"),
        ):
            raise ValueError("click failed")
        executor.interaction.send_key_up.assert_called_once_with("alt")

    def test_key_released_after_framework_cancellation(self):
        from ok import TaskDisabledException
        from ok.task.TaskExecutor import TaskExecutor

        executor = object.__new__(TaskExecutor)
        executor.device_manager = make_executor("browser").device_manager
        executor.device_manager.interaction = Mock()
        executor.paused = False
        executor.debug_mode = False
        executor.thread = None
        executor.current_job = None
        executor.current_task = SimpleNamespace(_enabled=True)
        executor._frame = None
        executor.scene = None
        task = SimpleNamespace(executor=executor, validate_key=lambda key: key)
        with self.assertRaises(TaskDisabledException), held_key(task, "alt"):
            executor.current_task._enabled = False
            executor.reset_scene()
        self.assertEqual(executor.interaction.method_calls, [call.send_key_down("alt"), call.send_key_up("alt")])

    def test_mapping_and_timing_use_framework_for_both_devices(self):
        from src.core.BaseEfTask import BaseEfTask

        for device in ("windows", "browser"):
            with self.subTest(device=device):
                task = object.__new__(BaseEfTask)
                task._executor = make_executor(device)
                task._resolve_config_key = Mock(return_value="f9")
                with patch("ok.task.task.communicate.emit_draw_box"), patch.object(task, "sleep") as sleep:
                    self.assertTrue(task.press_key("f8", down_time=0.2, interval=-1, after_sleep=0.3))
                task._resolve_config_key.assert_called_once_with("f8", "common")
                task.executor.interaction.send_key.assert_called_once_with("f9", 0.2)
                sleep.assert_called_once_with(0.3)

    def test_click_with_alt_preserves_order_and_danger_check(self):
        from src.core.BaseEfTask import BaseEfTask

        task = object.__new__(BaseEfTask)
        task._executor = make_executor("browser")
        task._executor.nullable_frame = Mock(return_value=None)
        task.sleep = Mock()
        task.find_danger = Mock(return_value=False)
        with patch("ok.task.task.communicate.emit_draw_box"):
            self.assertIsNone(task.click_with_alt(100, 200, down_time=0.1))
        self.assertEqual(
            task.executor.interaction.method_calls,
            [
                call.send_key_down("alt"),
                call.click(100, 200, move_back=False, name=None, move=True, down_time=0.1, key="left"),
                call.send_key_up("alt"),
            ],
        )
        task.find_danger.assert_called_once()

    def test_mail_no_attachment_keeps_original_result(self):
        from src.tasks.onetime.MailTask import MailTask

        task = Mock()
        task.wait_click_ocr.return_value = False
        self.assertTrue(MailTask.claim_mail(task))
        self.assertEqual(task.press_key.call_args_list, [call("k"), call("esc")])
        task.wait_pop_up.assert_not_called()

    def test_mail_with_attachment(self):
        from src.tasks.onetime.MailTask import MailTask

        task = Mock()
        task.wait_click_ocr.return_value = True
        task.wait_ocr.return_value = [SimpleNamespace(x=20, y=30)]
        task.height = 1080
        self.assertTrue(MailTask.claim_mail(task))
        self.assertEqual(task.press_key.call_args_list, [call("k"), call("esc")])
        self.assertEqual(task.wait_pop_up.call_count, 2)
        task.click.assert_called_once_with(x=20, y=300)

    def test_daily_rewards_original_sequence(self):
        from src.tasks.onetime.DailyRewardTask import DailyRewardTask

        task = Mock()
        task.wait_click_ocr.return_value = True
        task.wait_ocr.return_value = []
        task.find_one.return_value = None
        task.wait_until.return_value = False
        self.assertTrue(DailyRewardTask.claim_daily_rewards(task))
        task.press_key.assert_called_once_with("f8")
        task.send_key.assert_called_once_with("esc")

    def test_daily_runner_skips_disabled_and_sends_shift_for_enabled(self):
        from src.tasks.daily.daily_task_runner import DailyTaskRunner

        task = Mock(executor=make_executor("browser"))
        task.config = {"off": False, "on": True}
        task.tr.side_effect = lambda value: value
        action = Mock(return_value=True)
        runner = DailyTaskRunner(task, [("off", action), ("on", action)])
        self.assertTrue(runner.execute_task("off", action))
        task.send_key.assert_not_called()
        self.assertTrue(runner.execute_task("on", action))
        task.send_key.assert_called_once_with("shift")
        action.assert_called_once()
        self.assertEqual(runner.task_status["skipped"], ["off"])

    def test_all_skipped_is_success(self):
        from src.tasks.daily.daily_task_runner import DailyTaskRunner

        task = Mock(executor=make_executor("browser"))
        task.config = {}
        action = Mock()
        runner = DailyTaskRunner(task, [("off", action)])
        self.assertTrue(runner.execute_task("off", action))
        task.ensure_main.assert_not_called()
        action.assert_not_called()
        self.assertEqual(runner.task_status["skipped"], ["off"])

    def test_browser_main_uses_original_recovery(self):
        from src.core.base_mixin.game_flow_mixin import GameFlowMixin

        task = Mock(spec=GameFlowMixin)
        task.executor = make_executor("browser")
        task.send_key = Mock()
        task._logged_in = False
        task.in_world.return_value = True
        GameFlowMixin.press_esc(task)
        task.send_key.assert_called_once_with("esc")
        task.send_key.reset_mock()
        GameFlowMixin.wait_login(task)
        task.in_world.assert_called_once()
        task.send_key.assert_not_called()

    def test_ensure_main_recovery_is_identical_for_both_devices(self):
        from src.core.base_mixin.game_flow_mixin import GameFlowMixin

        traces = []
        for device in ("windows", "browser"):
            task = Mock()
            task.executor = make_executor(device)
            task.check_resolution = Mock()
            task.info_set = Mock()
            task.tr.side_effect = lambda value: value
            task.active_time.side_effect = range(20)
            task.is_main.side_effect = [False, True, True, True]
            task.wait_until.side_effect = lambda condition, **kwargs: condition()
            GameFlowMixin.ensure_main(task, time_out=90)
            traces.append(task.is_main.call_args_list)
            task.check_resolution.assert_called_once()
        self.assertEqual(traces[0], [call(esc=False), call(esc=True), call(esc=True), call(esc=False)])
        self.assertEqual(traces[0], traces[1])

    def test_browser_isolation_and_native_return(self):
        from src.core.base_mixin.runtime_mixin import RuntimeMixin
        from src.core.BaseEfTask import BaseEfTask

        task = object.__new__(BaseEfTask)
        task._executor = make_executor("browser")
        task.log_info = Mock()
        with (
            patch("src.core.BaseEfTask.find_game_hwnd", side_effect=AssertionError("native window")),
            patch("src.core.base_mixin.runtime_mixin.send_mouse_delta", side_effect=AssertionError("desktop input")),
        ):
            self.assertEqual(task.get_game_hwnd(), 0)
            self.assertTrue(RuntimeMixin.active_and_send_mouse_delta(task, only_activate=True))
            with patch("src.cloud.input.send_browser_mouse_delta", return_value=True) as send:
                self.assertTrue(RuntimeMixin.active_and_send_mouse_delta(task, 5, 2))
                send.assert_called_once_with(task.executor.interaction, 5, 2, 0.02, 3)
            task.kill_game()
        task._executor.device_manager.get_preferred_device = lambda: {"device": "windows"}
        with patch("src.core.BaseEfTask.find_game_hwnd", return_value=123):
            self.assertEqual(task.get_game_hwnd(), 123)

    def test_daily_exit_only_closes_browser_after_all_rounds(self):
        from ok.device.capture_methods.browser import BrowserCaptureMethod

        from src.tasks.daily.daily_task_runner import DailyTaskRunner

        for device, enabled in (("windows", True), ("browser", False), ("browser", True)):
            with (
                self.subTest(device=device, enabled=enabled),
                patch("ok.core.events.communicate.adb_devices.emit") as refresh,
                patch("ok.core.events.communicate.quit.emit") as quit_app,
            ):
                task = Mock(executor=make_executor(device), config={"仅退出游戏": enabled}, debug=False)
                task.tr.side_effect = lambda text: text
                task.iter_multi_account_context.return_value = [(0, 2), (1, 2)]
                manager = task.executor.device_manager
                capture = manager.capture_method = Mock(spec=BrowserCaptureMethod)
                manager.interaction = Mock()
                manager.update_browser_device = Mock()
                runner = DailyTaskRunner(task, [])
                if enabled:
                    with self.assertRaisesRegex(Exception, "任务完成，仅退出游戏"):
                        runner.run()
                else:
                    runner.run()
                self.assertEqual(task.ensure_main.call_count, 2)
                self.assertEqual(task.kill_game.call_count, int(device == "windows" and enabled))
                self.assertEqual(capture.close.call_count, int(device == "browser" and enabled))
                quit_app.assert_not_called()
                if device == "browser" and enabled:
                    self.assertIsNone(manager.capture_method)
                    self.assertIsNone(manager.interaction)
                    manager.update_browser_device.assert_called_once()
                    refresh.assert_called_once_with(True)
                else:
                    self.assertIs(manager.capture_method, capture)
                    refresh.assert_not_called()

    def test_browser_stop_does_not_kill_native_process(self):
        from ok.device.capture_methods.browser import BrowserCaptureMethod
        from ok.device.DeviceManager import DeviceManager
        from ok.task.TaskExecutor import TaskExecutor

        import src.patches.cloud_device_patch as cloud_patch
        from src.patches.cloud_device_patch import install_cloud_device_patch

        prepare = TaskExecutor._prepare_task_for_run
        manager = make_executor("browser").device_manager
        capture = manager.capture_method = Mock(spec=BrowserCaptureMethod)
        manager.update_browser_device = Mock()
        with (
            patch("ok.core.events.communicate.adb_devices.emit"),
            patch.object(DeviceManager, "stop_hwnd", DeviceManager.stop_hwnd),
            patch.object(DeviceManager, "set_preferred_device", DeviceManager.set_preferred_device),
            patch.object(cloud_patch, "_installed", False),
        ):
            install_cloud_device_patch()
            self.assertIs(TaskExecutor._prepare_task_for_run, prepare)
            with patch("ok.device.DeviceManager.kill_exe", side_effect=AssertionError("native process")):
                DeviceManager.stop_hwnd(manager)
        capture.close.assert_called_once()


if __name__ == "__main__":
    unittest.main()

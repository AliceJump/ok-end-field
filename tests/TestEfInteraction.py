import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, call, patch

import win32api
import win32con

from src.interaction.EfInteraction import EfInteraction, hold_native_ctrl


class TestEfInteraction(unittest.TestCase):
    @patch("src.interaction.EfInteraction.win32api.SetCursorPos")
    @patch("src.interaction.EfInteraction.SetCursorPos")
    @patch("src.interaction.EfInteraction.GetCursorPos", return_value=(10, 20))
    def test_swipe_holds_left_button_and_releases_at_destination(self, _cursor, restore, move):
        interaction = EfInteraction.__new__(EfInteraction)
        interaction.try_activate = MagicMock()
        interaction.capture = MagicMock()
        interaction.capture.get_abs_cords.side_effect = lambda x, y: (x + 10, y + 20)
        interaction.update_mouse_pos = MagicMock(side_effect=lambda x, y, *_: win32api.MAKELONG(x, y))
        interaction.post = MagicMock()

        interaction.swipe(700, 400, 700, 200, duration=0.05)

        messages = interaction.post.call_args_list
        self.assertIn(call(win32con.WM_LBUTTONDOWN, win32con.MK_LBUTTON, win32api.MAKELONG(700, 400)), messages)
        end_pos = win32api.MAKELONG(700, 200)
        self.assertIn(call(win32con.WM_MOUSEMOVE, win32con.MK_LBUTTON, end_pos), messages)
        self.assertEqual(messages[-1], call(win32con.WM_LBUTTONUP, 0, end_pos))
        move.assert_called_with((710, 220))
        restore.assert_called_once_with((10, 20))

    @patch("src.interaction.EfInteraction.win32api.keybd_event")
    def test_native_ctrl_releases_after_normal_or_exceptional_exit(self, event):
        for fail in (False, True):
            with self.subTest(fail=fail):
                event.reset_mock()
                if fail:
                    with self.assertRaisesRegex(ValueError, "interrupted"), hold_native_ctrl():
                        raise ValueError("interrupted")
                else:
                    with hold_native_ctrl():
                        pass
                self.assertEqual(
                    event.call_args_list,
                    [
                        call(win32con.VK_CONTROL, 0, 0, 0),
                        call(win32con.VK_CONTROL, 0, win32con.KEYEVENTF_KEYUP, 0),
                    ],
                )

    @patch("src.interaction.EfInteraction.win32api.keybd_event", side_effect=OSError("down failed"))
    def test_native_ctrl_failed_press_does_not_release(self, event):
        with self.assertRaisesRegex(OSError, "down failed"), hold_native_ctrl():
            self.fail("entered after failed press")
        event.assert_called_once_with(win32con.VK_CONTROL, 0, 0, 0)

    @patch("pyautogui.scroll")
    def test_scroll_at_cursor_passes_native_delta(self, scroll):
        from src.core.base_mixin.runtime_mixin import RuntimeMixin

        task = RuntimeMixin()
        task.executor = SimpleNamespace(
            device_manager=SimpleNamespace(get_preferred_device=lambda: {"device": "windows"}), interaction=object()
        )
        task.scroll_at_cursor(-266)
        scroll.assert_called_once_with(-266)

    @patch("src.interaction.EfInteraction.ctypes.windll.user32.mouse_event")
    @patch("src.interaction.EfInteraction.active_and_send_mouse_delta", return_value=False)
    def test_middle_click_does_not_send_mouse_events_when_activation_fails(self, activate, mouse_event):
        interaction = EfInteraction.__new__(EfInteraction)
        interaction._game_hwnd = MagicMock(return_value=200)

        interaction._click_middle()

        activate.assert_called_once_with(200, only_activate=True)
        mouse_event.assert_not_called()

    @patch("src.interaction.EfInteraction.active_and_send_mouse_delta", return_value=False)
    @patch("src.interaction.EfInteraction.win32gui")
    def test_rejected_foreground_input_is_observable_without_a_key_press(self, win32gui, _activate):
        interaction = EfInteraction.__new__(EfInteraction)
        interaction._game_hwnd = MagicMock(return_value=200)
        interaction.keyboard = MagicMock()
        win32gui.GetForegroundWindow.return_value = 7
        self.assertFalse(interaction.send_key_down("w"))
        self.assertEqual(interaction.key_down_rejections, 1)
        interaction.keyboard.press.assert_not_called()

    @patch("src.interaction.EfInteraction.time.sleep")
    @patch("src.interaction.EfInteraction.active_and_send_mouse_delta")
    @patch("src.interaction.EfInteraction.win32gui")
    def test_esc_foreground_forces_foreground_and_presses(self, win32gui, activate, sleep):
        interaction = EfInteraction.__new__(EfInteraction)
        interaction._last_key_log_times = {}  # 本地 ok-script BaseInteraction.send_key 新增的日志间隔表
        interaction.keyboard = MagicMock()
        interaction._game_hwnd = MagicMock(return_value=200)
        interaction._pressed_keys = {}
        win32gui.GetForegroundWindow.return_value = 200  # 游戏已在前台

        # foreground=True 时 ESC 走前置+pynput 路径
        interaction.send_key_down("esc", foreground=True)
        interaction.send_key_up("esc", foreground=True)

        activate.assert_called_once_with(200, only_activate=True)
        interaction.keyboard.press.assert_called_once()
        interaction.keyboard.release.assert_called_once()
        win32gui.PostMessage.assert_not_called()

    @patch("src.interaction.EfInteraction.time.sleep")
    @patch("src.interaction.EfInteraction.active_and_send_mouse_delta")
    @patch("src.interaction.EfInteraction.win32gui")
    def test_esc_default_posts_message_without_foreground(self, win32gui, activate, sleep):
        interaction = EfInteraction.__new__(EfInteraction)
        interaction._last_key_log_times = {}
        interaction.keyboard = MagicMock()
        interaction._game_hwnd = MagicMock(return_value=200)
        interaction._esc_hwnd = 0
        interaction.make_lparam = MagicMock(side_effect=(11, 22))

        # 默认（foreground=False）ESC 走 PostMessage，不前置
        interaction.send_key_down("esc")
        interaction.send_key_up("esc")

        activate.assert_not_called()
        interaction.keyboard.assert_not_called()
        win32gui.SendMessage.assert_called_once_with(200, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)
        self.assertEqual(
            win32gui.PostMessage.call_args_list,
            [
                call(200, win32con.WM_KEYDOWN, win32con.VK_ESCAPE, 11),
                call(200, win32con.WM_KEYUP, win32con.VK_ESCAPE, 22),
            ],
        )
        self.assertEqual(interaction._esc_hwnd, 0)

    @patch("src.interaction.EfInteraction.active_and_send_mouse_delta")
    @patch("src.interaction.EfInteraction.GetCursorPos", return_value=(10, 20))
    @patch("src.interaction.EfInteraction.win32gui")
    def test_try_activate_uses_background_message_for_mouse(self, win32gui, _cursor, force_activate):
        win32gui.GetForegroundWindow.return_value = 100
        interaction = EfInteraction.__new__(EfInteraction)
        interaction._game_hwnd = MagicMock(return_value=200)
        interaction.activated = False
        interaction.cursor_position = None
        interaction.try_unclip = MagicMock()

        interaction.try_activate()

        force_activate.assert_not_called()
        win32gui.SendMessage.assert_called_once_with(200, win32con.WM_ACTIVATE, win32con.WA_ACTIVE, 0)

    @patch("src.interaction.EfInteraction.active_and_send_mouse_delta")
    @patch("src.interaction.EfInteraction.win32gui")
    def test_regular_key_down_forces_configured_window_foreground(self, win32gui, force_activate):
        interaction = EfInteraction.__new__(EfInteraction)
        interaction._game_hwnd = MagicMock(return_value=200)
        interaction.keyboard = MagicMock()
        interaction._pressed_keys = {}
        win32gui.GetForegroundWindow.return_value = 200  # 游戏已在前台

        interaction.send_key_down("a")

        force_activate.assert_called_once_with(200, only_activate=True)
        interaction.keyboard.press.assert_called_once_with("a")


if __name__ == "__main__":
    unittest.main()

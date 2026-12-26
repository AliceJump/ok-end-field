import unittest
from types import SimpleNamespace
from unittest.mock import Mock

from ok import TaskDisabledException

from src.tasks.onetime.SwitchOtherAccountTask import SwitchOtherAccountTask as Switch
from src.tasks.onetime.SwitchOtherAccountTask import WindowNotReady, accounts, other_row

A = "130****0001"
B = "131****0002"


def word(name, y, x=10, confidence=0.99):
    return SimpleNamespace(name=name, y=y, x=x, width=50, confidence=confidence)


def panel():
    return [word(A, 5), word(B, 85), word("最近", 5, 200), word("上次登录", 30), word("上次登入", 110)]


class TestAccountSelection(unittest.TestCase):
    def test_current_first(self):
        self.assertEqual(other_row(panel(), A)[0], B)

    def test_current_second(self):
        words = panel()
        words[2].y = 85
        self.assertEqual(other_row(list(reversed(words)), B)[0], A)

    def test_missing_or_duplicate_marker(self):
        for words in [[*panel(), word("最近", 85)], [b for b in panel() if b.name != "最近"]]:
            with self.assertRaises(RuntimeError):
                other_row(words, A)

    def test_wrong_selection(self):
        with self.assertRaises(RuntimeError):
            other_row(panel(), B)

    def test_wrong_count(self):
        for words in [panel()[1:], [*panel(), word("132****0003", 160)]]:
            with self.assertRaises(RuntimeError):
                other_row(words, A)

    def test_duplicate_or_unreliable_row(self):
        for bad in [word(A, 85), word(B, 85, confidence=0.8), word(B, 15), word("131***0002", 85)]:
            words = panel()
            words[1] = bad
            with self.assertRaises(RuntimeError):
                other_row(words, A)

    def test_requires_both_login_labels(self):
        with self.assertRaises(RuntimeError):
            other_row(panel()[:-1], A)

    def test_country_code_and_arrow(self):
        self.assertEqual(accounts([word("+86 130＊＊＊＊0001 ▼", 1)])[0][0], A)

    def test_split_same_row_only(self):
        self.assertEqual(accounts([word("130****", 1), word("0001", 2, 65)])[0][0], A)
        self.assertFalse(accounts([word("130****", 1), word("0001", 85, 65)]))
        self.assertFalse(accounts([word("130****", 1), word("0001", 1, 165)]))


class TestSwitchFlow(unittest.TestCase):
    def setUp(self):
        self.t = Mock(spec=Switch)
        self.t.tr.side_effect = lambda s: s
        self.t.active_time.side_effect = range(100)
        self.t._wait = lambda *args: Switch._wait(self.t, *args)

    def test_retry_only_transient_reads(self):
        fn = Mock(side_effect=[WindowNotReady(), None, True])
        self.assertTrue(self.t._wait("登录", fn))
        for error in [RuntimeError("mismatch"), TaskDisabledException()]:
            with self.assertRaises(type(error)):
                self.t._wait("登录", Mock(side_effect=error))

    def test_alternate_uid_crop_requires_three_matching_reads(self):
        t = self.t
        t.screen_width, t.screen_height = 1280, 720
        t.ocr.side_effect = [[]] * 5 + [[word("1234567890", 0)]] * 3
        self.assertEqual(Switch._owner_uid(t), "1234567890")
        self.assertEqual(t.ocr.call_count, 8)
        self.assertEqual(t.ocr.call_args.kwargs["box"].x, 69)

    def test_hud_template_and_ocr(self):
        t = self.t
        t.in_world.return_value = True
        self.assertTrue(Switch._world_ready(t))
        t.ocr.assert_not_called()
        t.in_world.return_value = False
        t.ocr.return_value = [word("ESC", 7, 1220)]
        self.assertTrue(Switch._world_ready(t))
        t.ocr.return_value = [word("ESC", 70, 1220)]
        self.assertFalse(Switch._world_ready(t))

    def test_unchanged_or_unstable_uid_is_not_success(self):
        t = self.t
        t._qt.return_value = None
        t._activate_game.return_value = True
        t._world_ready.return_value = True
        t.find_one.return_value = None
        for second in ("1234567890", "9876543210"):
            t._title_ready.side_effect = [True, False]
            t._owner_uid.side_effect = ["1234567890", second]
            with self.assertRaises(RuntimeError):
                Switch._enter_world(t, "1234567890" if second == "1234567890" else "5555555555")
        t.log_info.assert_not_called()

    def test_timeout_names_step(self):
        with self.assertRaisesRegex(RuntimeError, "登录"):
            self.t._wait("登录", lambda: False, 3)

    def test_delayed_panel_and_readback(self):
        t = self.t
        t._qt.side_effect = [1, None]
        t._qt_words.side_effect = [[], panel()]
        t._selected.return_value = (B, None, "login")
        self.assertEqual(Switch._pick(t, A), "login")
        t._qt_click.assert_called_once()

    def test_reject_wrong_readback(self):
        t = self.t
        t._qt.side_effect = [1, None]
        t._qt_words.return_value = panel()
        t._selected.return_value = (A, None, "login")
        with self.assertRaises(RuntimeError):
            Switch._pick(t, A)
        t._qt_click.assert_called_once()

    def test_monitor_restored_on_failure(self):
        self.t._switch.side_effect = RuntimeError("stop")
        with self.assertRaises(RuntimeError):
            Switch.run.__wrapped__(self.t)
        self.t.pause_topmost_monitor.assert_called_once()
        self.t.resume_topmost_monitor.assert_called_once()

    def test_title_retry_and_close_only(self):
        t = self.t
        t._qt.return_value = None
        t._activate_game.return_value = True
        t._title_ready.side_effect = [True, True, False]
        t._world_ready.return_value = True
        t.find_one.side_effect = ["close", "claim", None]
        t._owner_uid.return_value = "0000001234"
        self.assertEqual(Switch._enter_world(t, "0000009999"), "1234")
        self.assertEqual([c.args for c in t.click.call_args_list], [(1180, 376), (1180, 376), ("close",)])

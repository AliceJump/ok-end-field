import unittest
from unittest.mock import MagicMock

from src.tasks.onetime.VisitorExchangeRemarkTask import VisitorExchangeRemarkTask, exchange_confirmed


class TestVisitorRoute(unittest.TestCase):
    def test_strict_activity(self):
        for text in ["在会客室参与情报交流", "在會客室參與情報交流"]:
            record = {"validity": "valid", "icon_score": 0.98, "aligned_exchange_text": True, "activity_text": [text]}
            self.assertTrue(exchange_confirmed(record))
            for change in [
                {"activity_text": []},
                {"activity_text": ["拜访", "制造舱助力"]},
                {"activity_text": ["情报交流"]},
                {"icon_score": 0.79},
                {"aligned_exchange_text": False},
                {"validity": "unknown"},
            ]:
                self.assertFalse(exchange_confirmed({**record, **change}))

    def test_live_state_priority(self):
        t = object.__new__(VisitorExchangeRemarkTask)
        checks = [
            "_in_visitor",
            "_entry_prompt",
            "_ship_map",
            "_platform_panel",
            "_route_hud",
            "_in_exchange",
            "_marker",
        ]
        for state, active in [
            ("records", [0, 1, 2, 4]),
            ("prompt", [1, 4]),
            ("map", [2]),
            ("platform", [2, 3]),
            ("world", [4]),
            ("progress", [5]),
            ("reception", [6]),
            ("unknown", []),
        ]:
            t.next_frame = MagicMock()
            t._route_words = MagicMock(return_value=[])
            for i, check in enumerate(checks):
                setattr(t, check, MagicMock(return_value=i in active))
            self.assertEqual(t._route_state(), state)
            t.next_frame.assert_called_once()

    def test_no_walking_on_visitor_page(self):
        t = object.__new__(VisitorExchangeRemarkTask)
        t.next_frame = MagicMock()
        t._in_visitor = MagicMock(return_value=True)
        t._audit = MagicMock()
        t.send_key = MagicMock()
        t._walk_west = MagicMock()
        self.assertTrue(t._open_visitor())
        t.send_key.assert_not_called()
        t._walk_west.assert_not_called()

    def test_only_interact_if_prompt(self):
        t = object.__new__(VisitorExchangeRemarkTask)
        t.next_frame = MagicMock()
        t._in_visitor = MagicMock(return_value=False)
        t._entry_prompt = MagicMock(return_value=True)
        t._wait_for = MagicMock(return_value=True)
        t._audit = MagicMock()
        t.send_key = MagicMock()
        self.assertTrue(t._open_visitor())
        t.send_key.assert_called_once_with("f")

    def test_icon_alone_never_opens_profile(self):
        t = object.__new__(VisitorExchangeRemarkTask)
        t._detail = MagicMock(return_value=({"validity": "valid", "icon_score": 0.99, "activity_text": []}, {}))
        t._collapse = MagicMock(return_value=True)
        t._profile_and_remark = MagicMock()
        t._audit = MagicMock()
        t.screenshot = MagicMock()
        result = t._process_visitor({}, {"keys": ["名字#1234"]}, "today", set())
        self.assertEqual(result["validity"], "unknown")
        t._profile_and_remark.assert_not_called()

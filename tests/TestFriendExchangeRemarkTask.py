import json
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from src.tasks.onetime.FriendExchangeRemarkTask import FriendExchangeRemarkTask, confirmed_visits, game_day
from src.tasks.onetime.VisitorExchangeAuditTask import VisitorTraversalError
from src.tasks.onetime.VisitorExchangeRemarkTask import VisitorExchangeRemarkTask


class TestFriendExchangeRemark(unittest.TestCase):
    def setUp(self):
        self.now = datetime(2026, 12, 26, 15)
        self.name = "好友#1234"
        self.uid = "1234567890"
        self.samples = [{"uid": self.uid, "scale": s} for s in (2, 3)]
        self.owner = FriendExchangeRemarkTask._owner_fields("1000000123")
        self.event = dict(
            **self.owner,
            event="visitor_record",
            tab="today",
            time=self.now.isoformat(),
            keys=[self.name],
            validity="valid",
            icon_score=0.97,
            aligned_exchange_text=True,
            activity_text=["在会客室参与情报交流"],
            profile={
                "identity": self.name,
                "uid": self.uid,
                "identity_matches_list": True,
                "uid_ocr_samples": self.samples,
            },
        )

    def visits(self, *events, tabs=("today",)):
        with TemporaryDirectory() as temp:
            folder = Path(temp) / "visitor_exchange_audit" / self.owner["account_tail"] / self.owner["account_key"]
            folder.mkdir(parents=True)
            (folder / "run.jsonl").write_text("\n".join(map(json.dumps, events)), encoding="utf8")
            return confirmed_visits(Path(temp), self.now, tabs, self.owner)

    def test_owner_isolation(self):
        other = FriendExchangeRemarkTask._owner_fields("2000000123")
        self.assertEqual(other["account_tail"], "0123")
        self.assertFalse(self.visits(dict(self.event, **other)))
        self.assertFalse(self.visits({k: v for k, v in self.event.items() if k not in self.owner}))

    def test_owner_change_and_path(self):
        t = object.__new__(FriendExchangeRemarkTask)
        t.log_info = MagicMock()
        t._owner_uid = MagicMock(side_effect=["1000000123", "2000000123"])
        with TemporaryDirectory() as temp:
            t._begin_account_log(Path(temp))
            t._audit("run_start")
            self.assertTrue(t._audit_path.name.startswith("0123_"))
            data = t._audit_path.read_text(encoding="utf8")
            self.assertTrue(data.startswith('{"account_tail":"0123"'))
            self.assertNotIn("1000000123", data)
            with self.assertRaises(RuntimeError):
                t._check_owner()

    def test_valid_and_date_scope(self):
        self.assertEqual(self.visits(self.event), {self.name: self.uid})
        yesterday = dict(self.event, tab="yesterday")
        self.assertFalse(self.visits(yesterday))
        self.assertTrue(self.visits(yesterday, tabs=("today", "yesterday")))
        self.assertFalse(self.visits(dict(self.event, time=(self.now - timedelta(days=1)).isoformat())))

    def test_reject_unverified(self):
        for fields in [
            {"validity": "unknown"},
            {"icon_score": 0.79},
            {"error": "failed"},
            {"icon_score": 0.99, "aligned_exchange_text": False},
            {"activity_text": []},
            {"activity_text": ["助力制造舱"]},
            {"activity_text": ["情报交流"]},
            {"profile": {}},
            {"keys": ["other"]},
            {"validity": "invalid"},
            {"profile": dict(self.event["profile"], uid_ocr_samples=self.samples[:1])},
        ]:
            with self.subTest(fields=fields):
                self.assertFalse(self.visits(dict(self.event, **fields)))

    def test_uid_conflict(self):
        uid = "9876543210"
        p = dict(self.event["profile"], uid=uid, uid_ocr_samples=[{"uid": uid, "scale": i} for i in (2, 3)])
        self.assertFalse(self.visits(self.event, dict(self.event, profile=p)))

    def test_shared_writer(self):
        for method in ("_load_remark_targets", "_remark_open_profile", "_selected_tabs"):
            self.assertIs(getattr(FriendExchangeRemarkTask, method), getattr(VisitorExchangeRemarkTask, method))

    def test_no_icon_shortcut(self):
        t = object.__new__(FriendExchangeRemarkTask)
        t._audit = MagicMock()
        t._open_card = MagicMock()
        t._allow_undated_progress = False
        t._handle_row({"key": self.name, "has_remark": False}, False, {}, set())
        t._open_card.assert_not_called()

    def test_progress_independent_of_visitors(self):
        t = object.__new__(FriendExchangeRemarkTask)
        t._day = game_day(datetime.now())
        t._allow_undated_progress = False
        t._undated = set()
        t._open_card = MagicMock()
        t._audit = MagicMock()
        t._return_list = MagicMock()
        t._read_editor = MagicMock(return_value="a09")

        def process(*args, **kwargs):
            result = {"uid": self.uid}
            t._write_remark(result, True)
            return result

        t._remark_open_profile = process
        with patch.object(VisitorExchangeRemarkTask, "_write_remark") as writer:
            for baseline in (None, {self.uid}, {"3333333333"}):
                t._baseline_ids = baseline
                t._handle_row({"key": self.name, "has_remark": True}, True, {}, set())
            self.assertEqual(t._open_card.call_count, 3)
            self.assertEqual(t._undated, {self.uid})
            writer.assert_not_called()
            t._handle_row({"key": self.name, "has_remark": True}, True, {self.name: self.uid}, set())
            writer.assert_called_once()

    def test_partial_or_other_owner_roster_is_not_evidence(self):
        t = object.__new__(FriendExchangeRemarkTask)
        t._owner = self.owner
        with TemporaryDirectory() as folder:
            t._audit_path = Path(folder) / "current.jsonl"
            path = Path(folder) / "baseline.jsonl"
            for complete, owner, stamp, expected in [
                (False, self.owner, self.now, None),
                (True, t._owner_fields("2000000123"), self.now, None),
                (True, self.owner, self.now - timedelta(days=1), None),
                (True, self.owner, self.now, {self.uid}),
            ]:
                events = [
                    dict(**owner, event="friend_record", profile={"uid": self.uid}),
                    dict(**owner, event="run_finished", expected=1, roster_complete=complete, time=stamp.isoformat()),
                ]
                path.write_text("\n".join(map(json.dumps, events)), encoding="utf8")
                self.assertEqual(t._baseline(self.now + timedelta(minutes=5)), expected)

    def test_uid_mismatch(self):
        t = object.__new__(FriendExchangeRemarkTask)
        t._wait_profile_identity = MagicMock(return_value=(self.name, self.uid))
        t._last_uid_samples = self.samples
        t._open_editor = MagicMock()
        with self.assertRaises(VisitorTraversalError):
            t._remark_open_profile([self.name], set(), "friends", True, "9876543210")
        t._open_editor.assert_not_called()

    def test_real_writer_both_routes(self):
        for progress in (False, True):
            for old, new in [("", "a09"), ("a10", "b09"), ("b11", "b09"), ("a09", None), ("b09", None)]:
                t = object.__new__(FriendExchangeRemarkTask)
                t._day = game_day(datetime.now())
                t._allow_undated_progress = False
                t._remark_targets = {"add": "a09", "update": "b09"}
                t._last_uid_samples = self.samples
                t._wait_profile_identity = MagicMock(return_value=(self.name, self.uid))
                for method in (
                    "_check_owner",
                    "_open_card",
                    "_return_list",
                    "_audit",
                    "_open_editor",
                    "_in_editor",
                    "next_frame",
                    "_wait_for",
                    "_confirm_button",
                    "click",
                    "send_key_down",
                    "send_key_up",
                    "send_key",
                    "input_text",
                    "sleep",
                ):
                    setattr(t, method, MagicMock())
                t._read_editor = MagicMock(side_effect=[old, new, new])
                seen = set()
                for _ in range(2):
                    t._handle_row({"key": self.name, "has_remark": bool(old)}, progress, {self.name: self.uid}, seen)
                t._open_card.assert_called_once()
                if new:
                    t.input_text.assert_called_once_with(new)
                    self.assertEqual(t._open_editor.call_count, 2)
                    self.assertEqual(t._read_editor.call_count, 3)
                else:
                    t.input_text.assert_not_called()

"""Tests for Skland hg/check content extraction and AccountConfigTab login button flow."""

import json
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from src.gui.AccountConfigTab import AccountConfigTab
from src.gui.WebViewDialog import (
    HG_CHECK_PATH_FRAGMENT,
    build_hg_check_sniffer_js,
    extract_hg_check_content,
    parse_hg_check_console_message,
)


class TestMapContentExtraction(unittest.TestCase):
    def test_extract_hg_check_content_handles_valid_json_and_dict(self):
        payload = {"code": 0, "message": "ok", "data": {"content": "  token-abc-123  "}}
        self.assertEqual(extract_hg_check_content(payload), "token-abc-123")
        self.assertEqual(extract_hg_check_content(json.dumps(payload)), "token-abc-123")
        self.assertEqual(extract_hg_check_content(json.dumps(payload).encode("utf-8")), "token-abc-123")

    def test_extract_hg_check_content_rejects_errors_and_invalid_payloads(self):
        for bad in (
            "",
            "not-json",
            {},
            {"code": 10001, "data": {"content": "should-ignore"}},
            {"code": 0, "data": {}},
            {"code": 0, "data": {"content": "   "}},
            {"code": 0, "data": {"content": 12345}},
            None,
        ):
            self.assertEqual(extract_hg_check_content(bad), "")

    def test_parse_hg_check_console_message(self):
        self.assertEqual(parse_hg_check_console_message("__OK_EF_HG_CHECK__:abc-xyz"), "abc-xyz")
        self.assertEqual(
            parse_hg_check_console_message('__OK_EF_HG_CHECK__:{"code":0,"data":{"content":"from-json"}}'),
            "from-json",
        )
        self.assertEqual(parse_hg_check_console_message("normal console message"), "")
        self.assertEqual(parse_hg_check_console_message("__OK_EF_HG_CHECK__:   "), "")

    def test_sniffer_script_hooks_fetch_and_xhr_for_hg_check(self):
        js = build_hg_check_sniffer_js()
        self.assertIn(HG_CHECK_PATH_FRAGMENT, js)
        self.assertIn("window.fetch", js)
        self.assertIn("XMLHttpRequest.prototype.send", js)


class _DummyAccountTab:
    _apply_captured_map_content = AccountConfigTab._apply_captured_map_content
    open_map_content_login_dialog = AccountConfigTab.open_map_content_login_dialog

    def __init__(self, account_key="acc_1", account_name="Alice"):
        self.current_map_account_key = account_key
        self.current_account_name = account_name
        self.map_content_edit = Mock()
        self._save_pending_changes = Mock(return_value=True)
        self._set_status = Mock()
        self._get_account_name_by_key = lambda _key: account_name

    def window(self):
        return None


class TestAccountConfigTabMapLogin(unittest.TestCase):
    def test_open_login_dialog_requires_selected_account(self):
        tab = _DummyAccountTab(account_key="", account_name="")
        with patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))):
            self.assertFalse(tab.open_map_content_login_dialog())
        tab._set_status.assert_called_once_with("请先选择账号")
        tab.map_content_edit.setText.assert_not_called()

    def test_open_login_dialog_populates_and_persists_captured_content(self):
        tab = _DummyAccountTab()

        class _FakeDialog:
            def __init__(self, parent=None):
                self.captured_content = ""

            def exec(self):
                self.captured_content = "  captured-content-999  "
                return 1

        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.WebViewDialog.SklandMapContentDialog", _FakeDialog),
        ):
            self.assertTrue(tab.open_map_content_login_dialog())

        tab.map_content_edit.setText.assert_called_once_with("captured-content-999")
        tab._save_pending_changes.assert_called_once_with(show_status=False)
        tab._set_status.assert_called_once_with("已自动获取并保存地图同步 content：Alice")

    def test_open_login_dialog_noop_when_cancelled(self):
        tab = _DummyAccountTab()

        class _CancelledDialog:
            def __init__(self, parent=None):
                self.captured_content = ""

            def exec(self):
                return 0

        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.WebViewDialog.SklandMapContentDialog", _CancelledDialog),
        ):
            self.assertFalse(tab.open_map_content_login_dialog())

        tab.map_content_edit.setText.assert_not_called()
        tab._save_pending_changes.assert_not_called()


if __name__ == "__main__":
    unittest.main()

"""Tests for Skland hg/check content extraction and AccountConfigTab login binding flow."""

import importlib.util
import json
import pathlib
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from src.gui.AccountConfigTab import AccountConfigTab
from src.gui.WebViewDialog import (
    HG_CHECK_PATH_FRAGMENT,
    SklandManualMapContentDialog,
    _HgCheckCapturePage,
    build_hg_check_sniffer_js,
    extract_hg_check_content,
    normalize_manual_map_content,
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

    def test_parse_hg_check_console_message_preserves_brace_prefixed_content(self):
        self.assertEqual(parse_hg_check_console_message("__OK_EF_HG_CHECK__:abc-xyz"), "abc-xyz")
        self.assertEqual(
            parse_hg_check_console_message('__OK_EF_HG_CHECK__:{"token":"raw-json-content"}'),
            '{"token":"raw-json-content"}',
        )
        self.assertEqual(parse_hg_check_console_message("normal console message"), "")
        self.assertEqual(parse_hg_check_console_message("__OK_EF_HG_CHECK__:   "), "")

    def test_capture_page_emits_brace_content_and_never_leaks_prefixed_console_logs(self):
        _app = QApplication.instance() or QApplication([])
        page = _HgCheckCapturePage()
        captured: list[str] = []
        page.content_detected.connect(captured.append)

        with patch.object(_HgCheckCapturePage.__bases__[0], "javaScriptConsoleMessage", create=True) as super_log:
            page.javaScriptConsoleMessage(0, '__OK_EF_HG_CHECK__:{"token":"secret"}', 1, "https://game.skland.com")
            self.assertEqual(captured, ['{"token":"secret"}'])
            super_log.assert_not_called()

            page.javaScriptConsoleMessage(0, "__OK_EF_HG_CHECK__:   ", 2, "https://game.skland.com")
            super_log.assert_not_called()

            page.javaScriptConsoleMessage(0, "ordinary log", 3, "https://game.skland.com")
            super_log.assert_called_once_with(0, "ordinary log", 3, "https://game.skland.com")

        page.deleteLater()

    def test_normalize_manual_map_content_accepts_raw_token_brace_content_or_envelope(self):
        self.assertEqual(normalize_manual_map_content("  raw-token-123  "), "raw-token-123")
        self.assertEqual(
            normalize_manual_map_content('  {"token": "raw-brace-content"}  '),
            '{"token": "raw-brace-content"}',
        )
        self.assertEqual(
            normalize_manual_map_content('{"code": 0, "data": {"content": "from-pasted-json"}}'),
            "from-pasted-json",
        )
        self.assertEqual(
            normalize_manual_map_content('{"code": 0, "data": {"content": "{\\"token\\":\\"nested\\"}"}}'),
            '{"token":"nested"}',
        )
        self.assertEqual(normalize_manual_map_content('{"code": 10001, "data": {"content": "bad"}}'), "")
        self.assertEqual(normalize_manual_map_content('{"code": 10001, "message": "unauthorized"}'), "")
        self.assertEqual(normalize_manual_map_content('{"status": 401, "msg": "unauthorized"}'), "")
        self.assertEqual(normalize_manual_map_content("{}"), "")
        self.assertEqual(normalize_manual_map_content("{broken json"), "")
        self.assertEqual(normalize_manual_map_content("   "), "")

    def test_sniffer_script_hooks_fetch_and_xhr_for_hg_check(self):
        js = build_hg_check_sniffer_js()
        self.assertIn(HG_CHECK_PATH_FRAGMENT, js)
        self.assertIn("window.fetch", js)
        self.assertIn("XMLHttpRequest.prototype.send", js)

    def test_webview_module_imports_cleanly_without_qtwebengine(self):
        module_path = pathlib.Path(__file__).resolve().parents[1] / "src" / "gui" / "WebViewDialog.py"
        spec = importlib.util.spec_from_file_location("_webview_no_engine_test", module_path)
        if spec is None or spec.loader is None:
            self.fail("Failed to load WebViewDialog module spec")
        module = importlib.util.module_from_spec(spec)
        with patch.dict(
            sys.modules,
            {
                "PySide6.QtWebEngineCore": None,
                "PySide6.QtWebEngineWidgets": None,
                "_webview_no_engine_test": module,
            },
        ):
            spec.loader.exec_module(module)

        self.assertFalse(module.HAS_WEBENGINE)
        with (
            patch.object(module, "og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            self.assertRaises(ImportError),
        ):
            module.SklandMapContentDialog()

    def test_manual_dialog_validates_and_submits_content(self):
        _app = QApplication.instance() or QApplication([])
        with patch("src.gui.WebViewDialog.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))):
            dialog = SklandManualMapContentDialog()
            captured: list[str] = []
            dialog.content_captured.connect(captured.append)

            dialog.manual_input.setText('{"code": 10001, "message": "err"}')
            self.assertFalse(dialog._submit_manual_content())
            self.assertEqual(dialog.captured_content, "")

            dialog.manual_input.setText('{"token":"manual-brace-ok"}')
            self.assertTrue(dialog._submit_manual_content())
            self.assertEqual(dialog.captured_content, '{"token":"manual-brace-ok"}')
            self.assertEqual(captured, ['{"token":"manual-brace-ok"}'])

            with patch("webbrowser.open") as mock_open:
                dialog._open_in_browser()
                mock_open.assert_called_once_with(dialog.url)

            dialog.deleteLater()


class _DummyTextWidget:
    def __init__(self, initial: str = ""):
        self._text = initial
        self.enabled = True

    def text(self) -> str:
        return self._text

    def setText(self, value: str):
        self._text = value

    def setEnabled(self, value: bool):
        self.enabled = bool(value)


class _DummyAccountTab:
    _refresh_map_content_ui = AccountConfigTab._refresh_map_content_ui
    _apply_captured_map_content = AccountConfigTab._apply_captured_map_content
    clear_current_map_content = AccountConfigTab.clear_current_map_content
    open_map_content_login_dialog = AccountConfigTab.open_map_content_login_dialog
    load_current_map_content = AccountConfigTab.load_current_map_content

    def __init__(self, account_key="acc_1", account_name="Alice", initial_content=""):
        self.current_map_account_key = account_key
        self.current_account_name = account_name
        self.current_map_value = initial_content
        self.map_content_edit = _DummyTextWidget(initial_content)
        self.map_content_status_label = _DummyTextWidget()
        self.fetch_map_content_button = _DummyTextWidget()
        self.clear_map_content_button = _DummyTextWidget()
        self._save_pending_changes = Mock(return_value=True)
        self._set_status = Mock()
        self._get_account_name_by_key = lambda _key: account_name

    def _current_account_key(self):
        return self.current_map_account_key

    def _current_account_name(self):
        return self.current_account_name

    def window(self):
        return None


class TestAccountConfigTabMapLogin(unittest.TestCase):
    def test_load_existing_persisted_content_preserves_value_and_shows_bound_state(self):
        tab = _DummyAccountTab(account_key="acc_1", account_name="Alice")
        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.AccountConfigTab.get_account_map_content", return_value="existing-secret-token"),
        ):
            tab.load_current_map_content()

        self.assertEqual(tab.current_map_value, "existing-secret-token")
        self.assertEqual(tab.map_content_edit.text(), "existing-secret-token")
        self.assertEqual(tab.map_content_status_label.text(), "已绑定")
        self.assertEqual(tab.fetch_map_content_button.text(), "重新登录绑定")
        self.assertTrue(tab.fetch_map_content_button.enabled)
        self.assertTrue(tab.clear_map_content_button.enabled)

    def test_open_login_dialog_requires_selected_account(self):
        tab = _DummyAccountTab(account_key="", account_name="")
        with patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))):
            self.assertFalse(tab.open_map_content_login_dialog())
        tab._set_status.assert_called_once_with("请先选择账号")
        self.assertEqual(tab.map_content_edit.text(), "")

    def test_open_login_dialog_populates_and_persists_captured_content_and_deletes_dialog(self):
        tab = _DummyAccountTab()
        deleted = []

        class _FakeDialog:
            def __init__(self, parent=None):
                self.captured_content = ""

            def exec(self):
                self.captured_content = "  captured-content-999  "
                return 1

            def deleteLater(self):
                deleted.append(True)

        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.WebViewDialog.SklandMapContentDialog", _FakeDialog),
        ):
            self.assertTrue(tab.open_map_content_login_dialog())

        self.assertEqual(deleted, [True])
        self.assertEqual(tab.map_content_edit.text(), "captured-content-999")
        self.assertEqual(tab.current_map_value, "captured-content-999")
        self.assertEqual(tab.map_content_status_label.text(), "已绑定")
        self.assertEqual(tab.fetch_map_content_button.text(), "重新登录绑定")
        self.assertTrue(tab.clear_map_content_button.enabled)
        tab._save_pending_changes.assert_called_once_with(show_status=False)
        tab._set_status.assert_called_once_with("已自动获取并保存地图同步 content：Alice")

    def test_cancelled_relogin_never_overwrites_existing_persisted_content_and_deletes_dialog(self):
        tab = _DummyAccountTab(initial_content="persisted-old-value")
        deleted = []

        class _CancelledDialog:
            def __init__(self, parent=None):
                self.captured_content = ""

            def exec(self):
                return 0

            def deleteLater(self):
                deleted.append(True)

        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.WebViewDialog.SklandMapContentDialog", _CancelledDialog),
        ):
            self.assertFalse(tab.open_map_content_login_dialog())

        self.assertEqual(deleted, [True])
        self.assertEqual(tab.current_map_value, "persisted-old-value")
        self.assertEqual(tab.map_content_edit.text(), "persisted-old-value")
        tab._save_pending_changes.assert_not_called()

    def test_open_login_dialog_falls_back_to_manual_dialog_when_webengine_unavailable(self):
        tab = _DummyAccountTab(initial_content="old-value")
        deleted = []

        class _MissingWebEngineDialog:
            def __init__(self, parent=None):
                raise ImportError("PySide6.QtWebEngineWidgets is not installed")

        class _ManualFallbackDialog:
            def __init__(self, parent=None):
                self.captured_content = ""

            def exec(self):
                self.captured_content = "  manual-release-token  "
                return 1

            def deleteLater(self):
                deleted.append(True)

        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.WebViewDialog.SklandMapContentDialog", _MissingWebEngineDialog),
            patch("src.gui.WebViewDialog.SklandManualMapContentDialog", _ManualFallbackDialog),
        ):
            self.assertTrue(tab.open_map_content_login_dialog())

        self.assertEqual(deleted, [True])
        self.assertEqual(tab.current_map_value, "manual-release-token")
        self.assertEqual(tab.map_content_edit.text(), "manual-release-token")
        self.assertEqual(
            [c.args[0] for c in tab._set_status.call_args_list],
            [
                "当前环境未安装内嵌网页组件，已切换为手动粘贴绑定",
                "已保存地图同步 content：Alice",
            ],
        )

    def test_clear_binding_removes_content_and_updates_ui(self):
        tab = _DummyAccountTab(initial_content="persisted-old-value")
        with patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))):
            self.assertTrue(tab.clear_current_map_content())

        self.assertEqual(tab.current_map_value, "")
        self.assertEqual(tab.map_content_edit.text(), "")
        self.assertEqual(tab.map_content_status_label.text(), "未绑定")
        self.assertEqual(tab.fetch_map_content_button.text(), "登录森空岛绑定")
        self.assertFalse(tab.clear_map_content_button.enabled)
        tab._save_pending_changes.assert_called_once_with(show_status=False)
        tab._set_status.assert_called_once_with("已清除地图同步绑定：Alice")


if __name__ == "__main__":
    unittest.main()

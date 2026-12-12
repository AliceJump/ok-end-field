"""Tests for Skland hg/check content extraction and AccountConfigTab login binding flow."""

import copy
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import QUrl
from PySide6.QtWidgets import QApplication

from src.gui.AccountConfigTab import AccountConfigTab
from src.gui.WebViewDialog import (
    HG_CHECK_API_HOST,
    HG_CHECK_API_URL,
    HG_CHECK_PATH_FRAGMENT,
    SKLAND_ENDFIELD_MAP_URL,
    SklandManualMapContentDialog,
    _HgCheckCapturePage,
    build_hg_check_sniffer_js,
    extract_hg_check_content,
    is_official_hg_check_url,
    is_trusted_console_source_id,
    is_trusted_skland_page_url,
    normalize_manual_map_content,
    parse_hg_check_console_message,
)
from src.tasks.account.account_scope_store import get_account_map_content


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

    def test_official_url_and_origin_validators_enforce_exact_https_endpoints(self):
        self.assertTrue(is_official_hg_check_url(HG_CHECK_API_URL))
        self.assertTrue(is_official_hg_check_url(f"{HG_CHECK_API_URL}?ts=123"))
        self.assertFalse(is_official_hg_check_url("http://web-api.skland.com/account/info/hg/check"))
        self.assertFalse(is_official_hg_check_url("https://evil.example/account/info/hg/check"))
        self.assertFalse(is_official_hg_check_url("https://web-api.skland.com/prefix/account/info/hg/check"))
        self.assertFalse(is_official_hg_check_url("https://web-api.skland.com:8443/account/info/hg/check"))

        self.assertTrue(is_trusted_skland_page_url(SKLAND_ENDFIELD_MAP_URL))
        self.assertTrue(is_trusted_skland_page_url("https://game.skland.com/map/endfield/sub"))
        self.assertFalse(is_trusted_skland_page_url("http://game.skland.com/map/endfield"))
        self.assertFalse(is_trusted_skland_page_url("https://game.skland.com/other"))
        self.assertFalse(is_trusted_skland_page_url("https://evil.example/map/endfield"))

        self.assertTrue(is_trusted_console_source_id("https://game.skland.com/__ok_ef_hg_check_sniffer__.js"))
        for source in ("", "inline", "https://game.skland.com/app.js"):
            with self.subTest(source=source):
                self.assertFalse(is_trusted_console_source_id(source))
        self.assertFalse(is_trusted_console_source_id("https://evil.example/inject.js"))
        self.assertFalse(is_trusted_console_source_id("http://game.skland.com/app.js"))
        self.assertFalse(is_trusted_console_source_id("data:text/javascript,alert(1)"))

    def test_parse_hg_check_console_message_requires_session_token_and_preserves_brace_content(self):
        token = "tok_secret_123"
        self.assertEqual(
            parse_hg_check_console_message(f"__OK_EF_HG_CHECK__:{token}:abc-xyz", capture_token=token),
            "abc-xyz",
        )
        self.assertEqual(
            parse_hg_check_console_message(
                f'__OK_EF_HG_CHECK__:{token}:{{"token":"raw-json-content"}}',
                capture_token=token,
            ),
            '{"token":"raw-json-content"}',
        )
        # Bare static prefix or mismatched token must be rejected
        self.assertEqual(parse_hg_check_console_message("__OK_EF_HG_CHECK__:abc-xyz", capture_token=token), "")
        self.assertEqual(parse_hg_check_console_message("__OK_EF_HG_CHECK__:wrong:abc-xyz", capture_token=token), "")
        self.assertEqual(parse_hg_check_console_message("normal console message", capture_token=token), "")
        self.assertEqual(parse_hg_check_console_message(f"__OK_EF_HG_CHECK__:{token}:   ", capture_token=token), "")

    def test_capture_page_verifies_token_and_origin_without_leaking_prefixed_logs(self):
        _app = QApplication.instance() or QApplication([])
        token = "session_nonce_abc"
        page = _HgCheckCapturePage(capture_token=token)
        captured: list[str] = []
        page.content_detected.connect(captured.append)

        trusted_source = "https://game.skland.com/__ok_ef_hg_check_sniffer__.js"
        with patch.object(_HgCheckCapturePage.__bases__[0], "javaScriptConsoleMessage", create=True) as super_log:
            # Spoofed static prefix or untrusted page URL is rejected and never logged
            with patch.object(page, "_current_page_url", return_value=QUrl("https://evil.example/map/endfield")):
                page.javaScriptConsoleMessage(0, f"__OK_EF_HG_CHECK__:{token}:from-evil-page", 1, trusted_source)
            self.assertEqual(captured, [])
            super_log.assert_not_called()

            with patch.object(page, "_current_page_url", return_value=QUrl(SKLAND_ENDFIELD_MAP_URL)):
                # Bare prefix without session token is rejected
                page.javaScriptConsoleMessage(0, "__OK_EF_HG_CHECK__:bare-spoof", 1, trusted_source)
                # Untrusted source_id is rejected
                page.javaScriptConsoleMessage(
                    0,
                    f"__OK_EF_HG_CHECK__:{token}:from-evil-script",
                    1,
                    "https://evil.example/xss.js",
                )
                self.assertEqual(captured, [])
                super_log.assert_not_called()

                # Valid page URL + trusted source + matching session token succeeds (including brace-prefixed content)
                page.javaScriptConsoleMessage(
                    0,
                    f'__OK_EF_HG_CHECK__:{token}:{{"token":"secret"}}',
                    1,
                    trusted_source,
                )
                self.assertEqual(captured, ['{"token":"secret"}'])
                super_log.assert_not_called()

                page.javaScriptConsoleMessage(0, "ordinary log", 3, trusted_source)
                super_log.assert_called_once_with(0, "ordinary log", 3, trusted_source)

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

    def test_sniffer_script_enforces_top_frame_and_official_https_response_url(self):
        js = build_hg_check_sniffer_js(capture_token="nonce_xyz")
        self.assertIn("window !== window.top", js)
        self.assertIn(HG_CHECK_API_HOST, js)
        self.assertIn(HG_CHECK_PATH_FRAGMENT, js)
        self.assertIn("resp.url", js)
        self.assertIn("this.responseURL", js)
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
            self.assertEqual(dialog.manual_input.echoMode(), dialog.manual_input.EchoMode.Password)
            captured: list[str] = []
            dialog.content_captured.connect(captured.append)

            dialog.manual_input.setText('{"code": 10001, "message": "err"}')
            self.assertFalse(dialog._submit_manual_content())
            self.assertEqual(dialog.captured_content, "")

            dialog.manual_input.setText('{"token":"manual-brace-ok"}')
            self.assertNotEqual(dialog.manual_input.displayText(), dialog.manual_input.text())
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


class _DummySelector:
    def __init__(self, initial: str = ""):
        self._text = initial
        self.signals_blocked = False

    def currentText(self) -> str:
        return self._text

    def setCurrentText(self, value: str):
        self._text = value

    def blockSignals(self, blocked: bool):
        self.signals_blocked = bool(blocked)


class _DummySwitch:
    def __init__(self, checked: bool = False):
        self._checked = bool(checked)
        self.signals_blocked = False

    def isChecked(self) -> bool:
        return self._checked

    def setChecked(self, checked: bool):
        self._checked = bool(checked)

    def blockSignals(self, blocked: bool):
        self.signals_blocked = bool(blocked)


class _DummyAccountTab:
    _refresh_map_content_ui = AccountConfigTab._refresh_map_content_ui
    _resolve_store_map_account_id = staticmethod(AccountConfigTab._resolve_store_map_account_id)
    _mutate_store_map_content = classmethod(AccountConfigTab._mutate_store_map_content.__func__)
    _persist_map_content_only = AccountConfigTab._persist_map_content_only
    _apply_captured_map_content = AccountConfigTab._apply_captured_map_content
    clear_current_map_content = AccountConfigTab.clear_current_map_content
    open_map_content_login_dialog = AccountConfigTab.open_map_content_login_dialog
    load_current_map_content = AccountConfigTab.load_current_map_content

    def __init__(self, account_key="acc_1", account_name="Alice", initial_content=""):
        self.current_map_account_key = account_key
        self.current_account_name = account_name
        self.current_map_value = initial_content
        self.overrides_data = {
            "account_registry": {account_key: {"username": account_name or account_key, "aliases": [account_name]}}
            if account_key.startswith("acc_")
            else {},
            "accounts": {},
            "map_contents": {account_key: initial_content} if account_key and initial_content else {},
        }
        self.map_content_edit = _DummyTextWidget(initial_content)
        self.map_content_status_label = _DummyTextWidget()
        self.fetch_map_content_button = _DummyTextWidget()
        self.clear_map_content_button = _DummyTextWidget()
        self._save_pending_changes = Mock(return_value=True)
        self._set_status = Mock()
        self._get_account_name_by_key = lambda _key: account_name

    def _in_memory_update_overrides(self, updater):
        updated = updater(copy.deepcopy(self.overrides_data))
        return copy.deepcopy(updated)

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

    def test_open_login_dialog_persists_only_map_content_without_committing_unsaved_task_edits(self):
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
            patch("src.gui.AccountConfigTab.update_overrides", side_effect=tab._in_memory_update_overrides),
            patch("src.gui.WebViewDialog.SklandMapContentDialog", _FakeDialog),
        ):
            self.assertTrue(tab.open_map_content_login_dialog())

        self.assertEqual(deleted, [True])
        self.assertEqual(tab.map_content_edit.text(), "captured-content-999")
        self.assertEqual(tab.current_map_value, "captured-content-999")
        self.assertEqual(tab.overrides_data["map_contents"], {"acc_1": "captured-content-999"})
        self.assertEqual(tab.map_content_status_label.text(), "已绑定")
        self.assertEqual(tab.fetch_map_content_button.text(), "重新登录绑定")
        self.assertTrue(tab.clear_map_content_button.enabled)
        # Binding map content must NOT flush unrelated unsaved task edits via _save_pending_changes
        tab._save_pending_changes.assert_not_called()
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
            patch("src.gui.AccountConfigTab.update_overrides", side_effect=tab._in_memory_update_overrides),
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

    def test_clear_binding_removes_content_without_committing_task_edits(self):
        tab = _DummyAccountTab(initial_content="persisted-old-value")
        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.AccountConfigTab.update_overrides", side_effect=tab._in_memory_update_overrides),
        ):
            self.assertTrue(tab.clear_current_map_content())

        self.assertEqual(tab.current_map_value, "")
        self.assertEqual(tab.map_content_edit.text(), "")
        self.assertEqual(tab.overrides_data["map_contents"], {})
        self.assertEqual(tab.map_content_status_label.text(), "未绑定")
        self.assertEqual(tab.fetch_map_content_button.text(), "登录森空岛绑定")
        self.assertFalse(tab.clear_map_content_button.enabled)
        tab._save_pending_changes.assert_not_called()
        tab._set_status.assert_called_once_with("已清除地图同步绑定：Alice")

    def test_write_failure_preserves_previous_baseline_and_allows_retry(self):
        tab = _DummyAccountTab(initial_content="persisted-old-value")
        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.AccountConfigTab.update_overrides", side_effect=OSError("disk full")),
        ):
            self.assertFalse(tab._apply_captured_map_content("new-token"))
            self.assertEqual(tab.current_map_value, "persisted-old-value")
            self.assertEqual(tab.map_content_edit.text(), "persisted-old-value")

            self.assertFalse(tab.clear_current_map_content())
            self.assertEqual(tab.current_map_value, "persisted-old-value")
            self.assertEqual(tab.map_content_edit.text(), "persisted-old-value")

        # Retrying after transient disk failure succeeds because baseline was not prematurely mutated
        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.AccountConfigTab.update_overrides", side_effect=tab._in_memory_update_overrides),
        ):
            self.assertTrue(tab.clear_current_map_content())
            self.assertEqual(tab.current_map_value, "")

    def test_real_store_roundtrip_binds_and_immediately_clears_unregistered_phone_key(self):
        phone = "13800138000"
        tab = _DummyAccountTab(account_key=phone, account_name=phone, initial_content="")

        class _PhoneCaptureDialog:
            def __init__(self, parent=None):
                self.captured_content = ""

            def exec(self):
                self.captured_content = "real-persisted-secret"
                return 1

            def deleteLater(self):
                pass

        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "account_scoped_overrides.json")
            with (
                patch("src.tasks.account.account_scope_store.get_store_path", return_value=store_file),
                patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
                patch("src.gui.WebViewDialog.SklandMapContentDialog", _PhoneCaptureDialog),
            ):
                self.assertTrue(tab.open_map_content_login_dialog())
                self.assertEqual(get_account_map_content(phone), "real-persisted-secret")
                # Page still holds phone key; clearing immediately must resolve registered acc_* ID and delete it
                self.assertEqual(tab.current_map_account_key, phone)
                self.assertTrue(tab.clear_current_map_content())
                self.assertEqual(get_account_map_content(phone), "")

    def test_switch_and_clear_abort_without_overwriting_error_when_disk_write_fails(self):
        class _SwitchHarness:
            def _has_current_task_changes(self):
                return True

            def _apply_current_task_override(self, cleanup_blacklist=False):
                return True

            _apply_current_map_content = AccountConfigTab._apply_current_map_content
            _save_pending_changes = AccountConfigTab._save_pending_changes
            _flush_pending_changes_before_switch = AccountConfigTab._flush_pending_changes_before_switch
            _restore_account_selector_to_current = AccountConfigTab._restore_account_selector_to_current
            _restore_task_selector_to_current = AccountConfigTab._restore_task_selector_to_current
            on_task_changed = AccountConfigTab.on_task_changed
            on_account_changed = AccountConfigTab.on_account_changed
            on_view_mode_changed = AccountConfigTab.on_view_mode_changed
            _clear_overrides_and_refresh = AccountConfigTab._clear_overrides_and_refresh
            clear_current_task_override = AccountConfigTab.clear_current_task_override
            clear_current_account_overrides = AccountConfigTab.clear_current_account_overrides

            def __init__(self):
                dummy_task = SimpleNamespace(name="Dummy", account_override_name="DummyTask")
                other_task = SimpleNamespace(name="Other", account_override_name="OtherTask")
                self._building = False
                self.current_map_account_key = "acc_1"
                self.current_account_key = "acc_1"
                self.current_account_name = "Alice"
                self.current_task = dummy_task
                self.current_map_value = "old"
                self.map_content_edit = _DummyTextWidget("old")
                self.account_display_to_key = {"Alice": "acc_1", "Bob": "acc_2"}
                self.task_map = {"Dummy (DummyTask)": dummy_task, "Other (OtherTask)": other_task}
                self.account_selector = _DummySelector("Alice")
                self.task_selector = _DummySelector("Dummy (DummyTask)")
                self.only_diff_switch = _DummySwitch(False)
                self.overrides_data = {"accounts": {"acc_1": {"DummyTask": {"x": 1}}}}
                self.render_task_editor = Mock()
                self.load_current_map_content = Mock()
                self.rebuild_account_selector = Mock()
                self._set_status = Mock()
                self._current_account_key = lambda: "acc_1"
                self._current_account_name = lambda: "Alice"
                self._current_task = lambda: dummy_task

        harness = _SwitchHarness()
        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.AccountConfigTab.update_overrides", side_effect=OSError("io error")),
            patch("src.gui.components.EndfieldTacticalDrawer.close_page_drawer"),
        ):
            harness.task_selector.setCurrentText("Other (OtherTask)")
            harness.on_task_changed("Other (OtherTask)")
            self.assertEqual(harness.task_selector.currentText(), "Dummy (DummyTask)")
            self.assertFalse(harness.task_selector.signals_blocked)

            harness.account_selector.setCurrentText("Bob")
            harness.on_account_changed("Bob")
            self.assertEqual(harness.account_selector.currentText(), "Alice")
            self.assertFalse(harness.account_selector.signals_blocked)

            harness.only_diff_switch.setChecked(True)
            harness.on_view_mode_changed(True)
            self.assertFalse(harness.only_diff_switch.isChecked())
            self.assertFalse(harness.only_diff_switch.signals_blocked)

            harness.render_task_editor.assert_not_called()
            harness.load_current_map_content.assert_not_called()

            harness._set_status.reset_mock()
            harness.clear_current_task_override()
            harness._set_status.assert_called_once_with("保存账号配置失败，请重试")

            harness._set_status.reset_mock()
            harness.clear_current_account_overrides()
            harness._set_status.assert_called_once_with("保存账号配置失败，请重试")
            harness.rebuild_account_selector.assert_not_called()


if __name__ == "__main__":
    unittest.main()

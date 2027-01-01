"""Tests for Skland hg/check content extraction and AccountConfigTab login binding flow."""

import copy
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import unittest
from contextlib import contextmanager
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
            {"code": False, "data": {"content": "should-ignore"}},
            {"status": 401, "msg": "unauthorized", "data": {"content": "example"}},
            {"status": 500, "message": "server error", "data": {"content": "example"}},
            {"status": "error", "msg": "failed", "data": {"content": "example"}},
            {"status": False, "msg": "failed", "data": {"content": "example"}},
            {"ok": False, "data": {"content": "example"}},
            {"success": False, "data": {"content": "example"}},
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
        self.assertEqual(
            normalize_manual_map_content('{"status": 200, "msg": "ok", "data": {"content": "http-200-ok"}}'),
            "http-200-ok",
        )
        self.assertEqual(
            normalize_manual_map_content('{"status": 0, "msg": "ok", "data": {"content": "status-0-ok"}}'),
            "status-0-ok",
        )
        self.assertEqual(
            normalize_manual_map_content('{"status": 401, "msg": "unauthorized", "data": {"content": "example"}}'),
            "",
        )
        self.assertEqual(
            normalize_manual_map_content('{"status": "error", "data": {"content": "example"}}'),
            "",
        )
        self.assertEqual(normalize_manual_map_content('{"status": 401, "data": null}'), "")
        self.assertEqual(normalize_manual_map_content('{"success": false, "data": null}'), "")
        self.assertEqual(normalize_manual_map_content('{"ok": false, "data": null}'), "")
        self.assertEqual(normalize_manual_map_content('{"status": 401}'), "")
        self.assertEqual(normalize_manual_map_content('{"ok": false}'), "")
        self.assertEqual(normalize_manual_map_content('{"code": "401"}'), "")
        self.assertEqual(normalize_manual_map_content('{"code": false}'), "")
        self.assertEqual(normalize_manual_map_content('{"success": 0}'), "")
        self.assertEqual(normalize_manual_map_content('{"ok": "false", "data": {"content": "bad"}}'), "")
        self.assertEqual(normalize_manual_map_content('{"success": "0", "data": {"content": "bad"}}'), "")
        self.assertEqual(
            normalize_manual_map_content('{"success": true, "ok": 1, "data": {"content": "good"}}'), "good"
        )
        self.assertEqual(normalize_manual_map_content('{"status": "00200", "data": {"content": "bad"}}'), "")
        self.assertEqual(normalize_manual_map_content('{"success": false, "message": "未登录"}'), "")
        self.assertEqual(normalize_manual_map_content('{"status": "²", "data": {"content": "example"}}'), "")
        self.assertEqual(normalize_manual_map_content(json.dumps({"status": "9" * 5000, "data": {"content": "x"}})), "")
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
        self.assertIn("input instanceof URLCtor", js)
        self.assertIn("input.href", js)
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

            dialog.manual_input.setText('{"status": 401, "msg": "unauthorized", "data": {"content": "example"}}')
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

    def test_both_manual_inputs_submit_long_raw_token_and_long_json_over_32767_chars(self):
        from PySide6.QtWidgets import QWidget

        from src.gui import WebViewDialog as webview_mod

        _app = QApplication.instance() or QApplication([])
        long_raw = "A" * 40_000
        long_inner = "B" * 40_000
        long_envelope = json.dumps({"code": 0, "message": "ok", "data": {"content": long_inner}})

        with patch("src.gui.WebViewDialog.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))):
            manual_dialog = SklandManualMapContentDialog()
            self.assertGreater(manual_dialog.manual_input.maxLength(), 40_000)

            manual_dialog.manual_input.setText(long_raw)
            self.assertEqual(len(manual_dialog.manual_input.text()), 40_000)
            self.assertTrue(manual_dialog._submit_manual_content())
            self.assertEqual(manual_dialog.captured_content, long_raw)

            manual_dialog.captured_content = ""
            manual_dialog.manual_input.setText(long_envelope)
            self.assertEqual(manual_dialog.manual_input.text(), long_envelope)
            self.assertTrue(manual_dialog._submit_manual_content())
            self.assertEqual(manual_dialog.captured_content, long_inner)
            manual_dialog.deleteLater()

            class _FakeSignal:
                def connect(self, _cb):
                    pass

                def disconnect(self, _cb):
                    pass

            class _FakeWebView(QWidget):
                def __init__(self):
                    super().__init__()
                    self.titleChanged = _FakeSignal()
                    self.urlChanged = _FakeSignal()
                    self.page_obj = None
                    self.loaded_urls = []

                def setUrl(self, url):
                    self.loaded_urls.append(url.toString())

                def setPage(self, page):
                    self.page_obj = page

            class _FakeScripts:
                def __init__(self):
                    self.items = []

                def insert(self, script):
                    self.items.append(script)

            class _FakeProfile:
                def __init__(self, parent=None):
                    self.parent = parent
                    self._scripts = _FakeScripts()

                def scripts(self):
                    return self._scripts

                def cookieStore(self):
                    return SimpleNamespace(deleteAllCookies=lambda: None)

                def deleteLater(self):
                    pass

            class _FakeScript:
                class InjectionPoint:
                    DocumentCreation = 1

                class ScriptWorldId:
                    MainWorld = 0

                def setName(self, _name):
                    pass

                def setSourceCode(self, _code):
                    pass

                def setInjectionPoint(self, _pt):
                    pass

                def setWorldId(self, _wid):
                    pass

                def setRunsOnSubFrames(self, _flag):
                    pass

            class _FakeCapturePage:
                def __init__(self, profile, parent=None, capture_token=""):
                    self.profile = profile
                    self.parent = parent
                    self._capture_token = capture_token
                    self.content_detected = _FakeSignal()

                def deleteLater(self):
                    pass

            with (
                patch.object(webview_mod, "HAS_WEBENGINE", True),
                patch.object(webview_mod, "QWebEngineView", _FakeWebView),
                patch.object(webview_mod, "QWebEngineProfile", _FakeProfile),
                patch.object(webview_mod, "QWebEngineScript", _FakeScript),
                patch.object(webview_mod, "_HgCheckCapturePage", _FakeCapturePage),
            ):
                web_dialog = webview_mod.SklandMapContentDialog()
                self.assertGreater(web_dialog.manual_input.maxLength(), 40_000)
                self.assertFalse(web_dialog.manual_submission)

                web_dialog.manual_input.setText(long_raw)
                self.assertEqual(len(web_dialog.manual_input.text()), 40_000)
                self.assertTrue(web_dialog._submit_manual_content())
                self.assertEqual(web_dialog.captured_content, long_raw)
                self.assertTrue(web_dialog.manual_submission)

                web_dialog.captured_content = ""
                web_dialog.manual_input.setText(long_envelope)
                self.assertEqual(web_dialog.manual_input.text(), long_envelope)
                self.assertTrue(web_dialog._submit_manual_content())
                self.assertEqual(web_dialog.captured_content, long_inner)
                web_dialog.deleteLater()

    def test_reset_login_session_rebuilds_ephemeral_profile_and_page_in_safe_order(self):
        from PySide6.QtWidgets import QWidget

        from src.gui import WebViewDialog as webview_mod

        _app = QApplication.instance() or QApplication([])
        events: list[str] = []
        created_profiles: list = []
        created_pages: list = []

        class _FakeSignal:
            def __init__(self, tag=""):
                self.tag = tag

            def connect(self, _cb):
                if self.tag:
                    events.append(f"connect:{self.tag}")

            def disconnect(self, _cb):
                if self.tag:
                    events.append(f"disconnect:{self.tag}")

        class _FakeWebView(QWidget):
            def __init__(self):
                super().__init__()
                self.titleChanged = _FakeSignal()
                self.urlChanged = _FakeSignal()
                self.page_obj = None
                self.loaded_urls: list[str] = []

            def setUrl(self, url):
                self.loaded_urls.append(url.toString())
                events.append(f"setUrl:{url.toString()}")

            def setPage(self, page):
                self.page_obj = page
                label = "None" if page is None else page.label
                events.append(f"setPage:{label}")

        class _FakeScripts:
            def __init__(self, label):
                self.label = label
                self.items = []

            def insert(self, script):
                self.items.append(script)
                events.append(f"insertScript:{self.label}")

        class _FakeProfile:
            def __init__(self, parent=None):
                self.label = f"profile{len(created_profiles) + 1}"
                self._scripts = _FakeScripts(self.label)
                created_profiles.append(self)

            def scripts(self):
                return self._scripts

            def cookieStore(self):
                return SimpleNamespace(deleteAllCookies=lambda: events.append(f"clearCookies:{self.label}"))

            def deleteLater(self):
                events.append(f"deleteProfile:{self.label}")

        class _FakeScript:
            class InjectionPoint:
                DocumentCreation = 1

            class ScriptWorldId:
                MainWorld = 0

            def __init__(self):
                self.source_code = ""

            def setName(self, _name):
                pass

            def setSourceCode(self, code):
                self.source_code = code

            def setInjectionPoint(self, _pt):
                pass

            def setWorldId(self, _wid):
                pass

            def setRunsOnSubFrames(self, _flag):
                pass

        class _FakeCapturePage:
            def __init__(self, profile, parent=None, capture_token=""):
                self.label = f"page{len(created_pages) + 1}"
                self.profile = profile
                self._capture_token = capture_token
                self.content_detected = _FakeSignal(self.label)
                created_pages.append(self)

            def deleteLater(self):
                events.append(f"deletePage:{self.label}")

        with (
            patch("src.gui.WebViewDialog.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch.object(webview_mod, "HAS_WEBENGINE", True),
            patch.object(webview_mod, "QWebEngineView", _FakeWebView),
            patch.object(webview_mod, "QWebEngineProfile", _FakeProfile),
            patch.object(webview_mod, "QWebEngineScript", _FakeScript),
            patch.object(webview_mod, "_HgCheckCapturePage", _FakeCapturePage),
        ):
            dialog = webview_mod.SklandMapContentDialog()
            dialog.captured_content = "stale-token"
            dialog.manual_submission = True
            dialog.manual_input.setText("stale-manual-content")
            events.clear()

            dialog._reset_login_session()

            self.assertEqual(dialog.captured_content, "")
            self.assertFalse(dialog.manual_submission)
            self.assertEqual(dialog.manual_input.text(), "")
            self.assertEqual(dialog.hint_label.text(), "已重置登录态，请重新登录森空岛账号")
            self.assertEqual(len(created_profiles), 2)
            self.assertEqual(len(created_pages), 2)
            self.assertIs(dialog._ephemeral_profile, created_profiles[1])
            self.assertIs(dialog._capture_page, created_pages[1])
            self.assertIs(dialog.web_view.page_obj, created_pages[1])
            self.assertNotEqual(created_pages[0]._capture_token, created_pages[1]._capture_token)
            self.assertEqual(len(created_profiles[1].scripts().items), 1)
            self.assertIn(created_pages[1]._capture_token, created_profiles[1].scripts().items[0].source_code)
            # Old page must be detached and scheduled for deletion BEFORE old profile is released.
            self.assertLess(events.index("setPage:None"), events.index("deletePage:page1"))
            self.assertLess(events.index("deletePage:page1"), events.index("deleteProfile:profile1"))
            self.assertLess(events.index("deleteProfile:profile1"), events.index("insertScript:profile2"))
            self.assertLess(events.index("setPage:page2"), events.index(f"setUrl:{SKLAND_ENDFIELD_MAP_URL}"))
            dialog.deleteLater()

    def test_reset_isolates_cookies_and_web_storage_on_the_same_origin(self):
        from src.gui import WebViewDialog as webview_mod

        if not webview_mod.HAS_WEBENGINE:
            self.skipTest("QtWebEngine is optional")

        from PySide6.QtCore import QCoreApplication, QEvent
        from PySide6.QtTest import QSignalSpy

        _app = QApplication.instance() or QApplication([])
        # setHtml 为两次会话指定相同的来源，不访问外部网站，也不需要真实凭证。
        html = """
            <!doctype html><script>
              document.title = JSON.stringify([
                document.cookie, localStorage.getItem('user'), sessionStorage.getItem('user')
              ]);
              document.cookie = 'user=Alice; path=/';
              localStorage.setItem('user', 'Alice');
              sessionStorage.setItem('user', 'Alice');
            </script>
        """

        def load_local_page(dialog):
            page = dialog.web_view.page()
            loaded = QSignalSpy(page.loadFinished)
            page.setHtml(html, QUrl("https://session.test/"))
            self.assertTrue(loaded.count() or loaded.wait(10_000), "Local page load timed out")
            self.assertTrue(loaded.at(0)[0])
            return json.loads(page.title())

        with (
            patch.object(webview_mod, "og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch.object(webview_mod.SklandMapContentDialog, "_load_url"),
        ):
            dialog = webview_mod.SklandMapContentDialog()
            try:
                self.assertTrue(dialog.web_view.page().profile().isOffTheRecord())
                self.assertEqual(load_local_page(dialog), ["", None, None])
                self.assertEqual(load_local_page(dialog), ["user=Alice", "Alice", "Alice"])
                dialog._reset_login_session()
                self.assertTrue(dialog.web_view.page().profile().isOffTheRecord())
                self.assertEqual(load_local_page(dialog), ["", None, None])
            finally:
                dialog.reject()
                dialog.deleteLater()
                QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)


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
    _clear_overrides_and_refresh = AccountConfigTab._clear_overrides_and_refresh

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


@contextmanager
def _block_mtime_after_replace(store_file):
    """仅在账号存储原子替换成功后持续拒绝读取其修改时间。"""
    store_path = os.path.abspath(store_file)
    real_replace = os.replace
    real_getmtime = os.path.getmtime
    replaced = False
    blocked = Mock()

    def tracking_replace(src, dst):
        nonlocal replaced
        real_replace(src, dst)
        if os.path.abspath(dst) == store_path:
            replaced = True

    def getmtime(path):
        if replaced and os.path.abspath(path) == store_path:
            blocked()
            raise PermissionError("stat blocked after replace")
        return real_getmtime(path)

    with (
        patch("src.tasks.account.account_scope_store.get_store_path", return_value=store_path),
        patch("src.tasks.account.account_scope_store._CACHE_PATH", None),
        patch("src.tasks.account.account_scope_store._CACHE_MTIME", object()),
        patch("src.tasks.account.account_scope_store._CACHE_DATA", {}),
        patch("os.replace", side_effect=tracking_replace),
        patch("os.path.getmtime", side_effect=getmtime),
    ):
        yield blocked


class TestAccountConfigTabMapLogin(unittest.TestCase):
    def test_load_existing_persisted_content_preserves_value_and_shows_bound_state(self):
        tab = _DummyAccountTab(account_key="acc_1", account_name="Alice")
        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.AccountConfigTab.get_account_map_content", return_value="existing-secret-token"),
        ):
            tab.load_current_map_content()

        self.assertEqual(tab.current_map_value, "existing-secret-token")
        self.assertEqual(tab.map_content_status_label.text(), "已绑定")
        self.assertEqual(tab.fetch_map_content_button.text(), "重新登录绑定")
        self.assertTrue(tab.fetch_map_content_button.enabled)
        self.assertTrue(tab.clear_map_content_button.enabled)

    def test_open_login_dialog_requires_selected_account(self):
        tab = _DummyAccountTab(account_key="", account_name="")
        with patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))):
            self.assertFalse(tab.open_map_content_login_dialog())
        tab._set_status.assert_called_once_with("请先选择账号")
        self.assertEqual(tab.current_map_value, "")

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
        self.assertEqual(tab.current_map_value, "captured-content-999")
        self.assertEqual(tab.overrides_data["map_contents"], {"acc_1": "captured-content-999"})
        self.assertEqual(tab.map_content_status_label.text(), "已绑定")
        self.assertEqual(tab.fetch_map_content_button.text(), "重新登录绑定")
        self.assertTrue(tab.clear_map_content_button.enabled)
        # Binding map content must NOT flush unrelated unsaved task edits via _save_pending_changes
        tab._save_pending_changes.assert_not_called()
        tab._set_status.assert_called_once_with("已自动获取并保存地图同步 content：Alice")

    def test_embedded_manual_submission_reports_manual_save(self):
        tab = _DummyAccountTab()
        dialog = Mock(captured_content="manual-input", manual_submission=True)
        with (
            patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            patch("src.gui.AccountConfigTab.update_overrides", side_effect=tab._in_memory_update_overrides),
            patch("src.gui.WebViewDialog.SklandMapContentDialog", return_value=dialog),
        ):
            self.assertTrue(tab.open_map_content_login_dialog())

        self.assertEqual(tab.current_map_value, "manual-input")
        tab._set_status.assert_called_once_with("已保存地图同步 content：Alice")
        dialog.deleteLater.assert_called_once_with()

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

            self.assertFalse(tab.clear_current_map_content())
            self.assertEqual(tab.current_map_value, "persisted-old-value")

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
                # After first bind creates acc_*, page state syncs from raw phone key to registered ID.
                self.assertTrue(tab.current_map_account_key.startswith("acc_"))
                self.assertIn(tab.current_map_account_key, tab.overrides_data["account_registry"])
                self.assertTrue(tab.clear_current_map_content())
                self.assertEqual(get_account_map_content(phone), "")

    def test_first_bind_of_unsaved_second_phone_syncs_registered_id_and_keeps_selection_on_rebuild(self):
        first_phone = "13700000000"
        second_phone = "13800138000"

        class _ListSelector(_DummySelector):
            def __init__(self, items: list[str], current: str):
                super().__init__(current)
                self._items = list(items)

            def count(self) -> int:
                return len(self._items)

            def itemText(self, idx: int) -> str:
                return self._items[idx]

            def clear(self):
                self._items.clear()

            def addItem(self, text: str):
                self._items.append(text)

        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "account_scoped_overrides.json")
            initial_store = {
                "account_list_text": first_phone,
                "account_registry": {
                    "acc_first": {"username": first_phone, "aliases": [first_phone]},
                },
                "accounts": {},
                "map_contents": {},
            }
            pathlib.Path(store_file).write_text(json.dumps(initial_store), encoding="utf-8")

            tab = _DummyAccountTab(account_key=second_phone, account_name=second_phone, initial_content="")
            tab.overrides_data = copy.deepcopy(initial_store)
            tab.current_account_key = second_phone
            tab.account_display_to_key = {first_phone: "acc_first", second_phone: second_phone}
            tab.account_display_to_name = {first_phone: first_phone, second_phone: second_phone}
            tab.account_selector = _ListSelector([first_phone, second_phone], current=second_phone)
            tab.account_list_edit = SimpleNamespace(toPlainText=lambda: f"{first_phone}\n{second_phone}")
            tab._parse_accounts = AccountConfigTab._parse_accounts
            tab._resolve_account_key_by_username = AccountConfigTab._resolve_account_key_by_username.__get__(tab)
            tab._get_account_name_by_key = AccountConfigTab._get_account_name_by_key.__get__(tab)
            tab._current_account_key = AccountConfigTab._current_account_key.__get__(tab)

            with (
                patch("src.tasks.account.account_scope_store.get_store_path", return_value=store_file),
                patch("src.tasks.account.account_scope_store._CACHE_PATH", None),
                patch("src.tasks.account.account_scope_store._CACHE_MTIME", object()),
                patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            ):
                self.assertTrue(tab._apply_captured_map_content("second-account-secret"))
                new_id = tab.current_map_account_key
                self.assertTrue(new_id.startswith("acc_"))
                self.assertNotEqual(new_id, "acc_first")
                self.assertEqual(tab.current_account_key, new_id)
                self.assertEqual(tab.account_display_to_key[second_phone], new_id)

                # Rebuilding selector on tab return keeps second_phone selected instead of falling back to first_phone.
                AccountConfigTab.rebuild_account_selector(tab, keep_selection=True)
                self.assertEqual(tab.account_selector.currentText(), second_phone)
                self.assertEqual(tab._current_account_key(), new_id)

    def test_switch_and_clear_abort_without_overwriting_error_when_disk_write_fails(self):
        class _SwitchHarness:
            def _has_current_task_changes(self):
                return True

            def _apply_current_task_override(self, cleanup_blacklist=False):
                return True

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

    def test_old_phone_alias_in_unsaved_list_does_not_overwrite_registered_account_and_reloads_consistently(self):
        old_phone = "13800000000"
        new_phone = "13900000000"

        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "account_scoped_overrides.json")
            initial_store = {
                "account_list_text": new_phone,
                "account_registry": {
                    "acc_1": {"username": new_phone, "aliases": [new_phone, old_phone]},
                },
                "accounts": {},
                "map_contents": {"acc_1": "acc1-bound-token"},
            }
            pathlib.Path(store_file).write_text(json.dumps(initial_store), encoding="utf-8")

            tab = _DummyAccountTab(account_key=old_phone, account_name=old_phone, initial_content="")
            tab.overrides_data = copy.deepcopy(initial_store)

            with (
                patch("src.tasks.account.account_scope_store.get_store_path", return_value=store_file),
                patch("src.tasks.account.account_scope_store._CACHE_PATH", None),
                patch("src.tasks.account.account_scope_store._CACHE_MTIME", object()),
                patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            ):
                # Selecting unsaved old phone alias must not read acc_1's binding.
                tab.load_current_map_content()
                self.assertEqual(tab.current_map_value, "")
                self.assertEqual(tab.map_content_status_label.text(), "未绑定")

                # Binding old phone creates its own registered ID and preserves acc_1's binding.
                self.assertTrue(tab._apply_captured_map_content("old-phone-secret"))
                self.assertEqual(tab.current_map_value, "old-phone-secret")
                self.assertEqual(tab.map_content_status_label.text(), "已绑定")
                self.assertEqual(get_account_map_content("acc_1", account_name=new_phone), "acc1-bound-token")
                self.assertEqual(get_account_map_content(old_phone, account_name=old_phone), "old-phone-secret")

                # Switching away to acc_1 and back to old_phone reloads consistent bound states.
                tab.current_map_account_key = "acc_1"
                tab.current_account_name = new_phone
                tab.load_current_map_content()
                self.assertEqual(tab.current_map_value, "acc1-bound-token")
                self.assertEqual(tab.map_content_status_label.text(), "已绑定")

                tab.current_map_account_key = old_phone
                tab.current_account_name = old_phone
                tab.load_current_map_content()
                self.assertEqual(tab.current_map_value, "old-phone-secret")
                self.assertEqual(tab.map_content_status_label.text(), "已绑定")

                # Clearing old_phone only clears its own binding and never touches acc_1.
                self.assertTrue(tab.clear_current_map_content())
                self.assertEqual(get_account_map_content(old_phone, account_name=old_phone), "")
                self.assertEqual(get_account_map_content("acc_1", account_name=new_phone), "acc1-bound-token")

    def test_long_content_over_32767_chars_survives_bind_task_switch_and_reload(self):
        long_token = "A" * 40_000

        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "account_scoped_overrides.json")
            tab = _DummyAccountTab(account_key="acc_1", account_name="Alice", initial_content="")
            tab.current_account_key = "acc_1"
            tab.current_virtual_config = None
            tab.current_editable_keys = []
            tab.current_original_values = {}
            tab._has_current_task_changes = lambda: False

            with (
                patch("src.tasks.account.account_scope_store.get_store_path", return_value=store_file),
                patch("src.tasks.account.account_scope_store._CACHE_PATH", None),
                patch("src.tasks.account.account_scope_store._CACHE_MTIME", object()),
                patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            ):
                self.assertTrue(tab._apply_captured_map_content(long_token))
                self.assertEqual(len(tab.current_map_value), 40_000)
                self.assertEqual(tab.current_map_value, long_token)

                # Switching tasks via _save_pending_changes must not detect false dirty map state or truncate disk value.
                self.assertFalse(AccountConfigTab._save_pending_changes(tab))
                self.assertEqual(get_account_map_content("acc_1", account_name="Alice"), long_token)

                tab.load_current_map_content()
                self.assertEqual(tab.current_map_value, long_token)

    def test_switch_account_reads_new_binding_if_mtime_keeps_failing_after_save(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = pathlib.Path(tmp_dir) / "account_scoped_overrides.json"
            initial = {
                "account_registry": {"acc_1": {"username": "Alice"}, "acc_2": {"username": "Bob"}},
                "map_contents": {"acc_1": "first-binding", "acc_2": "second-binding"},
            }
            store_file.write_text(json.dumps(initial), encoding="utf-8")
            tab = _DummyAccountTab(initial_content="first-binding")
            tab._building = False
            tab.current_account_key = "acc_1"
            tab.current_task = SimpleNamespace(name="Task", account_override_name="Task")
            tab.current_virtual_config = {"x": 2}
            tab.current_original_values = {"x": 1}
            tab.current_editable_keys = ["x"]
            tab._build_virtual_config = Mock(return_value=({"x": 1}, ["x"], {}, 1))
            tab._has_current_task_changes = AccountConfigTab._has_current_task_changes.__get__(tab)
            tab._apply_current_task_override = AccountConfigTab._apply_current_task_override.__get__(tab)
            tab._save_pending_changes = AccountConfigTab._save_pending_changes.__get__(tab)
            tab._flush_pending_changes_before_switch = AccountConfigTab._flush_pending_changes_before_switch.__get__(
                tab
            )
            tab._current_account_key = lambda: "acc_2"
            tab._current_account_name = lambda: "Bob"
            tab.render_task_editor = Mock()

            with (
                _block_mtime_after_replace(store_file) as blocked,
                patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            ):
                AccountConfigTab.on_account_changed(tab, "Bob")

            blocked.assert_called()
            on_disk = json.loads(store_file.read_text(encoding="utf-8"))
            self.assertEqual(on_disk["accounts"], {"acc_1": {"Task": {"x": 2}}})
            self.assertEqual(on_disk["map_contents"], initial["map_contents"])
            self.assertEqual(tab.current_map_account_key, "acc_2")
            self.assertEqual(tab.current_map_value, "second-binding")
            tab.render_task_editor.assert_called_once_with()

    def test_clear_overrides_refreshes_editor_when_getmtime_keeps_failing_after_replace(self):
        initial = {
            "account_registry": {"acc_1": {"username": "Alice"}},
            "accounts": {"acc_1": {"Task": {"x": 1}, "Other": {"y": 2}}},
            "map_contents": {"acc_1": "latest-binding"},
        }
        for clear_all in (False, True):
            with self.subTest(clear_all=clear_all), tempfile.TemporaryDirectory() as tmp_dir:
                store_file = pathlib.Path(tmp_dir) / "account_scoped_overrides.json"
                store_file.write_text(json.dumps(initial), encoding="utf-8")
                tab = _DummyAccountTab(initial_content="old-binding")
                tab.rebuild_account_selector = Mock()
                tab.render_task_editor = Mock()
                tab._current_task = lambda: SimpleNamespace(name="Task", account_override_name="Task")

                with (
                    _block_mtime_after_replace(store_file) as blocked,
                    patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
                    patch("src.gui.components.EndfieldTacticalDrawer.close_page_drawer"),
                ):
                    if clear_all:
                        AccountConfigTab.clear_current_account_overrides(tab)
                    else:
                        AccountConfigTab.clear_current_task_override(tab)

                blocked.assert_called_once_with()
                on_disk = json.loads(store_file.read_text(encoding="utf-8"))
                expected = {} if clear_all else {"acc_1": {"Other": {"y": 2}}}
                self.assertEqual(on_disk["accounts"], expected)
                self.assertEqual(on_disk["map_contents"], initial["map_contents"])
                self.assertEqual(tab.overrides_data, on_disk)
                self.assertEqual(tab.current_map_value, "latest-binding")
                self.assertEqual(tab.map_content_status_label.text(), "已绑定")
                tab.rebuild_account_selector.assert_called_once()
                tab.render_task_editor.assert_called_once()
                self.assertIn("已清空", tab._set_status.call_args.args[0])

    def test_post_replace_getmtime_failure_keeps_committed_binding_in_ui(self):
        with tempfile.TemporaryDirectory() as tmp_dir:
            store_file = os.path.join(tmp_dir, "account_scoped_overrides.json")
            pathlib.Path(store_file).write_text(
                json.dumps(
                    {
                        "account_list_text": "Alice",
                        "account_registry": {"acc_1": {"username": "Alice", "aliases": ["Alice"]}},
                        "accounts": {},
                        "map_contents": {"acc_1": "old-token"},
                    }
                ),
                encoding="utf-8",
            )
            tab = _DummyAccountTab(account_key="acc_1", account_name="Alice", initial_content="old-token")
            with (
                _block_mtime_after_replace(store_file) as blocked,
                patch("src.gui.AccountConfigTab.og", SimpleNamespace(app=SimpleNamespace(tr=lambda s: s))),
            ):
                self.assertTrue(tab._apply_captured_map_content("committed-token"))

            blocked.assert_called_once_with()
            self.assertEqual(tab.current_map_value, "committed-token")
            self.assertEqual(tab.map_content_status_label.text(), "已绑定")
            self.assertEqual(
                json.loads(pathlib.Path(store_file).read_text(encoding="utf-8"))["map_contents"]["acc_1"],
                "committed-token",
            )


if __name__ == "__main__":
    unittest.main()

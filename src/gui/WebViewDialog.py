"""内嵌 WebView 对话框组件，用于显示网页内容及森空岛地图登录抓包（无 QtWebEngine 时提供纯 Qt 手动绑定兜底）。"""

from __future__ import annotations

import contextlib
import json
from typing import Any

from ok.gui.tasks.ConfigCard import og
from PySide6.QtCore import QObject, QUrl, Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget
from qfluentwidgets import BodyLabel, FluentIcon, FluentStyleSheet, LineEdit, PushButton

try:
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile, QWebEngineScript
    from PySide6.QtWebEngineWidgets import QWebEngineView

    HAS_WEBENGINE = True
except ImportError:
    QWebEnginePage = None  # type: ignore[assignment,misc]
    QWebEngineProfile = None  # type: ignore[assignment,misc]
    QWebEngineScript = None  # type: ignore[assignment,misc]
    QWebEngineView = None  # type: ignore[assignment,misc]
    HAS_WEBENGINE = False

SKLAND_ENDFIELD_MAP_URL = "https://game.skland.com/map/endfield"
HG_CHECK_PATH_FRAGMENT = "/account/info/hg/check"
_HG_CHECK_CONSOLE_PREFIX = "__OK_EF_HG_CHECK__:"
_MANUAL_INPUT_PLACEHOLDER = "粘贴 data.content 字符串，或直接粘贴 hg/check 响应 JSON"
_MANUAL_INVALID_HINT = "请输入有效的 data.content 或 hg/check 响应 JSON"
_MANUAL_CONFIRM_TEXT = "确认填入"


def _is_hg_check_envelope(data: dict[str, Any]) -> bool:
    """判断 JSON 对象是否为森空岛 hg/check 接口响应外壳，而非以 { 开头的原始 content。"""
    has_msg = "message" in data or "msg" in data
    has_code = "code" in data
    inner = data.get("data")
    if isinstance(inner, dict) and ("content" in inner or has_code or has_msg):
        return True
    if "data" in data and (has_code or has_msg):
        return True
    code = data.get("code")
    if has_code and (has_msg or (isinstance(code, int) and not isinstance(code, bool))):
        return True
    return "status" in data and has_msg


def extract_hg_check_content(payload: Any) -> str:
    """从森空岛 hg/check 接口响应体中提取 data.content。"""
    data: Any = payload
    if isinstance(payload, (bytes, bytearray)):
        try:
            payload = payload.decode("utf-8", errors="ignore")
        except Exception:
            return ""
    if isinstance(payload, str):
        text = payload.strip()
        if not text:
            return ""
        try:
            data = json.loads(text)
        except Exception:
            return ""
    if not isinstance(data, dict):
        return ""
    code = data.get("code")
    if code is not None and str(code).strip() not in {"0", ""}:
        return ""
    inner = data.get("data")
    if not isinstance(inner, dict):
        return ""
    content = inner.get("content")
    if not isinstance(content, str):
        return ""
    return content.strip()


def normalize_manual_map_content(raw: str) -> str:
    """规范化手动填入的凭证：支持直接粘贴 data.content（含以 { 开头的 JSON 字符串）或整段 hg/check 响应 JSON。"""
    if not isinstance(raw, str):
        return ""
    text = raw.strip()
    if not text:
        return ""
    if not text.startswith("{"):
        return text
    try:
        parsed = json.loads(text)
    except Exception:
        return ""
    if not isinstance(parsed, dict) or not parsed:
        return ""
    if _is_hg_check_envelope(parsed):
        return extract_hg_check_content(parsed)
    return text


def parse_hg_check_console_message(message: str) -> str:
    """解析注入脚本通过 console 上报的已提取 hg/check data.content 消息。"""
    if not isinstance(message, str) or not message.startswith(_HG_CHECK_CONSOLE_PREFIX):
        return ""
    return message[len(_HG_CHECK_CONSOLE_PREFIX) :].strip()


def build_hg_check_sniffer_js() -> str:
    """构造在 DocumentCreation 阶段注入的 fetch / XHR 响应监听脚本。"""
    prefix_literal = json.dumps(_HG_CHECK_CONSOLE_PREFIX)
    path_literal = json.dumps(HG_CHECK_PATH_FRAGMENT)
    return f"""
(() => {{
  if (window.__okEfHgCheckHooked) return;
  window.__okEfHgCheckHooked = true;
  const PREFIX = {prefix_literal};
  const TARGET = {path_literal};
  let emitted = false;

  function matchesTarget(url) {{
    return typeof url === "string" && url.indexOf(TARGET) !== -1;
  }}

  function inspectPayload(raw) {{
    if (emitted || raw == null) return;
    let obj = raw;
    if (typeof raw === "string") {{
      const trimmed = raw.trim();
      if (!trimmed) return;
      try {{
        obj = JSON.parse(trimmed);
      }} catch (_e) {{
        return;
      }}
    }}
    if (!obj || typeof obj !== "object") return;
    if (obj.code !== undefined && obj.code !== null && String(obj.code) !== "0") return;
    const content = obj.data && typeof obj.data.content === "string" ? obj.data.content.trim() : "";
    if (!content) return;
    emitted = true;
    console.info(PREFIX + content);
  }}

  const origFetch = window.fetch;
  if (typeof origFetch === "function") {{
    window.fetch = function(input, init) {{
      const url = typeof input === "string" ? input : (input && input.url) || "";
      const promise = origFetch.apply(this, arguments);
      if (matchesTarget(url) && promise && typeof promise.then === "function") {{
        promise.then((resp) => {{
          try {{
            if (resp && typeof resp.clone === "function") {{
              resp.clone().text().then(inspectPayload).catch(() => {{}});
            }}
          }} catch (_e) {{}}
        }}).catch(() => {{}});
      }}
      return promise;
    }};
  }}

  const origOpen = XMLHttpRequest.prototype.open;
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.open = function(_method, url) {{
    this.__okEfUrl = typeof url === "string" ? url : String(url || "");
    return origOpen.apply(this, arguments);
  }};
  XMLHttpRequest.prototype.send = function() {{
    if (matchesTarget(this.__okEfUrl)) {{
      this.addEventListener("load", function() {{
        try {{
          if (this.responseType === "json") {{
            inspectPayload(this.response);
          }} else if (!this.responseType || this.responseType === "text") {{
            inspectPayload(this.responseText);
          }}
        }} catch (_e) {{}}
      }});
    }}
    return origSend.apply(this, arguments);
  }};
}})();
"""


class WebViewDialog(QDialog):
    """内嵌 WebView 的对话框，用于显示网页内容。"""

    def __init__(self, title: str, url: str, parent=None):
        """
        Args:
            title: 对话框标题
            url: 要加载的网页 URL
            parent: 父窗口
        """
        if not HAS_WEBENGINE or QWebEngineView is None:
            raise ImportError("PySide6.QtWebEngineWidgets is not installed")
        super().__init__(parent)
        self.setWindowTitle(title)
        self.url = url
        self._setup_ui()
        self._load_url()

    def _setup_ui(self):
        """设置对话框 UI 布局。"""
        self.setMinimumSize(900, 600)
        self.resize(1000, 700)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(8, 8, 8, 8)
        main_layout.setSpacing(8)
        self.main_layout = main_layout

        toolbar = QWidget()
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(8, 4, 8, 4)
        self.toolbar_layout = toolbar_layout

        self.back_button = PushButton(og.app.tr("后退"))
        self.back_button.setIcon(FluentIcon.LEFT_ARROW)
        self.back_button.clicked.connect(self._go_back)
        toolbar_layout.addWidget(self.back_button)

        self.forward_button = PushButton(og.app.tr("前进"))
        self.forward_button.setIcon(FluentIcon.RIGHT_ARROW)
        self.forward_button.clicked.connect(self._go_forward)
        toolbar_layout.addWidget(self.forward_button)

        self.refresh_button = PushButton(og.app.tr("刷新"))
        self.refresh_button.setIcon(FluentIcon.SYNC)
        self.refresh_button.clicked.connect(self._refresh)
        toolbar_layout.addWidget(self.refresh_button)

        self.open_in_browser_button = PushButton(og.app.tr("在浏览器中打开"))
        self.open_in_browser_button.setIcon(FluentIcon.LINK)
        self.open_in_browser_button.clicked.connect(self._open_in_browser)
        toolbar_layout.addWidget(self.open_in_browser_button)

        toolbar_layout.addStretch(1)
        main_layout.addWidget(toolbar)

        self.web_view = QWebEngineView()
        main_layout.addWidget(self.web_view, 1)

        self.web_view.titleChanged.connect(self._on_title_changed)
        self.web_view.urlChanged.connect(self._on_url_changed)

        with contextlib.suppress(Exception):
            FluentStyleSheet.DIALOG.apply(self)

    def _load_url(self):
        """加载指定的 URL。"""
        self.web_view.setUrl(QUrl(self.url))

    def _go_back(self):
        """后退到上一页。"""
        self.web_view.back()

    def _go_forward(self):
        """前进到下一页。"""
        self.web_view.forward()

    def _refresh(self):
        """刷新当前页面。"""
        self.web_view.reload()

    def _open_in_browser(self):
        """在默认浏览器中打开当前页面。"""
        import webbrowser

        webbrowser.open(self.web_view.url().toString())

    def _on_title_changed(self, title: str):
        """页面标题变化时更新对话框标题。"""
        if title:
            self.setWindowTitle(title)

    def _on_url_changed(self, _url: QUrl):
        """URL 变化时更新按钮状态。"""
        self.back_button.setEnabled(self.web_view.history().canGoBack())
        self.forward_button.setEnabled(self.web_view.history().canGoForward())

    def closeEvent(self, event):
        """关闭对话框时清理资源。"""
        self.web_view.setUrl(QUrl("about:blank"))
        super().closeEvent(event)


_CapturePageBase = QWebEnginePage if HAS_WEBENGINE and QWebEnginePage is not None else QObject


class _HgCheckCapturePage(_CapturePageBase):  # type: ignore[misc,valid-type]
    """自定义页面：截获注入脚本上报的 hg/check content，且不将其泄露到控制台日志。"""

    content_detected = Signal(str)

    def javaScriptConsoleMessage(self, level, message, line_number, source_id):
        if isinstance(message, str) and message.startswith(_HG_CHECK_CONSOLE_PREFIX):
            content = parse_hg_check_console_message(message)
            if content:
                self.content_detected.emit(content)
            return
        super().javaScriptConsoleMessage(level, message, line_number, source_id)


class SklandManualMapContentDialog(QDialog):
    """无 QtWebEngine 环境下的纯 Qt 手动绑定弹窗，支持一键打开浏览器并粘贴凭证。"""

    content_captured = Signal(str)

    def __init__(self, parent=None, url: str = SKLAND_ENDFIELD_MAP_URL):
        super().__init__(parent)
        self.url = url
        self.captured_content: str = ""
        self.setWindowTitle(og.app.tr("手动绑定地图同步 content"))
        self._setup_ui()

    def _setup_ui(self):
        self.setMinimumWidth(520)

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(16, 16, 16, 16)
        main_layout.setSpacing(12)
        self.main_layout = main_layout

        self.notice_label = BodyLabel(
            og.app.tr(
                "当前环境未安装内嵌网页组件（QtWebEngine）。请点击下方按钮在系统浏览器打开森空岛官方地图并登录，"
                "在开发者工具（F12 → Network）中找到 /account/info/hg/check 请求，"
                "复制响应中的 data.content 字符串或整段响应 JSON 粘贴至下方。"
            )
        )
        self.notice_label.setWordWrap(True)
        main_layout.addWidget(self.notice_label)

        browser_row = QHBoxLayout()
        browser_row.setContentsMargins(0, 0, 0, 0)
        browser_row.setSpacing(8)
        self.open_in_browser_button = PushButton(og.app.tr("在浏览器中打开森空岛地图"))
        self.open_in_browser_button.setIcon(FluentIcon.LINK)
        self.open_in_browser_button.clicked.connect(self._open_in_browser)
        browser_row.addWidget(self.open_in_browser_button, stretch=0)
        browser_row.addStretch(1)
        main_layout.addLayout(browser_row)

        self.manual_input = LineEdit(self)
        self.manual_input.setPlaceholderText(og.app.tr(_MANUAL_INPUT_PLACEHOLDER))
        self.manual_input.returnPressed.connect(self._submit_manual_content)
        main_layout.addWidget(self.manual_input)

        self.hint_label = BodyLabel("")
        self.hint_label.setWordWrap(True)
        self.hint_label.hide()
        main_layout.addWidget(self.hint_label)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)
        action_row.addStretch(1)
        self.cancel_button = PushButton(og.app.tr("取消"))
        self.cancel_button.clicked.connect(self.reject)
        self.manual_confirm_button = PushButton(og.app.tr(_MANUAL_CONFIRM_TEXT))
        self.manual_confirm_button.clicked.connect(self._submit_manual_content)
        action_row.addWidget(self.cancel_button)
        action_row.addWidget(self.manual_confirm_button)
        main_layout.addLayout(action_row)

        with contextlib.suppress(Exception):
            FluentStyleSheet.DIALOG.apply(self)

    def _open_in_browser(self):
        import webbrowser

        webbrowser.open(self.url)

    def _submit_manual_content(self) -> bool:
        value = normalize_manual_map_content(self.manual_input.text())
        if not value:
            self.hint_label.setText(og.app.tr(_MANUAL_INVALID_HINT))
            self.hint_label.show()
            return False
        self.captured_content = value
        self.content_captured.emit(value)
        self.accept()
        return True


class SklandMapContentDialog(WebViewDialog):
    """内嵌森空岛官方地图登录弹窗，登录后自动拦截 hg/check 的 data.content 并关闭。"""

    content_captured = Signal(str)

    def __init__(self, parent=None, url: str = SKLAND_ENDFIELD_MAP_URL):
        self.captured_content: str = ""
        self._ephemeral_profile: QWebEngineProfile | None = None
        self._capture_page: _HgCheckCapturePage | None = None
        super().__init__(og.app.tr("登录森空岛获取地图同步 content"), url, parent)

    def _setup_ui(self):
        super()._setup_ui()

        self.reset_login_button = PushButton(og.app.tr("重置登录态"))
        self.reset_login_button.setIcon(FluentIcon.DELETE)
        self.reset_login_button.clicked.connect(self._reset_login_session)
        # 插在右侧 stretch 之前
        self.manual_toggle_button = PushButton(og.app.tr("手动填入"))
        self.manual_toggle_button.setIcon(FluentIcon.EDIT)
        self.manual_toggle_button.clicked.connect(self._toggle_manual_panel)

        insert_idx = max(0, self.toolbar_layout.count() - 1)
        self.toolbar_layout.insertWidget(insert_idx, self.reset_login_button)
        self.toolbar_layout.insertWidget(insert_idx + 1, self.manual_toggle_button)

        self.hint_label = BodyLabel(og.app.tr("请登录森空岛账号，登录成功后将自动获取并填入地图同步 content"))
        self.hint_label.setWordWrap(True)
        self.main_layout.insertWidget(1, self.hint_label)

        # 默认折叠的手动兜底条：仅在页面改版或自动拦截失效时由高级用户按需展开
        self.manual_panel = QWidget(self)
        manual_layout = QHBoxLayout(self.manual_panel)
        manual_layout.setContentsMargins(0, 0, 0, 0)
        manual_layout.setSpacing(8)
        self.manual_input = LineEdit(self.manual_panel)
        self.manual_input.setPlaceholderText(og.app.tr(_MANUAL_INPUT_PLACEHOLDER))
        self.manual_input.returnPressed.connect(self._submit_manual_content)
        self.manual_confirm_button = PushButton(og.app.tr(_MANUAL_CONFIRM_TEXT))
        self.manual_confirm_button.clicked.connect(self._submit_manual_content)
        manual_layout.addWidget(self.manual_input, stretch=1)
        manual_layout.addWidget(self.manual_confirm_button, stretch=0)
        self.manual_panel.hide()
        self.main_layout.addWidget(self.manual_panel)

        # 使用独立的非持久化 Profile，多账号切换不串号且不将登录 Cookie 留在默认全局目录
        profile = QWebEngineProfile(self)
        script = QWebEngineScript()
        script.setName("ok_ef_hg_check_sniffer")
        script.setSourceCode(build_hg_check_sniffer_js())
        script.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        script.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        script.setRunsOnSubFrames(True)
        profile.scripts().insert(script)

        page = _HgCheckCapturePage(profile, self.web_view)
        page.content_detected.connect(self._on_content_detected)
        self._ephemeral_profile = profile
        self._capture_page = page
        self.web_view.setPage(page)

    def _toggle_manual_panel(self):
        """展开或收起底部手动填入兜底输入框。"""
        visible = not self.manual_panel.isVisible()
        self.manual_panel.setVisible(visible)
        if visible:
            self.manual_input.setFocus()

    def _submit_manual_content(self) -> bool:
        """提交手动粘贴的 content 或 hg/check JSON 响应。"""
        value = normalize_manual_map_content(self.manual_input.text())
        if not value:
            self.hint_label.setText(og.app.tr(_MANUAL_INVALID_HINT))
            return False
        self._on_content_detected(value)
        return True

    def _reset_login_session(self):
        """清空当前弹窗的临时登录 Cookie 并重新打开登录页。"""
        if self._ephemeral_profile is not None:
            with contextlib.suppress(Exception):
                self._ephemeral_profile.cookieStore().deleteAllCookies()
        self.captured_content = ""
        self.hint_label.setText(og.app.tr("已重置登录态，请重新登录森空岛账号"))
        self._load_url()

    def _on_content_detected(self, content: str):
        cleaned = str(content or "").strip()
        if not cleaned or self.captured_content:
            return
        self.captured_content = cleaned
        self.hint_label.setText(og.app.tr("已获取地图同步 content，正在自动填入..."))
        self.content_captured.emit(cleaned)
        self.accept()

    def _cleanup_web_page(self):
        with contextlib.suppress(Exception):
            self.web_view.setUrl(QUrl("about:blank"))
        if self._ephemeral_profile is not None:
            with contextlib.suppress(Exception):
                self._ephemeral_profile.cookieStore().deleteAllCookies()
        if self._capture_page is not None:
            page = self._capture_page
            self._capture_page = None
            with contextlib.suppress(Exception):
                self.web_view.setPage(None)
            with contextlib.suppress(Exception):
                page.deleteLater()

    def done(self, result: int):
        self._cleanup_web_page()
        super().done(result)

    def closeEvent(self, event):
        self._cleanup_web_page()
        QDialog.closeEvent(self, event)


def show_webview_dialog(title: str, url: str, parent=None) -> WebViewDialog:
    """
    显示 WebView 对话框的便捷函数。

    Args:
        title: 对话框标题
        url: 要加载的网页 URL
        parent: 父窗口

    Returns:
        WebViewDialog 实例
    """
    dialog = WebViewDialog(title, url, parent)
    dialog.show()
    return dialog

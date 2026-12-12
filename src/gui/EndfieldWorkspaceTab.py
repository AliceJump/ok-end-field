# Endfield Workspace Container & Segmented Navigation

from collections.abc import Callable
from contextlib import suppress
from typing import Any

from ok import Logger, og
from ok.ui.qt.common.OKIcon import OKIcon
from ok.ui.qt.Communicate import communicate
from PySide6.QtCore import QCoreApplication, QRectF, QSize, Qt, QVariantAnimation, Signal  # type: ignore
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPixmap  # type: ignore
from PySide6.QtWidgets import (  # type: ignore
    QBoxLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import FlowLayout, FluentIcon, Theme, qconfig  # type: ignore
from shiboken6 import isValid  # type: ignore

from src.gui.EndfieldEntryCards import (
    EndfieldEntryNumbering,
    EndfieldSectionBanner,
    english_title,
    remove_page_decorations,
)
from src.gui.EndfieldPrimitives import (
    KEYBOARD_REASONS,
    EndfieldActionButton,
    EndfieldHatchBand,
    ThemeRepaint,
    cut_polygon,
    draw_focus_ring,
    paint_contours,
    ui_tr,
)
from src.gui.EndfieldTheme import TRI_STRIP, palette
from src.gui.EndfieldTypography import field_font, ui_font

logger = Logger.get_logger(__name__)


# 页签眉标：短英文代号，长名称会把 9px 眉标撑出页签
TAB_CODES = {
    "截图方式": "CAPTURE",
    "全局配置": "GLOBAL",
    "账号配置": "ACCOUNTS",
    "任务": "TASKS",
    "测试": "TEST",
    "通知": "NOTICE",
    "设置": "SETTINGS",
    "关于": "ABOUT",
    "帝江号": "DIJIANG",
    "战斗": "COMBAT",
    "奖励": "REWARDS",
    "其他": "OTHERS",
    "大世界": "WORLD",
    "自动战斗": "AUTO",
    "副本": "DUNGEON",
    "计划": "SCHEDULE",
    "计划任务": "SCHEDULE",
    "脚本": "SCRIPTS",
    "模板": "TEMPLATES",
    "诊断": "DIAGNOSIS",
    "日志": "LOGS",
    "子会话": "SESSION",
    "调试": "DEBUG",
    "工具与调试": "TOOLS",
    "运行代码": "CODE",
    "插件": "PLUGINS",
}


def tab_code(name: str) -> str:
    return TAB_CODES.get(name) or english_title(name).split(" ")[0]


def tab_key(name: str, widget: QWidget) -> str:
    # 主窗口补丁给原生页面记下简体中文页签名；版面表按它查，name 是界面语言的显示文字
    return getattr(widget, "endfield_tab_key", name)


def is_dark_theme() -> bool:
    try:
        return qconfig.theme == Theme.DARK
    except Exception:
        return True


def _normalize_wrapped_kit_page(page_widget: QWidget, tab_name: str) -> None:
    """Hide duplicate 3.x display titles and remove redundant outer margins inside wrapped workspace pages."""
    target = tab_name.strip()
    if target:
        for label in page_widget.findChildren(QLabel):
            if label.property("role") == "display" and label.text().strip() == target:
                label.hide()
                break
    root_layout = QWidget.layout(page_widget)
    if root_layout is not None and not hasattr(page_widget, "is_built"):
        margins = root_layout.contentsMargins()
        if margins.left() >= 20 or margins.right() >= 20:
            root_layout.setContentsMargins(0, 0, 0, min(16, margins.bottom()))


class EndfieldTabButton(QPushButton):
    """Two-line tab: the current one is a signal block with a cut corner, the others are muted text."""

    def __init__(self, text: str, icon_obj: Any = None, parent: QWidget | None = None, key: str | None = None):
        super().__init__(text, parent)
        self.icon_obj = icon_obj
        self.code = tab_code(key or text)
        self.is_active = False
        self._keyboard_focus = False
        self.setCheckable(True)
        self.setCursor(Qt.PointingHandCursor)
        self.setFocusPolicy(Qt.TabFocus)
        self.setToolTip(text)
        self.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
        self.setFont(ui_font(14, QFont.DemiBold))
        self._code_font = field_font(9, label=True)
        self.setFixedSize(self.sizeHint())

    def sizeHint(self) -> QSize:
        # 所有工作区共用同一宽度，按最长的中文页签名留出加粗后的空间；其他语言的长名称按自身加宽，不截断
        bold = QFontMetrics(ui_font(14, QFont.Bold))
        width = max(bold.horizontalAdvance("工具与调试"), bold.horizontalAdvance(self.text())) + 32
        return QSize(max(92, width), 46)

    def minimumSizeHint(self) -> QSize:
        return self.sizeHint()

    def set_active(self, active: bool):
        self.is_active = active
        self.setChecked(active)
        self.update()

    def focusInEvent(self, event):
        self._keyboard_focus = event.reason() in KEYBOARD_REASONS
        super().focusInEvent(event)

    def focusOutEvent(self, event):
        self._keyboard_focus = False
        super().focusOutEvent(event)

    def paintEvent(self, event):
        colors = palette(is_dark_theme())
        w, h = self.width(), self.height()
        hover = self.underMouse() and not self.is_active
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        if self.is_active:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["signal"]))
            painter.drawPolygon(cut_polygon(w, h, 7))
            ink = colors["on_signal"]
        else:
            ink = colors["text"] if hover else colors["muted"]
        if hover:
            painter.fillRect(0, h - 3, w, 3, QColor(colors["accent"]))
        painter.setPen(QColor(ink))
        painter.setFont(self._code_font)
        painter.drawText(QRectF(12, 6, w - 20, 12), Qt.AlignLeft | Qt.AlignVCenter, self.code)
        painter.setFont(ui_font(14, QFont.Bold if self.is_active else QFont.Medium))
        painter.drawText(QRectF(12, 18, w - 20, 20), Qt.AlignLeft | Qt.AlignVCenter, self.text())
        if self.hasFocus() and self._keyboard_focus:
            draw_focus_ring(painter, QRectF(0, 0, w, h), ink, cut=7 if self.is_active else 0)
        painter.end()


class EndfieldSegmentedBar(QWidget):
    """Uniform tab buttons that wrap as whole controls at narrow widths."""

    tabChanged = Signal(int)

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        self.layout = FlowLayout(self, isTight=False)
        self.layout.setContentsMargins(0, 0, 0, 0)
        self.layout.setHorizontalSpacing(2)
        self.layout.setVerticalSpacing(2)
        self.buttons: list[EndfieldTabButton] = []
        self.current_index = 0

    def sizeHint(self) -> QSize:
        widths = sum(button.sizeHint().width() for button in self.buttons)
        spacing = self.layout.horizontalSpacing() * max(0, len(self.buttons) - 1)
        # FlowLayout compares against QRect.right(), which is one pixel short of its width.
        return QSize(widths + spacing + 1, 46)

    def add_tab(self, text: str, icon_obj: Any = None, key: str | None = None) -> int:
        idx = len(self.buttons)
        btn = EndfieldTabButton(text, icon_obj, self, key)
        btn.clicked.connect(lambda: self.set_current_index(self.buttons.index(btn)))
        self.buttons.append(btn)
        self.layout.addWidget(btn)
        if idx == 0:
            self.current_index = idx
            btn.set_active(True)
        return idx

    def set_current_index(self, index: int):
        if 0 <= index < len(self.buttons):
            self.current_index = index
            for i, b in enumerate(self.buttons):
                b.set_active(i == index)
            self.tabChanged.emit(index)

    def remove_tab(self, index: int, current_index: int):
        button = self.buttons.pop(index)
        self.layout.removeWidget(button)
        button.hide()
        button.deleteLater()
        self.current_index = current_index
        self.set_current_index(current_index)


# 页眉运行状态：英文代码与中文状态，版式同页签
RUN_STATES = {
    "running": ("RUNNING", "运行中"),
    "paused": ("PAUSED", "已暂停"),
    "waiting": ("QUEUED", "等待执行"),
    "online": ("ONLINE", "游戏已连接"),
}


def run_state(task: Any) -> str:
    """State of a one-time task as its run controls show it: idle, waiting, running or paused."""
    if task is None or not getattr(task, "enabled", False):
        return "idle"
    if getattr(task, "paused", False):
        return "paused"
    return "running" if getattr(task, "running", False) else "waiting"


class EndfieldRunState(ThemeRepaint, QWidget):
    """Run state in the tab label style: an English code over the status, led by a square marker.

    Compact, only the marker shows and the status moves to the tooltip.
    """

    def __init__(self, parent: QWidget | None = None, *, marker_left: float = 0.5, text_left: int = 16):
        super().__init__(parent)
        self.state = "waiting"
        self.compact = False
        self.marker_left = marker_left
        self.text_left = text_left
        self._label = ""
        self._pulse = 1.0
        self._code_font = field_font(9, label=True)
        self._name_font = ui_font(14, QFont.DemiBold)
        # 运行中方块慢闪，表示任务仍在执行
        self._pulse_ani = QVariantAnimation(self)
        self._pulse_ani.setDuration(1400)
        self._pulse_ani.setLoopCount(-1)
        self._pulse_ani.setKeyValueAt(0.0, 1.0)
        self._pulse_ani.setKeyValueAt(0.5, 0.25)
        self._pulse_ani.setKeyValueAt(1.0, 1.0)
        self._pulse_ani.valueChanged.connect(self._set_pulse)
        qconfig.themeChanged.connect(self._repaint)

    def text(self) -> str:
        return self._label

    def set_state(self, state: str):
        self.state = state
        self._label = ui_tr(RUN_STATES[state][1])
        self._resize()
        self._sync_pulse()

    def set_compact(self, compact: bool):
        self.compact = compact
        self._resize()

    def _resize(self):
        self.setToolTip(self._label if self.compact else "")
        if self.compact:
            self.setFixedSize(40, 24)
        else:
            width = max(
                QFontMetrics(self._code_font).horizontalAdvance(RUN_STATES[self.state][0]),
                QFontMetrics(self._name_font).horizontalAdvance(self._label),
            )
            self.setFixedSize(self.text_left + width + 2, 36)
        self.update()

    def _set_pulse(self, value):
        self._pulse = float(value)
        self.update()

    def _sync_pulse(self):
        if self.state == "running" and self.isVisible():
            if self._pulse_ani.state() != QVariantAnimation.Running:
                self._pulse_ani.start()
        else:
            self._pulse_ani.stop()
            self._pulse = 1.0

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_pulse()

    def hideEvent(self, event):
        super().hideEvent(event)
        self._sync_pulse()

    def paintEvent(self, event):
        colors = palette(is_dark_theme())
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        marker = QRectF(self.marker_left, 8.5 if self.compact else 20.5, 7, 7)
        if self.state == "running":
            fill = QColor(colors["signal"])
            fill.setAlphaF(self._pulse)
            painter.setPen(QColor(colors["text"]))
            painter.setBrush(fill)
        elif self.state == "online":
            painter.setPen(QColor(colors["text"]))
            painter.setBrush(QColor(TRI_STRIP[2]))
        elif self.state == "paused":
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(colors["text"]))
        else:
            painter.setPen(QColor(colors["muted"]))
            painter.setBrush(Qt.NoBrush)
        painter.drawRect(marker)
        if not self.compact:
            left, width = self.text_left, self.width() - self.text_left
            painter.setPen(QColor(colors["muted"]))
            painter.setFont(self._code_font)
            painter.drawText(QRectF(left, 2, width, 12), Qt.AlignLeft | Qt.AlignVCenter, RUN_STATES[self.state][0])
            painter.setPen(QColor(colors["text"]))
            painter.setFont(self._name_font)
            painter.drawText(QRectF(left, 14, width, 20), Qt.AlignLeft | Qt.AlignVCenter, self._label)
        painter.end()


class EndfieldWorkspaceHeader(ThemeRepaint, QWidget):
    """Title row and tab row; the tabs stand on a 1px rule along its bottom edge."""

    INSET = 16

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        qconfig.themeChanged.connect(self._repaint)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(
            self.INSET, self.height() - 1, self.width() - 2 * self.INSET, 1, QColor(palette(is_dark_theme())["border"])
        )
        painter.end()


class EndfieldWorkspaceTab(QWidget):
    """Top-level workspace: title row, tab row, and a stack of the native child pages."""

    def __init__(
        self,
        category_code: str,
        category_title: str,
        tabs: list[tuple[str, Any, QWidget]],
        parent: QWidget | None = None,
        primary_action: tuple[str, Callable[[], None]] | None = None,
        secondary_action: tuple[str, Callable[[], None]] | None = None,
        run_task: Callable[[], Any] | None = None,
    ):
        super().__init__(parent)
        self.setObjectName(f"{category_code.lower()}_workspace")
        self.setProperty("skip_transition", True)
        self.setMinimumSize(0, 0)
        self.category_code = category_code
        self.category_title = category_title
        self.child_tabs: list[tuple[str, Any, QWidget]] = []
        self.primary_action_button: EndfieldActionButton | None = None
        self.secondary_action_button: EndfieldActionButton | None = None
        self._backdrop: QPixmap | None = None
        self._backdrop_key: tuple | None = None

        self.main_layout = QVBoxLayout(self)
        self.main_layout.setContentsMargins(20, 16, 20, 16)
        self.main_layout.setSpacing(16)

        self.header_bar = EndfieldWorkspaceHeader(self)
        self.header_bar.setObjectName("EndfieldWorkspaceHeader")
        header = QVBoxLayout(self.header_bar)
        # Native pages inset their content by 16px; the header lines up with them.
        inset = EndfieldWorkspaceHeader.INSET
        header.setContentsMargins(inset, 0, inset, 1)
        header.setSpacing(14)

        title_row = QHBoxLayout()
        title_row.setSpacing(20)
        title_box = QWidget(self.header_bar)
        self.title_box = title_box
        title_vlayout = QVBoxLayout(title_box)
        title_vlayout.setContentsMargins(0, 0, 0, 0)
        title_vlayout.setSpacing(2)
        workspace_code = english_title(category_title)
        self.eyebrow_label = QLabel(f"// {workspace_code}" if workspace_code else "//", title_box)
        self.eyebrow_label.setObjectName("workspaceEyebrow")
        self.eyebrow_label.setFont(field_font(11, label=True))
        self.title_label = QLabel(ui_tr(category_title), title_box)
        self.title_label.setFont(ui_font(30, QFont.Black))
        title_vlayout.addWidget(self.eyebrow_label)
        title_vlayout.addWidget(self.title_label)
        title_row.addWidget(title_box, 0, Qt.AlignBottom)
        self.hatch_band = EndfieldHatchBand(self.header_bar)
        band_box = QVBoxLayout()
        band_box.setContentsMargins(0, 0, 0, 8)
        band_box.addStretch(1)
        band_box.addWidget(self.hatch_band)
        title_row.addLayout(band_box, 1)
        header.addLayout(title_row)

        self.header_layout = QBoxLayout(QBoxLayout.LeftToRight)
        self.header_layout.setContentsMargins(0, 0, 0, 0)
        self.header_layout.setSpacing(12)
        self.tab_bar = EndfieldSegmentedBar(self.header_bar)
        self.header_layout.addWidget(self.tab_bar, 0, Qt.AlignBottom)
        self.header_layout.addStretch(1)

        # Keep the workspace actions separate from section navigation.
        self.action_row = QHBoxLayout()
        self.action_row.setSpacing(12)
        # 主操作启动的任务：按它的状态在“开始 / 暂停、停止 / 继续、停止”之间切换，规则同原生任务卡片
        self._run_task = run_task if primary_action is not None else None
        self._announce_start = False
        self.run_status: EndfieldRunState | None = None
        self.pause_action_button: EndfieldActionButton | None = None
        self.stop_action_button: EndfieldActionButton | None = None
        if self._run_task is not None:
            self.run_status = EndfieldRunState(self.header_bar)
            self.run_status.hide()
            self.action_row.addWidget(self.run_status, 0, Qt.AlignVCenter)
        if secondary_action is not None:
            setting_text, setting_callback = secondary_action
            setting_btn = self._action_button(FluentIcon.SETTING, setting_text, "workspaceSecondaryAction")
            setting_btn.clicked.connect(lambda: setting_callback())
            self.secondary_action_button = setting_btn
        if self._run_task is not None:
            self.pause_action_button = self._action_button(FluentIcon.PAUSE, "暂停", "workspacePauseAction")
            self.pause_action_button.clicked.connect(self.pause_run)
            self.stop_action_button = self._action_button(OKIcon.STOP, "停止", "workspaceStopAction", primary=True)
            self.stop_action_button.clicked.connect(self.stop_run)
        if primary_action is not None:
            action_text, action_callback = primary_action
            self._primary_text = ui_tr(action_text)
            self._primary_callback = action_callback
            action_btn = self._action_button(FluentIcon.PLAY, action_text, "workspacePrimaryAction", signal=True)
            action_btn.clicked.connect(self.start_run)
            self.primary_action_button = action_btn
        if self.action_row.count():
            self.header_layout.addLayout(self.action_row)
        header.addLayout(self.header_layout)
        if self._run_task is not None:
            # 事件总线强引用订阅者，页面销毁时要退订
            sync = self._sync_run_state
            communicate.task.connect(sync)
            self.destroyed.connect(lambda *_args: communicate.task.disconnect(sync))
            self._sync_run_state()

        self.main_layout.addWidget(self.header_bar)

        self.stack = QStackedWidget(self)
        self.stack.setObjectName("EndfieldWorkspaceStack")
        self.stack.setMinimumSize(0, 0)
        self.stack.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        # 必须带选择器：裸写会级联到子孙控件的原生提示框，透明底的提示窗显示为黑块
        self.stack.setStyleSheet("#EndfieldWorkspaceStack { background: transparent; }")

        self._page_containers: dict[QWidget, QWidget] = {}
        self.stack.widgetRemoved.connect(self._page_removed)
        # 编号页的任务行贴在一起，由 EndfieldEntryNumbering 维护间距
        row_spacing = 12 if category_code == "DAILY" else 0
        for index, (name, icon, tab_widget) in enumerate(tabs, 1):
            for attr, spacing in (("vBoxLayout", 12), ("taskCardLayout", row_spacing)):
                layout = getattr(tab_widget, attr, None)
                if layout is not None:
                    layout.setSpacing(spacing)
            container = tab_widget
            key = tab_key(name, tab_widget)
            plain_page = key in ("截图方式", "关于")
            if plain_page:
                vlayout = getattr(tab_widget, "vBoxLayout", None)
                if isinstance(vlayout, QVBoxLayout):
                    vlayout.setContentsMargins(16, 16, 16, 20)
            if category_code != "DAILY" and not plain_page:
                banner = EndfieldSectionBanner(f"{index:02d}", name, english_title(key), tab_widget)
                native_layout: Any = getattr(tab_widget, "vBoxLayout", None)
                if isinstance(native_layout, QVBoxLayout):
                    native_layout.insertWidget(0, banner)
                    native_title = tab_widget.findChild(QLabel, "viewTitleLabel")
                    if native_title is not None and native_title.text() == name:
                        native_title.hide()
                else:
                    _normalize_wrapped_kit_page(tab_widget, name)
                    container = QWidget(self.stack)
                    content = QVBoxLayout(container)
                    content.setContentsMargins(16, 16, 16, 0)
                    content.setSpacing(12)
                    content.addWidget(banner)
                    content.addWidget(tab_widget, 1)
                    # stack 持有外层容器，内页销毁时让容器一起退出页签。
                    container._ef_destroy_bound = True
                    tab_widget.destroyed.connect(container.deleteLater)
            self.add_page(tab_widget, name, icon, container=container)
            if plain_page:
                remove_page_decorations(tab_widget)
            elif category_code != "DAILY":
                tab_widget._endfield_numbering = EndfieldEntryNumbering(tab_widget)

        self.main_layout.addWidget(self.stack, 1)

        self.tab_bar.tabChanged.connect(self._on_tab_index_changed)
        self._ensure_current_lazy_built()
        self.apply_theme_colors()
        with suppress(Exception):
            qconfig.themeChanged.connect(self.apply_theme_colors)

    def _on_tab_index_changed(self, index: int):
        self.stack.setCurrentIndex(index)
        self._ensure_current_lazy_built()

    def _ensure_current_lazy_built(self):
        idx = self.stack.currentIndex()
        if 0 <= idx < len(self.child_tabs):
            name, _icon, widget = self.child_tabs[idx]
            if hasattr(widget, "is_built") and callable(getattr(widget, "page", None)):
                built = widget.page()
                if isinstance(built, QWidget):
                    _normalize_wrapped_kit_page(built, name)

    def _action_button(
        self, icon: Any, text: str, name: str, *, primary: bool = False, signal: bool = False
    ) -> EndfieldActionButton:
        button = EndfieldActionButton(icon, ui_tr(text), self.header_bar, primary=primary, signal=signal)
        button.setObjectName(name)
        button.setIconSize(QSize(14, 14))
        button.setFont(ui_font(14, QFont.DemiBold))
        button.setFixedSize(max(132, button.sizeHint().width()), 36)
        self.action_row.addWidget(button, 0, Qt.AlignVCenter)
        return button

    # 页眉和导航底部的运行控制区共用下面三个操作，“启动成功”提示只由页眉发一次
    def run_task(self) -> Any:
        return self._run_task() if self._run_task is not None else None

    def start_run(self):
        task = self.run_task()
        # 执行器从暂停恢复时 ok 自己会提示“启动成功”；执行器已在运行时由页眉补这条提示
        self._announce_start = (
            task is not None
            and not getattr(task, "enabled", False)
            and not getattr(getattr(og, "executor", None), "paused", True)
        )
        self._primary_callback()

    def pause_run(self):
        task = self.run_task()
        if task is not None:
            task.pause()

    def stop_run(self):
        task = self.run_task()
        if task is not None:
            controller = getattr(getattr(og, "app", None), "start_controller", None)
            if (
                controller is not None
                and callable(getattr(controller, "is_task_pending", None))
                and controller.is_task_pending(task)
            ):
                if callable(getattr(controller, "cancel_task", None)):
                    controller.cancel_task(task)
                elif callable(getattr(controller, "cancel_pending_task", None)):
                    controller.cancel_pending_task()
            task.disable()
            task.unpause()

    def _sync_run_state(self, *_args):
        task = self.run_task()
        if task is None or self.primary_action_button is None:
            return
        state = run_state(task)
        enabled = state != "idle"
        self.primary_action_button.setText(ui_tr("继续") if state == "paused" else self._primary_text)
        self.primary_action_button.setVisible(state in ("idle", "paused"))
        if self.pause_action_button is not None:
            self.pause_action_button.setVisible(state == "running")
        if self.stop_action_button is not None:
            self.stop_action_button.setVisible(enabled)
        if self.run_status is not None:
            if enabled:
                self.run_status.set_state(state)
            self.run_status.setVisible(enabled)
        if enabled and self._announce_start:
            self._announce_start = False
            notify = getattr(self.window(), "show_notification", None)
            if notify is not None:
                notify(QCoreApplication.translate("MainWindow", "Start Success."), tray=False)

    def showEvent(self, event):
        super().showEvent(event)
        self._ensure_current_lazy_built()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if not hasattr(self, "tab_bar"):
            return
        required = self.tab_bar.sizeHint().width() + 2 * EndfieldWorkspaceHeader.INSET
        if self.action_row.count():
            required += self.action_row.sizeHint().width() + self.header_layout.spacing()
        compact = self.header_bar.width() < required
        direction = QBoxLayout.TopToBottom if compact else QBoxLayout.LeftToRight
        if self.header_layout.direction() != direction:
            self.header_layout.setDirection(direction)
            if self.action_row.count():
                self.header_layout.setAlignment(self.action_row, Qt.AlignRight if compact else Qt.AlignVCenter)

    def paintEvent(self, event):
        # 画布底色和等高线缓存成一张图，子控件重绘时直接贴图
        dark = is_dark_theme()
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), dark, ratio)
        if self._backdrop_key != key:
            backdrop = QPixmap(round(self.width() * ratio), round(self.height() * ratio))
            backdrop.setDevicePixelRatio(ratio)
            backdrop.fill(QColor(palette(dark)["canvas"]))
            painter = QPainter(backdrop)
            paint_contours(painter, self.width(), self.height(), dark)
            painter.end()
            self._backdrop, self._backdrop_key = backdrop, key
        painter = QPainter(self)
        painter.drawPixmap(0, 0, self._backdrop)
        painter.end()

    def apply_theme_colors(self, *_args):
        colors = palette(is_dark_theme())
        self.eyebrow_label.setStyleSheet(f"color: {colors['muted']};")
        self.title_label.setStyleSheet(f"color: {colors['text']};")
        for btn in self.tab_bar.buttons:
            btn.update()
        self.update()

    def add_page(self, widget: QWidget, title: str, icon=None, *, key=None, container=None):
        if self.has_child(widget):
            return
        container = widget if container is None else container
        self.child_tabs.append((title, icon, widget))
        self._page_containers[widget] = container
        self.tab_bar.add_tab(title, icon, key or tab_key(title, widget))
        self.stack.addWidget(container)

    def remove_page(self, widget: QWidget):
        container = self._page_containers.get(widget)
        if container is None:
            return
        if container is not widget:
            if getattr(container, "_ef_destroy_bound", False):
                container._ef_destroy_bound = False
                with suppress(Exception):
                    widget.destroyed.disconnect(container.deleteLater)
            lay = QWidget.layout(container)
            if lay is not None:
                lay.removeWidget(widget)
            widget.setParent(None)
        idx = self.stack.indexOf(container)
        stack_layout = self.stack.layout()
        if idx != -1 and stack_layout is not None:
            stack_layout.takeAt(idx)
        else:
            self.stack.removeWidget(container)
        if container is not widget:
            container.hide()
            container.deleteLater()
        if not isValid(widget):
            return
        current_container = self._page_containers.get(widget)
        if current_container is not None:
            if current_container is not widget or self.stack.currentWidget() is widget:
                widget.show()
        elif widget.parentWidget() is not self.stack:
            widget.hide()

    def _page_removed(self, index: int):
        # Qt 在显式移除或销毁 stack 页时都发出此信号，两个入口共用一次清理。
        _, _, widget = self.child_tabs.pop(index)
        del self._page_containers[widget]
        self.tab_bar.remove_tab(index, self.stack.currentIndex())

    def has_child(self, widget: QWidget) -> bool:
        return widget in self._page_containers

    def switch_to_child(self, widget: QWidget):
        idx = self.stack.indexOf(self._page_containers.get(widget, widget))
        if idx != -1:
            self.tab_bar.set_current_index(idx)

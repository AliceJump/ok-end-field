# pyright: reportMissingImports=false, reportConstantRedefinition=false
from __future__ import annotations

import importlib
import logging
import time
from collections.abc import Callable
from contextlib import suppress
from pathlib import Path
from types import MethodType
from typing import Any

from ok.ui.qt.common.style_sheet import StyleSheet as OkStyleSheet  # type: ignore
from PySide6.QtCore import QEvent, QObject, Qt, QTimer  # type: ignore
from PySide6.QtGui import QColor, QIcon, QPainter, QPalette, QPen, QPolygon  # type: ignore
from PySide6.QtWidgets import (  # type: ignore
    QApplication,
    QHBoxLayout,
    QLabel,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (  # type: ignore
    FluentIcon,
    NavigationItemPosition,
    Theme,
    qconfig,
    setThemeColor,
)
from qfluentwidgets.common.style_sheet import updateStyleSheet  # type: ignore
from shiboken6 import isValid  # type: ignore

from src.gui.EndfieldControls import install_control_paint
from src.gui.EndfieldEntryCards import (
    display_title,
    style_expand_header,
    style_panel_title,
    style_setting_header,
    update_task_status,
)
from src.gui.EndfieldNavigation import (
    EndfieldNavBrand,
    install_navigation_paint,
    style_kit_nav_item,
    style_kit_navigation,
    style_navigation_item,
)
from src.gui.EndfieldPrimitives import EndfieldTriStrip
from src.gui.EndfieldTheme import DARK, LIGHT, palette
from src.gui.EndfieldWindowLayout import install_window_size_button, patch_window_layout

_PATCH_INSTALLED = False
logger = logging.getLogger("ok.theme_patch")

ENDFIELD_ACCENT_DARK = DARK["accent"]
ENDFIELD_ACCENT_LIGHT = LIGHT["accent"]

_QSS_CACHE: dict[bool, str] = {}
_CARD_CLASS_CACHE: list[str] | None = None

# 勾选点对勾图标（QSS 无法绘制文字，用 SVG 资源标记“已勾选”状态）
_CHECK_TICK_PATH = Path(__file__).resolve().parent.parent / "gui" / "assets" / "check_tick.svg"

# 卡片面板配色 Token：非 QSS 路径（paintEvent 接管、控件级样式表覆写）共用同一套颜色
CARD_PANEL_TOKENS = {
    True: {"bg": DARK["panel"], "border": DARK["border"]},
    False: {"bg": LIGHT["panel"], "border": LIGHT["border"]},
}


def _widget_scope_override_qss(dark: bool) -> str:
    """控件级样式表尾部追加的终末地覆写规则（ok 自带 tab.qss 优先级高于应用级 QSS）。"""
    tokens = CARD_PANEL_TOKENS[dark]
    colors = palette(dark)
    expand_bg = colors["panel"]
    expand_border = colors["divider"]
    text_main = colors["text"]
    text_sub = colors["muted"]
    accent, accent_ink = colors["accent"], colors["on_accent"]
    signal, on_signal = colors["signal"], colors["on_signal"]
    # 字体颜色取按钮底色相对颜色
    status_ink = colors["on_go"] if dark else text_main
    return f"""
Card, EmptyCard {{
    background: transparent !important;
}}

Card > #card, EmptyCard > #card {{
    background-color: {tokens["bg"]} !important;
    border: 1px solid {tokens["border"]} !important;
    border-radius: 0px !important;
}}

/* 卡片页眉与展开容器自身不画底色，让父卡片自绘的面板填充透上来 */
QScrollArea,
QScrollArea > QWidget#qt_scrollarea_viewport,
QAbstractScrollArea > QWidget#qt_scrollarea_viewport,
QScrollArea > QWidget > QWidget#scrollContents,
QWidget#scrollContents {{
    background: transparent !important;
    background-color: transparent !important;
    border: none !important;
}}

HeaderSettingCard, ExpandSettingCard, ConfigCard QWidget#headerView {{
    background: transparent !important;
    border: none !important;
}}

/* 设置卡的面板由 paintEvent 自绘；QSS 边框只会让内容内缩 1px，与可展开卡的页眉错位 */
SettingCard {{ border: none !important; }}

#configContentFrame, #scrollWidget > #view {{
    background-color: {expand_bg} !important;
    border: none !important;
    border-radius: 0px !important;
}}

#drawerConfigForm {{
    background-color: {expand_bg}; border: 1px solid {tokens["border"]};
    border-radius: 0px;
}}

#configRow {{
    background-color: transparent !important;
    border-top: 1px solid {expand_border} !important;
    border-bottom: none !important;
}}
#configRow[configFirst=true] {{ border-top: none !important; }}

#sourceWidget {{
    background-color: {tokens["bg"]} !important;
    border-radius: 0px !important;
}}

QLabel#viewTitleLabel, TitleLabel {{ color: {text_main} !important; font-size: 20px; font-weight: 600; }}
QLabel#titleLabel {{ color: {text_main} !important; font-size: 14px; font-weight: 500; }}
SettingCard QLabel#titleLabel, HeaderSettingCard QLabel#titleLabel {{
    font-size: 14px; font-weight: 600;
}}
#EndfieldPanelHeader {{
    background: {tokens["bg"]}; border: 1px solid {tokens["border"]};
}}
QLabel#combatSource, QLabel#accountHint {{
    color: {text_main}; background: {expand_bg};
    border: 1px solid {text_main}; border-left: 6px solid {signal};
    padding: 10px 12px; margin: 0px;
}}
#configRow[configGroup=true] {{ background-color: transparent !important; }}
#configRow[subConfig=true] {{ border-top: none !important; border-left: none; }}
#configRow QLabel#titleLabel[configGroup=true] {{ font-size: 14px; font-weight: 500; }}
QLabel#contentLabel {{ color: {text_sub} !important; font-size: 12px; font-weight: 400; }}
QLabel#optionText {{ color: {text_main}; font-size: 14px; font-weight: 400; }}
QLabel#workspaceEyebrow, QLabel#bannerCode, QLabel#drawerEyebrow, QLabel#checkpointIdx {{
    font-family: 'Saira';
}}
QLabel#workspaceEyebrow, QLabel#bannerCode, QLabel#drawerEyebrow {{
    color: {text_sub}; font-size: 11px; font-weight: 600;
}}
/* 实时任务状态条：修复白底白字按钮 */
StatusBar QLabel#titleLabel {{
    color: {status_ink} !important;
}}
PushButton, PrimaryPushButton, ToolButton, ComboBox, LineEdit, SpinBox, DoubleSpinBox {{
    border-radius: 0px;
}}
PushButton, ToolButton {{
    background-color: {colors["chip"]}; color: {text_main}; border: none;
}}
PrimaryPushButton, PrimaryToolButton {{
    background-color: {colors["go"]}; color: {colors["on_go"]}; border: none; border-radius: 0px;
}}
PushButton:hover, ToolButton:hover, PrimaryPushButton:hover, PrimaryToolButton:hover {{
    background-color: {signal}; color: {on_signal}; border: none;
}}
PushButton:pressed, ToolButton:pressed, PrimaryPushButton:pressed, PrimaryToolButton:pressed {{
    background-color: {colors["primary_pressed"]}; color: {on_signal};
}}
PrimaryPushButton:disabled, PrimaryToolButton:disabled, PushButton:disabled, ToolButton:disabled {{
    background-color: {colors["disabled_bg"]}; color: {colors["disabled_text"]}; border: none;
}}
TransparentPushButton, TransparentToolButton, HyperlinkButton {{ background-color: transparent; border: none; }}
ComboBox, LineEdit, TextEdit, PlainTextEdit, SpinBox, DoubleSpinBox {{
    background-color: {colors["input"]}; color: {text_main};
    border: 1px solid {colors["border_hover"]}; border-radius: 0px;
    selection-background-color: {accent}; selection-color: {accent_ink};
}}
ComboBox:hover, LineEdit:hover, TextEdit:hover, PlainTextEdit:hover, SpinBox:hover, DoubleSpinBox:hover {{
    border: 1px solid {text_main};
}}
ComboBox:focus, LineEdit:focus, TextEdit:focus, PlainTextEdit:focus, SpinBox:focus, DoubleSpinBox:focus {{
    border: 1px solid {accent};
}}
ComboBox:disabled, LineEdit:disabled, TextEdit:disabled, PlainTextEdit:disabled, SpinBox:disabled, DoubleSpinBox:disabled {{
    color: {colors["disabled_text"]}; background-color: {colors["disabled_bg"]}; border: 1px solid {tokens["border"]};
}}
CheckBox::indicator {{ border-radius: 0px; }}
QWidget#combatSettingsHeader {{ background: transparent; }}
"""


def _kit_endfield_override_qss(dark: bool) -> str:
    """Append Endfield 0px sharp-corner and signal-yellow overrides to ok-script 3.x kit QSS."""
    c = palette(dark)
    _tick_svg = _CHECK_TICK_PATH if dark else _CHECK_TICK_PATH.with_name("check_tick_inverse.svg")
    check_tick_url = _tick_svg.as_posix()
    return f"""
/* ENDFIELD-KIT-OVERRIDE */
KitWindow, QWidget#kitRoot {{
    background: {c["canvas"]};
}}
QScrollArea,
QScrollArea > QWidget#qt_scrollarea_viewport,
QAbstractScrollArea > QWidget#qt_scrollarea_viewport,
QScrollArea > QWidget > QWidget#scrollContents,
QWidget#scrollContents {{
    background: transparent;
    background-color: transparent;
    border: none;
}}
QWidget#kitTitleBar {{
    background: {c["navigation"]};
    border-bottom: 1px solid {c["divider"]};
}}
QLabel#titleBadge {{
    color: {c["muted"]};
    background: {c["chip"]};
    border: 1px solid {c["border"]};
    border-radius: 0px;
    padding: 0 7px;
}}
QWidget#kitSidebar {{
    background: {c["navigation"]};
    border-right: 1px solid {c["border"]};
}}
RunBar {{
    background: {c["navigation"]};
    border: 0;
    border-bottom: 1px solid {c["divider"]};
}}
ConnectionPill {{
    background: transparent;
    border: 1px solid transparent;
    border-radius: 0px;
}}
ConnectionPill:hover {{
    background: {c["hover"]};
    border-color: {c["border_hover"]};
}}
ConnectionPill[open="true"] {{
    background: {c["hover"]};
    border-color: {c["text"]};
}}
Popover, DialogPanel, Toast, QFrame#loadingPanel {{
    background: {c["panel"]};
    border: 1px solid {c["border"]};
    border-radius: 0px;
}}
Card, Card[look="inset"], QFrame#templateCard, QPlainTextEdit#logView, QAbstractItemView {{
    background: {c["panel"]};
    border: 1px solid {c["border"]};
    border-radius: 0px;
}}
Card:hover {{
    border-color: {c["border_hover"]};
}}
OptionCard {{
    background: {c["panel"]};
    border: 1px solid {c["border"]};
    border-radius: 0px;
}}
OptionCard:hover {{
    background: {c["row_hover"]};
    border-color: {c["border_hover"]};
}}
OptionCard[selected="true"] {{
    background: {c["hover"]};
    border: 1px solid {c["text"]};
}}
/* Button 由 EndfieldControls.install_kit_button_paint 自绘切角与信号黄擦入 */
Button,
Button:hover,
Button:pressed,
Button:disabled,
Button:checked,
Button[variant="primary"],
Button[variant="primary"]:hover,
Button[variant="primary"]:pressed,
Button[variant="primary"]:disabled,
Button[variant="tonal"],
Button[variant="tonal"]:hover,
Button[variant="tonal"]:pressed,
Button[variant="tonal"]:disabled,
Button[variant="subtle"],
Button[variant="subtle"]:hover,
Button[variant="subtle"]:pressed,
Button[variant="danger"],
Button[variant="danger"]:hover {{
    background: transparent;
    border: none;
    border-radius: 0px;
}}
TabStrip {{
    background: {c["panel"]};
    border: 1px solid {c["border"]};
    border-radius: 0px;
}}
TabStrip[look="underline"] {{
    background: transparent;
    border: 0;
    border-bottom: 1px solid {c["divider"]};
    border-radius: 0px;
}}
TabItem, Pill, AnchorItem, TaskRow, QLabel[role="chip"], QLabel[role="kbd"], QFrame#noticeBanner, QLabel#errorBanner, QLabel#taskTile {{
    border-radius: 0px;
}}
TabItem[look="pill"] QLabel#tabText[selected="true"] {{
    color: {c["on_signal"]};
    font-weight: 700;
}}
QLineEdit, QAbstractSpinBox, QTextEdit, QPlainTextEdit, NumberBox, QComboBox {{
    background: {c["input"]};
    color: {c["text"]};
    border: 1px solid {c["border_hover"]};
    border-radius: 0px;
    selection-background-color: {c["accent"]};
    selection-color: {c["on_accent"]};
}}
QLineEdit:focus, QAbstractSpinBox:focus, QTextEdit:focus, QPlainTextEdit:focus, QComboBox:focus, QComboBox:on {{
    border-color: {c["accent"]};
}}
NumberBox Button#numberMinus, NumberBox Button#numberPlus {{
    border-radius: 0px;
}}
QComboBox QAbstractItemView, QListView#comboPopupList, QMenu, QToolTip {{
    background: {c["panel"]};
    border: 1px solid {c["border_hover"]};
    border-radius: 0px;
}}
QComboBox QAbstractItemView::item, QListView#comboPopupList::item, QMenu::item, QListWidget#shotList::item, QListWidget#featureList::item, QTreeWidget#templateTree::item {{
    border-radius: 0px;
}}
QCheckBox::indicator {{
    border-radius: 0px;
    border: 1px solid {c["border_hover"]};
    background: {c["input"]};
}}
QCheckBox::indicator:checked {{
    background: {c["accent"]};
    border-color: {c["accent"]};
    image: url("{check_tick_url}");
}}
QRadioButton::indicator {{
    width: 16px;
    height: 16px;
    border-radius: 0px;
    border: 1px solid {c["border_hover"]};
    background: {c["input"]};
}}
QRadioButton::indicator:hover {{
    border-color: {c["accent"]};
}}
QRadioButton::indicator:checked {{
    width: 8px;
    height: 8px;
    border-radius: 0px;
    border: 4px solid {c["accent"]};
    background: {c["signal"]};
}}
QScrollBar::handle:vertical, QScrollBar::handle:horizontal, QProgressBar, QProgressBar::chunk {{
    border-radius: 0px;
}}
"""


def _card_class_names() -> list[str]:
    """收集所有需套用终末地面板样式的卡片类名（QSS 类型选择器只匹配确切类名，不含子类）。"""
    global _CARD_CLASS_CACHE
    if _CARD_CLASS_CACHE is not None:
        return _CARD_CLASS_CACHE

    names: set[str] = {
        "Card",
        "CardWidget",
        "SettingCard",
        "HeaderSettingCard",
        "SimpleCardWidget",
        "ElevatedCardWidget",
        "HeaderCardWidget",
        "ExpandSettingCard",
        "ConfigCard",
        "TaskCard",
        "GlobalConfigCard",
    }
    try:
        from qfluentwidgets import CardWidget, SettingCard  # type: ignore

        pending = [SettingCard, CardWidget]
        while pending:
            cls = pending.pop()
            name = getattr(cls, "__name__", "")
            if name and name not in names:
                names.add(name)
            pending.extend(cls.__subclasses__())
    except Exception as exc:
        logger.debug("Failed to enumerate card classes: %s", exc)

    _CARD_CLASS_CACHE = sorted(names)
    return _CARD_CLASS_CACHE


# 终末地样式下发的目标窗口（窗口级 QSS 比应用级快约 10 倍）
_ENDFIELD_WINDOWS: list[Any] = []
# 主题切换起点时间戳（毫秒计时器），用于统计整条切换链耗时
_theme_switch_start: float = 0.0


def _mark_theme_switch_start(*_args: Any) -> None:
    """记录主题切换起点，供 themeChangedFinished 统计总耗时。"""
    global _theme_switch_start
    _theme_switch_start = time.perf_counter()


def generate_endfield_qss(dark: bool = True) -> str:
    """Build paper/ink surfaces; signal yellow only fills hovered or current controls."""
    # 深色主题勾选框是浅墨底，用黑勾；浅色主题是深墨底，用白勾
    _tick_svg = _CHECK_TICK_PATH if dark else _CHECK_TICK_PATH.with_name("check_tick_inverse.svg")
    check_tick_url = _tick_svg.as_posix()
    c = palette(dark)
    bg_canvas, bg_nav, nav_border = c["canvas"], c["navigation"], c["border"]
    card_bg, card_border, card_hover_border, card_hover_bg = c["panel"], c["border"], c["border_hover"], c["hover"]
    expand_view_bg, expand_view_border = c["panel"], c["divider"]
    text_main, text_sub = c["text"], c["muted"]
    primary_btn_bg, primary_btn_fg = c["go"], c["on_go"]
    signal, on_signal, pressed_bg = c["signal"], c["on_signal"], c["primary_pressed"]
    switch_on_bg, switch_on_fg = c["accent"], c["on_accent"]
    btn_normal_bg, btn_normal_fg = c["chip"], c["text"]
    input_bg, input_border, input_fg, input_focus_border = c["input"], c["border_hover"], c["text"], c["accent"]
    scrollbar_handle, scrollbar_handle_hover = c["border"], c["border_hover"]
    chk_card_border, chk_card_hover_border, chk_idx_color = c["border_hover"], c["text"], c["muted"]
    drawer_bg, drawer_header_bg, drawer_border = c["panel"], c["canvas"], c["border"]
    banner_bg, banner_title_fg = c["panel"], c["text"]
    section_title_fg = c["text"]

    card_classes = _card_class_names()
    card_selector = ",\n".join([*card_classes, "#card", "#configContentFrame", "EmptyCard > #card"])
    card_hover_selector = ",\n".join(f"{name}:hover" for name in card_classes) + (
        ",\n#card:hover, #configContentFrame:hover"
    )

    return (
        f"""
/* ============================================================
   ENDFIELD TACTICAL UI - DUAL THEME QSS ({"DARK" if dark else "LIGHT"})
   ============================================================ */

/* 1. 全局基础字体与直角重置 (避免裸配 QWidget 造成全树级联卡顿) */
QLabel, QAbstractButton, QLineEdit, QComboBox, QPlainTextEdit, QTextEdit, QSpinBox, QDoubleSpinBox {{
    font-family: 'Segoe UI', 'Microsoft YaHei UI', sans-serif;
    color: {text_main};
    outline: none;
}}

/* 2. 顶级主窗口背景；工作区自绘画布与等高线，Tab 与 #view 保持透明 */
FluentWindow,
KitWindow,
#kitContentLayer,
#stackedWidget,
#mainView,
ToolBar,
RoundCornerContainer {{
    background-color: {bg_canvas} !important;
    border: none !important;
    border-radius: 0px !important;
}}

/* 2.1 滚动容器与 scrollContents 透明：ExpandSettingCard / TaskCard 本身是 QScrollArea，
   Tab / AboutTab 的内容区是 #scrollContents，透明后露出底部深浅等高线画布 */
QScrollArea,
QScrollArea > QWidget#qt_scrollarea_viewport,
QAbstractScrollArea > QWidget#qt_scrollarea_viewport,
QScrollArea > QWidget > QWidget#scrollContents,
QWidget#scrollContents {{
    background: transparent !important;
    background-color: transparent !important;
    border: none !important;
    border-radius: 0px !important;
}}

/* 2.2 配置行分隔线（ok 的 LabelAndWidget 行是普通 QWidget，不经过 qfluentwidgets 样式管线） */
#configRow {{
    background-color: transparent !important;
    border-bottom: 1px solid {card_border} !important;
}}

/* 3. 导航侧边栏 (NavigationPanel)；导航项由 EndfieldNavigation 自绘 */
NavigationInterface, NavigationPanel, #kitSidebar {{
    background-color: {bg_nav} !important;
    border-right: 1px solid {nav_border} !important;
}}

/* 4. 核心任务卡片、配置卡片与展开面板 (TaskCard, ConfigCard, ExpandSettingCard) */
{card_selector} {{
    background-color: {card_bg} !important;
    border: 1px solid {card_border} !important;
    border-radius: 0px !important;
}}

{card_hover_selector} {{
    border: 1px solid {card_hover_border} !important;
    background-color: {card_hover_bg} !important;
}}

/* 展开卡片的内部配置内容区域 (内凹底色 + 1px 顶分割线) */
ExpandSettingCard #view,
ExpandSettingCard QScrollArea,
#configContentFrame {{
    background-color: {expand_view_bg} !important;
    border-top: 1px solid {expand_view_border} !important;
    border-radius: 0px !important;
}}

/* 5. 主操作按钮 (PrimaryPushButton)：墨底；悬停与按下换成信号黄 */
PrimaryPushButton,
PrimaryToolButton,
#startBtn,
#primaryButton {{
    background-color: {primary_btn_bg} !important;
    color: {primary_btn_fg} !important;
    border: none !important;
    border-radius: 0px !important;
    font-weight: 700 !important;
    font-size: 13px;
    padding: 6px 22px 6px 14px;
}}

/* 6. 普通操作按钮 (PushButton)：浅灰块，无描边 */
PushButton,
ToolButton {{
    background-color: {btn_normal_bg} !important;
    color: {btn_normal_fg} !important;
    border: none !important;
    border-radius: 0px !important;
    font-weight: 600;
    font-size: 12px;
    padding: 5px 18px 5px 12px;
}}

TransparentPushButton,
HyperlinkButton {{
    background-color: transparent !important;
    border: none !important;
    border-radius: 0px !important;
}}

PushButton:hover,
ToolButton:hover,
PrimaryPushButton:hover,
PrimaryToolButton:hover,
#startBtn:hover,
#primaryButton:hover {{
    background-color: {signal} !important;
    color: {on_signal} !important;
}}

PushButton:pressed,
ToolButton:pressed,
PrimaryPushButton:pressed,
PrimaryToolButton:pressed,
#startBtn:pressed,
#primaryButton:pressed {{
    background-color: {pressed_bg} !important;
    color: {on_signal} !important;
}}

/* 7. Native Indicator painting is installed by EndfieldControls. */
SwitchButton {{
    qproperty-spacing: 10;
}}

/* 8. 文本标签、标题与说明 */
QLabel {{
    font-family: 'Segoe UI', 'Microsoft YaHei UI', sans-serif;
    color: {text_main};
}}

QLabel#titleLabel {{
    color: {text_main} !important;
    font-size: 14px;
    font-weight: 500;
}}

TitleLabel, LargeTitleLabel {{
    color: {text_main} !important;
    font-size: 20px;
    font-weight: 600;
}}

QLabel#contentLabel, CaptionLabel {{
    color: {text_sub} !important;
    font-size: 12px;
    font-weight: 400;
}}

SubtitleLabel {{ font-size: 18px; font-weight: 600; color: {text_main}; }}
QLabel[role="display"] {{ font-size: 24px; font-weight: 700; color: {text_main}; }}
QLabel[role="title"] {{ font-size: 20px; font-weight: 700; color: {text_main}; }}
QLabel[role="subtitle"] {{ font-size: 15px; font-weight: 600; color: {text_main}; }}
QLabel[role="strong"] {{ font-weight: 600; color: {text_main}; }}
QLabel[role="secondary"] {{ color: {text_sub}; font-size: 12.5px; }}
QLabel[role="caption"] {{ color: {text_sub}; font-size: 12px; }}
QLabel[role="section"] {{ color: {text_sub}; font-size: 11.5px; font-weight: 600; letter-spacing: 0.6px; }}
QLabel[role="mono"] {{ font-family: "Cascadia Mono", Consolas, monospace; font-size: 12px; }}
QLabel[role="chip"] {{
    font-size: 11.5px; color: {text_sub}; background: {c["chip"]};
    border: 1px solid {c["border_hover"]}; border-radius: 0px; padding: 1px 8px;
}}

/* 9. 输入框、下拉选择框 (LineEdit, ComboBox) */
LineEdit,
TextEdit,
PlainTextEdit,
ComboBox,
SpinBox,
DoubleSpinBox {{
    background-color: {input_bg} !important;
    border: 1px solid {input_border} !important;
    border-radius: 0px !important;
    color: {input_fg} !important;
    padding: 4px 8px;
    selection-background-color: {switch_on_bg};
    selection-color: {switch_on_fg};
}}

LineEdit:focus,
TextEdit:focus,
PlainTextEdit:focus,
ComboBox:focus,
SpinBox:focus {{
    border: 1px solid {input_focus_border} !important;
}}

/* 10. 滚动条 (QScrollBar) */
QScrollBar:vertical {{
    width: 6px;
    background: transparent;
    margin: 0px;
}}

QScrollBar::handle:vertical {{
    background: {scrollbar_handle};
    min-height: 24px;
    border-radius: 0px;
}}

QScrollBar::handle:vertical:hover {{
    background: {scrollbar_handle_hover};
}}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {{
    height: 0px;
}}

QScrollBar:horizontal {{
    height: 6px;
    background: transparent;
}}

QScrollBar::handle:horizontal {{
    background: {scrollbar_handle};
    min-width: 24px;
    border-radius: 0px;
}}

QScrollBar::handle:horizontal:hover {{
    background: {scrollbar_handle_hover};
}}

/* 11. 检查点卡片组件 (EndfieldCheckpointCard)
   底色与描边由控件 paintEvent 自绘（描边内缩 1px，避免被父容器裁掉右边框） */

#EndfieldCheckpointCard QLabel#checkpointIdx {{
    color: {chk_idx_color} !important;
    font-weight: 800;
}}

#EndfieldCheckpointCard QLabel#checkpointName {{
    color: {text_main} !important;
    font-weight: 700;
}}

#EndfieldCheckpointCard QLabel#checkpointTime {{
    color: {text_sub} !important;
}}

#EndfieldCheckpointCard QCheckBox {{
    spacing: 5px;
}}

#EndfieldCheckpointCard QCheckBox::indicator {{
    width: 16px;
    height: 16px;
    border: 1px solid {chk_card_border};
    background: {input_bg};
}}

#EndfieldCheckpointCard QCheckBox::indicator:hover {{
    border: 1px solid {chk_card_hover_border};
}}

#EndfieldCheckpointCard QCheckBox::indicator:checked {{
    background-color: {switch_on_bg};
    border: 1px solid {switch_on_bg};
    image: url("{check_tick_url}");
}}

#EndfieldCheckpointCard QCheckBox::indicator:disabled {{
    background-color: {c["disabled_bg"]};
    border: 1px solid {card_border};
}}
#EndfieldCheckpointCard QCheckBox::indicator:checked:disabled {{
    background-color: {c["disabled_text"]};
    border: 1px solid {c["disabled_text"]};
}}

/* 12. 分区横幅：独立时是带墨色页签的面板，在日常面板里是压一条墨线的标题行 */
#compositeBanner {{
    background-color: {banner_bg} !important;
    border: 1px solid {card_border};
}}

#EndfieldSectionMatrix #compositeBanner {{
    background-color: transparent !important;
    border: none;
    border-bottom: 1px solid {text_main};
}}

#compositeBanner QLabel#bannerTitle {{
    color: {banner_title_fg} !important;
    font-weight: 800;
}}

#compositeBanner QLabel#bannerDesc {{
    color: {text_sub} !important;
}}

QLabel#sectionTitle {{
    color: {section_title_fg} !important;
    font-weight: 700;
    letter-spacing: 0.5px;
}}

/* 13. 战术抽屉 (EndfieldTacticalDrawer) 全局高速样式 */
#EndfieldTacticalDrawer {{
    background-color: {drawer_bg} !important;
    border-left: 1px solid {drawer_border} !important;
}}

#EndfieldTacticalDrawer #drawerHeader {{
    background-color: {drawer_header_bg} !important;
    border-bottom: 1px solid {drawer_border} !important;
}}

#EndfieldTacticalDrawer #drawerFooter {{
    background-color: {drawer_header_bg} !important;
    border-top: 1px solid {drawer_border} !important;
}}

#EndfieldTacticalDrawer QScrollArea,
#EndfieldTacticalDrawer #drawerScrollWidget {{
    background-color: {drawer_bg} !important;
    border: none !important;
}}
"""
        + _widget_scope_override_qss(dark)
        + _kit_endfield_override_qss(dark)
    )


# 顶栏页签命名与顺序（与 reorganize_tasks_architecture 写入的 group_name 严格一致）
ENDFIELD_DAILY_TAB_ORDER = ("帝江号", "战斗", "奖励", "其他")
ENDFIELD_COMBAT_TAB_ORDER = ("大世界", "自动战斗", "副本", "收尾")
ENDFIELD_AUTOMATION_TAB_KEYS = ("计划任务", "脚本", "模板")
ENDFIELD_DEVELOPER_TAB_KEYS = ("诊断", "日志", "调试", "运行代码", "工具与调试")

# 原生页签与 ok-ef 自己的自动战斗页的键取简体中文页签名，与界面语言无关；TAB_CODES、ENGLISH_TITLES 和上面的分栏都按它登记。
# ok 的 GlobalConfigTab 只承载通知；src 里同名的全局配置页是 CustomTab，不查这张表。
NATIVE_TAB_KEYS = {
    "EndfieldCombatTab": "自动战斗",
    "StartTab": "截图方式",
    "TriggerTaskTab": "大世界",
    "OneTimeTaskTab": "任务",
    "DiagnosisPage": "诊断",
    "LogPage": "日志",
    "DebugTab": "调试",
    "RunCodeTab": "运行代码",
    "EditTaskTab": "脚本",
    "TemplateTab": "模板",
    "ScheduleTaskTab": "计划任务",
    "GlobalConfigTab": "通知",
    "SettingTab": "设置",
    "SettingsPage": "设置",
    "AboutTab": "关于",
    "PluginTab": "插件",
    "ChildSessionTab": "子会话",
}


def endfield_tab_key(widget: Any, text: str) -> str:
    """按页面身份取页签键：任务分组用组名，自定义页签用未翻译的源名，原生页签按类名查表。"""
    from ok.ui.qt.widget.CustomTab import CustomTab  # type: ignore

    explicit_key = getattr(widget, "_endfield_native_key", None)
    if explicit_key:
        return explicit_key
    group_name = getattr(widget, "group_name", None)
    if group_name:
        return group_name
    if isinstance(widget, CustomTab):
        return widget.name
    factory = getattr(widget, "_factory", None)
    if callable(factory):
        fname = getattr(factory, "__name__", "")
        if fname == "template_tab":
            return "模板"
        if fname == "settings_page":
            return "设置"
        if fname == "global_config_tab":
            return "通知"
    return NATIVE_TAB_KEYS.get(type(widget).__name__, text)


def route_endfield_tabs(
    pending_tabs: list[dict[str, Any]], tr: Callable[[str], str]
) -> dict[str, list[tuple[str, Any, Any]]]:
    """按页签键分组、排序；页签文字跟随界面语言。"""
    routed: dict[str, list[tuple[str, str, Any, Any]]] = {
        "ENVIRONMENT": [],
        "DAILY": [],
        "COMBAT": [],
        "AUTOMATION": [],
        "DEVELOPER": [],
        "PLUGINS": [],
    }
    for item in pending_tabs:
        widget, label = item["widget"], item["text"]
        key = endfield_tab_key(widget, label)
        # 触发任务页签叫「大世界」；业务与战斗的「收尾」组显示为「其他」，归类仍按组名，免得与日常的「其他」合并
        shown_key = "其他" if key == "收尾" else key
        if key in ("大世界", "收尾", "插件"):
            label = tr(shown_key)
        widget.endfield_tab_key = shown_key
        if key in ENDFIELD_DEVELOPER_TAB_KEYS:
            code = "DEVELOPER"
        elif key in ENDFIELD_AUTOMATION_TAB_KEYS:
            code = "AUTOMATION"
        elif key == "插件":
            code = "PLUGINS"
        # 日常一条龙四大分栏（与 EndfieldSectionMatrix.SECTION_META 一致）
        elif key in ENDFIELD_DAILY_TAB_ORDER:
            code = "DAILY"
        elif key in ENDFIELD_COMBAT_TAB_ORDER:
            code = "COMBAT"
        # 其余归为系统与环境 (截图方式, 全局配置, 账号配置, 任务, 测试, 通知, 设置, 关于)
        else:
            code = "ENVIRONMENT"
        routed[code].append((key, label, item["icon"], widget))
    routed["DAILY"].sort(key=lambda entry: ENDFIELD_DAILY_TAB_ORDER.index(entry[0]))
    routed["COMBAT"].sort(key=lambda entry: ENDFIELD_COMBAT_TAB_ORDER.index(entry[0]))
    return {code: [(label, icon, widget) for _, label, icon, widget in entries] for code, entries in routed.items()}


def reorganize_tasks_architecture(executor: Any) -> None:
    """按类名改写任务的 group_name，决定任务落在哪个工作区页签。

    1. 日常一条龙：清单内的子任务分到帝江号、战斗、奖励、其他四个分栏。
    2. 业务与战斗：副本类任务归「副本」；DailyTask 与清单外的独立任务归「收尾」，页签显示为「其他」。
    """
    if not executor or not hasattr(executor, "onetime_tasks"):
        return

    TASK_GROUP_MAPPING = {
        # 1. 业务与战斗（核心副本与周本演练）
        "BattleTask": "副本",
        "YingTuoTask": "副本",
        "WarEchoTask": "副本",
        "DemoDrawTask": "副本",
        "BaiQuArenaTask": "副本",
        "AutoCombatTask": "副本",
        # 启动一次游戏：原属旧「日常任务」页，随日常任务汇总页一起归入业务与战斗的「收尾」
        "TestStartGame": "收尾",
        # 2. 日常一条龙：四大分区流水线；DailyTask 自身的卡片不再展示（职能由一条龙接管）
        "DailyTask": "收尾",
        "BoatHarvestTask": "帝江号",
        "BoatOrganizeTask": "帝江号",
        "LiaisonGiftTask": "帝江号",
        "MailTask": "其他",
        "MatrixCleanTask": "其他",
        "DeliverySendTask": "其他",
        "RegionalBuildTask": "其他",
        "EnvironmentMonitoringPhotoTask": "其他",
        "CraftWeaponTask": "其他",
        "WeaponUpgradeTask": "其他",
        "LevelUpOperatorTask": "其他",
        "WarehouseTransferTask": "收尾",
        # 清理基质的独立单次运行入口：与一条龙勾选行分属两个页签
        "MatrixCleanOnceTask": "收尾",
        "CreditCollectTask": "其他",
        "CreditShopTask": "其他",
        # 独立「自动送货」不在一条龙清单内（清单里的自动送货由 DailyDeliveryTask 执行）
        "DeliveryTask": "收尾",
        # 接取委托 / 仓库物品转移同样不在清单内，留在「收尾」作为独立任务
        "TakeDeliveryTask": "收尾",
        "DailyBattleTask": "战斗",
        "DemoBattleTask": "战斗",
        "DailyYingTuoTask": "战斗",
        "DailyWarEchoTask": "战斗",
        "ActivityRewardTask": "奖励",
        "DailyRewardTask": "奖励",
        # 农牧领取按一条龙执行顺序排在自动送货之前，行序见 _endfield_refresh_ui 的 roster 排序
        "FarmRelatedTask": "其他",
        "HomePointTask": "其他",
        # 清单里的「自动送货」由日常自动送货执行，随其它物流任务同栏
        "DailyDeliveryTask": "其他",
    }

    for task in executor.onetime_tasks:
        cls_name = task.__class__.__name__
        if cls_name in TASK_GROUP_MAPPING:
            task.group_name = TASK_GROUP_MAPPING[cls_name]
            logger.debug(
                "Reassigned task %s (%s) to group: %s",
                getattr(task, "name", cls_name),
                cls_name,
                task.group_name,
            )


def _prune_endfield_windows() -> list[Any]:
    alive = [w for w in _ENDFIELD_WINDOWS if w is not None and isValid(w)]
    _ENDFIELD_WINDOWS[:] = alive
    return alive


def register_endfield_window(window: Any) -> None:
    """登记需要套用终末地样式的主窗口。"""
    alive = _prune_endfield_windows()
    if window not in alive:
        _ENDFIELD_WINDOWS.append(window)


ENDFIELD_MIN_EXPAND_WIDTH = 1008


def _resolve_is_dark(theme: Any = None) -> bool:
    if theme == Theme.DARK:
        return True
    if theme == Theme.LIGHT:
        return False
    return qconfig.theme == Theme.DARK


def update_application_theme_qss(theme: Theme | None = None) -> None:
    """动态编译并注入当前深浅主题的 QSS，编译结果按主题缓存，切换时零编译。"""
    started = time.perf_counter()
    try:
        app_inst = QApplication.instance()
        if not app_inst:
            return

        is_dark = _resolve_is_dark(theme)
        qss = _qss_for_theme(is_dark)
        targets = _prune_endfield_windows()
        applied_count = 0
        if targets:
            for target in targets:
                with suppress(RuntimeError):
                    if getattr(target, "_endfield_applied_dark", None) == is_dark and target.styleSheet() == qss:
                        continue
                    target.setStyleSheet(qss)
                    target._endfield_applied_dark = is_dark
                    applied_count += 1
        elif getattr(app_inst, "_endfield_applied_dark", None) != is_dark or app_inst.styleSheet() != qss:
            app_inst.setStyleSheet(qss)
            app_inst._endfield_applied_dark = is_dark
            applied_count += 1
        if applied_count:
            logger.info(
                "Endfield theme QSS applied to %d window(s): %s in %.1f ms",
                applied_count,
                "DARK" if is_dark else "LIGHT",
                (time.perf_counter() - started) * 1000,
            )
    except Exception as exc:
        logger.warning("Failed to apply theme QSS: %s", exc)


def _qss_for_theme(dark: bool) -> str:
    """按主题缓存编译好的 QSS，避免每次切换重复拼接上千行字符串。"""
    cached = _QSS_CACHE.get(dark)
    if cached is None:
        cached = generate_endfield_qss(dark=dark)
        _QSS_CACHE[dark] = cached
    return cached


def _kit_token_mapping(tokens: dict[str, str]) -> dict[str, str]:
    return {
        "window": tokens["canvas"],
        "sidebar": tokens["navigation"],
        "surface": tokens["panel"],
        "surface_alt": tokens["panel"],
        "control": tokens["input"],
        "control_hover": tokens["hover"],
        "control_pressed": tokens["chip"],
        "border": tokens["border"],
        "border_strong": tokens["border_hover"],
        "separator": tokens["divider"],
        "text": tokens["text"],
        "text_secondary": tokens["muted"],
        "text_tertiary": tokens["muted"],
        "text_disabled": tokens["disabled_text"],
        "switch_off": tokens["muted"],
        "danger": tokens["danger"],
    }


def _apply_kit_theme_tokens(kit_theme_mod: Any, kit_window_mod: Any) -> None:
    kit_theme_mod.DARK_TOKENS.update(_kit_token_mapping(DARK))
    kit_theme_mod.LIGHT_TOKENS.update(_kit_token_mapping(LIGHT))
    with suppress(Exception):
        kit_window_mod.ContentLayer.RADIUS = 0


def _sync_kit_theme_state(kit_theme: Any, target_mode: Any, dark: bool, backdrop_none: Any) -> None:
    target_accent = QColor(ENDFIELD_ACCENT_DARK if dark else ENDFIELD_ACCENT_LIGHT)
    roots_sig = tuple(id(r()) for r in kit_theme._live_roots() if r() is not None)
    state = (target_mode, bool(dark), target_accent.rgba(), roots_sig)
    kit_theme._backdrop = backdrop_none
    if (
        kit_theme.mode == target_mode
        and kit_theme._accent == target_accent
        and getattr(kit_theme, "_endfield_sync_state", None) == state
    ):
        return
    kit_theme._mode = target_mode
    kit_theme._accent = target_accent
    kit_theme._watch_system()
    kit_theme._endfield_sync_state = state
    try:
        kit_theme._refresh()
    except Exception:
        kit_theme._endfield_sync_state = None
        raise


def _patch_kit_theme_manager(kit_theme_mod: Any) -> None:
    ThemeManager = kit_theme_mod.ThemeManager
    Backdrop = kit_theme_mod.Backdrop
    KitTheme = kit_theme_mod.Theme
    if getattr(ThemeManager.color, "_endfield_patched", False):
        return

    orig_color = ThemeManager.color
    orig_set_backdrop = ThemeManager.set_backdrop
    orig_on_scheme = ThemeManager._on_system_scheme_changed

    def _is_dark(self: Any) -> bool:
        if self._mode == KitTheme.AUTO:
            return _resolve_is_dark(Theme.AUTO)
        return self._mode == KitTheme.DARK

    def _color(self: Any, name: str) -> QColor:
        if name == "accent":
            return QColor(ENDFIELD_ACCENT_DARK if self.is_dark() else ENDFIELD_ACCENT_LIGHT)
        if name == "on_accent":
            return QColor(DARK["on_go"] if self.is_dark() else LIGHT["on_go"])
        return orig_color(self, name)

    def _accent(self: Any) -> QColor:
        return QColor(ENDFIELD_ACCENT_DARK if self.is_dark() else ENDFIELD_ACCENT_LIGHT)

    def _set_backdrop(self: Any, _backdrop: Any) -> None:
        orig_set_backdrop(self, Backdrop.NONE)

    def _on_system_scheme_changed(self: Any, scheme: Any) -> None:
        if self._mode == KitTheme.AUTO and qconfig.get(qconfig.themeMode) == Theme.AUTO:
            last_notified = getattr(self, "_endfield_last_notified_theme", qconfig.theme)
            if scheme in (Qt.ColorScheme.Dark, Qt.ColorScheme.Light):
                resolved = Theme.DARK if scheme == Qt.ColorScheme.Dark else Theme.LIGHT
                self._endfield_explicit_scheme = resolved
                qconfig._cfg._theme = resolved
            else:
                self._endfield_explicit_scheme = None
                with suppress(Exception):
                    qconfig._cfg.theme = Theme.AUTO
                resolved = qconfig.theme
            _sync_kit_theme_state(self, KitTheme.AUTO, resolved == Theme.DARK, Backdrop.NONE)
            if resolved != last_notified:
                qconfig.themeChanged.emit(Theme.AUTO)
                self._endfield_last_notified_theme = resolved
            else:
                update_application_theme_qss(Theme.AUTO)
            return
        orig_on_scheme(self, scheme)

    _color._endfield_patched = True  # type: ignore[attr-defined]
    ThemeManager.is_dark = _is_dark
    ThemeManager.color = _color
    ThemeManager.accent = _accent
    ThemeManager.set_backdrop = _set_backdrop
    ThemeManager._on_system_scheme_changed = _on_system_scheme_changed


def _patch_kit_stylesheet_builder(kit_qss_mod: Any) -> None:
    orig_build_stylesheet = kit_qss_mod.build_stylesheet
    if getattr(orig_build_stylesheet, "_endfield_patched", False):
        return

    def _build_stylesheet(manager: Any) -> str:
        base = orig_build_stylesheet(manager)
        base = base.replace("    font-size: 13px;\n}", "}", 1)
        return base + "\n" + _kit_endfield_override_qss(manager.is_dark())

    _build_stylesheet._endfield_patched = True  # type: ignore[attr-defined]
    kit_qss_mod.build_stylesheet = _build_stylesheet


def _bind_kit_theme_to_qconfig(kit_theme_mod: Any) -> None:
    Backdrop = kit_theme_mod.Backdrop
    KitTheme = kit_theme_mod.Theme
    kit_theme = kit_theme_mod.theme

    def _sync_kit_from_qconfig(th: Any = None) -> None:
        configured = th if th in (Theme.LIGHT, Theme.DARK, Theme.AUTO) else qconfig.get(qconfig.themeMode)
        if configured == Theme.AUTO:
            target_mode = KitTheme.AUTO
            dark = _resolve_is_dark(Theme.AUTO)
        else:
            kit_theme._endfield_explicit_scheme = None
            dark = _resolve_is_dark(configured)
            target_mode = KitTheme.DARK if dark else KitTheme.LIGHT
        _sync_kit_theme_state(kit_theme, target_mode, dark, Backdrop.NONE)
        kit_theme._endfield_last_notified_theme = Theme.DARK if dark else Theme.LIGHT

    if not getattr(kit_theme, "_endfield_qconfig_bound", False):
        kit_theme._endfield_qconfig_bound = True
        kit_theme._endfield_qconfig_slot = _sync_kit_from_qconfig
        with suppress(Exception):
            qconfig.themeChanged.connect(_sync_kit_from_qconfig)
    _sync_kit_from_qconfig(qconfig.get(qconfig.themeMode))


def patch_kit_theme_bridge() -> None:
    """Bridge ok-script 3.x kit theme tokens, backdrop, and stylesheet to Endfield tokens."""
    try:
        kit_qss_mod = importlib.import_module("ok.ui.qt.kit.qss")
        kit_theme_mod = importlib.import_module("ok.ui.qt.kit.theme")
        kit_window_mod = importlib.import_module("ok.ui.qt.kit.window")
    except Exception as exc:
        logger.debug("ok.ui.qt.kit not present, skipping kit theme bridge: %s", exc)
        return

    _apply_kit_theme_tokens(kit_theme_mod, kit_window_mod)
    _patch_kit_theme_manager(kit_theme_mod)
    _patch_kit_stylesheet_builder(kit_qss_mod)
    _bind_kit_theme_to_qconfig(kit_theme_mod)


def patch_onetime_task_tab() -> None:
    """拦截 OneTimeTaskTab，把一条龙四大分栏渲染为分区矩阵，并隐藏 DailyTask 汇总卡。"""
    try:
        from ok import og  # type: ignore
        from ok.ui.qt.tasks.OneTimeTaskTab import OneTimeTaskTab  # type: ignore
        from ok.ui.qt.tasks.TaskCard import TaskCard  # type: ignore

        from src.gui.components.EndfieldSectionMatrix import (  # type: ignore
            MATRIX_GROUPS,
            EndfieldSectionMatrix,
            daily_group_map,
        )

        def _endfield_refresh_ui(self: Any) -> None:
            # 移除旧卡片
            for w in self.card_widgets:
                self.remove_task_card(w)
                if hasattr(w, "dispose"):
                    w.dispose()
                w.deleteLater()
            self.card_widgets.clear()

            self.tasks = []
            executor: Any = getattr(og, "executor", None)
            if executor and hasattr(executor, "onetime_tasks"):
                for task in executor.onetime_tasks:
                    if not getattr(task, "visible", True):
                        continue
                    # DailyTask 汇总卡不再展示：子项勾选与参数已由「日常一条龙」分区矩阵接管
                    if task.__class__.__name__ == "DailyTask":
                        continue
                    task_group = getattr(task, "group_name", None)
                    if (self.is_standalone and not task_group) or (self.group_name and task_group == self.group_name):
                        self.tasks.append(task)

            # 日常分栏只保留 DailyTask 执行清单内的子任务：清单外的独立任务勾不动勾选点，改归「收尾」
            if self.group_name in MATRIX_GROUPS:
                roster = daily_group_map()
                dropped = [t for t in self.tasks if (getattr(t, "name", "") or "") not in roster]
                if dropped:
                    logger.info(
                        "Endfield daily tab %s hides non-roster tasks: %s",
                        self.group_name,
                        [getattr(t, "name", "") for t in dropped],
                    )
                self.tasks = [t for t in self.tasks if (getattr(t, "name", "") or "") in roster]
                # 行序按一条龙执行顺序，而非任务注册顺序（注册末尾的农牧领取要排在自动送货之前）
                order = {name: index for index, name in enumerate(roster)}
                self.tasks.sort(key=lambda task: order.get(getattr(task, "name", "") or "", len(order)))

            # 日常类顶栏统一渲染为终末地分区矩阵（统一勾选点、策略 Tag、预估耗时与配置入口）
            if self.group_name in MATRIX_GROUPS and self.tasks:
                matrix = EndfieldSectionMatrix(self.group_name, self.tasks, self)
                self.card_widgets.append(matrix)
                self.add_task_card(matrix)
                return

            for task in self.tasks:
                card = TaskCard(task, True)
                apply_native_card_panel(card)
                self.card_widgets.append(card)
                self.add_task_card(card)

        OneTimeTaskTab.refresh_ui = _endfield_refresh_ui
        logger.info("OneTimeTaskTab patched for Endfield subtask convergence.")
    except Exception as exc:
        logger.warning("Failed to patch OneTimeTaskTab: %s", exc)


def find_daily_composite_task() -> Any:
    """定位一键日常的复合总控任务实例（class DailyTask / name 日常任务）。"""
    from ok import og  # type: ignore

    executor = getattr(og, "executor", None)
    for task in getattr(executor, "onetime_tasks", None) or []:
        if task.__class__.__name__ == "DailyTask":
            return task
    return None


def start_daily_dispatch() -> None:
    """页眉「开始一条龙」按钮入口：等同于点击日常任务卡片上的「开始」。"""
    from ok import og  # type: ignore

    task = find_daily_composite_task()
    if task is None:
        logger.warning("Daily composite task not found, cannot start daily dispatch")
        return
    try:
        app = getattr(og, "app", None)
        start_controller = getattr(app, "start_controller", None)
        if start_controller is None:
            logger.warning("start_controller unavailable, cannot start daily dispatch")
            return
        start_controller.start(task)
        logger.info("Daily dispatch started from workspace header action")
    except Exception as exc:
        logger.error(f"Failed to start daily dispatch: {exc}")


def apply_native_card_panel(card: Any) -> None:
    """给原生 TaskCard/ConfigCard 套上终末地硬直角面板。"""
    dark = qconfig.theme == Theme.DARK
    tokens = CARD_PANEL_TOKENS[dark]
    inner_bg = tokens["bg"]
    with suppress(Exception):
        card.setStyleSheet(
            f"ExpandSettingCard {{ background-color: {tokens['bg']};"
            f" border: 1px solid {tokens['border']}; border-radius: 0px; }}"
            f" #configContentFrame {{ background-color: {inner_bg};"
            f" border: none; border-radius: 0px; }}"
        )
        pal = card.palette()
        pal.setColor(QPalette.Window, QColor(tokens["bg"]))
        pal.setColor(QPalette.Base, QColor(tokens["bg"]))
        card.setPalette(pal)
        viewport_getter = getattr(card, "viewport", None)
        if callable(viewport_getter):
            viewport: Any = viewport_getter()
            if viewport is not None:
                viewport.setAutoFillBackground(True)
                viewport_palette = viewport.palette()
                viewport_palette.setColor(QPalette.Window, QColor(tokens["bg"]))
                viewport_palette.setColor(QPalette.Base, QColor(tokens["bg"]))
                viewport.setPalette(viewport_palette)


def _synthesize_endfield_task_tabs(window: Any) -> list[dict[str, Any]]:
    """Build per-group OneTimeTaskTab + TriggerTaskTab entries for ok-script 3.x MainWindow."""
    from ok.ui.qt.tasks.OneTimeTaskTab import OneTimeTaskTab  # type: ignore
    from ok.ui.qt.tasks.TriggerTaskTab import TriggerTaskTab  # type: ignore

    entries: list[dict[str, Any]] = []
    task_tabs: list[Any] = []
    window._endfield_task_tabs = task_tabs
    executor = getattr(window, "executor", None)
    onetime_tasks = [
        task
        for task in (getattr(executor, "onetime_tasks", None) or [])
        if getattr(task, "visible", True) and task.__class__.__name__ != "DailyTask"
    ]
    has_standalone = any(not getattr(task, "group_name", None) for task in onetime_tasks)
    if has_standalone:
        standalone_tab = OneTimeTaskTab(is_standalone=True)
        task_tabs.append(standalone_tab)
        entries.append({"widget": standalone_tab, "icon": FluentIcon.PLAY, "text": window.tr("Tasks")})

    seen_groups: list[str] = []
    for task in onetime_tasks:
        group_name = getattr(task, "group_name", None)
        if group_name and group_name not in seen_groups:
            seen_groups.append(group_name)

    for group_name in seen_groups:
        group_tab = OneTimeTaskTab(is_standalone=False, group_name=group_name)
        task_tabs.append(group_tab)
        entries.append({"widget": group_tab, "icon": FluentIcon.PLAY, "text": window.app.tr(group_name)})

    trigger_tasks = [
        task for task in (getattr(executor, "trigger_tasks", None) or []) if getattr(task, "visible", True)
    ]
    window.trigger_task_tab = None
    if trigger_tasks:
        trigger_tab = TriggerTaskTab()
        window.trigger_task_tab = trigger_tab
        task_tabs.append(trigger_tab)
        entries.append({"widget": trigger_tab, "icon": FluentIcon.PLAY, "text": window.app.tr("大世界")})

    return entries


def _restructure_kit_shell_layout(window: Any) -> None:
    """Place NavigationView full-height on the left and [RunBar, ContentLayer] on the right."""
    from ok.ui.qt.kit.theme import set_style_property

    body_layout = window.body.layout()
    if body_layout is None:
        return
    body_layout.removeWidget(window.run_bar)
    while body_layout.count():
        item = body_layout.takeAt(0)
        sub_layout = item.layout() if item is not None else None
        if sub_layout is not None:
            sub_layout.removeWidget(window.navigation)
            sub_layout.removeWidget(window.content_layer)

    window.stack.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
    window.stack.setMinimumSize(0, 0)
    window.content_layer.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
    window.content_layer.setMinimumSize(0, 0)
    window.body.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
    window.body.setMinimumSize(0, 0)
    window.navigation.setMinimumHeight(0)
    window.navigation.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Ignored)
    window.run_bar.setMinimumWidth(0)
    for target_w in (window, window.body, window.content_layer, window.stack, window.run_bar):
        lay = QWidget.layout(target_w)
        if lay is not None:
            lay.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)

    right_col = QVBoxLayout()
    right_col.setContentsMargins(0, 0, 0, 0)
    right_col.setSpacing(0)
    right_col.addWidget(window.run_bar)
    right_col.addWidget(window.content_layer, 1)

    shell_row = QHBoxLayout()
    shell_row.setContentsMargins(0, 0, 0, 0)
    shell_row.setSpacing(0)
    shell_row.addWidget(window.navigation)
    shell_row.addLayout(right_col, 1)
    body_layout.addLayout(shell_row, 1)
    set_style_property(window.title_bar, "fused", False)


def install_endfield_theme_patch() -> None:
    """把终末地风格界面装到 ok-ef 主窗口。"""
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    try:
        from ok.util import logger as ok_logger_module  # type: ignore

        ok_logger_module._ensure_default_console_logger()
    except Exception as exc:
        logging.getLogger("ok.theme_patch").debug("Logger bootstrap skipped: %s", exc)

    try:
        main_window_module = importlib.import_module("ok.ui.qt.MainWindow")
        MainWindow = main_window_module.MainWindow
    except Exception as exc:
        logger.warning("Failed to import MainWindow for Endfield theme patch: %s", exc)
        return

    try:
        setThemeColor(QColor(ENDFIELD_ACCENT_DARK))
    except Exception as exc:
        logger.warning("Failed to pre-set Endfield theme color: %s", exc)

    is_kit_window = hasattr(MainWindow, "add_page")
    orig_init = MainWindow.__init__

    def _patched_sync_system_accent_color(self: Any, refresh: bool = False) -> bool:
        dark = qconfig.theme == Theme.DARK
        target_color = QColor(ENDFIELD_ACCENT_DARK if dark else ENDFIELD_ACCENT_LIGHT)
        current = qconfig.get(qconfig.themeColor)
        if current != target_color:
            qconfig.set(qconfig.themeColor, target_color, save=False)
            if refresh:
                updateStyleSheet(lazy=True)
            return True
        return False

    if is_kit_window:
        orig_add_page = MainWindow.add_page
        orig_switch_to = MainWindow.switch_to
        orig_dispose = MainWindow.dispose
        orig_apply_navigation_state = MainWindow.apply_navigation_state
        orig_resize_event = MainWindow.resizeEvent

        def _sync_responsive_navigation(win: Any, *, animate: bool) -> None:
            nav = getattr(win, "navigation", None)
            if nav is None or not getattr(nav, "_endfield_styled", False):
                return
            narrow = win.width() < ENDFIELD_MIN_EXPAND_WIDTH
            if narrow:
                if getattr(win, "_endfield_narrow_manual_compact", None) is False:
                    return
                if not nav.is_compact():
                    win._endfield_auto_compacted = True
                    win._endfield_in_auto_compact = True
                    try:
                        nav.set_compact(True, animate=animate)
                    finally:
                        win._endfield_in_auto_compact = False
            else:
                win._endfield_narrow_manual_compact = None
                if getattr(win, "_endfield_auto_compacted", False):
                    win._endfield_auto_compacted = False
                    if win.ok_config.get("navigation_expanded", True) and nav.is_compact():
                        win._endfield_in_auto_compact = True
                        try:
                            nav.set_compact(False, animate=animate)
                        finally:
                            win._endfield_in_auto_compact = False

        def _patched_apply_navigation_state(self: Any) -> None:
            self._endfield_auto_compacted = False
            self._endfield_narrow_manual_compact = None
            self._endfield_in_auto_compact = True
            try:
                orig_apply_navigation_state(self)
            finally:
                self._endfield_in_auto_compact = False
            _sync_responsive_navigation(self, animate=False)

        def _patched_main_resize_event(self: Any, event: Any) -> None:
            orig_resize_event(self, event)
            _sync_responsive_navigation(self, animate=False)

        def _patched_sync_kit_theme(self: Any) -> None:
            from ok.ui.qt.common.config import cfg as ui_config
            from ok.ui.qt.kit.theme import Backdrop
            from ok.ui.qt.kit.theme import Theme as KitTheme
            from ok.ui.qt.kit.theme import theme as kit_theme

            mode_str = str(getattr(ui_config, "theme_mode", "auto")).lower()
            theme_map = {"light": Theme.LIGHT, "dark": Theme.DARK, "auto": Theme.AUTO}
            desired_qtheme = theme_map.get(mode_str, Theme.AUTO)
            emit_pending = bool(getattr(qconfig._cfg, "_compat_theme_emit_pending", False))
            if desired_qtheme != Theme.AUTO or emit_pending:
                kit_theme._endfield_explicit_scheme = None
            auto_refreshed = False
            qtheme_changed_via_set = False
            if qconfig.get(qconfig.themeMode) != desired_qtheme:
                kit_theme._endfield_explicit_scheme = None
                prev_theme = qconfig.theme
                qconfig.set(qconfig.themeMode, desired_qtheme, save=False)
                qtheme_changed_via_set = qconfig.theme != prev_theme
            elif desired_qtheme == Theme.AUTO:
                prev_resolved = qconfig.theme
                explicit_scheme = getattr(kit_theme, "_endfield_explicit_scheme", None)
                if explicit_scheme in (Theme.DARK, Theme.LIGHT):
                    qconfig._cfg._theme = explicit_scheme
                else:
                    with suppress(Exception):
                        qconfig._cfg.theme = Theme.AUTO
                auto_refreshed = qconfig.theme != prev_resolved
            target_kit_mode = KitTheme(mode_str if mode_str in ("light", "dark", "auto") else "auto")
            if desired_qtheme == Theme.DARK:
                dark = True
            elif desired_qtheme == Theme.LIGHT:
                dark = False
            else:
                dark = _resolve_is_dark(Theme.AUTO)
            _sync_kit_theme_state(kit_theme, target_kit_mode, dark, Backdrop.NONE)
            _patched_sync_system_accent_color(self, refresh=False)
            if auto_refreshed and not emit_pending:
                qconfig.themeChanged.emit(Theme.AUTO)
            elif (
                not qtheme_changed_via_set
                and not emit_pending
                and getattr(self, "_endfield_theme_slot", None) is not None
                and getattr(self, "_endfield_applied_dark", None) != dark
            ):
                update_application_theme_qss(desired_qtheme)

        def _patched_kit_init(self: Any, *args: Any, **kwargs: Any) -> None:
            from ok import og  # type: ignore

            if hasattr(og, "executor") and og.executor:
                reorganize_tasks_architecture(og.executor)
            for a in args:
                if hasattr(a, "onetime_tasks"):
                    reorganize_tasks_architecture(a)
            if "executor" in kwargs:
                reorganize_tasks_architecture(kwargs["executor"])

            pending_tabs: list[dict[str, Any]] = []

            def _collector_add_page(
                widget: Any, icon: Any, text: str, section: Any = None, bottom: bool = False
            ) -> str:
                if not widget.objectName():
                    widget.setObjectName(f"page_{id(widget)}")
                if widget is getattr(self, "tasks_page", None) or type(widget).__name__ == "TasksPage":
                    return widget.objectName()
                pending_tabs.append(
                    {
                        "widget": widget,
                        "icon": icon,
                        "text": text,
                        "section": section,
                        "bottom": bottom,
                    }
                )
                return widget.objectName()

            self.add_page = _collector_add_page

            import types

            original_update_imported_tabs = self.update_imported_tabs
            workspaces_ready = False

            def _update_imported_tabs(_win: Any) -> Any:
                if workspaces_ready:
                    return original_update_imported_tabs()
                return None

            self.update_imported_tabs = types.MethodType(_update_imported_tabs, self)

            try:
                try:
                    orig_init(self, *args, **kwargs)
                finally:
                    self.add_page = lambda widget, icon, text, section=None, bottom=False: orig_add_page(
                        self, widget, icon, text, section, bottom
                    )
                # Dispose upstream monolithic TasksPage and synthesize Endfield's per-group tabs
                tasks_page = getattr(self, "tasks_page", None)
                if tasks_page is not None:
                    if isValid(tasks_page):
                        with suppress(Exception):
                            tasks_page.dispose()
                            tasks_page.setParent(None)
                            tasks_page.deleteLater()
                    self.tasks_page = None

                # Replace LazyPage(settings_page) with Endfield's numbered SettingTab
                from ok.ui.qt.settings.SettingTab import SettingTab  # type: ignore

                old_setting_tab = getattr(self, "setting_tab", None)
                new_setting_tab = SettingTab()
                self.setting_tab = new_setting_tab
                replaced_settings = False
                for item in pending_tabs:
                    if item["widget"] is old_setting_tab:
                        item["widget"] = new_setting_tab
                        replaced_settings = True
                        break
                if not replaced_settings:
                    pending_tabs.append(
                        {"widget": new_setting_tab, "icon": "gear", "text": self.tr("Settings"), "bottom": True}
                    )
                if old_setting_tab is not None and old_setting_tab is not new_setting_tab:
                    with suppress(Exception):
                        if hasattr(old_setting_tab, "dispose"):
                            old_setting_tab.dispose()
                        old_setting_tab.setParent(None)
                        old_setting_tab.deleteLater()

                # Replace LazyPage(global_config_tab) (e.g. Notification) with Endfield's numbered GlobalConfigTab(Tab)
                from ok.ui.qt.settings.GlobalConfigTab import GlobalConfigTab as EndfieldGlobalConfigTab  # type: ignore

                old_notification_tab = getattr(self, "notification_tab", None)
                rebuilt_global_tabs: list[tuple[Any, Any]] = []
                for cfg_obj, old_cfg_tab in list(getattr(self, "global_config_tabs", ())):
                    factory = getattr(old_cfg_tab, "_factory", None)
                    option = None
                    if callable(factory) and getattr(factory, "__defaults__", None) and len(factory.__defaults__) >= 2:
                        option = factory.__defaults__[1]
                    if option is None:
                        built_inner = (
                            old_cfg_tab.page() if callable(getattr(old_cfg_tab, "page", None)) else old_cfg_tab
                        )
                        option = getattr(built_inner, "option", None)
                    if option is None:
                        rebuilt_global_tabs.append((cfg_obj, old_cfg_tab))
                        continue
                    new_cfg_tab = EndfieldGlobalConfigTab(cfg_obj, option)
                    if old_cfg_tab is old_notification_tab:
                        new_cfg_tab._endfield_native_key = "通知"
                        self.notification_tab = new_cfg_tab
                    for item in pending_tabs:
                        if item["widget"] is old_cfg_tab:
                            item["widget"] = new_cfg_tab
                            break
                    if old_cfg_tab is not None and old_cfg_tab is not new_cfg_tab:
                        with suppress(Exception):
                            old_cfg_tab.setParent(None)
                            old_cfg_tab.deleteLater()
                    rebuilt_global_tabs.append((cfg_obj, new_cfg_tab))
                self.global_config_tabs = rebuilt_global_tabs

                if getattr(self, "notification_tab", None) is not None:
                    self.notification_tab._endfield_native_key = "通知"
                if getattr(self, "template_tab", None) is not None:
                    self.template_tab._endfield_native_key = "模板"

                from src.gui.components.EndfieldSectionMatrix import open_daily_settings_drawer
                from src.gui.EndfieldCombatTab import EndfieldCombatTab
                from src.gui.EndfieldPluginWorkspaceTab import EndfieldPluginWorkspaceTab
                from src.gui.EndfieldWorkspaceTab import EndfieldWorkspaceTab

                synthesized = _synthesize_endfield_task_tabs(self)
                pending_tabs[:0] = [
                    {"widget": EndfieldCombatTab(), "icon": FluentIcon.PLAY, "text": self.app.tr("自动战斗")},
                    *synthesized,
                ]
                routed_tabs = route_endfield_tabs(pending_tabs, self.app.tr)

                _restructure_kit_shell_layout(self)
                if self.minimumWidth() == 0 and self.minimumHeight() == 0:
                    raw_cfg = getattr(self, "config", None) or {}
                    raw_gui = raw_cfg.get("gui") if isinstance(raw_cfg, dict) else None
                    raw_ws = raw_gui.get("window_size") if isinstance(raw_gui, dict) else None
                    if raw_ws is None and isinstance(raw_cfg, dict):
                        raw_ws = raw_cfg.get("window_size")
                    if isinstance(raw_ws, dict) and ("min_width" in raw_ws or "min_height" in raw_ws):
                        with suppress(TypeError, ValueError):
                            min_w = max(0, int(raw_ws.get("min_width", 0)))
                            min_h = max(0, int(raw_ws.get("min_height", 0)))
                            screen_obj = self.screen()
                            avail = screen_obj.availableGeometry() if screen_obj is not None else None
                            if avail is not None and avail.width() > 0 and avail.height() > 0:
                                min_w = min(min_w, avail.width())
                                min_h = min(min_h, avail.height())
                            self.setMinimumSize(min_w, min_h)
                self._endfield_tri_strip = EndfieldTriStrip(self)
                install_window_size_button(self)

                workspaces: list[EndfieldWorkspaceTab] = []
                daily_settings = ("一条龙设置", lambda: open_daily_settings_drawer(self))
                sections = (
                    ("ENVIRONMENT", "系统与环境", "SYSTEM", FluentIcon.SETTING, "gear", None, None),
                    (
                        "DAILY",
                        "日常一条龙",
                        "DAILY",
                        FluentIcon.PLAY,
                        "play",
                        ("开始一条龙", start_daily_dispatch),
                        daily_settings,
                    ),
                    ("COMBAT", "业务与战斗", "OPERATIONS", FluentIcon.ACCEPT, "tasks", None, None),
                    ("AUTOMATION", "自动化调度", "AUTOMATION", FluentIcon.CALENDAR, "calendar", None, None),
                    ("DEVELOPER", "开发者工具", "DEVELOPER", FluentIcon.DEVELOPER_TOOLS, "code", None, None),
                    ("PLUGINS", "插件", "PLUGINS", FluentIcon.APPLICATION, "grid", None, None),
                )
                for code, title, nav_code, fluent_icon, kit_icon_name, action, setting in sections:
                    tabs = routed_tabs[code]
                    if not tabs:
                        continue
                    workspace_type = EndfieldPluginWorkspaceTab if code == "PLUGINS" else EndfieldWorkspaceTab
                    workspace = workspace_type(
                        code,
                        title,
                        tabs,
                        self,
                        primary_action=action,
                        secondary_action=setting,
                        run_task=find_daily_composite_task if code == "DAILY" else None,
                    )
                    nav_key = orig_add_page(self, workspace, kit_icon_name, self.app.tr(title), section="run")
                    if self.navigation.has_item(nav_key):
                        style_kit_nav_item(
                            self.navigation.item(nav_key),
                            f"{len(workspaces) + 1:02d} · {nav_code}",
                            fluent_icon=fluent_icon,
                        )
                    workspaces.append(workspace)
                    if isinstance(workspace, EndfieldPluginWorkspaceTab):
                        workspace.bind_plugins(self)

                self._endfield_workspaces = workspaces

                window_icon = kwargs.get("icon", args[3] if len(args) > 3 else None)
                if not isinstance(window_icon, QIcon) or window_icon.isNull():
                    window_icon = self.windowIcon()
                self._endfield_brand = EndfieldNavBrand(
                    window_icon, str(getattr(self, "version", "") or ""), self.navigation
                )

                daily = next((ws for ws in workspaces if ws.category_code == "DAILY"), None)
                self._endfield_run_dock = None
                if daily is not None:
                    from src.gui.EndfieldRunDock import EndfieldRunDock

                    self._endfield_run_dock = EndfieldRunDock(daily, self.navigation, kit_sidebar=True)

                with suppress(Exception):
                    self.navigation.compact_changed.disconnect(self._save_navigation_state)

                def _on_nav_compact_changed(win_self: Any, compact: bool) -> None:
                    if getattr(win_self, "_endfield_in_auto_compact", False):
                        return
                    win_self.ok_config["navigation_expanded"] = not compact
                    win_self._endfield_auto_compacted = False
                    if win_self.width() < ENDFIELD_MIN_EXPAND_WIDTH:
                        win_self._endfield_narrow_manual_compact = compact

                self._endfield_nav_compact_slot = MethodType(_on_nav_compact_changed, self)
                self.navigation.compact_changed.connect(self._endfield_nav_compact_slot)

                style_kit_navigation(self.navigation, self._endfield_brand, self._endfield_run_dock)
                self.apply_navigation_state()

                def _close_drawer() -> None:
                    from src.gui.components.EndfieldTacticalDrawer import _DRAWERS

                    entry = _DRAWERS.get(id(self))
                    if entry is not None:
                        entry[0].close_drawer()

                for ws in workspaces:
                    ws.tab_bar.tabChanged.connect(lambda _index: _close_drawer())

                def _patched_switch_to(target: Any) -> None:
                    if target is None:
                        return
                    _close_drawer()
                    for ws in self._endfield_workspaces:
                        if ws.has_child(target):
                            ws.switch_to_child(target)
                            orig_switch_to(self, ws)
                            return
                    orig_switch_to(self, target)

                def _patched_navigate_tab(index: Any) -> None:
                    if index == "start":
                        self.run_bar.open_popover()
                    elif index == "onetime":
                        target_ws = daily or (workspaces[0] if workspaces else None)
                        if target_ws is not None:
                            _patched_switch_to(target_ws)
                    elif index == "trigger":
                        if getattr(self, "trigger_task_tab", None) is not None:
                            _patched_switch_to(self.trigger_task_tab)
                        else:
                            combat_ws = next((ws for ws in workspaces if ws.category_code == "COMBAT"), None)
                            if combat_ws is not None:
                                _patched_switch_to(combat_ws)
                    elif index == "schedule" and getattr(self, "schedule_tab", None) is not None:
                        _patched_switch_to(self.schedule_tab)
                    elif index == "log" and getattr(self, "log_page", None) is not None:
                        _patched_switch_to(self.log_page)
                    elif index == "diagnosis" and getattr(self, "diagnosis_page", None) is not None:
                        _patched_switch_to(self.diagnosis_page)
                    elif index == "about" and getattr(self, "about_tab", None) is not None:
                        _patched_switch_to(self.about_tab)
                    elif index == "child_session" and getattr(self, "child_session_tab", None) is not None:
                        _patched_switch_to(self.child_session_tab)
                    elif isinstance(index, int) and 0 <= index < len(workspaces):
                        _patched_switch_to(workspaces[index])

                def _patched_show_task(task: Any) -> bool:
                    if task is None:
                        return False
                    if task.__class__.__name__ == "DailyTask" and daily is not None:
                        _patched_switch_to(daily)
                        return True
                    for tab in getattr(self, "_endfield_task_tabs", ()):
                        if hasattr(tab, "in_current_list") and tab.in_current_list(task):
                            _patched_switch_to(tab)
                            return True
                    for tab in self.imported_tabs.values():
                        if hasattr(tab, "in_current_list") and tab.in_current_list(task):
                            _patched_switch_to(tab)
                            return True
                    return False

                def _patched_set_about_badge(available: bool) -> None:
                    env_ws = next((ws for ws in workspaces if ws.category_code == "ENVIRONMENT"), None)
                    if env_ws is not None:
                        self.navigation.set_badge(env_ws.objectName(), bool(available))

                def _patched_dispose() -> None:
                    for tab in getattr(self, "_endfield_task_tabs", ()):
                        if isValid(tab) and hasattr(tab, "dispose"):
                            with suppress(Exception):
                                tab.dispose()
                    for ws in getattr(self, "_endfield_workspaces", ()):
                        for _title, _icon, child in getattr(ws, "child_tabs", ()):
                            if not isValid(child):
                                continue
                            cleanup = getattr(child, "dispose", None) or getattr(child, "stop_worker", None)
                            if callable(cleanup):
                                with suppress(Exception):
                                    cleanup()
                    for sig, slot_attr in (
                        (qconfig.themeChanged, "_endfield_theme_slot"),
                        (qconfig.themeChanged, "_endfield_mark_switch_slot"),
                        (qconfig.themeChangedFinished, "_endfield_theme_finished_slot"),
                    ):
                        slot = getattr(self, slot_attr, None)
                        if slot is not None:
                            with suppress(Exception):
                                sig.disconnect(slot)
                    with suppress(Exception):
                        from ok.ui.qt.common.config import cfg as ui_cfg

                        ui_cfg.theme_changed.disconnect(self._sync_kit_theme)
                    if self in _ENDFIELD_WINDOWS:
                        _ENDFIELD_WINDOWS.remove(self)
                    orig_dispose(self)

                from ok.ui.qt.Communicate import communicate as qt_comm

                orig_bound_navigate = self.navigate_tab
                orig_bound_badge = self._set_about_update_available
                orig_bound_goto = getattr(self, "goto_global_config", None)

                self.switch_to = MethodType(lambda _w, target: _patched_switch_to(target), self)
                self.switchTo = self.switch_to
                self.navigate_tab = MethodType(lambda _w, index: _patched_navigate_tab(index), self)
                self.show_task = MethodType(lambda _w, task: _patched_show_task(task), self)
                self._set_about_update_available = MethodType(
                    lambda _w, available: _patched_set_about_badge(available), self
                )
                self.dispose = MethodType(lambda _w: _patched_dispose(), self)

                with suppress(Exception):
                    qt_comm.tab.disconnect(orig_bound_navigate)
                qt_comm.tab.connect(self.navigate_tab)

                update_card = getattr(getattr(self, "about_tab", None), "update_card", None)
                if update_card is not None:
                    with suppress(Exception):
                        update_card.update_available_changed.disconnect(orig_bound_badge)
                    update_card.update_available_changed.connect(self._set_about_update_available)

                if callable(orig_bound_goto):

                    def _patched_goto_global_config(_w: Any, key: Any) -> None:
                        for cfg_obj, cfg_tab in getattr(self, "global_config_tabs", ()):
                            if key in cfg_obj:
                                _patched_switch_to(cfg_tab)
                                if hasattr(cfg_tab, "goto_config"):
                                    cfg_tab.goto_config(key)
                                return
                        _patched_switch_to(self.setting_tab)
                        self.setting_tab.page().goto_config(key)

                    self.goto_global_config = MethodType(_patched_goto_global_config, self)
                    with suppress(Exception):
                        qt_comm.global_config.disconnect(orig_bound_goto)
                    qt_comm.global_config.connect(self.goto_global_config)

                default_ws = daily or (workspaces[0] if workspaces else None)
                if default_ws is not None:
                    _patched_switch_to(default_ws)

                with suppress(Exception):
                    from ok.ui.qt.kit.theme import theme as kit_theme_mgr

                    kit_theme_mgr.uninstall(self)
                register_endfield_window(self)

                def _on_theme_changed(th: Any) -> None:
                    started = time.perf_counter()
                    is_d = _resolve_is_dark(th)
                    with suppress(Exception):
                        qconfig.set(
                            qconfig.themeColor,
                            QColor(ENDFIELD_ACCENT_DARK if is_d else ENDFIELD_ACCENT_LIGHT),
                            save=False,
                        )
                    update_application_theme_qss(th)
                    logger.info("Endfield theme slot finished in %.1f ms", (time.perf_counter() - started) * 1000)

                self._endfield_theme_slot = _on_theme_changed
                with suppress(Exception):
                    qconfig.themeChanged.connect(self._endfield_theme_slot)

                def _on_theme_finished() -> None:
                    if not _theme_switch_start:
                        return
                    elapsed = (time.perf_counter() - _theme_switch_start) * 1000
                    logger.info("Endfield theme switch completed in %.1f ms", elapsed)

                self._endfield_theme_finished_slot = _on_theme_finished
                self._endfield_mark_switch_slot = lambda *_a: _mark_theme_switch_start()
                with suppress(Exception):
                    qconfig.themeChangedFinished.connect(self._endfield_theme_finished_slot)
                    qconfig.themeChanged.connect(self._endfield_mark_switch_slot)

                _on_theme_changed(qconfig.get(qconfig.themeMode))
                workspaces_ready = True
                self.update_imported_tabs()
                logger.info("Endfield UI architecture applied to KitWindow successfully.")
            except Exception as e:
                logger.exception("Error applying Endfield UI architecture in KitWindow: %s", e)
                tasks_page = getattr(self, "tasks_page", None)
                if tasks_page is not None:
                    if isValid(tasks_page):
                        with suppress(Exception):
                            if hasattr(tasks_page, "dispose"):
                                tasks_page.dispose()
                            tasks_page.deleteLater()
                    self.tasks_page = None
                pending_owners: set[int] = set()
                for tab in getattr(self, "_endfield_task_tabs", ()):
                    if isValid(tab):
                        pending_owners.add(id(tab))
                        with suppress(Exception):
                            pending_owners.update(id(child) for child in tab.findChildren(QObject))
                        with suppress(Exception):
                            if hasattr(tab, "dispose"):
                                tab.dispose()
                            tab.deleteLater()
                for ws in getattr(self, "_endfield_workspaces", ()):
                    if isValid(ws):
                        for _title, _icon, child in getattr(ws, "child_tabs", ()):
                            if isValid(child):
                                cleanup = getattr(child, "dispose", None) or getattr(child, "stop_worker", None)
                                if callable(cleanup):
                                    with suppress(Exception):
                                        cleanup()
                        with suppress(Exception):
                            ws.deleteLater()
                registered_pages = set(getattr(self, "_pages", {}).values())
                for item in pending_tabs:
                    w = item.get("widget")
                    if isinstance(w, QWidget) and isValid(w) and w not in registered_pages:
                        pending_owners.add(id(w))
                        with suppress(Exception):
                            pending_owners.update(id(child) for child in w.findChildren(QObject))
                        with suppress(Exception):
                            cleanup = getattr(w, "dispose", None) or getattr(w, "stop_worker", None)
                            if callable(cleanup):
                                cleanup()
                            w.deleteLater()
                if pending_owners:
                    with suppress(Exception):
                        from ok.core.events import communicate as core_comm

                        core_comm.disconnect_where(lambda cb: id(getattr(cb, "__self__", None)) in pending_owners)
                for sig, slot_attr in (
                    (qconfig.themeChanged, "_endfield_theme_slot"),
                    (qconfig.themeChanged, "_endfield_mark_switch_slot"),
                    (qconfig.themeChangedFinished, "_endfield_theme_finished_slot"),
                ):
                    slot = getattr(self, slot_attr, None)
                    if slot is not None:
                        with suppress(Exception):
                            sig.disconnect(slot)
                with suppress(Exception):
                    from ok.ui.qt.common.config import cfg as ui_cfg

                    ui_cfg.theme_changed.disconnect(self._sync_kit_theme)
                with suppress(Exception):
                    from ok.ui.qt.kit.theme import theme as kit_theme_mgr

                    for root_w in (self, getattr(self, "title_bar", None), getattr(self, "navigation", None)):
                        if root_w is not None:
                            kit_theme_mgr.uninstall(root_w)
                if self in _ENDFIELD_WINDOWS:
                    _ENDFIELD_WINDOWS.remove(self)
                disposed_cleanly = False
                try:
                    MainWindow.dispose(self)
                    disposed_cleanly = True
                except Exception:
                    pass
                if not disposed_cleanly:
                    import threading

                    with suppress(Exception):
                        if hasattr(self, "tray") and self.tray is not None:
                            self.tray.hide()
                    with suppress(Exception):
                        if hasattr(self, "run_bar") and self.run_bar is not None:
                            self.run_bar.dispose()
                    with suppress(Exception):
                        nm = getattr(self, "notification_manager", None)
                        if nm is not None:
                            threading.Thread(target=nm.stop, name="NotificationStop", daemon=True).start()
                    with suppress(Exception):
                        ctrl = getattr(self, "_imported_tab_controller", None)
                        if ctrl is not None:
                            ctrl.dispose()
                    for page in list(getattr(self, "_pages", {}).values()):
                        if isValid(page):
                            cleanup = getattr(page, "dispose", None) or getattr(page, "stop_worker", None)
                            if callable(cleanup):
                                with suppress(Exception):
                                    cleanup()
                    with suppress(Exception):
                        from ok.core.events import communicate as core_comm

                        owners = {id(obj) for obj in (self, *self.findChildren(QObject))}
                        core_comm.disconnect_where(lambda cb: id(getattr(cb, "__self__", None)) in owners)
                with suppress(Exception):
                    self.hide()
                    self.deleteLater()
                raise

        patched_main_init = _patched_kit_init
    else:
        orig_add_sub_interface = MainWindow.addSubInterface
        orig_switch_to = MainWindow.switchTo

        def _patched_fluent_init(self: Any, *args: Any, **kwargs: Any) -> None:
            from ok import og  # type: ignore

            if hasattr(og, "executor") and og.executor:
                reorganize_tasks_architecture(og.executor)
            for a in args:
                if hasattr(a, "onetime_tasks"):
                    reorganize_tasks_architecture(a)
            if "executor" in kwargs:
                reorganize_tasks_architecture(kwargs["executor"])

            pending_tabs: list[dict[str, Any]] = []
            temporary_navigation_keys: list[str] = []

            def _collector_add_sub_interface(
                widget: Any, icon: Any, text: str, position: Any = None, parent: Any = None
            ) -> Any:
                pending_tabs.append(
                    {
                        "widget": widget,
                        "icon": icon,
                        "text": text,
                        "position": position,
                        "parent": parent,
                    }
                )
                if widget in (getattr(self, "edit_task_tab", None), getattr(self, "plugin_tab", None)):
                    key = widget.objectName()
                    self.navigationInterface.addItem(key, icon, text, position=position)
                    temporary_navigation_keys.append(key)
                return None

            self.addSubInterface = _collector_add_sub_interface

            original_update_imported_tabs = self.update_imported_tabs
            workspaces_ready = False

            def _update_imported_tabs():
                if workspaces_ready:
                    return original_update_imported_tabs()
                return None

            self.update_imported_tabs = _update_imported_tabs

            try:
                orig_init(self, *args, **kwargs)
            finally:
                for key in temporary_navigation_keys:
                    self.navigationInterface.removeWidget(key)
                self.addSubInterface = lambda widget, icon, text, position=None, parent=None: orig_add_sub_interface(
                    self, widget, icon, text, position, parent
                )

            try:
                with suppress(Exception):
                    if self.isMicaEffectEnabled():
                        self.setMicaEffectEnabled(False)
                with suppress(Exception):
                    self.setCustomBackgroundColor(LIGHT["canvas"], DARK["canvas"])

                from src.gui.components.EndfieldSectionMatrix import open_daily_settings_drawer
                from src.gui.EndfieldCombatTab import EndfieldCombatTab
                from src.gui.EndfieldPluginWorkspaceTab import EndfieldPluginWorkspaceTab
                from src.gui.EndfieldWorkspaceTab import EndfieldWorkspaceTab

                pending_tabs.insert(
                    0, {"widget": EndfieldCombatTab(), "icon": FluentIcon.PLAY, "text": self.app.tr("自动战斗")}
                )
                routed_tabs = route_endfield_tabs(pending_tabs, self.app.tr)

                install_navigation_paint()
                navigation = self.navigationInterface
                navigation.panel.setIndicatorAnimationEnabled(False)
                window_icon = kwargs.get("icon", args[3] if len(args) > 3 else None)
                if not isinstance(window_icon, QIcon) or window_icon.isNull():
                    window_icon = self.windowIcon()
                self._endfield_brand = EndfieldNavBrand(window_icon, str(getattr(self, "version", "") or ""))
                navigation.addWidget("endfield_brand", self._endfield_brand, position=NavigationItemPosition.TOP)
                self._endfield_tri_strip = EndfieldTriStrip(self)
                install_window_size_button(self)

                workspaces: list[EndfieldWorkspaceTab] = []
                daily_settings = ("一条龙设置", lambda: open_daily_settings_drawer(self))
                sections = (
                    ("ENVIRONMENT", "系统与环境", "SYSTEM", FluentIcon.SETTING, None, None),
                    (
                        "DAILY",
                        "日常一条龙",
                        "DAILY",
                        FluentIcon.PLAY,
                        ("开始一条龙", start_daily_dispatch),
                        daily_settings,
                    ),
                    ("COMBAT", "业务与战斗", "OPERATIONS", FluentIcon.ACCEPT, None, None),
                    ("AUTOMATION", "自动化调度", "AUTOMATION", FluentIcon.CALENDAR, None, None),
                    ("DEVELOPER", "开发者工具", "DEVELOPER", FluentIcon.DEVELOPER_TOOLS, None, None),
                    ("PLUGINS", "插件", "PLUGINS", FluentIcon.APPLICATION, None, None),
                )
                for code, title, nav_code, icon, action, setting in sections:
                    tabs = routed_tabs[code]
                    if not tabs:
                        continue
                    workspace_type = EndfieldPluginWorkspaceTab if code == "PLUGINS" else EndfieldWorkspaceTab
                    workspace = workspace_type(
                        code,
                        title,
                        tabs,
                        self,
                        primary_action=action,
                        secondary_action=setting,
                        run_task=find_daily_composite_task if code == "DAILY" else None,
                    )
                    item = self.addSubInterface(
                        workspace, icon, self.app.tr(title), position=NavigationItemPosition.SCROLL
                    )
                    if item is not None:
                        style_navigation_item(item, f"{len(workspaces) + 1:02d} · {nav_code}")
                    workspaces.append(workspace)
                    if isinstance(workspace, EndfieldPluginWorkspaceTab):
                        workspace.bind_plugins(self)

                self._endfield_workspaces = workspaces

                daily = next((ws for ws in workspaces if ws.category_code == "DAILY"), None)
                if daily is not None:
                    from src.gui.EndfieldRunDock import EndfieldRunDock

                    self._endfield_run_dock = EndfieldRunDock(daily)
                    navigation.addWidget(
                        "endfield_run_dock", self._endfield_run_dock, position=NavigationItemPosition.BOTTOM
                    )

                for ws in workspaces:
                    ws.tab_bar.tabChanged.connect(lambda _index: _close_drawer())

                def _close_drawer() -> None:
                    from src.gui.components.EndfieldTacticalDrawer import _DRAWERS

                    entry = _DRAWERS.get(id(self))
                    if entry is not None:
                        entry[0].close_drawer()

                def _patched_switch_to(target: Any) -> None:
                    _close_drawer()
                    for ws in self._endfield_workspaces:
                        if ws.has_child(target):
                            ws.switch_to_child(target)
                            orig_switch_to(self, ws)
                            return
                    orig_switch_to(self, target)

                self.switchTo = _patched_switch_to
                register_endfield_window(self)

                def _on_theme_changed(th: Any) -> None:
                    is_d = th == Theme.DARK
                    with suppress(Exception):
                        qconfig.set(
                            qconfig.themeColor,
                            QColor(ENDFIELD_ACCENT_DARK if is_d else ENDFIELD_ACCENT_LIGHT),
                            save=False,
                        )
                    update_application_theme_qss(th)

                self._endfield_theme_slot = _on_theme_changed
                with suppress(Exception):
                    qconfig.themeChanged.connect(self._endfield_theme_slot)
                _on_theme_changed(qconfig.theme)

                if hasattr(self, "navigationInterface"):
                    self.navigationInterface.setExpandWidth(216)
            except Exception as e:
                logger.warning("Error applying Endfield UI architecture in MainWindow: %s", e)
            finally:
                workspaces_ready = True
                self.update_imported_tabs()

        patched_main_init = _patched_fluent_init

    try:
        patch_theme_acceleration()
        patch_kit_theme_bridge()
        install_control_paint()
        patch_widget_paint_bridge()
        patch_config_row_background()
        patch_ok_style_sheet_override()
        MainWindow._sync_system_accent_color = _patched_sync_system_accent_color
        if is_kit_window:
            MainWindow._sync_kit_theme = _patched_sync_kit_theme
            MainWindow.apply_navigation_state = _patched_apply_navigation_state
            MainWindow.resizeEvent = _patched_main_resize_event
        MainWindow.__init__ = patched_main_init
        patch_onetime_task_tab()
        patch_combat_config_forms()
        patch_about_content_layout()
        patch_window_layout()
        _PATCH_INSTALLED = True
        logger.info("Endfield UI Theme Patch installed successfully.")
    except Exception as exc:
        logger.warning("Failed to hook MainWindow with Endfield UI patch: %s", exc)


def patch_combat_config_forms() -> None:
    """Move battle fields out of task/account forms without changing their stored schema."""
    from ok.ui.qt.tasks.ConfigCard import ConfigContentMixin

    from src.gui.EndfieldConfigContent import visible_config_types
    from src.gui.GlobalConfigTab import GlobalConfigTab

    collect_cards = GlobalConfigTab._collect_cards
    if not getattr(collect_cards, "_endfield_patched", False):

        def _collect_without_battle(self: Any) -> list:
            return [entry for entry in collect_cards(self) if entry[0] != "战斗配置"]

        _collect_without_battle._endfield_patched = True  # type: ignore
        GlobalConfigTab._collect_cards = _collect_without_battle

    with suppress(Exception):
        from ok.ui.qt.tasks.config_form import ConfigContentMixin as KitConfigContentMixin  # type: ignore

        kit_orig = KitConfigContentMixin._init_config_content
        if not getattr(kit_orig, "_endfield_patched", False):

            def _kit_init_content(
                self: Any,
                task: Any,
                config: Any,
                default_config: Any,
                config_description: Any,
                config_type: Any,
            ) -> None:
                config_type = visible_config_types(task, config, config_type)
                kit_orig(self, task, config, default_config, config_description, config_type)

            _kit_init_content._endfield_patched = True  # type: ignore
            KitConfigContentMixin._init_config_content = _kit_init_content

    original = ConfigContentMixin._init_config_content
    if getattr(original, "_endfield_patched", False):
        return

    def _init_content(
        self: Any,
        task: Any,
        config: Any,
        default_config: Any,
        config_description: Any,
        config_type: Any,
    ) -> None:
        config_type = visible_config_types(task, config, config_type)
        original(self, task, config, default_config, config_description, config_type)
        for key, row in self.config_widget_by_key.items():
            grouped = key in self.sub_configs_rules
            row.setProperty("configGroup", grouped)
            # Project editors can wrap the native label row inside their own panel.
            label_row = getattr(row, "_row", row)
            title = getattr(label_row, "title", None)
            if title is None or not isinstance(title, QLabel):
                continue
            label_row.setProperty("configGroup", grouped)
            label_row.setProperty("subConfig", bool(row.property("subConfig")))
            title.setProperty("configGroup", grouped)
            # Visibility dependencies do not imply a separate visual group.
            label_row.layout.setContentsMargins(38 if row.property("subConfig") else 14, 10, 14, 10)
            label_row.setMinimumHeight(max(64, label_row.minimumHeight()))
            label_row.title_layout.setSpacing(6)
            for styled in (label_row, title):
                styled.style().unpolish(styled)
                styled.style().polish(styled)
                styled.updateGeometry()
        self.viewLayout.setContentsMargins(0, 0, 0, 0)
        self._adjust_config_content_size()

    original_adjust = ConfigContentMixin._adjust_config_content_size

    def _adjust_content(self: Any) -> None:
        first = True
        for index in range(self.viewLayout.count()):
            widget = self.viewLayout.itemAt(index).widget()
            if widget is None:
                continue
            row = getattr(widget, "_row", widget)
            is_first = first and not widget.isHidden()
            if row.property("configFirst") != is_first:
                row.setProperty("configFirst", is_first)
                row.style().unpolish(row)
                row.style().polish(row)
                row.update()
            if not widget.isHidden():
                first = False
        original_adjust(self)

    ConfigContentMixin._adjust_config_content_size = _adjust_content
    _init_content._endfield_patched = True  # type: ignore
    ConfigContentMixin._init_config_content = _init_content


def patch_about_content_layout() -> None:
    """Give project links and update status the available text width."""
    from ok.ui.qt import about as about_pkg
    from ok.ui.qt.about import AboutTab as about_tab_mod
    from ok.ui.qt.about.AboutTab import AboutTab
    from ok.ui.qt.about.LinksBar import LinksBar
    from ok.ui.qt.about.ProjectCard import ProjectCard
    from ok.ui.qt.about.UpdateCard import UpdateCard

    kit_project_cls = getattr(about_tab_mod, "ProjectCard", None)

    about_resize = AboutTab.resizeEvent
    if not getattr(about_resize, "_endfield_patched", False):
        about_init = AboutTab.__init__
        about_show = AboutTab.showEvent

        def _sync_about_project_columns(tab: Any) -> None:
            if not isValid(tab):
                return
            group = getattr(tab, "group", None)
            if group is not None:
                cards = group.findChildren(ProjectCard)
                viewport_fn = getattr(tab, "viewport", None)
                avail_width = viewport_fn().width() if callable(viewport_fn) else tab.width()
            else:
                cards = tab.findChildren(kit_project_cls) if kit_project_cls is not None else []
                scroll = tab.findChild(QScrollArea)
                vp_width = scroll.viewport().width() if scroll is not None else 0
                avail_width = vp_width if vp_width > 100 else tab.width()
            if not cards:
                return
            columns = 2 if avail_width >= 1000 else 1
            if getattr(tab, "_endfield_project_columns", None) == columns:
                return
            tab._endfield_project_columns = columns
            parent_widget = cards[0].parentWidget()
            grid = parent_widget.layout() if parent_widget is not None else None
            if grid is None:
                return
            for card in cards:
                grid.removeWidget(card)
            for index, card in enumerate(cards):
                grid.addWidget(card, index // columns, index % columns)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1 if columns == 2 else 0)
            if group is not None:
                group.updateGeometry()
            elif parent_widget is not None:
                parent_widget.updateGeometry()

        class _AboutViewportWatcher(QObject):
            def __init__(self, tab: Any) -> None:
                super().__init__(tab)
                self._tab = tab

            def eventFilter(self, watched: Any, event: Any) -> bool:
                if event.type() in (QEvent.Type.Resize, QEvent.Type.Show):
                    _sync_about_project_columns(self._tab)
                return super().eventFilter(watched, event)

        def _about_init(self: Any, *args: Any, **kwargs: Any) -> None:
            about_init(self, *args, **kwargs)
            with suppress(Exception):
                from ok.ui.qt.kit.theme import theme as kit_theme_mgr

                kit_theme_mgr.uninstall(self)
            self.setAutoFillBackground(False)
            self.setStyleSheet(
                "QScrollArea, QWidget#qt_scrollarea_viewport, QWidget#scrollContents "
                "{ background: transparent; background-color: transparent; border: none; }"
            )
            scroll = self.findChild(QScrollArea)
            if scroll is not None:
                scroll.setAutoFillBackground(False)
                if scroll.viewport() is not None:
                    scroll.viewport().setAutoFillBackground(False)
                    watcher = _AboutViewportWatcher(self)
                    self._endfield_viewport_watcher = watcher
                    scroll.viewport().installEventFilter(watcher)
                if scroll.widget() is not None:
                    scroll.widget().setAutoFillBackground(False)

        def _about_show(self: Any, event: Any) -> None:
            about_show(self, event)
            _sync_about_project_columns(self)
            QTimer.singleShot(0, lambda t=self: _sync_about_project_columns(t))

        def _about_resize(self: Any, event: Any) -> None:
            about_resize(self, event)
            _sync_about_project_columns(self)

        _about_resize._endfield_patched = True  # type: ignore
        AboutTab.__init__ = _about_init
        AboutTab.showEvent = _about_show
        AboutTab.resizeEvent = _about_resize

    if kit_project_cls is not None and kit_project_cls is not ProjectCard:
        kit_proj_init = kit_project_cls.__init__
        if not getattr(kit_proj_init, "_endfield_patched", False):

            def _kit_project_init(self: Any, *args: Any, **kwargs: Any) -> None:
                kit_proj_init(self, *args, **kwargs)
                self.setFixedHeight(72)
                self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
                self.url_label.setText(self.url)

            kit_proj_resize = kit_project_cls.resizeEvent

            def _kit_project_resize(self: Any, event: Any) -> None:
                kit_proj_resize(self, event)
                width = max(40, self.url_label.width())
                self.url_label.setText(self.url_label.fontMetrics().elidedText(self.url, Qt.ElideRight, width))

            _kit_project_init._endfield_patched = True  # type: ignore
            kit_project_cls.__init__ = _kit_project_init
            kit_project_cls.resizeEvent = _kit_project_resize

    links_init = LinksBar.__init__
    if not getattr(links_init, "_endfield_patched", False):

        def _links_init(self: Any, *args: Any, **kwargs: Any) -> None:
            links_init(self, *args, **kwargs)
            self._endfield_links = [(b, b.text(), b.sizeHint().width()) for b in self.findChildren(QPushButton)]
            self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.setMinimumWidth(0)
            for button, text, _ in self._endfield_links:
                button.setToolTip(text)

        links_resize = LinksBar.resizeEvent

        def _links_resize(self: Any, event: Any) -> None:
            links_resize(self, event)
            items = self._endfield_links
            required = sum(width for _, _, width in items) + len(items) * self.layout.spacing() + 20
            compact = self.width() < required
            for button, text, width in items:
                button.setText("" if compact else text)
                button.setFixedWidth(34 if compact else width)

        _links_init._endfield_patched = True  # type: ignore
        LinksBar.__init__ = _links_init
        LinksBar.resizeEvent = _links_resize

    project_init = ProjectCard.__init__
    if not getattr(project_init, "_endfield_patched", False):

        def _project_init(self: Any, *args: Any, **kwargs: Any) -> None:
            project_init(self, *args, **kwargs)
            self.contentLabel.setText(self.url)
            self.contentLabel.setMaximumWidth(16777215)
            self.contentLabel.setWordWrap(False)
            self.contentLabel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.titleLabel.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
            self.titleLabel.setToolTip(self.titleLabel.text())
            self.vBoxLayout.setAlignment(self.titleLabel, Qt.AlignmentFlag(0))
            self.vBoxLayout.setAlignment(self.contentLabel, Qt.AlignmentFlag(0))
            self.hBoxLayout.setStretch(self.hBoxLayout.indexOf(self.vBoxLayout), 1)
            for index in range(self.hBoxLayout.count()):
                if self.hBoxLayout.itemAt(index).spacerItem() is not None:
                    self.hBoxLayout.setStretch(index, 0)
            self.setFixedHeight(72)
            self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
            for label in (self.titleLabel, self.contentLabel):
                font = label.font()
                font.setPointSize(9)
                label.setFont(font)

        _project_init._endfield_patched = True  # type: ignore
        ProjectCard.__init__ = _project_init
        project_resize = ProjectCard.resizeEvent

        def _project_resize(self: Any, event: Any) -> None:
            project_resize(self, event)
            self.hBoxLayout.activate()
            width = max(0, self.vBoxLayout.geometry().width())
            for label, text in ((self.titleLabel, self.titleLabel.toolTip()), (self.contentLabel, self.url)):
                label.setText(label.fontMetrics().elidedText(text, Qt.ElideRight, width))

        ProjectCard.resizeEvent = _project_resize

    update_init = UpdateCard.__init__
    if not getattr(update_init, "_endfield_patched", False):

        def _update_init(self: Any, *args: Any, **kwargs: Any) -> None:
            update_init(self, *args, **kwargs)
            if hasattr(self, "status_label") and hasattr(self, "controls_layout"):
                self.status_label.setMaximumWidth(16777215)
                idx = self.controls_layout.indexOf(self.status_label)
                if idx >= 0:
                    self.controls_layout.setStretch(idx, 1)
                for index in range(self.controls_layout.count()):
                    item = self.controls_layout.itemAt(index)
                    if item is not None and item.spacerItem() is not None:
                        self.controls_layout.setStretch(index, 0)

        _update_init._endfield_patched = True  # type: ignore
        UpdateCard.__init__ = _update_init
    _ = about_pkg


def patch_theme_acceleration() -> None:
    """包装 qfluentwidgets.setTheme 启用 lazy=True，避免全树同步重新计算 QSS 阻塞主线程。"""
    try:
        import qfluentwidgets  # type: ignore

        orig_set_theme = getattr(qfluentwidgets, "setTheme", None)
        if orig_set_theme and not getattr(orig_set_theme, "_endfield_patched", False):

            def _fast_set_theme(theme: Any, save: bool = False, lazy: bool = True) -> None:
                orig_set_theme(theme, save=save, lazy=True)

            _fast_set_theme._endfield_patched = True  # type: ignore
            qfluentwidgets.setTheme = _fast_set_theme  # type: ignore
            logger.info("qfluentwidgets.setTheme accelerated with lazy=True")
    except Exception as exc:
        logger.warning("Failed to patch setTheme acceleration: %s", exc)

    try:
        setting_tab_module = importlib.import_module("ok.ui.qt.settings.SettingTab")
        orig = getattr(setting_tab_module, "setTheme", None)
        if orig is not None and not getattr(orig, "_endfield_patched", False):

            def _fast_set_theme_tab(theme: Any, save: bool = False, lazy: bool = True) -> None:
                orig(theme, save=save, lazy=True)

            _fast_set_theme_tab._endfield_patched = True  # type: ignore
            setting_tab_module.setTheme = _fast_set_theme_tab  # type: ignore
            logger.info("SettingTab.setTheme accelerated with lazy=True")
    except Exception as exc:
        logger.debug("Failed to patch SettingTab.setTheme: %s", exc)

    try:
        from ok.ui.qt.util import touch_scroll  # type: ignore

        guard_cls = getattr(touch_scroll, "_TouchScrollClickGuard", None)
        orig_filter = getattr(guard_cls, "eventFilter", None)
        if guard_cls is not None and orig_filter is not None and not getattr(orig_filter, "_endfield_patched", False):
            press_type = QEvent.Type.MouseButtonPress
            release_type = QEvent.Type.MouseButtonRelease

            def _fast_touch_event_filter(self: Any, obj: Any, event: Any) -> bool:
                if not getattr(self, "_active", True):
                    return False
                etype = event.type()
                if etype != press_type and (etype != release_type or not getattr(self, "dragged", False)):
                    return False
                return orig_filter(self, obj, event)

            _fast_touch_event_filter._endfield_patched = True  # type: ignore
            guard_cls.eventFilter = _fast_touch_event_filter
            logger.info("touch_scroll eventFilter accelerated with mouse-event short-circuit")
    except Exception as exc:
        logger.debug("Failed to patch touch_scroll eventFilter: %s", exc)


def patch_ok_style_sheet_override() -> None:
    """把终末地覆写规则追加到 ok 自己的控件级样式表面。"""
    try:
        from qfluentwidgets.common.config import isDarkTheme  # type: ignore

        orig_content = OkStyleSheet.content
        if getattr(orig_content, "_endfield_patched", False):
            return

        def _content(self: Any, theme: Any = Theme.AUTO) -> str:
            base = orig_content(self, theme)
            dark = isDarkTheme() if theme == Theme.AUTO else theme == Theme.DARK
            return base + "\n/* ENDFIELD-WIDGET-SCOPE */" + _widget_scope_override_qss(dark)

        _content._endfield_patched = True  # type: ignore
        OkStyleSheet.content = _content
        logger.info("Endfield ok stylesheet override installed")
    except Exception as exc:
        logger.debug("Failed to patch ok stylesheet content: %s", exc)


def patch_config_row_background() -> None:
    """让 ok 的配置行（#configRow，普通 QWidget）真正画出 QSS 分隔线。"""
    try:
        from ok import og  # type: ignore
        from ok.ui.qt.common.design_system import DesignToken  # type: ignore
        from ok.ui.qt.settings.GlobalConfigTab import GlobalConfigTab
        from ok.ui.qt.tasks.LabelAndMultiSelection import LabelAndMultiSelection
        from ok.ui.qt.tasks.LabelAndWidget import LabelAndWidget  # type: ignore
        from ok.ui.qt.tasks.ModifyListDialog import ModifyListDialog
        from ok.ui.qt.tasks.ModifyListItem import ModifyListItem

        from src.core.sequence_parser import parse_sequence_list

        orig_init = LabelAndWidget.__init__
        if getattr(orig_init, "_endfield_patched", False):
            return

        def _patched_label_init(self: Any, *args: Any, **kwargs: Any) -> None:
            orig_init(self, *args, **kwargs)
            with suppress(Exception):
                self.setAttribute(Qt.WA_StyledBackground, True)
                self.layout.setStretch(0, 1)
                self.layout.setStretch(1, 0)
                self.title.setText(display_title(self.title.text()))
                self.title.setWordWrap(True)
                self.setMinimumHeight(64)
                self.title.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                self.title_layout.setSpacing(6)
                self.layout.setContentsMargins(14, 10, 14, 10)
                content = getattr(self, "contentLabel", None)
                if content is not None:
                    content.setMinimumWidth(0)

        original_add_widget = LabelAndWidget.add_widget
        original_add_layout = LabelAndWidget.add_layout

        def _add_widget(self: Any, widget: QWidget, stretch: int = 1) -> None:
            original_add_widget(self, widget, stretch=0)

        def _add_layout(self: Any, layout: Any, stretch: int = 1) -> None:
            original_add_layout(self, layout, stretch=0)

        LabelAndWidget.add_widget = _add_widget
        LabelAndWidget.add_layout = _add_layout
        _patched_label_init._endfield_patched = True  # type: ignore
        LabelAndWidget.__init__ = _patched_label_init

        def _list_update_value(self: Any) -> None:
            """列表行按项展示；逗号规则拆分，超宽文本可换行。"""
            items = self.config.get(self.key)
            if self.options_available is not None:
                items = [og.app.tr(item) for item in items]
            else:
                items = parse_sequence_list(items)
            metrics = self.list_text.fontMetrics()
            items = [
                "\u200b".join(item) if metrics.horizontalAdvance(item) > DesignToken.CONTROL_MAX_WIDTH else item
                for item in items
            ]
            self.list_text.setWordWrap(True)
            self.list_text.setMaximumWidth(DesignToken.CONTROL_MAX_WIDTH)
            self.list_text.setText("\n".join(items))

        ModifyListItem.update_value = _list_update_value

        original_list_confirm = ModifyListDialog.confirm

        def _list_confirm(self: Any) -> None:
            """确认时把逗号串规范为独立列表项；取消路径不改写配置。"""
            if self.options_available is None:
                items = [self.list_widget.item(i).text() for i in range(self.list_widget.count())]
                normalized = parse_sequence_list(items)
                if normalized != items:
                    self.list_widget.clear()
                    self.list_widget.addItems(normalized)
            original_list_confirm(self)

        ModifyListDialog.confirm = _list_confirm

        original_multi_init = LabelAndMultiSelection.__init__

        class _OptionColumn(QWidget):
            def __init__(self, parent: QWidget) -> None:
                super().__init__(parent)
                self._height_timer = QTimer(self)
                self._height_timer.setSingleShot(True)
                self._height_timer.timeout.connect(self._sync_height)
                parent.installEventFilter(self)

            def _schedule_height(self) -> None:
                timer = getattr(self, "_height_timer", None)
                if timer is not None and not timer.isActive():
                    timer.start(0)

            def _sync_height(self) -> None:
                layout = self.layout()
                row = self.parentWidget()
                if layout is None or row is None:
                    return
                required = max(layout.minimumSize().height(), layout.totalHeightForWidth(self.width()))
                if self.minimumHeight() != required:
                    self.setMinimumHeight(required)
                margins = row.layout.contentsMargins()
                height = max(64, required + margins.top() + margins.bottom())
                if row.minimumHeight() != height:
                    row.setMinimumHeight(height)
                    row.updateGeometry()

            def event(self, event: Any) -> bool:
                result = super().event(event)
                if event.type() in (QEvent.LayoutRequest, QEvent.Resize, QEvent.FontChange, QEvent.StyleChange):
                    self._schedule_height()
                return result

            def eventFilter(self, watched: Any, event: Any) -> bool:
                if event.type() in (QEvent.LayoutRequest, QEvent.FontChange, QEvent.StyleChange) or (
                    event.type() == QEvent.Resize and event.size().width() != event.oldSize().width()
                ):
                    self._schedule_height()
                return super().eventFilter(watched, event)

        def _multi_init(self: Any, *args: Any, **kwargs: Any) -> None:
            original_multi_init(self, *args, **kwargs)
            old = self.content_layout
            column = _OptionColumn(self)
            column.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Minimum)
            column.setFixedWidth(180)
            rows = QVBoxLayout(column)
            rows.setContentsMargins(0, 0, 0, 0)
            rows.setSpacing(10)
            for option in self.check_boxes:
                option.setParent(column)
                option.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
                option.setMinimumHeight(24)
                option.checkbox.setFixedSize(20, 20)
                option.label.setObjectName("optionText")
                option.label.setWordWrap(True)
                option.label.setAlignment(Qt.AlignLeft | Qt.AlignTop)
                option.layout().setContentsMargins(0, 0, 0, 0)
                option.layout().setSpacing(8)
                option.layout().setAlignment(option.label, Qt.AlignmentFlag(0))
                rows.addWidget(option)
            self.layout.replaceWidget(old, column)
            old.hide()
            old.deleteLater()
            self.content_layout = column
            self.layout.setStretch(0, 1)
            self.layout.setStretch(2, 0)
            self.layout.setAlignment(column, Qt.AlignRight | Qt.AlignVCenter)
            required = max(rows.minimumSize().height(), rows.totalHeightForWidth(180))
            column.setMinimumHeight(required)
            margins = self.layout.contentsMargins()
            self.setMinimumHeight(max(64, required + margins.top() + margins.bottom()))

        LabelAndMultiSelection.__init__ = _multi_init

        original_global_init = GlobalConfigTab.__init__

        def _global_init(self: Any, *args: Any, **kwargs: Any) -> None:
            original_global_init(self, *args, **kwargs)
            view_layout = getattr(self, "viewLayout", None)
            if view_layout is not None:
                view_layout.setContentsMargins(0, 0, 0, 0)
                for index in range(view_layout.count()):
                    row = view_layout.itemAt(index).widget()
                    if row is not None and not row.property("subConfig"):
                        row.setMinimumHeight(max(64, row.minimumHeight()))

        GlobalConfigTab.__init__ = _global_init
        logger.info("Endfield config row background bridge installed")
    except Exception as exc:
        logger.debug("Failed to patch config row background: %s", exc)


def patch_widget_paint_bridge() -> None:
    """接管 QFluentWidgets 自绘卡片背景，实现全站页面统一终末地样式。"""
    try:
        from qfluentwidgets import CardWidget, SettingCard  # type: ignore
        from qfluentwidgets.common import style_sheet as qss_module  # type: ignore
        from qfluentwidgets.components.settings.expand_setting_card import (  # type: ignore
            ExpandBorderWidget,
            ExpandSettingCard,
            HeaderSettingCard,
        )

        def _paint_card_panel(target: Any, owner: Any) -> None:
            colors = palette(qconfig.theme == Theme.DARK)
            hovered = owner.underMouse()
            row = hasattr(owner, "_endfield_entry_index")
            painter = QPainter(target)
            rect = target.rect().adjusted(0, 0, -1, -1)
            painter.fillRect(rect, QColor(colors["row_hover"] if row and hovered else colors["panel"]))
            pen = QPen(QColor(colors["border_hover"] if hovered and not row else colors["border"]))
            pen.setWidth(1)
            painter.setPen(pen)
            painter.setBrush(Qt.NoBrush)
            if getattr(owner, "_endfield_join_top", False):
                edge = target.rect()
                painter.drawPolyline(QPolygon([edge.topLeft(), edge.bottomLeft(), edge.bottomRight(), edge.topRight()]))
            else:
                painter.drawRect(rect)
            painter.end()

        def _styled_paint(self: Any, _event: Any) -> None:
            target = self
            viewport_getter = getattr(self, "viewport", None)
            if callable(viewport_getter):
                viewport = viewport_getter()
                if isinstance(viewport, QWidget):
                    target = viewport
            _paint_card_panel(target, self)

        def _empty_paint(self: Any, _event: Any) -> None:
            return

        SettingCard.paintEvent = _styled_paint
        CardWidget.paintEvent = _styled_paint
        ExpandSettingCard.paintEvent = _styled_paint
        HeaderSettingCard.paintEvent = _styled_paint
        ExpandBorderWidget.paintEvent = _empty_paint

        if not getattr(SettingCard.__init__, "_endfield_entry_sized", False):
            original_setting_init = SettingCard.__init__

            def _setting_init(self: Any, *args: Any, **kwargs: Any) -> None:
                original_setting_init(self, *args, **kwargs)
                self.titleLabel.setText(display_title(self.titleLabel.text()))
                self.setFixedHeight(56)
                style_setting_header(self)

            _setting_init._endfield_entry_sized = True  # type: ignore
            SettingCard.__init__ = _setting_init  # type: ignore

        if not getattr(ExpandSettingCard.__init__, "_endfield_patched", False):
            orig_expand_init = ExpandSettingCard.__init__

            from src.gui.components.EndfieldTacticalDrawer import (
                _DRAWERS,
                card_has_configuration,
                open_card_drawer,
            )

            def _adjust_view_size(self: Any) -> None:
                self.setFixedHeight(self.card.height())
                self.card.expandButton.setVisible(card_has_configuration(self))
                if not self.isExpand:
                    self.view.hide()
                else:
                    layout = self.viewLayout
                    height = (
                        layout.totalHeightForWidth(max(1, self.view.width()))
                        if layout.hasHeightForWidth()
                        else layout.sizeHint().height()
                    )
                    self.view.setMinimumHeight(max(layout.minimumSize().height(), height))
                    self.view.updateGeometry()

            def _settle_height(self: Any) -> None:
                self.expandAni.stop()
                self._adjustViewSize()

            def _set_expand(self: Any, expanded: bool) -> None:
                if expanded:
                    if self.isVisible():
                        open_card_drawer(self)
                else:
                    entry = _DRAWERS.get(id(self.window()))
                    if entry is not None and entry[0]._source_card is self:
                        entry[0].close_drawer()

            orig_expand_resize = ExpandSettingCard.resizeEvent
            orig_expand_hide = ExpandSettingCard.hideEvent

            def _expand_resize(self: Any, event: Any) -> None:
                orig_expand_resize(self, event)
                self._adjustViewSize()

            def _expand_hide(self: Any, event: Any) -> None:
                _set_expand(self, False)
                orig_expand_hide(self, event)

            def _expand_init(self: Any, *args: Any, **kwargs: Any) -> None:
                orig_expand_init(self, *args, **kwargs)
                self.expandAni.stop()
                self.scrollLayout.removeWidget(self.spaceWidget)
                self.spaceWidget.hide()
                self.view.hide()
                style_expand_header(self)

            original_header_filter = HeaderSettingCard.eventFilter

            def _header_filter(self: Any, obj: Any, event: Any) -> bool:
                if obj is self and event.type() in (QEvent.MouseButtonPress, QEvent.MouseButtonRelease):
                    return False
                return original_header_filter(self, obj, event)

            HeaderSettingCard.eventFilter = _header_filter

            _expand_init._endfield_patched = True  # type: ignore
            ExpandSettingCard._endfield_settle_height = _settle_height  # type: ignore
            ExpandSettingCard._adjustViewSize = _adjust_view_size  # type: ignore
            ExpandSettingCard.setExpand = _set_expand  # type: ignore
            ExpandSettingCard.resizeEvent = _expand_resize  # type: ignore
            ExpandSettingCard.hideEvent = _expand_hide  # type: ignore
            ExpandSettingCard.__init__ = _expand_init  # type: ignore

        from ok.ui.qt.tasks.TaskCard import TaskCard  # type: ignore

        if not getattr(TaskCard.__init__, "_endfield_patched", False):
            orig_taskcard_init = TaskCard.__init__

            def _taskcard_init(self: Any, *args: Any, **kwargs: Any) -> None:
                from src.gui.EndfieldPrimitives import EndfieldElidedLabel

                orig_taskcard_init(self, *args, **kwargs)
                for attr in ("titleLabel", "contentLabel"):
                    old = getattr(self.card, attr)
                    label = EndfieldElidedLabel(old.text(), self.card)
                    label.setObjectName(old.objectName())
                    label.setFont(old.font())
                    label.setAlignment(old.alignment())
                    label.setToolTip(old.text())
                    label.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Preferred)
                    self.header_text_layout.replaceWidget(old, label)
                    label.setVisible(not old.isHidden())
                    old.hide()
                    old.deleteLater()
                    setattr(self.card, attr, label)
                style_expand_header(self)
                update_task_status(self)
                apply_native_card_panel(self)

            _taskcard_init._endfield_patched = True  # type: ignore
            TaskCard.__init__ = _taskcard_init  # type: ignore
            original_update_buttons = TaskCard.update_buttons

            def _taskcard_update(self: Any, task: Any) -> None:
                original_update_buttons(self, task)
                update_task_status(self)

            TaskCard.update_buttons = _taskcard_update  # type: ignore

        from ok.ui.qt.widget.Card import Card
        from ok.ui.qt.widget.Tab import Tab

        if not getattr(Tab.__init__, "_endfield_patched", False):
            from qfluentwidgets.common.style_sheet import getStyleSheet as get_fluent_qss  # type: ignore

            original_tab_init = Tab.__init__
            original_tab_show = Tab.showEvent

            def _refresh_tab_qss(tab_self: Any) -> None:
                if not isValid(tab_self):
                    return
                want_dark = qconfig.theme == Theme.DARK
                if getattr(tab_self, "_endfield_tab_dark", None) == want_dark and not tab_self.property("dirty-qss"):
                    return
                tab_self._endfield_tab_dark = want_dark
                tab_self.setProperty("dirty-qss", False)
                with suppress(Exception):
                    tab_self.setStyleSheet(get_fluent_qss(OkStyleSheet.TAB, Theme.DARK if want_dark else Theme.LIGHT))

            def _on_tab_theme_changed(tab_self: Any, *_args: Any) -> None:
                if not isValid(tab_self):
                    return
                if tab_self.isVisible():
                    _refresh_tab_qss(tab_self)
                else:
                    tab_self.setProperty("dirty-qss", True)

            def _disconnect_tab_slot(slot: Any) -> None:
                with suppress(Exception):
                    qconfig.themeChanged.disconnect(slot)

            def _tab_init(self: Any, *args: Any, **kwargs: Any) -> None:
                original_tab_init(self, *args, **kwargs)
                with suppress(Exception):
                    from ok.ui.qt.kit.theme import theme as kit_theme_mgr

                    kit_theme_mgr.uninstall(self)
                    self.setStyleSheet("")
                self.setAutoFillBackground(False)
                if self.viewport() is not None:
                    self.viewport().setAutoFillBackground(False)
                if getattr(self, "view", None) is not None:
                    self.view.setAutoFillBackground(False)
                self.vBoxLayout.setContentsMargins(16, 16, 16, 16)
                self.vBoxLayout.setSpacing(12)
                self._endfield_tab_dark = None
                _refresh_tab_qss(self)
                slot = MethodType(_on_tab_theme_changed, self)
                self._endfield_tab_theme_slot = slot
                with suppress(Exception):
                    qconfig.themeChanged.connect(slot)
                    self.destroyed.connect(lambda *_a, s=slot: _disconnect_tab_slot(s))

            def _tab_show(self: Any, event: Any) -> None:
                _refresh_tab_qss(self)
                original_tab_show(self, event)

            _tab_init._endfield_patched = True  # type: ignore
            Tab.__init__ = _tab_init  # type: ignore
            Tab.showEvent = _tab_show  # type: ignore

        if not getattr(Card.__init__, "_endfield_patched", False):
            original_card_init = Card.__init__

            def _panel_init(self: Any, *args: Any, **kwargs: Any) -> None:
                original_card_init(self, *args, **kwargs)
                style_panel_title(self)

            _panel_init._endfield_patched = True  # type: ignore
            Card.__init__ = _panel_init  # type: ignore

        logger.info("Endfield card paint bridge installed")

        orig_fluent_content = qss_module.FluentStyleSheet.content
        if not getattr(orig_fluent_content, "_endfield_patched", False):
            from qfluentwidgets.common.config import isDarkTheme  # type: ignore

            def _fluent_content(self: Any, theme: Any = Theme.AUTO) -> str:
                base = orig_fluent_content(self, theme)
                dark = isDarkTheme() if theme == Theme.AUTO else theme == Theme.DARK
                return base + "\n/* ENDFIELD-WIDGET-SCOPE */" + _widget_scope_override_qss(dark)

            _fluent_content._endfield_patched = True  # type: ignore
            qss_module.FluentStyleSheet.content = _fluent_content  # type: ignore
            logger.info("Endfield widget-scope QSS override installed")
    except Exception as exc:
        logger.warning("Failed to install card paint bridge: %s", exc)

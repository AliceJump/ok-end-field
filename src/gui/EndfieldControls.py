"""Square geometry on Fluent and ok-script 3.x kit controls while retaining native state and input handling."""

from collections import OrderedDict
from contextlib import suppress
from typing import Any

from PySide6.QtCore import QAbstractAnimation, QEvent, QObject, QRectF, QSize, Qt, QVariantAnimation  # type: ignore
from PySide6.QtGui import QColor, QFont, QFontMetrics, QIcon, QPainter, QPainterPath, QPen, QRegion  # type: ignore
from PySide6.QtWidgets import QCheckBox, QLabel, QStyle, QStyleOptionButton  # type: ignore
from qfluentwidgets import LineEdit, Theme, qconfig  # type: ignore
from qfluentwidgets.common.icon import FluentIconBase  # type: ignore
from qfluentwidgets.components.widgets.button import (  # type: ignore
    HyperlinkButton,
    PrimaryPushButton,
    PushButton,
    TransparentPushButton,
)
from qfluentwidgets.components.widgets.check_box import CheckBox, CheckBoxIcon  # type: ignore
from qfluentwidgets.components.widgets.list_view import ListItemDelegate  # type: ignore
from qfluentwidgets.components.widgets.switch_button import Indicator, SwitchButton  # type: ignore
from shiboken6 import isValid  # type: ignore

from src.gui.EndfieldPrimitives import (
    KEYBOARD_REASONS,
    MECH_CURVE,
    WIPE_MS,
    cut_path,
    cut_polygon,
    draw_fluent_icon,
    draw_focus_ring,
    snap_wipe_split,
    widget_pointer_hovered,
)
from src.gui.EndfieldTheme import DARK, LIGHT, TRI_STRIP, palette
from src.gui.EndfieldTypography import field_font, ui_font

_MONO_ICON_CACHE_MAX = 256
_MONO_ICON_CACHE: OrderedDict[int, bool] = OrderedDict()


def _is_mono_qicon(source: QIcon, checker: Any) -> bool:
    key = int(source.cacheKey())
    cached = _MONO_ICON_CACHE.get(key)
    if cached is not None:
        _MONO_ICON_CACHE.move_to_end(key)
        return cached
    mono = bool(checker(source))
    _MONO_ICON_CACHE[key] = mono
    while len(_MONO_ICON_CACHE) > _MONO_ICON_CACHE_MAX:
        _MONO_ICON_CACHE.popitem(last=False)
    return mono


def _dark() -> bool:
    return qconfig.theme == Theme.DARK


class _ChildPaintSuppressor(QObject):
    """Suppress native child QLabel painting inside kit.Button so paintEvent renders everything cleanly."""

    def eventFilter(self, _watched: QObject, event: QEvent) -> bool:
        return event.type() == QEvent.Type.Paint


_PAINT_SUPPRESSOR: _ChildPaintSuppressor | None = None


def _paint_suppressor() -> _ChildPaintSuppressor:
    global _PAINT_SUPPRESSOR
    if _PAINT_SUPPRESSOR is None:
        _PAINT_SUPPRESSOR = _ChildPaintSuppressor()
    return _PAINT_SUPPRESSOR


def install_control_paint() -> None:
    if getattr(Indicator._drawBackground, "_endfield_patched", False):
        return

    original_init = Indicator.__init__
    original_indicator_focus_in = Indicator.focusInEvent
    original_indicator_focus_out = Indicator.focusOutEvent
    original_switch_set_checked = SwitchButton.setChecked

    def indicator_init(self: Any, parent: Any) -> None:
        original_init(self, parent)
        self._endfield_keyboard_focus = False
        self.setFocusPolicy(Qt.TabFocus)
        with suppress(Exception):
            qconfig.themeChanged.connect(self.update)

    def indicator_focus_in(self: Any, event: Any) -> None:
        self._endfield_keyboard_focus = event.reason() in KEYBOARD_REASONS
        original_indicator_focus_in(self, event)

    def indicator_focus_out(self: Any, event: Any) -> None:
        self._endfield_keyboard_focus = False
        original_indicator_focus_out(self, event)

    def switch_set_checked(self: Any, is_checked: bool) -> None:
        instant = not self.isVisible() or self.signalsBlocked()
        original_switch_set_checked(self, is_checked)
        if instant and hasattr(self, "indicator") and hasattr(self.indicator, "slideAni"):
            self.indicator.slideAni.stop()
        self._updateText()
        self.indicator.update()

    def background(self: Any, painter: QPainter) -> None:
        colors = palette(_dark())
        enabled, checked = self.isEnabled(), self.isChecked()
        if not enabled:
            fill = colors["disabled_bg"]
        elif checked:
            fill = colors["signal"]
        else:
            fill = colors["border"] if (self.isHover or self.isPressed) else colors["chip"]
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(fill))
        painter.drawRect(self.rect())
        painter.restore()

    def slider(self: Any, painter: QPainter) -> None:
        colors = palette(_dark())
        if not self.isEnabled():
            color = colors["disabled_text"]
        elif self.isChecked():
            color = colors["on_signal"]
        else:
            # 白色旋钮在浅灰轨道上几乎看不见，关闭态统一用次要文字色
            color = colors["muted"]
        side = self.height() - 6
        if self.slideAni.state() == QAbstractAnimation.State.Running:
            knob_x = int(self.sliderX) - 2
        else:
            knob_x = (self.width() - side - 3) if self.isChecked() else 3
        painter.save()
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRect(knob_x, 3, side, side)
        if self.hasFocus() and self.isEnabled() and getattr(self, "_endfield_keyboard_focus", False):
            draw_focus_ring(painter, QRectF(self.rect()), colors["text"], inset=0)
        painter.restore()

    def checkbox_paint(self: Any, event: Any) -> None:
        QCheckBox.paintEvent(self, event)
        painter = QPainter(self)
        option = QStyleOptionButton()
        option.initFrom(self)
        rect = self.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, self)
        painter.setPen(self._borderColor())
        painter.setBrush(self._backgroundColor())
        painter.drawRect(rect.adjusted(0, 0, -1, -1))
        if not self.isEnabled():
            painter.setOpacity(0.8)
        if self.checkState() == Qt.Checked:
            CheckBoxIcon.ACCEPT.render(painter, rect)
        elif self.checkState() == Qt.PartiallyChecked:
            CheckBoxIcon.PARTIAL_ACCEPT.render(painter, rect)
        if self.hasFocus() and self.isEnabled():
            painter.setPen(QPen(QColor(palette(_dark())["text"]), 1, Qt.DotLine))
            painter.setBrush(Qt.NoBrush)
            painter.drawRect(rect.adjusted(1, 1, -2, -2))
        painter.end()

    original_line_init = LineEdit.__init__

    def line_init(self: Any, parent: Any = None) -> None:
        original_line_init(self, parent)
        # The native error-state color still takes precedence over these normal focus colors.
        self.setCustomFocusedBorderColor(LIGHT["accent"], DARK["accent"])

    background._endfield_patched = True  # type: ignore[attr-defined]
    Indicator.__init__ = indicator_init
    Indicator.focusInEvent = indicator_focus_in
    Indicator.focusOutEvent = indicator_focus_out
    Indicator._drawBackground = background
    Indicator._drawCircle = slider
    SwitchButton.setChecked = switch_set_checked
    CheckBox.paintEvent = checkbox_paint
    LineEdit.__init__ = line_init
    install_button_shape()
    install_list_rows()
    install_kit_switch_paint()
    install_kit_button_paint()
    install_kit_surfaces_paint()


def _cut_button(button: Any) -> bool:
    return isinstance(button, PushButton) and not isinstance(button, (TransparentPushButton, HyperlinkButton))


def install_button_shape() -> None:
    """Native push buttons: cut bottom-right corner, black icon on the yellow hover, keyboard-only focus."""
    original_post_init = PushButton._postInit
    original_resize = PushButton.resizeEvent
    original_focus_in = PushButton.focusInEvent
    original_focus_out = PushButton.focusOutEvent
    original_paint = PushButton.paintEvent

    def post_init(self: Any) -> None:
        original_post_init(self)
        self._endfield_keyboard_focus = False
        if _cut_button(self):
            self.setFocusPolicy(Qt.TabFocus)

    def resize_event(self: Any, event: Any) -> None:
        original_resize(self, event)
        if _cut_button(self) and self.height() >= 24:
            cut = 7 if self.height() <= 30 else 8
            self.setMask(QRegion(cut_polygon(self.width(), self.height(), cut).toPolygon()))

    def focus_in(self: Any, event: Any) -> None:
        self._endfield_keyboard_focus = event.reason() in KEYBOARD_REASONS
        original_focus_in(self, event)

    def focus_out(self: Any, event: Any) -> None:
        self._endfield_keyboard_focus = False
        original_focus_out(self, event)

    def paint_event(self: Any, event: Any) -> None:
        original_paint(self, event)
        if self.hasFocus() and getattr(self, "_endfield_keyboard_focus", False) and _cut_button(self):
            colors = palette(_dark())
            if self.isHover:
                ring = colors["on_signal"]
            else:
                ring = colors["on_go"] if isinstance(self, PrimaryPushButton) else colors["text"]
            cut = (7 if self.height() <= 30 else 8) if self.height() >= 24 else 0
            painter = QPainter(self)
            draw_focus_ring(painter, QRectF(self.rect()), ring, cut=cut)
            painter.end()

    def hover_icon(original: Any) -> Any:
        def draw_icon(self: Any, icon: Any, painter: Any, rect: Any, state: Any = QIcon.Off) -> None:
            # 悬停底色是信号黄，图标与文字一起换成黑色
            if self.isEnabled() and (self.isHover or self.isPressed) and isinstance(icon, FluentIconBase):
                icon = icon.icon(Theme.LIGHT)
            original(self, icon, painter, rect, state)

        return draw_icon

    PushButton._postInit = post_init
    PushButton.resizeEvent = resize_event
    PushButton.focusInEvent = focus_in
    PushButton.focusOutEvent = focus_out
    PushButton.paintEvent = paint_event
    PushButton._drawIcon = hover_icon(PushButton._drawIcon)
    PrimaryPushButton._drawIcon = hover_icon(PrimaryPushButton._drawIcon)


def install_kit_switch_paint() -> None:
    """ok-script 3.x kit Switch: sharp 0px signal-yellow track + square knob matching Endfield Indicator."""
    try:
        from ok.ui.qt.kit.switch import Switch
    except Exception:
        return

    if getattr(Switch.paintEvent, "_endfield_patched", False):
        return

    orig_init = Switch.__init__
    orig_focus_in = Switch.focusInEvent
    orig_focus_out = Switch.focusOutEvent
    orig_enter = Switch.enterEvent
    orig_leave = Switch.leaveEvent

    def switch_init(self: Any, *args: Any, **kwargs: Any) -> None:
        orig_init(self, *args, **kwargs)
        self.setFocusPolicy(Qt.TabFocus)
        with suppress(Exception):
            qconfig.themeChanged.connect(self.update)

    def switch_focus_in(self: Any, event: Any) -> None:
        self._keyboard_focus = event.reason() in KEYBOARD_REASONS
        orig_focus_in(self, event)
        self.update()

    def switch_focus_out(self: Any, event: Any) -> None:
        self._keyboard_focus = False
        orig_focus_out(self, event)
        self.update()

    def switch_enter(self: Any, event: Any) -> None:
        orig_enter(self, event)
        self.update()

    def switch_leave(self: Any, event: Any) -> None:
        orig_leave(self, event)
        self.update()

    def switch_paint(self: Any, _event: Any) -> None:
        colors = palette(_dark())
        enabled, checked = self.isEnabled(), self.isChecked()
        if self._animation.state() != QAbstractAnimation.State.Running:
            self._position = 1.0 if checked else 0.0
        pos = float(self._position)

        if not enabled:
            track_fill = colors["disabled_bg"]
            knob_fill = colors["disabled_text"]
        elif checked:
            track_fill = colors["signal"]
            knob_fill = colors["on_signal"]
        else:
            track_fill = colors["border"] if (self.underMouse() or self.isDown()) else colors["chip"]
            knob_fill = colors["muted"]

        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, False)
        painter.setPen(Qt.NoPen)
        painter.setBrush(QColor(track_fill))
        painter.drawRect(self.rect())

        side = self.height() - 6
        knob_x = round(3 + (self.width() - 6 - side) * pos)
        painter.setBrush(QColor(knob_fill))
        painter.drawRect(knob_x, 3, side, side)

        if self.hasFocus() and enabled and getattr(self, "_keyboard_focus", False):
            draw_focus_ring(painter, QRectF(self.rect()), colors["text"], inset=0)
        painter.end()

    switch_paint._endfield_patched = True  # type: ignore[attr-defined]
    Switch.__init__ = switch_init
    Switch.focusInEvent = switch_focus_in
    Switch.focusOutEvent = switch_focus_out
    Switch.enterEvent = switch_enter
    Switch.leaveEvent = switch_leave
    Switch.paintEvent = switch_paint


def _is_kit_stepper(button: Any) -> bool:
    return button.objectName() in ("numberMinus", "numberPlus")


def _kit_button_has_icon(source: Any) -> bool:
    if source is None:
        return False
    if isinstance(source, (str, FluentIconBase)):
        return bool(source)
    if isinstance(source, QIcon):
        return not source.isNull()
    return False


def _draw_kit_button_icon(painter: QPainter, source: Any, rect: QRectF, ink: str, enabled: bool) -> None:
    from ok.ui.qt.kit.icons import icon as kit_icon
    from ok.ui.qt.kit.icons import is_single_color, tinted_icon

    if isinstance(source, str):
        painter.save()
        if not enabled:
            painter.setOpacity(0.55)
        kit_icon(source, ink).paint(painter, rect.toRect())
        painter.restore()
        return
    if isinstance(source, FluentIconBase):
        draw_fluent_icon(painter, source, rect, ink, enabled)
        return
    if isinstance(source, QIcon) and not source.isNull():
        mono = _is_mono_qicon(source, is_single_color)
        painter.save()
        if not enabled:
            painter.setOpacity(0.55)
        target_icon = tinted_icon(source, ink) if mono else source
        target_icon.paint(painter, rect.toRect())
        painter.restore()


def install_kit_button_paint() -> None:
    """ok-script 3.x kit Button: cut-corner chip, 280ms signal-yellow wipe, live icon & kbd tinting."""
    try:
        from ok.ui.qt.kit.buttons import SIZES, Button
    except Exception:
        return

    if getattr(Button.paintEvent, "_endfield_patched", False):
        return

    orig_init = Button.__init__
    orig_set_text = Button.setText
    orig_set_hint = Button.set_hint
    orig_set_icon = Button.set_icon
    orig_set_variant = Button.set_variant
    orig_enter = Button.enterEvent
    orig_leave = Button.leaveEvent
    orig_focus_in = Button.focusInEvent
    orig_focus_out = Button.focusOutEvent
    orig_change = Button.changeEvent
    orig_set_fixed_width = Button.setFixedWidth
    orig_set_min_width = Button.setMinimumWidth
    orig_set_max_width = Button.setMaximumWidth
    orig_set_fixed_size = Button.setFixedSize
    orig_set_min_size = Button.setMinimumSize
    orig_set_max_size = Button.setMaximumSize

    def _fonts(self: Any) -> tuple[QFont, QFont]:
        small = self._size == "small"
        weight = QFont.Bold if self._variant == "primary" else QFont.DemiBold
        return ui_font(12 if small else 13, weight), field_font(10 if small else 11, label=True)

    def _set_wipe(self: Any, value: Any) -> None:
        self._ef_wipe = float(value)
        self.update()

    def _run_wipe(self: Any, target: float) -> None:
        ani = getattr(self, "_ef_wipe_ani", None)
        if ani is None:
            return
        ani.stop()
        ani.setStartValue(self._ef_wipe)
        ani.setEndValue(target)
        ani.start()

    def button_set_fixed_width(self: Any, width: int) -> None:
        self._ef_icon_only_min_width = None
        self._ef_icon_only_max_width = None
        orig_set_fixed_width(self, width)

    def button_set_min_width(self: Any, width: int) -> None:
        self._ef_icon_only_min_width = None
        orig_set_min_width(self, width)

    def button_set_max_width(self: Any, width: int) -> None:
        self._ef_icon_only_max_width = None
        orig_set_max_width(self, width)

    def button_set_fixed_size(self: Any, *args: Any) -> None:
        self._ef_icon_only_min_width = None
        self._ef_icon_only_max_width = None
        orig_set_fixed_size(self, *args)

    def button_set_min_size(self: Any, *args: Any) -> None:
        self._ef_icon_only_min_width = None
        orig_set_min_size(self, *args)

    def button_set_max_size(self: Any, *args: Any) -> None:
        self._ef_icon_only_max_width = None
        orig_set_max_size(self, *args)

    def button_update_icon_only(self: Any) -> None:
        icon_only = (
            not self._text_label.text() and not self._hint_label.text() and _kit_button_has_icon(self._icon_source)
        )
        if icon_only:
            if getattr(self, "_ef_saved_width_bounds", None) is None:
                self._ef_saved_width_bounds = (self.minimumWidth(), self.maximumWidth())
                target_w = self.height()
                self._ef_icon_only_min_width = target_w
                self._ef_icon_only_max_width = target_w
                orig_set_fixed_width(self, target_w)
            else:
                target_w = self.height()
                locked_min = getattr(self, "_ef_icon_only_min_width", None)
                if locked_min is not None and self.minimumWidth() == locked_min:
                    self._ef_icon_only_min_width = target_w
                    orig_set_min_width(self, target_w)
                else:
                    self._ef_icon_only_min_width = None
                locked_max = getattr(self, "_ef_icon_only_max_width", None)
                if locked_max is not None and self.maximumWidth() == locked_max:
                    self._ef_icon_only_max_width = target_w
                    orig_set_max_width(self, target_w)
                else:
                    self._ef_icon_only_max_width = None
            self.layout().setContentsMargins(0, 0, 0, 0)
        else:
            saved_bounds = getattr(self, "_ef_saved_width_bounds", None)
            locked_min = getattr(self, "_ef_icon_only_min_width", None)
            locked_max = getattr(self, "_ef_icon_only_max_width", None)
            if saved_bounds is not None:
                self._ef_saved_width_bounds = None
                self._ef_icon_only_min_width = None
                self._ef_icon_only_max_width = None
                if locked_min is not None and self.minimumWidth() == locked_min:
                    orig_set_min_width(self, saved_bounds[0])
                if locked_max is not None and self.maximumWidth() == locked_max:
                    orig_set_max_width(self, saved_bounds[1])
            padding = SIZES[self._size][1]
            self.layout().setContentsMargins(padding, 0, padding, 0)

    def button_init(self: Any, *args: Any, **kwargs: Any) -> None:
        self._ef_wipe = 0.0
        self._ef_keyboard_focus = False
        self._ef_wipe_ani = None
        orig_init(self, *args, **kwargs)
        suppressor = _paint_suppressor()
        for label in (self._icon_label, self._text_label, self._hint_label):
            label.installEventFilter(suppressor)
        ani = QVariantAnimation(self)
        ani.setDuration(WIPE_MS)
        ani.setEasingCurve(MECH_CURVE)
        ani.valueChanged.connect(lambda val, btn=self: _set_wipe(btn, val))
        self._ef_wipe_ani = ani
        if self.focusPolicy() != Qt.NoFocus:
            self.setFocusPolicy(Qt.TabFocus)
        with suppress(Exception):
            qconfig.themeChanged.connect(self.update)
        self._update_icon_only()
        self.updateGeometry()

    def button_set_text(self: Any, text: str) -> None:
        orig_set_text(self, text)
        self._update_icon_only()
        self.updateGeometry()
        self.update()

    def button_set_hint(self: Any, hint: Any) -> None:
        orig_set_hint(self, hint)
        # 快捷键由按钮自绘，原生 kbd 标签的样式背景会遮住文字。
        self._hint_label.hide()
        self._update_icon_only()
        self.updateGeometry()
        self.update()

    def button_set_icon(self: Any, icon: Any) -> None:
        orig_set_icon(self, icon)
        self._update_icon_only()
        self.updateGeometry()
        self.update()

    def button_set_variant(self: Any, variant: str) -> None:
        orig_set_variant(self, variant)
        self.updateGeometry()
        self.update()

    def button_enter(self: Any, event: Any) -> None:
        orig_enter(self, event)
        if self.isEnabled() and not _is_kit_stepper(self):
            _run_wipe(self, 1.0)
        else:
            self.update()

    def button_leave(self: Any, event: Any) -> None:
        orig_leave(self, event)
        if not _is_kit_stepper(self):
            _run_wipe(self, 0.0)
        else:
            self.update()

    def button_focus_in(self: Any, event: Any) -> None:
        self._ef_keyboard_focus = event.reason() in KEYBOARD_REASONS
        orig_focus_in(self, event)
        self.update()

    def button_focus_out(self: Any, event: Any) -> None:
        self._ef_keyboard_focus = False
        orig_focus_out(self, event)
        self.update()

    def button_change(self: Any, event: Any) -> None:
        orig_change(self, event)
        if event.type() == QEvent.Type.EnabledChange:
            if not self.isEnabled():
                ani = getattr(self, "_ef_wipe_ani", None)
                if ani is not None:
                    ani.stop()
                self._ef_wipe = 0.0
                self.update()
            elif not _is_kit_stepper(self) and widget_pointer_hovered(self):
                _run_wipe(self, 1.0)
            else:
                self.update()

    def button_size_hint(self: Any) -> QSize:
        height, padding, icon_side = SIZES[self._size]
        text = self._text_label.text()
        hint = self._hint_label.text()
        has_icon = _kit_button_has_icon(self._icon_source)
        if has_icon and not text and not hint:
            return QSize(height, height)
        text_font, hint_font = _fonts(self)
        parts: list[int] = []
        if has_icon:
            parts.append(icon_side)
        if text:
            parts.append(QFontMetrics(text_font).horizontalAdvance(text))
        if hint:
            parts.append(QFontMetrics(hint_font).horizontalAdvance(hint) + 12)
        content_width = sum(parts) + 6 * max(0, len(parts) - 1)
        pad = max(padding, 12 if self._size == "small" else 16)
        cut_room = 0 if _is_kit_stepper(self) else 6
        return QSize(max(height, content_width + pad * 2 + cut_room), height)

    def button_paint(self: Any, _event: Any) -> None:
        dark = _dark()
        colors = palette(dark)
        stepper = _is_kit_stepper(self)
        text = self._text_label.text()
        hint = self._hint_label.text()
        has_icon = _kit_button_has_icon(self._icon_source)
        icon_only = has_icon and not text and not hint
        chamfered = not stepper
        variant = self._variant

        base: str | None
        if variant == "primary" or (self.isCheckable() and self.isChecked()):
            base, ink = colors["go"], colors["on_go"]
        elif variant == "danger":
            base, ink = colors["danger"], ("#161616" if dark else "#FFFFFF")
        elif variant == "subtle":
            base, ink = None, (colors["muted"] if icon_only else colors["text"])
        else:
            base, ink = colors["chip"], colors["text"]

        band, band_ink = colors["signal"], colors["on_signal"]
        wipe = float(getattr(self, "_ef_wipe", 0.0))

        if not self.isEnabled():
            base = None if (variant == "subtle" or stepper) else colors["disabled_bg"]
            ink, wipe = colors["disabled_text"], 0.0
        elif self.isDown():
            base, ink, wipe = colors["primary_pressed"], colors["on_signal"], 0.0
        elif stepper:
            if self.underMouse():
                base, ink = colors["signal"], colors["on_signal"]
            wipe = 0.0
        elif wipe >= 1.0:
            base, ink, wipe = band, band_ink, 0.0

        w, h = self.width(), self.height()
        split_px, total_px, split_x = snap_wipe_split(w, wipe, self.devicePixelRatioF()) if wipe > 0 else (0, 1, 0.0)
        if wipe > 0:
            if split_px >= total_px:
                base, ink, wipe = band, band_ink, 0.0
            elif split_px <= 0:
                wipe = 0.0
        cut = (6 if h <= 30 else 8) if chamfered else 0
        shape = cut_path(w, h, cut) if chamfered else QPainterPath()
        if not chamfered:
            shape.addRect(0, 0, w, h)

        icon_side = SIZES[self._size][2]
        text_font, hint_font = _fonts(self)
        text_w = QFontMetrics(text_font).horizontalAdvance(text) if text else 0
        hint_w = (QFontMetrics(hint_font).horizontalAdvance(hint) + 12) if hint else 0
        parts_w = [p for p in (icon_side if has_icon else 0, text_w, hint_w) if p > 0]
        total_w = sum(parts_w) + 6 * max(0, len(parts_w) - 1)
        start_x = (w - total_w) / 2 - (2 if chamfered and not icon_only else 0)
        enabled = self.isEnabled()
        focused = self.hasFocus() and getattr(self, "_ef_keyboard_focus", False) and not stepper
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing, chamfered)

        def _paint_foreground(fg_ink: str) -> None:
            x = start_x
            if has_icon:
                icon_rect = QRectF(x, (h - icon_side) / 2, icon_side, icon_side)
                _draw_kit_button_icon(painter, self._icon_source, icon_rect, fg_ink, enabled)
                x += icon_side + 6

            if text:
                painter.setPen(QColor(fg_ink))
                painter.setFont(text_font)
                painter.drawText(QRectF(x, 0, text_w + 2, h), Qt.AlignLeft | Qt.AlignVCenter, text)
                x += text_w + 6

            if hint:
                badge_h = 18 if self._size == "normal" else 16
                badge_rect = QRectF(round(x), round((h - badge_h) / 2), hint_w, badge_h)
                painter.save()
                painter.setRenderHint(QPainter.Antialiasing, False)
                badge_fill = QColor(fg_ink)
                badge_fill.setAlpha(24)
                badge_border = QColor(fg_ink)
                badge_border.setAlpha(96)
                painter.setBrush(badge_fill)
                painter.setPen(QPen(badge_border, 1))
                painter.drawRect(badge_rect.adjusted(0, 0, -1, -1))
                painter.setPen(QColor(fg_ink))
                painter.setFont(hint_font)
                painter.drawText(badge_rect, Qt.AlignCenter, hint)
                painter.restore()

            if focused:
                draw_focus_ring(painter, QRectF(0, 0, w, h), fg_ink, cut=cut)

        if 0.0 < wipe < 1.0:
            painter.save()
            painter.setClipRect(QRectF(0, 0, split_x, h))
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor(band))
            painter.drawPath(shape)
            painter.setClipPath(shape, Qt.IntersectClip)
            _paint_foreground(band_ink)
            painter.restore()

            painter.save()
            painter.setClipRect(QRectF(split_x, 0, max(0.0, w - split_x), h))
            if base is not None:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(base))
                painter.drawPath(shape)
            painter.setClipPath(shape, Qt.IntersectClip)
            _paint_foreground(ink)
            painter.restore()
        else:
            if base is not None:
                painter.setPen(Qt.NoPen)
                painter.setBrush(QColor(base))
                painter.drawPath(shape)
            _paint_foreground(ink)
        painter.end()

    button_paint._endfield_patched = True  # type: ignore[attr-defined]
    Button._update_icon_only = button_update_icon_only
    Button.setFixedWidth = button_set_fixed_width
    Button.setMinimumWidth = button_set_min_width
    Button.setMaximumWidth = button_set_max_width
    Button.setFixedSize = button_set_fixed_size
    Button.setMinimumSize = button_set_min_size
    Button.setMaximumSize = button_set_max_size
    Button.__init__ = button_init
    Button.setText = button_set_text
    Button.set_hint = button_set_hint
    Button.set_icon = button_set_icon
    Button.set_variant = button_set_variant
    Button.enterEvent = button_enter
    Button.leaveEvent = button_leave
    Button.focusInEvent = button_focus_in
    Button.focusOutEvent = button_focus_out
    Button.changeEvent = button_change
    Button.sizeHint = button_size_hint
    Button.minimumSizeHint = button_size_hint
    Button.paintEvent = button_paint


def install_kit_surfaces_paint() -> None:
    """Replace rounded kit Pill, StatusDot, and TabStrip shapes with sharp Endfield tactical geometry."""
    with suppress(Exception):
        from ok.ui.qt.kit.feedback import _TONE_COLOR, Pill, StatusDot
        from ok.ui.qt.kit.theme import theme as kit_theme

        if not getattr(Pill.paintEvent, "_endfield_patched", False):

            def pill_paint(self: Any, event: Any) -> None:
                tone = self.property("tone") or "neutral"
                colors = palette(_dark())
                if tone == "neutral":
                    fill = QColor(colors["chip"])
                    outline = QColor(colors["border_hover"])
                else:
                    base_color = QColor(kit_theme.color(_TONE_COLOR.get(tone, "text_tertiary")))
                    fill, outline = QColor(base_color), QColor(base_color)
                    fill_alpha, line_alpha = {
                        "accent": (0.14, 0.6),
                        "success": (0.14, 0.45),
                        "warning": (0.16, 0.5),
                        "danger": (0.16, 0.55),
                    }.get(tone, (0.12, 0.4))
                    fill.setAlphaF(fill_alpha)
                    outline.setAlphaF(line_alpha)
                painter = QPainter(self)
                painter.setRenderHint(QPainter.Antialiasing, False)
                painter.setBrush(fill)
                painter.setPen(QPen(outline, 1))
                painter.drawRect(self.rect().adjusted(0, 0, -1, -1))
                painter.end()
                QLabel.paintEvent(self, event)

            pill_paint._endfield_patched = True  # type: ignore[attr-defined]
            Pill.paintEvent = pill_paint

        if not getattr(StatusDot.paintEvent, "_endfield_patched", False):

            def status_dot_paint(self: Any, _event: Any) -> None:
                colors = palette(_dark())
                tone = getattr(self, "_tone", "neutral")
                painter = QPainter(self)
                painter.setRenderHint(QPainter.Antialiasing, False)
                box = QRectF(4.0, 4.0, 7.0, 7.0)
                if tone == "success":
                    painter.setPen(QPen(QColor(colors["text"]), 1))
                    painter.setBrush(QColor(TRI_STRIP[2]))
                elif tone in ("warning", "accent"):
                    painter.setPen(QPen(QColor(colors["text"]), 1))
                    painter.setBrush(QColor(colors["signal"]))
                elif tone == "danger":
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(colors["danger"]))
                else:
                    painter.setPen(QPen(QColor(colors["muted"]), 1))
                    painter.setBrush(Qt.NoBrush)
                painter.drawRect(box)
                painter.end()

            status_dot_paint._endfield_patched = True  # type: ignore[attr-defined]
            StatusDot.paintEvent = status_dot_paint

    with suppress(Exception):
        from ok.ui.qt.kit.icons import icon as kit_icon
        from ok.ui.qt.kit.tabs import TabItem, TabStrip
        from PySide6.QtWidgets import QFrame

        if not getattr(TabStrip.paintEvent, "_endfield_patched", False):

            def tab_strip_paint(self: Any, event: Any) -> None:
                QFrame.paintEvent(self, event)
                rect = self._indicator.rect()
                if rect is None:
                    return
                colors = palette(_dark())
                painter = QPainter(self)
                if self._look == "underline":
                    painter.setRenderHint(QPainter.Antialiasing, False)
                    painter.fillRect(rect, QColor(colors["accent"]))
                else:
                    painter.setRenderHint(QPainter.Antialiasing, True)
                    painter.setPen(Qt.NoPen)
                    painter.setBrush(QColor(colors["signal"]))
                    painter.drawPolygon(cut_polygon(rect.width(), rect.height(), 6, rect.left(), rect.top()))
                painter.end()

            def tab_item_refresh_icon(self: Any) -> None:
                if not isValid(self) or not isValid(self.icon_label):
                    return
                source = self._icon_source
                if source is None:
                    self.icon_label.hide()
                    return
                colors = palette(_dark())
                if self.property("look") == "pill" and self.isChecked():
                    tint = colors["on_signal"]
                else:
                    tint = "text" if self.isChecked() else "text_secondary"
                resolved = source if isinstance(source, QIcon) else kit_icon(source, tint)
                size = 20 if isinstance(source, QIcon) else 16
                self.icon_label.setPixmap(resolved.pixmap(QSize(size, size), self.devicePixelRatioF()))
                self.icon_label.setFixedSize(size, size)
                self.icon_label.show()

            tab_strip_paint._endfield_patched = True  # type: ignore[attr-defined]
            TabStrip.paintEvent = tab_strip_paint
            TabItem._refresh_icon = tab_item_refresh_icon


def install_list_rows() -> None:
    """List rows: square, hairline-separated; the selected row gets a full-height 4px trace bar."""

    def draw_background(self: Any, painter: QPainter, option: Any, index: Any) -> None:
        colors = palette(_dark())
        rect = option.rect.adjusted(0, -self.margin, 0, self.margin)
        selected = index.row() in self.selectedRows
        if self.hoverRow == index.row() or self.pressedRow == index.row():
            painter.fillRect(rect, QColor(colors["row_hover"]))
        painter.fillRect(rect.left(), rect.bottom(), rect.width(), 1, QColor(colors["divider"]))
        if selected:
            painter.fillRect(rect.left(), rect.top(), 4, rect.height(), QColor(colors["accent"]))

    def draw_indicator(self: Any, painter: QPainter, option: Any, index: Any) -> None:
        return

    original_style = ListItemDelegate.initStyleOption
    original_size = ListItemDelegate.sizeHint

    def init_style(self: Any, option: Any, index: Any) -> None:
        original_style(self, option, index)
        option.rect.adjust(10, 0, 0, 0)
        if index.row() in self.selectedRows:
            font = QFont(option.font)
            font.setWeight(QFont.Bold)
            option.font = font

    def size_hint(self: Any, option: Any, index: Any) -> Any:
        size = original_size(self, option, index)
        size.setHeight(max(size.height(), 40))
        return size

    ListItemDelegate._drawBackground = draw_background
    ListItemDelegate._drawIndicator = draw_indicator
    ListItemDelegate.initStyleOption = init_style
    ListItemDelegate.sizeHint = size_hint

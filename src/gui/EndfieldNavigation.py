"""Navigation panel: ok-ef brand block, square items, a signal block on the current workspace."""

from __future__ import annotations

from contextlib import suppress
from typing import Any

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt  # type: ignore
from PySide6.QtGui import QColor, QCursor, QFont, QFontMetrics, QIcon, QImage, QPainter  # type: ignore
from qfluentwidgets import Theme, qconfig  # type: ignore
from qfluentwidgets.components.navigation.navigation_widget import (  # type: ignore
    NavigationPushButton,
    NavigationWidget,
)

from src.gui.EndfieldPrimitives import (
    KEYBOARD_REASONS,
    ThemeRepaint,
    cut_path,
    cut_polygon,
    draw_fluent_icon,
    draw_focus_ring,
)
from src.gui.EndfieldTheme import palette
from src.gui.EndfieldTypography import field_font, ui_font

NAV_ITEM_HEIGHT = 46
BRAND_HEIGHT = 64
BRAND_ICON = 34


def _dark() -> bool:
    return qconfig.theme == Theme.DARK


def _code_font() -> QFont:
    return field_font(10, label=True)


def paint_navigation_button(self: Any, _event: Any) -> None:
    """Square hover; the current item is a signal block with a cut corner and black icon and text."""
    colors = palette(_dark())
    painter = QPainter(self)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
    painter.setPen(Qt.NoPen)
    if not self.isEnabled():
        painter.setOpacity(0.4)
    margins = self._margins()
    left_margin, right_margin = margins.left(), margins.right()
    selected = self._canDrawIndicator()
    under_cursor = self.isEnter and QRect(self.mapToGlobal(QPoint()), self.size()).contains(QCursor.pos())
    hover = (under_cursor or self.isAboutSelected) and self.isEnabled()
    if selected:
        painter.setBrush(QColor(colors["signal"]))
        painter.drawPolygon(cut_polygon(self.width(), self.height(), 7))
        ink = colors["on_signal"]
    else:
        if hover:
            painter.fillRect(self.rect(), QColor(colors["hover"]))
        ink = colors["text"] if hover else colors["muted"]
    icon = self._icon if hasattr(self._icon, "render") else self.icon()
    draw_fluent_icon(painter, icon, QRectF(11.5 + left_margin, (self.height() - 16) / 2, 16, 16), ink)
    if self.isCompacted:
        painter.end()
        return
    left = 44 + left_margin if not self.icon().isNull() else left_margin + 16
    width = self.width() - 13 - left - right_margin
    code = getattr(self, "_endfield_code", "")
    painter.setPen(QColor(ink))
    if code:
        painter.setFont(_code_font())
        painter.drawText(QRectF(left, 6, width, 13), Qt.AlignLeft | Qt.AlignVCenter, code)
        painter.setFont(ui_font(14, QFont.Bold if selected else QFont.Medium))
        painter.drawText(QRectF(left, 19, width, self.height() - 25), Qt.AlignLeft | Qt.AlignVCenter, self.text())
    else:
        painter.setFont(self.font())
        painter.drawText(QRectF(left, 0, width, self.height()), Qt.AlignVCenter, self.text())
    painter.end()


def install_navigation_paint() -> None:
    if getattr(NavigationPushButton.paintEvent, "_endfield_patched", False):
        return
    paint_navigation_button._endfield_patched = True  # type: ignore[attr-defined]
    NavigationPushButton.paintEvent = paint_navigation_button


def style_navigation_item(item: Any, code: str) -> None:
    """Two-line workspace item: a numbered English code above the Chinese name."""
    button = getattr(item, "itemWidget", item)
    button._endfield_code = code
    for widget in {item, button}:
        original = widget.setCompacted

        def set_compacted(compacted: bool, widget: Any = widget, original: Any = original) -> None:
            original(compacted)
            widget.setFixedHeight(NAV_ITEM_HEIGHT)

        widget.setCompacted = set_compacted
        widget.setFixedHeight(NAV_ITEM_HEIGHT)
    original_width = getattr(item, "suitableWidth", None)
    if callable(original_width):
        code_width = QFontMetrics(_code_font()).horizontalAdvance(code)
        item.suitableWidth = lambda: max(original_width(), 44 + code_width + 24)


def _draw_kit_nav_icon(painter: QPainter, item: Any, rect: QRectF, ink: str) -> None:
    fluent_icon = getattr(item, "_endfield_fluent_icon", None)
    if fluent_icon is not None:
        draw_fluent_icon(painter, fluent_icon, rect, ink, item.isEnabled())
        return
    source = getattr(item, "_icon_source", None)
    if isinstance(source, str):
        from ok.ui.qt.kit.icons import icon as kit_icon

        pix = kit_icon(source, QColor(ink), 1.7).pixmap(
            QSize(int(rect.width()), int(rect.height())),
            item.devicePixelRatioF(),
        )
        painter.drawPixmap(rect.topLeft().toPoint(), pix)
    elif isinstance(source, QIcon) and not source.isNull():
        draw_fluent_icon(painter, source, rect, ink, item.isEnabled())


ENDFIELD_COMPACT_SIDEBAR_WIDTH = 48
ENDFIELD_COMPACT_SIDEBAR_PADDING = 4


def _paint_kit_nav_surface(item: Any, painter: QPainter, colors: dict[str, str], selected: bool) -> str:
    if selected:
        painter.setBrush(QColor(colors["signal"]))
        painter.drawPolygon(cut_polygon(item.width(), item.height(), 7))
        return colors["on_signal"]
    hover = (item.underMouse() or item.isDown()) and item.isEnabled()
    if hover:
        painter.fillRect(item.rect(), QColor(colors["chip"] if item.isDown() else colors["hover"]))
    return colors["text"] if hover else colors["muted"]


def _paint_kit_nav_label(item: Any, painter: QPainter, ink: str, selected: bool) -> None:
    left = 44.0
    width = max(0.0, item.width() - 12.0 - left)
    code = getattr(item, "_endfield_code", "")
    painter.setPen(QColor(ink))
    if code:
        painter.setFont(_code_font())
        painter.drawText(QRectF(left, 6, width, 13), Qt.AlignLeft | Qt.AlignVCenter, code)
        painter.setFont(ui_font(14, QFont.Bold if selected else QFont.Medium))
        painter.drawText(QRectF(left, 19, width, item.height() - 25), Qt.AlignLeft | Qt.AlignVCenter, item.text())
    else:
        painter.setFont(ui_font(13, QFont.DemiBold))
        painter.drawText(QRectF(left, 0, width, item.height()), Qt.AlignLeft | Qt.AlignVCenter, item.text())


def paint_kit_nav_item(self: Any, _event: Any) -> None:
    """Paint ok-script 3.x NavItem with Endfield's cut-corner signal block and two-line code/title."""
    colors = palette(_dark())
    painter = QPainter(self)
    painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing | QPainter.SmoothPixmapTransform)
    painter.setPen(Qt.NoPen)
    if not self.isEnabled():
        painter.setOpacity(0.4)

    selected = self.isCheckable() and self.isChecked()
    ink = _paint_kit_nav_surface(self, painter, colors, selected)
    compact = bool(getattr(self, "_endfield_compact", False))

    icon_size = 16
    icon_x = (self.width() - icon_size) / 2 if compact else 12.0
    _draw_kit_nav_icon(painter, self, QRectF(icon_x, (self.height() - icon_size) / 2, icon_size, icon_size), ink)

    if getattr(self, "_endfield_badge", False):
        painter.setBrush(QColor(colors["on_signal"] if selected else colors["signal"]))
        dot_x = self.width() - 10 if compact else self.width() - 15
        painter.drawRect(QRectF(dot_x, (self.height() - 6) / 2, 6, 6))

    if not compact:
        _paint_kit_nav_label(self, painter, ink, selected)

    if self.hasFocus() and getattr(self, "_endfield_kb_focus", False):
        draw_focus_ring(painter, QRectF(0, 0, self.width(), self.height()), ink)
    painter.end()


def style_kit_nav_item(item: Any, code: str = "", fluent_icon: Any = None, *, height: int = NAV_ITEM_HEIGHT) -> None:
    """Attach Endfield custom painting, keyboard focus tracking, and two-line code metadata to a 3.x NavItem."""
    item._endfield_code = code
    item._endfield_fluent_icon = fluent_icon
    item._endfield_compact = not item.text_label.isVisible()
    item._endfield_badge = not item.dot.isHidden()
    item._endfield_kb_focus = False
    item.setFocusPolicy(Qt.TabFocus)
    item.setFixedHeight(height)
    for child in (item.icon_label, item.text_label, item.dot):
        child.hide()

    def set_compact(compact: bool) -> None:
        item._endfield_compact = compact
        item.setFixedHeight(height)
        item.update()

    def set_badge(visible: bool) -> None:
        item._endfield_badge = bool(visible)
        item.update()

    orig_focus_in = item.focusInEvent
    orig_focus_out = item.focusOutEvent

    def focus_in(event: Any) -> None:
        item._endfield_kb_focus = event.reason() in KEYBOARD_REASONS
        orig_focus_in(event)
        item.update()

    def focus_out(event: Any) -> None:
        item._endfield_kb_focus = False
        orig_focus_out(event)
        item.update()

    item.set_compact = set_compact
    item.set_badge = set_badge
    item.focusInEvent = focus_in
    item.focusOutEvent = focus_out
    item.paintEvent = lambda event: paint_kit_nav_item(item, event)
    qconfig.themeChanged.connect(item.update)
    item.update()


def style_kit_navigation(navigation: Any, brand: EndfieldNavBrand, run_dock: Any = None) -> None:
    """Style ok-script 3.x NavigationView as Endfield's left tactical rail."""
    from ok.ui.qt.kit.navigation import EXPANDED_WIDTH, SIDEBAR_PADDING
    from PySide6.QtWidgets import QFrame

    inner_width = EXPANDED_WIDTH - 2 * SIDEBAR_PADDING
    brand.EXPAND_WIDTH = inner_width
    brand.setCompacted(navigation.is_compact())

    root_layout = navigation.layout()

    def _sync_sidebar_margins(compact: bool) -> None:
        if root_layout is not None:
            pad = ENDFIELD_COMPACT_SIDEBAR_PADDING if compact else SIDEBAR_PADDING
            root_layout.setContentsMargins(pad, 8, pad, 8)

    if root_layout is not None:
        _sync_sidebar_margins(navigation.is_compact())
        root_layout.setSpacing(6)
        root_layout.insertWidget(0, brand)

    for sep in navigation.findChildren(QFrame, "navSeparator"):
        sep.hide()

    for _box, box_layout, header in navigation._sections.values():
        header.hide()
        box_layout.setContentsMargins(0, 0, 0, 2)
        box_layout.setSpacing(2)

    if run_dock is not None:
        run_dock.EXPAND_WIDTH = inner_width
        run_dock.setCompacted(navigation.is_compact())
        navigation._bottom.insertWidget(0, run_dock)

    style_kit_nav_item(navigation.collapse_button, "", None, height=36)

    original_show_text = navigation._show_text

    def _show_text(visible: bool) -> None:
        original_show_text(visible)
        for _box, _box_layout, header in navigation._sections.values():
            header.hide()
        brand.setCompacted(not visible)
        if run_dock is not None:
            run_dock.setCompacted(not visible)

    navigation._show_text = _show_text

    def _paint_sidebar(_event: Any) -> None:
        colors = palette(_dark())
        painter = QPainter(navigation)
        painter.fillRect(navigation.rect(), QColor(colors["navigation"]))
        painter.fillRect(navigation.width() - 1, 0, 1, navigation.height(), QColor(colors["border"]))
        painter.end()

    def _finish_resize(width: int | None = None) -> None:
        target = (
            width if width is not None else (ENDFIELD_COMPACT_SIDEBAR_WIDTH if navigation._compact else EXPANDED_WIDTH)
        )
        _sync_sidebar_margins(navigation._compact)
        navigation.setFixedWidth(target)
        if not navigation._compact:
            navigation._show_text(True)

    def _set_compact(compact: bool, animate: bool = True) -> None:
        if compact == navigation._compact:
            return
        navigation._compact = compact
        navigation.collapse_button.setText(navigation.tr("Expand") if compact else navigation.tr("Collapse"))
        target = ENDFIELD_COMPACT_SIDEBAR_WIDTH if compact else EXPANDED_WIDTH
        navigation._animation.stop()
        if compact:
            navigation._show_text(False)
            _sync_sidebar_margins(True)
        if animate and navigation.isVisible():
            navigation._animation.setStartValue(navigation.width())
            navigation._animation.setEndValue(target)
            navigation._animation.start()
        else:
            _finish_resize(target)
        navigation.compact_changed.emit(compact)

    with suppress(Exception):
        navigation._animation.finished.disconnect(navigation._finish_resize)
    navigation._finish_resize = _finish_resize
    navigation.set_compact = _set_compact
    navigation._animation.finished.connect(_finish_resize)
    navigation._endfield_styled = True

    navigation.paintEvent = _paint_sidebar
    qconfig.themeChanged.connect(navigation.update)
    _finish_resize()
    _show_text(not navigation.is_compact())
    navigation.update()


class EndfieldNavBrand(ThemeRepaint, NavigationWidget):
    """ok-ef window icon with the product name and version; only the icon shows when compact."""

    def __init__(self, icon: QIcon, version: str, parent: Any = None):
        super().__init__(isSelectable=False, parent=parent)
        self._icon = icon
        self._version = version or ""
        self._icon_cache: tuple[tuple, QImage] | None = None
        self.setCursor(Qt.ArrowCursor)
        self.setToolTip(f"OK-EF {self._version}".strip())
        self.setFixedSize(40, BRAND_HEIGHT)
        qconfig.themeChanged.connect(self._repaint)

    def setCompacted(self, isCompacted: bool):
        self.isCompacted = isCompacted
        self.setFixedSize(40 if isCompacted else self.EXPAND_WIDTH, BRAND_HEIGHT)
        self.update()

    # 品牌区只展示，不响应点击，也不弹出导航菜单
    def mousePressEvent(self, event):
        event.ignore()

    def mouseReleaseEvent(self, event):
        event.ignore()

    def _cut_icon(self, size: int, ratio: float) -> QImage:
        key = (size, ratio, self._icon.cacheKey())
        if self._icon_cache is None or self._icon_cache[0] != key:
            pixels = round(size * ratio)
            image = QImage(pixels, pixels, QImage.Format_ARGB32_Premultiplied)
            image.fill(Qt.transparent)
            painter = QPainter(image)
            painter.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
            painter.fillPath(cut_path(pixels, pixels, round(7 * ratio)), QColor("white"))
            painter.setCompositionMode(QPainter.CompositionMode_SourceIn)
            source = (
                self._icon.pixmap(QSize(pixels, pixels))
                .toImage()
                .scaled(pixels, pixels, Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            )
            source.setDevicePixelRatio(1)
            painter.drawImage(0, 0, source)
            painter.end()
            image.setDevicePixelRatio(ratio)
            self._icon_cache = (key, image)
        return self._icon_cache[1]

    def paintEvent(self, event):
        colors = palette(_dark())
        size = 28 if self.isCompacted else BRAND_ICON
        x = (self.width() - size) // 2 if self.isCompacted else 6
        y = (self.height() - size) // 2
        painter = QPainter(self)
        painter.setRenderHints(QPainter.Antialiasing | QPainter.TextAntialiasing)
        painter.drawImage(QPoint(x, y), self._cut_icon(size, self.devicePixelRatioF()))
        if not self.isCompacted:
            left = x + size + 10
            name = field_font(15, label=True)
            name.setVariableAxis(QFont.Tag("wght"), 800.0)
            painter.setFont(name)
            painter.setPen(QColor(colors["text"]))
            painter.drawText(QRectF(left, y - 1, self.width() - left, 19), Qt.AlignLeft | Qt.AlignVCenter, "OK-EF")
            painter.setFont(field_font(12))
            painter.setPen(QColor(colors["muted"]))
            painter.drawText(
                QRectF(left, y + 18, self.width() - left, 16), Qt.AlignLeft | Qt.AlignVCenter, self._version
            )
        painter.end()

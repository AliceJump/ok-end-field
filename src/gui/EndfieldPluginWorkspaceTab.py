from __future__ import annotations

from enum import Enum
from typing import Any

from ok.ui.qt.plugins.imported_tabs import ImportedTabs
from PySide6.QtCore import QObject
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIconBase

from src.gui.EndfieldWorkspaceTab import EndfieldWorkspaceTab


class _PluginKitHost(QObject):
    """Explicit ok-script 3.x KitWindow host boundary for ImportedTabs."""

    def __init__(self, workspace: EndfieldPluginWorkspaceTab, window: Any) -> None:
        super().__init__(workspace)
        self._workspace = workspace
        self._window = window

    @property
    def app(self) -> Any:
        return self._window.app

    @property
    def executor(self) -> Any:
        return self._window.executor

    @property
    def imported_tabs(self) -> Any:
        return self._window.imported_tabs

    def add_page(
        self,
        widget: QWidget,
        icon: Any = None,
        text: str = "",
        section: Any = None,
        bottom: bool = False,
    ) -> str:
        return self._workspace.add_kit_page(widget, icon, text, section=section, bottom=bottom)

    def remove_page(self, widget: QWidget) -> None:
        self._workspace.remove_page(widget)


class EndfieldPluginWorkspaceTab(EndfieldWorkspaceTab):
    """插件工作区同时作为 ok-script 的 ImportedTabs 宿主。"""

    def bind_plugins(self, window: Any) -> None:
        self.app = window.app
        self.executor = window.executor
        self.imported_tabs = window.imported_tabs
        self.update_navigation_width = getattr(window, "update_navigation_width", lambda: None)
        self.stackedWidget = self.stack
        self.navigationInterface = self
        self.kit_host = _PluginKitHost(self, window)
        window._imported_tab_controller = ImportedTabs(self.kit_host)

    def add_kit_page(
        self,
        widget: QWidget,
        icon: Any = None,
        text: str = "",
        *,
        section: Any = None,
        bottom: bool = False,
        key: str | None = None,
        container: QWidget | None = None,
    ) -> str:
        _ = (section, bottom)
        if not widget.objectName():
            widget.setObjectName(f"plugin_{id(widget)}")
        super().add_page(widget, str(text), icon, key=key or "插件", container=container)
        return widget.objectName()

    def add_page(
        self,
        widget: QWidget,
        *args: Any,
        title: str | None = None,
        icon: Any = None,
        section: Any = None,
        bottom: bool = False,
        text: str | None = None,
        key: str | None = None,
        container: QWidget | None = None,
    ) -> str | None:
        # Workspace callers pass (widget, title, icon=None, *, key=None, container=None);
        # Kit callers use kit_host.add_page / add_kit_page or pass text= / section= / bottom=True.
        if title is not None or container is not None:
            page_title = title if title is not None else (args[0] if args else "")
            page_icon = icon if icon is not None else (args[1] if len(args) >= 2 else None)
            super().add_page(widget, page_title, page_icon, key=key, container=container)
            return None

        if text is not None or section is not None or bottom or len(args) >= 3:
            raw_icon = args[0] if len(args) >= 1 else icon
            raw_text = args[1] if len(args) >= 2 else (text if text is not None else "")
            return self.add_kit_page(
                widget,
                raw_icon,
                str(raw_text),
                section=section,
                bottom=bottom,
                key=key,
                container=container,
            )

        if len(args) == 2:
            first, second = args
            if first is None or isinstance(first, (Enum, FluentIconBase, QIcon)):
                return self.add_kit_page(widget, first, str(second), key=key, container=container)
            super().add_page(widget, first, second, key=key, container=container)
            return None

        page_title = args[0] if len(args) == 1 else ""
        super().add_page(widget, page_title, icon, key=key, container=container)
        return None

    def addSubInterface(self, widget: QWidget, icon: Any, text: str, **_kwargs: Any) -> None:
        super().add_page(widget, text, icon, key="插件")

    def removeWidget(self, route_key: Any) -> None:
        # ImportedTabs 先按名称移除侧栏项，再按 QWidget 从 stackedWidget 移除页面。
        # 本工作区只注册了后者，widgetRemoved 会同步移除对应的顶部页签。
        pass

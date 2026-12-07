import os
from enum import Enum
from typing import Any

from ok.ui.qt.kit.icons import ICON_NAMES
from ok.ui.qt.plugins.imported_tabs import ImportedTabs
from PySide6.QtGui import QIcon
from qfluentwidgets import FluentIconBase

from src.gui.EndfieldWorkspaceTab import EndfieldWorkspaceTab

_KIT_ICON_NAME_SET = frozenset(ICON_NAMES)


def _is_icon_value(value: Any) -> bool:
    if isinstance(value, (Enum, FluentIconBase, QIcon)):
        return True
    if isinstance(value, str) and value:
        return value in _KIT_ICON_NAME_SET or os.path.isfile(value)
    return False


class EndfieldPluginWorkspaceTab(EndfieldWorkspaceTab):
    """插件工作区同时作为 ok-script 的 ImportedTabs 宿主。"""

    def bind_plugins(self, window):
        self.app = window.app
        self.executor = window.executor
        self.imported_tabs = window.imported_tabs
        self.update_navigation_width = getattr(window, "update_navigation_width", lambda: None)
        self.stackedWidget = self.stack
        self.navigationInterface = self
        window._imported_tab_controller = ImportedTabs(self)

    def add_page(
        self,
        widget,
        *args,
        title=None,
        icon=None,
        section=None,
        bottom=False,
        text=None,
        key=None,
        container=None,
    ):
        # Kit MainWindow.add_page uses (widget, icon, text, section=None, bottom=False),
        # whereas EndfieldWorkspaceTab.add_page uses (widget, title, icon=None, *, key=None, container=None).
        if title is not None or container is not None:
            page_title = title if title is not None else (args[0] if args else "")
            page_icon = icon if icon is not None else (args[1] if len(args) >= 2 else None)
            super().add_page(widget, page_title, page_icon, key=key, container=container)
            return None

        if text is not None or section is not None or bottom or len(args) >= 3:
            raw_icon = args[0] if len(args) >= 1 else icon
            raw_text = args[1] if len(args) >= 2 else (text if text is not None else "")
            if not widget.objectName():
                widget.setObjectName(f"plugin_{id(widget)}")
            super().add_page(widget, str(raw_text), raw_icon, key=key or "插件", container=container)
            return widget.objectName()

        if len(args) == 2:
            first, second = args
            is_kit_positional = (
                first is None
                or isinstance(first, (Enum, FluentIconBase, QIcon))
                or (
                    isinstance(first, str)
                    and isinstance(second, str)
                    and _is_icon_value(first)
                    and not _is_icon_value(second)
                )
            )
            if is_kit_positional:
                if not widget.objectName():
                    widget.setObjectName(f"plugin_{id(widget)}")
                super().add_page(widget, str(second), first, key=key or "插件", container=container)
                return widget.objectName()
            super().add_page(widget, first, second, key=key, container=container)
            return None

        page_title = args[0] if len(args) == 1 else ""
        super().add_page(widget, page_title, icon, key=key, container=container)
        return None

    def addSubInterface(self, widget, icon, text, **_kwargs):
        super().add_page(widget, text, icon, key="插件")

    def removeWidget(self, route_key):
        # ImportedTabs 先按名称移除侧栏项，再按 QWidget 从 stackedWidget 移除页面。
        # 本工作区只注册了后者，widgetRemoved 会同步移除对应的顶部页签。
        pass

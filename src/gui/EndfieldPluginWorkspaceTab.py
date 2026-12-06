from ok.ui.qt.plugins.imported_tabs import ImportedTabs

from src.gui.EndfieldWorkspaceTab import EndfieldWorkspaceTab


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

    def add_page(self, widget, title_or_icon, icon_or_text=None, section=None, *, key=None, container=None, bottom=False):
        if section is not None or bottom:
            super().add_page(widget, icon_or_text, title_or_icon, key=key or "插件", container=container)
            return widget.objectName()
        super().add_page(widget, title_or_icon, icon_or_text, key=key, container=container)
        return None

    def addSubInterface(self, widget, icon, text, **_kwargs):
        super().add_page(widget, text, icon, key="插件")

    def removeWidget(self, route_key):
        # ImportedTabs 先按名称移除侧栏项，再按 QWidget 从 stackedWidget 移除页面。
        # 本工作区只注册了后者，widgetRemoved 会同步移除对应的顶部页签。
        pass

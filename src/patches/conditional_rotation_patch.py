from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QVBoxLayout, QWidget

_PATCH_INSTALLED = False


class _KitConditionalRotationRow(QWidget):
    """Host ConditionalRotationPanel inside ok-script 3.x ConfigForm."""

    value_changed = Signal(object)

    def __init__(self, config) -> None:
        from src.gui.ConditionalRotationPanel import ConditionalRotationPanel

        super().__init__()
        self.config = config
        self.panel = ConditionalRotationPanel(config=config)
        self._row = getattr(self.panel, "_row", self.panel)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        layout.addWidget(self.panel)

    def update_value(self) -> None:
        self.panel.update_value()

    def set_indent(self, indent: bool) -> None:
        return

    def set_first(self, first: bool) -> None:
        return


def install_conditional_rotation_patch():
    """把 config_type 里 type=="cond_sequence_editor" 的 key 渲染为动作列表编辑按钮。"""
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    import ok.gui.tasks.ConfigItemFactory as factory
    import ok.ui.qt.tasks.config_editors as kit_editors

    from src.gui.ConditionalRotationPanel import ConditionalRotationPanel

    original_config_widget = factory.config_widget

    def patched_config_widget(config_type, config_desc, config, key, value, task):
        the_type = config_type.get(key) if config_type is not None else None
        if isinstance(the_type, dict) and the_type.get("type") == "cond_sequence_editor":
            return ConditionalRotationPanel(config=config)
        return original_config_widget(config_type, config_desc, config, key, value, task)

    factory.config_widget = patched_config_widget

    original_config_editor = kit_editors.config_editor

    def patched_config_editor(config_type, config_desc, config, key, value, task):
        the_type = config_type.get(key) if config_type is not None else None
        if isinstance(the_type, dict) and the_type.get("type") == "cond_sequence_editor":
            return _KitConditionalRotationRow(config=config)
        return original_config_editor(config_type, config_desc, config, key, value, task)

    kit_editors.config_editor = patched_config_editor
    from ok.ui.qt.tasks import config_form

    config_form.config_editor = patched_config_editor
    _PATCH_INSTALLED = True

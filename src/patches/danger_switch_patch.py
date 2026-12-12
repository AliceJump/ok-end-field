"""给任务配置加一个「带风险确认的开关」类型。"""

from __future__ import annotations

import contextlib

from PySide6.QtCore import QSignalBlocker, QTimer
from PySide6.QtWidgets import QApplication
from qfluentwidgets import (
    BodyLabel,
    FluentStyleSheet,
    IndicatorPosition,
    MessageBoxBase,
    SubtitleLabel,
    SwitchButton,
)

_PATCH_INSTALLED = False

#: 确认键必须等待的秒数
CONFIRM_DELAY_SECONDS = 5

#: 弹窗文案（gettext msgid 必须与这里的字面量逐字一致）
TITLE_ENABLE = "启用实验技术"
WARNING_BODY = (
    "该技术通过抓取游戏网络流量解析角色坐标，可能违反游戏服务条款，存在账号被封禁的风险。请确认你已了解并自行承担后果。"
)
CONFIRM_BUTTON = "我已知晓风险"
COUNTDOWN_TEMPLATE = "请等待 {seconds} 秒"


def _tr(text: str) -> str:
    from ok import og

    app = getattr(og, "app", None)
    return app.tr(text) if app is not None else text


def _warn_modal(parent) -> bool:
    """弹出风险警告；返回 True 表示用户等满并确认。"""
    dlg = MessageBoxBase(parent)
    dlg.setWindowTitle(_tr(TITLE_ENABLE))
    with contextlib.suppress(Exception):
        FluentStyleSheet.DIALOG.apply(dlg)

    title = SubtitleLabel(_tr(TITLE_ENABLE), dlg)
    body = BodyLabel(_tr(WARNING_BODY), dlg)
    body.setWordWrap(True)
    dlg.viewLayout.addWidget(title)
    dlg.viewLayout.addWidget(body)

    remaining = CONFIRM_DELAY_SECONDS
    dlg.yesButton.setText(_tr(COUNTDOWN_TEMPLATE).format(seconds=remaining))
    dlg.yesButton.setEnabled(False)
    dlg.yesButton.clicked.connect(dlg.accept)
    dlg.cancelButton.clicked.connect(dlg.reject)

    timer = QTimer(dlg)
    timer.setInterval(1000)

    def _tick() -> None:
        nonlocal remaining
        if not dlg.isVisible():
            timer.stop()
            return
        remaining -= 1
        if remaining > 0:
            dlg.yesButton.setText(_tr(COUNTDOWN_TEMPLATE).format(seconds=remaining))
            return
        timer.stop()
        dlg.yesButton.setText(_tr(CONFIRM_BUTTON))
        dlg.yesButton.setEnabled(True)

    timer.timeout.connect(_tick)
    timer.start()
    return bool(dlg.exec())


def _notify_confirmed(task, key: str) -> None:
    if task is None:
        from src.localization.position_service import get_world_pose_service

        task = get_world_pose_service()

    hook = getattr(task, "on_danger_switch_confirmed", None)
    if not callable(hook):
        return
    with contextlib.suppress(Exception):
        hook(key)


class LabelAndDangerSwitch:
    """项目自建的 ``danger_switch`` 配置控件。"""

    def __new__(cls, config_desc, config, key: str, task=None):
        from ok.ui.qt.tasks.ConfigLabelAndWidget import ConfigLabelAndWidget

        class _Widget(ConfigLabelAndWidget):
            def __init__(self):
                super().__init__(config_desc, config, key)
                self.switch_button = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
                self.switch_button.setOnText(_tr("Yes"))
                self.switch_button.setOffText(_tr("No"))
                self.update_value()
                self.switch_button.checkedChanged.connect(self.on_toggled)
                self.add_widget(self.switch_button, stretch=0)

            def update_value(self):
                value = bool(self.config.get(self.key))
                if self.switch_button.isChecked() != value:
                    self.switch_button.setChecked(value)

            def on_toggled(self, checked: bool):
                if bool(checked) == bool(self.config.get(self.key)):
                    return
                if not checked:
                    self.update_config(False)
                    return
                parent = QApplication.activeWindow() or self.window()
                if _warn_modal(parent):
                    self.update_config(True)
                    _notify_confirmed(task, self.key)
                    return
                self.update_value()

        return _Widget()


def _create_kit_danger_switch_editor(config_desc, config, key: str, task=None):
    from ok.ui.qt.kit.switch import Switch
    from ok.ui.qt.tasks.config_editors import ConfigEditor

    class _DangerSwitchEditor(ConfigEditor):
        def __init__(self):
            self.switch_button = Switch()
            super().__init__(config_desc, config, key, self.switch_button)
            self.update_value()
            self.switch_button.toggled.connect(self.on_toggled)

        def update_value(self):
            with QSignalBlocker(self.switch_button):
                self.switch_button.setChecked(bool(self.config.get(self.key)))

        def on_toggled(self, checked: bool):
            if bool(checked) == bool(self.config.get(self.key)):
                return
            if not checked:
                self.update_config(False)
                return
            parent = QApplication.activeWindow() or self.window()
            if _warn_modal(parent):
                self.update_config(True)
                _notify_confirmed(task, self.key)
                return
            self.update_value()

    return _DangerSwitchEditor()


def install_danger_switch_patch():
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    import ok.ui.qt.tasks.config_editors as kit_editors
    import ok.ui.qt.tasks.ConfigItemFactory as factory

    original_config_widget = factory.config_widget

    def patched_config_widget(config_type, config_desc, config, key, value, task):
        the_type = config_type.get(key) if config_type is not None else None
        if isinstance(the_type, dict) and the_type.get("type") == "danger_switch":
            return LabelAndDangerSwitch(config_desc, config, key, task)
        return original_config_widget(config_type, config_desc, config, key, value, task)

    factory.config_widget = patched_config_widget

    original_config_editor = kit_editors.config_editor

    def patched_config_editor(config_type, config_desc, config, key, value, task):
        the_type = config_type.get(key) if config_type is not None else None
        if isinstance(the_type, dict) and the_type.get("type") == "danger_switch":
            return _create_kit_danger_switch_editor(config_desc, config, key, task)
        return original_config_editor(config_type, config_desc, config, key, value, task)

    kit_editors.config_editor = patched_config_editor
    from ok.ui.qt.tasks import config_form

    config_form.config_editor = patched_config_editor
    _PATCH_INSTALLED = True

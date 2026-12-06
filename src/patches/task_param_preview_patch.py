"""任务卡悬停参数概要弹层注入。"""

from __future__ import annotations

import contextlib

from ok import Logger
from PySide6.QtCore import QTimer

logger = Logger.get_logger(__name__)

_PATCH_INSTALLED = False


def install_task_param_preview_patch():
    """包装 TaskCard.__init__ 与 TaskRow.__init__：构建完成后按需安装悬停弹出。"""
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from ok.ui.qt.Communicate import communicate
    from ok.ui.qt.tasks.TaskCard import TaskCard
    from ok.ui.qt.tasks.tasks_page import TaskRow

    from src.gui.param_preview_popup import (
        ParamPreviewController,
        install_param_preview_hover,
    )

    original_init = TaskCard.__init__
    original_row_init = TaskRow.__init__

    def _install_hover_after_mount(card):
        try:
            install_param_preview_hover(card)
        except Exception as e:
            logger.error("param preview hover install failed", exception=e)

    def __init__(self, task, onetime):
        original_init(self, task, onetime)
        QTimer.singleShot(0, self, lambda: _install_hover_after_mount(self))

    def _row_init(self, task, is_trigger: bool, parent=None):
        original_row_init(self, task, is_trigger, parent)
        if not hasattr(self, "card"):
            self.card = self
        QTimer.singleShot(0, self, lambda: _install_hover_after_mount(self))

    def _on_task_refresh(*_args):
        with contextlib.suppress(Exception):
            ParamPreviewController.hide()

    TaskCard.__init__ = __init__
    TaskRow.__init__ = _row_init
    with contextlib.suppress(Exception):
        communicate.task.connect(_on_task_refresh)

    _PATCH_INSTALLED = True

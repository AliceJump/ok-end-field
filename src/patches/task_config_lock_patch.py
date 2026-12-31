from __future__ import annotations

_PATCH_INSTALLED = False


def is_task_config_editable(task) -> bool:
    """Return whether task configuration may be edited safely."""
    return not bool(task and getattr(task, "running", False))


def install_task_config_lock_patch():
    """Disable task configuration inputs while the task is actually running."""
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from ok.gui.tasks.TaskCard import TaskCard
    from ok.ui.qt.tasks.tasks_page import TaskDetail

    original_update_buttons = TaskCard.update_buttons
    original_detail_refresh = TaskDetail.refresh

    def update_buttons(self, task=None):
        original_update_buttons(self, task)
        if getattr(self, "_config_content_built", True) is False:
            return
        editable = is_task_config_editable(self.task)
        for widget in getattr(self, "config_widgets", ()):
            widget.setEnabled(editable)
        reset_config = getattr(self, "reset_config", None)
        if reset_config is not None:
            reset_config.setEnabled(editable)

    def detail_refresh(self):
        original_detail_refresh(self)
        editable = is_task_config_editable(self.task)
        form = getattr(self, "form", None)
        if form is not None:
            for widget in getattr(form, "config_widgets", ()):
                widget.setEnabled(editable)
        reset_btn = getattr(self, "reset_button", None)
        if reset_btn is not None:
            reset_btn.setEnabled(editable)

    update_buttons.__wrapped__ = original_update_buttons
    detail_refresh.__wrapped__ = original_detail_refresh
    TaskCard.update_buttons = update_buttons
    TaskDetail.refresh = detail_refresh
    _PATCH_INSTALLED = True

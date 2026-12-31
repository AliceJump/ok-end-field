from __future__ import annotations

from functools import wraps

from PySide6.QtCore import QObject, Signal, Slot

_PATCH_INSTALLED = False


class _TriggerLock(QObject):
    changed = Signal()


class _EditorLock(QObject):
    """Only the editor for this trigger receives its run transitions."""

    def __init__(self, editor, refresh):
        super().__init__(editor)
        self.refresh = refresh
        self.source = None

    @Slot()
    def sync(self):
        self.refresh(self.parent())


def watch_trigger_lock(editor, task, refresh):
    source = getattr(task, "_trigger_config_lock", None)
    watcher = getattr(editor, "_trigger_lock_watcher", None)
    if watcher is None:
        if source is None:
            return
        watcher = editor._trigger_lock_watcher = _EditorLock(editor, refresh)
    if watcher.source is source:
        return
    if watcher.source is not None:
        watcher.source.changed.disconnect(watcher.sync)
    watcher.source = source
    if source is not None:
        source.changed.connect(watcher.sync)


def is_task_config_editable(task) -> bool:
    """Return whether task configuration may be edited safely."""
    return not bool(task and getattr(task, "running", False))


def wrap_trigger_run(task, emit_state):
    """Wrap one TriggerTask run so UI state follows the real invocation lifetime."""
    if getattr(task, "_config_lock_run_wrapped", False):
        return

    original_run = task.run

    @wraps(original_run)
    def run_with_config_lock(*args, **kwargs):
        executor = getattr(task, "_executor", None)
        managed_invocation = bool(
            getattr(task, "running", False) and executor is not None and getattr(executor, "current_task", None) is task
        )
        if managed_invocation:
            emit_state(task)
        try:
            return original_run(*args, **kwargs)
        finally:
            if managed_invocation:
                task.running = False
                if getattr(executor, "current_task", None) is task:
                    executor.current_task = None
                emit_state(task)

    task.run = run_with_config_lock
    task._config_lock_run_wrapped = True


def install_task_config_lock_patch():
    """Disable task configuration inputs while the task is actually running."""
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from ok import TriggerTask
    from ok.gui.tasks.TaskCard import TaskCard
    from ok.ui.qt.tasks.tasks_page import TaskDetail

    original_update_buttons = TaskCard.update_buttons
    original_trigger_after_init = TriggerTask.after_init
    original_detail_refresh = TaskDetail.refresh

    def update_buttons(self, task=None):
        original_update_buttons(self, task)
        if getattr(self, "_config_content_built", True) is False:
            return
        watch_trigger_lock(self, self.task, sync_card)
        sync_card(self)

    def sync_card(self):
        editable = is_task_config_editable(self.task)
        for widget in getattr(self, "config_widgets", ()):
            widget.setEnabled(editable)
        reset_config = getattr(self, "reset_config", None)
        if reset_config is not None:
            reset_config.setEnabled(editable)

    def detail_refresh(self):
        original_detail_refresh(self)
        watch_trigger_lock(self, self.task, sync_detail)
        sync_detail(self)

    def sync_detail(self):
        editable = is_task_config_editable(self.task)
        form = getattr(self, "form", None)
        if form is not None:
            for widget in getattr(form, "config_widgets", ()):
                widget.setEnabled(editable)
        reset_btn = getattr(self, "reset_button", None)
        if reset_btn is not None:
            reset_btn.setEnabled(editable)

    def trigger_after_init(self, *args, **kwargs):
        original_trigger_after_init(self, *args, **kwargs)
        if not getattr(self, "_config_lock_run_wrapped", False):
            self._trigger_config_lock = _TriggerLock()
            wrap_trigger_run(self, lambda task: task._trigger_config_lock.changed.emit())

    update_buttons.__wrapped__ = original_update_buttons
    detail_refresh.__wrapped__ = original_detail_refresh
    trigger_after_init.__wrapped__ = original_trigger_after_init
    TaskCard.update_buttons = update_buttons
    TaskDetail.refresh = detail_refresh
    TriggerTask.after_init = trigger_after_init
    _PATCH_INSTALLED = True

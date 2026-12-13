"""Shared one-time task actions for the task card, daily header and dock."""

from typing import Any

from ok import og


def is_task_pending(task: Any) -> bool:
    controller = getattr(getattr(og, "app", None), "start_controller", None)
    checker = getattr(controller, "is_task_pending", None)
    return bool(callable(checker) and checker(task) is True)


def stop_task(task: Any) -> None:
    controller = getattr(getattr(og, "app", None), "start_controller", None)
    cancel = getattr(controller, "cancel_task", None)
    if callable(cancel):
        cancel(task)
    elif is_task_pending(task) and callable(getattr(controller, "cancel_pending_task", None)):
        controller.cancel_pending_task()

    # Pending-only tasks have not entered the executor. unpause() calls
    # executor.start() even for a disabled task, resuming unrelated work.
    # Recheck after cancellation in case the worker has already enabled it.
    if task.enabled:
        task.disable()
        task.unpause()

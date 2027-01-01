"""Synchronize pending start requests, handoff cancellation and executor startup."""

import contextlib
import threading
from functools import wraps

_QUEUED_GEN = threading.local()
_CLEANUP_GEN = threading.local()


def _launch_state(controller) -> dict:
    state = controller.__dict__.get("_endfield_launch_state")
    if state is None:
        state = controller.__dict__["_endfield_launch_state"] = {
            "next_gen": 0,
            "pending_gens": {},
            "in_flight_gens": {},
            "cancelled_up_to": {},
            "cancelled_all_up_to": 0,
            "active_task": None,
            "active_gen": 0,
            "handoff_gens": {},
        }
    return state


def _discard_for_gen_locked(tasks: list, state: dict, task, gen: int | None) -> bool:
    if task is None or isinstance(task, int):
        return False
    pending_gen = state["pending_gens"].get(task)
    if gen is not None and pending_gen != gen:
        if state["in_flight_gens"].get(task) == gen:
            state["in_flight_gens"].pop(task, None)
        return False
    removed = False
    if task in tasks:
        tasks.remove(task)
        removed = True
    state["pending_gens"].pop(task, None)
    if gen is None or state["in_flight_gens"].get(task) == gen:
        state["in_flight_gens"].pop(task, None)
    return removed


def _has_queued_starts_locked(controller, pending: list) -> bool:
    return bool(pending) or bool(len(getattr(controller.handler, "task_queue", ())))


def _cloud_launch_context():
    from src.cloud.startup import allow_cloud_launch

    return allow_cloud_launch()


def install_pending_start_patch():
    from ok import og
    from ok.core import start_controller
    from ok.core.events import communicate

    StartController = start_controller.StartController
    original_do_start = StartController.do_start
    if getattr(original_do_start, "_endfield_pending_cleanup", False):
        return

    original_start = StartController.start
    original_add_pending = StartController._add_pending
    original_discard_pending = StartController._discard_pending
    original_is_task_pending = StartController.is_task_pending
    original_cancel_task = StartController.cancel_task
    original_cancel_start = StartController.cancel_start
    original_mark_enabled = StartController._mark_task_enabled
    original_inner_do_start = StartController._do_start
    logger = getattr(start_controller, "logger", None)

    @wraps(original_start)
    def start(self, task=None, exit_after=False):
        self.starting = True
        pending_task = self._resolve_task(task)
        lock, tasks = self._pending
        emit_task = False
        with lock:
            state = _launch_state(self)
            state["next_gen"] += 1
            request_gen = state["next_gen"]
            if pending_task is not None and not isinstance(pending_task, int):
                state["pending_gens"][pending_task] = request_gen
                state["in_flight_gens"][pending_task] = request_gen
                if pending_task not in tasks:
                    tasks.append(pending_task)
                emit_task = True
        if emit_task:
            communicate.task.emit(pending_task)

        def run_queued():
            prev = getattr(_QUEUED_GEN, "value", None)
            _QUEUED_GEN.value = (self, request_gen)
            try:
                return self.do_start(pending_task, exit_after, from_queue=True)
            finally:
                _QUEUED_GEN.value = prev

        try:
            self.handler.post(run_queued)
        except Exception:
            with lock:
                state = _launch_state(self)
                discarded = _discard_for_gen_locked(tasks, state, pending_task, request_gen)
                if not _has_queued_starts_locked(self, tasks):
                    self.starting = False
            if discarded:
                communicate.task.emit(pending_task)
            raise

    @wraps(original_add_pending)
    def _add_pending(self, task):
        if task is None or isinstance(task, int):
            return
        lock, tasks = self._pending
        with lock:
            state = _launch_state(self)
            state["next_gen"] += 1
            gen = state["next_gen"]
            state["pending_gens"][task] = gen
            state["in_flight_gens"][task] = gen
            if task not in tasks:
                tasks.append(task)
        communicate.task.emit(task)

    @wraps(original_discard_pending)
    def _discard_pending(self, task):
        if task is None or isinstance(task, int):
            return False
        cleanup = getattr(_CLEANUP_GEN, "value", None)
        cleanup_gen = cleanup[2] if cleanup is not None and cleanup[0] is self and cleanup[1] is task else None
        lock, tasks = self._pending
        with lock:
            state = _launch_state(self)
            removed = _discard_for_gen_locked(tasks, state, task, cleanup_gen)
        if removed:
            communicate.task.emit(task)
        return removed

    @wraps(original_is_task_pending)
    def is_task_pending(self, task):
        if task is None or isinstance(task, int):
            return False
        lock, tasks = self._pending
        with lock:
            state = _launch_state(self)
            cancelled_up_to = max(state["cancelled_up_to"].get(task, 0), state["cancelled_all_up_to"])
            if task in tasks:
                if task not in state["pending_gens"]:
                    return True
                return state["pending_gens"][task] > cancelled_up_to
            return state["in_flight_gens"].get(task, 0) > cancelled_up_to

    @wraps(original_cancel_task)
    def cancel_task(self, task, *args, **kwargs):
        if task is None or isinstance(task, int):
            return original_cancel_task(self, task, *args, **kwargs)
        lock, tasks = self._pending
        with lock:
            state = _launch_state(self)
            pending_gen = state["pending_gens"].get(task, 0)
            in_flight_gen = state["in_flight_gens"].get(task, 0)
            was_pending = task in tasks
            was_in_flight = in_flight_gen > 0
            target_gen = max(pending_gen, in_flight_gen)
            if was_pending or was_in_flight:
                if target_gen > 0:
                    state["cancelled_up_to"][task] = max(state["cancelled_up_to"].get(task, 0), target_gen)
                state["pending_gens"].pop(task, None)
                state["in_flight_gens"].pop(task, None)
                if state["active_task"] is task and (state["active_gen"] == 0 or state["active_gen"] <= target_gen):
                    self._cancel_requested.set()
        prev_cleanup = getattr(_CLEANUP_GEN, "value", None)
        _CLEANUP_GEN.value = None
        try:
            result = original_cancel_task(self, task, *args, **kwargs)
        finally:
            _CLEANUP_GEN.value = prev_cleanup
        if (was_pending or was_in_flight) and not result:
            communicate.task.emit(task)
            return True
        return result

    @wraps(original_cancel_start)
    def cancel_start(self, *args, **kwargs):
        lock, tasks = self._pending
        with lock:
            state = _launch_state(self)
            state["cancelled_all_up_to"] = max(state["cancelled_all_up_to"], state["next_gen"])
            handoff_only = [task for task in state["in_flight_gens"] if task not in tasks]
            for task, gen in list(state["pending_gens"].items()):
                state["cancelled_up_to"][task] = max(state["cancelled_up_to"].get(task, 0), gen)
            for task, gen in list(state["in_flight_gens"].items()):
                state["cancelled_up_to"][task] = max(state["cancelled_up_to"].get(task, 0), gen)
            state["pending_gens"].clear()
            state["in_flight_gens"].clear()
        result = original_cancel_start(self, *args, **kwargs)
        for task in handoff_only:
            communicate.task.emit(task)
        return result

    class _SyncedMarkTaskEnabled:
        def __get__(self, instance, owner=None):
            if instance is None:
                return original_mark_enabled

            def mark_task_enabled(task):
                lock, _tasks = instance._pending
                with lock:
                    state = _launch_state(instance)
                    req_gen = state["handoff_gens"].pop(task, None)
                    if req_gen is None:
                        req_gen = state["in_flight_gens"].get(task, 0)
                    cancelled_up_to = max(state["cancelled_up_to"].get(task, 0), state["cancelled_all_up_to"])
                    if req_gen > 0 and req_gen <= cancelled_up_to:
                        if state["in_flight_gens"].get(task) == req_gen:
                            state["in_flight_gens"].pop(task, None)
                        skipped = True
                    else:
                        if req_gen > 0 and state["in_flight_gens"].get(task) == req_gen:
                            state["in_flight_gens"].pop(task, None)
                        skipped = False
                        if not task.enabled:
                            task._enabled = True
                            task.info_clear()
                            task.executor.enqueue_onetime_task(task)
                            if logger is not None:
                                logger.info(f"enabled task {task}")
                if skipped:
                    if logger is not None:
                        logger.info(f"skip enabling cancelled task {task}")
                    communicate.task.emit(task)
                    return False
                communicate.task.emit(task)
                return True

            return mark_task_enabled

    def _run_inner_do_start(self, task=None, exit_after=False):
        if (owner := getattr(getattr(og, "executor", None), "exclusive_owner", None)) is not None:
            if logger is not None:
                logger.info(f"do_start refused, executor held by {owner}")
            communicate.starting_emulator.emit(
                True,
                self.tr("Cannot start: the app is controlled by {owner}").format(owner=owner),
                0,
            )
            return False

        communicate.starting_emulator.emit(False, None, self.start_timeout)
        lock, pending = self._pending
        try:
            if isinstance(task, int):
                task = og.executor.onetime_tasks[task]
                if logger is not None:
                    logger.info(f"enable param task {task}")

            if task and task.enabled and task.paused:
                with lock:
                    state = _launch_state(self)
                    launch_gen = state["active_gen"]
                    cancelled_up_to = max(state["cancelled_up_to"].get(task, 0), state["cancelled_all_up_to"])
                    resume_cancelled = self._cancel_requested.is_set() or (
                        launch_gen > 0 and launch_gen <= cancelled_up_to
                    )
                    has_more = _has_queued_starts_locked(self, pending)
                if resume_cancelled:
                    if not has_more:
                        communicate.starting_emulator.emit(True, None, 0)
                    return False
                if logger is not None:
                    logger.info(f"resume paused task {task}")
                if exit_after:
                    task.exit_after_task = True
                    communicate.task.emit(task)
                task.unpause()
                communicate.starting_emulator.emit(True, None, 0)
                return True

            if task and og.executor.current_task and og.executor.current_task != task:
                with lock:
                    state = _launch_state(self)
                    launch_gen = state["active_gen"] or state["pending_gens"].get(task, 0)
                    if launch_gen > 0:
                        state["handoff_gens"][task] = launch_gen
                        if state["pending_gens"].get(task) == launch_gen:
                            if task in pending:
                                pending.remove(task)
                            state["pending_gens"].pop(task, None)
                if self._mark_task_enabled(task) is False:
                    with lock:
                        has_more = _has_queued_starts_locked(self, pending)
                    if not has_more:
                        communicate.starting_emulator.emit(True, None, 0)
                    return False
                if logger is not None:
                    logger.info(f"queue task while another task is running {task}")
                if exit_after:
                    task.exit_after_task = True
                if og.executor.paused:
                    og.executor.start()
                communicate.starting_emulator.emit(True, None, 0)
                return True
        except Exception as exc:
            if logger is not None:
                logger.error(f"do_start resume exception: {exc}", exc)
            communicate.starting_emulator.emit(True, self.tr("Start failed: {error}").format(error=exc), 0)
            return False

        try:
            if logger is not None:
                logger.info(f"do_start: call do_refresh {self.start_exe}")
            og.device_manager.do_refresh(True)
        except Exception as exc:
            if logger is not None:
                logger.error(f"do_start do_refresh exception: {exc}", exc)
            communicate.starting_emulator.emit(True, self.tr(str(exc)), 0)
            return False

        try:
            if self.start_exe:
                if not self.start_device(initial_refresh_done=True):
                    return False
            else:
                if logger is not None:
                    logger.info("windows.start_exe is False, skip start_device")
                self.resize_to_requested_size()
            self.check_auto_hdr()
            gpu_check = getattr(self, "_start_gpu_driver_post_processing_check", None) or getattr(
                self, "check_gpu_driver_post_processing", None
            )
            if callable(gpu_check):
                gpu_check()

            auto_tasks = [
                start_task
                for start_task in og.executor.get_all_tasks()
                if getattr(start_task, "enable_after_start", False)
            ]

            with lock:
                state = _launch_state(self)
                launch_gen = state["active_gen"]
                requested_tasks: list = []
                if task is None:
                    cancelled_launch = self._cancel_requested.is_set() or (
                        launch_gen > 0 and launch_gen <= state["cancelled_all_up_to"]
                    )
                    if not cancelled_launch:
                        for waiting_task in list(pending):
                            w_gen = state["pending_gens"].get(waiting_task, 0)
                            w_cancelled = max(
                                state["cancelled_up_to"].get(waiting_task, 0),
                                state["cancelled_all_up_to"],
                            )
                            if w_gen == 0 or w_gen > w_cancelled:
                                requested_tasks.append(waiting_task)
                                if w_gen > 0:
                                    state["handoff_gens"][waiting_task] = w_gen
                        pending.clear()
                        state["pending_gens"].clear()
                else:
                    task_gen = state["pending_gens"].get(task, 0)
                    effective_gen = launch_gen or task_gen
                    task_cancelled_up_to = max(
                        state["cancelled_up_to"].get(task, 0),
                        state["cancelled_all_up_to"],
                    )
                    task_valid = (
                        not self._cancel_requested.is_set()
                        and task in pending
                        and (effective_gen == 0 or (task_gen == effective_gen and effective_gen > task_cancelled_up_to))
                    )
                    if not task_valid:
                        # Do not drain unrelated or retried pending requests; their own queued
                        # callbacks will run them, and this cancelled launch must not unpause.
                        cancelled_launch = True
                    else:
                        cancelled_launch = False
                        requested_tasks.append(task)
                        if effective_gen > 0:
                            state["handoff_gens"][task] = effective_gen
                        for waiting_task in list(pending):
                            if waiting_task is task:
                                continue
                            w_gen = state["pending_gens"].get(waiting_task, 0)
                            w_cancelled = max(
                                state["cancelled_up_to"].get(waiting_task, 0),
                                state["cancelled_all_up_to"],
                            )
                            if w_gen == 0 or w_gen > w_cancelled:
                                requested_tasks.append(waiting_task)
                                if w_gen > 0:
                                    state["handoff_gens"][waiting_task] = w_gen
                        pending.clear()
                        state["pending_gens"].clear()

            if cancelled_launch:
                if logger is not None:
                    logger.info(f"{task or 'game'} was cancelled before commit")
                with lock:
                    has_more = _has_queued_starts_locked(self, pending)
                if not has_more:
                    communicate.starting_emulator.emit(True, None, 0)
                return False

            enabled_requested = []
            for req_task in requested_tasks:
                if self._mark_task_enabled(req_task) is not False:
                    enabled_requested.append(req_task)
                    if req_task is task and exit_after:
                        req_task.exit_after_task = True

            if task is not None and not enabled_requested:
                if logger is not None:
                    logger.info(f"{task} was cancelled during handoff")
                with lock:
                    has_more = _has_queued_starts_locked(self, pending)
                if not has_more:
                    communicate.starting_emulator.emit(True, None, 0)
                return False

            if task is None:
                with lock:
                    state = _launch_state(self)
                    launch_gen = state["active_gen"]
                    game_cancelled = self._cancel_requested.is_set() or (
                        launch_gen > 0 and launch_gen <= state["cancelled_all_up_to"]
                    )
                    has_more = _has_queued_starts_locked(self, pending)
                if game_cancelled:
                    if not has_more:
                        communicate.starting_emulator.emit(True, None, 0)
                    return False

            for start_task in auto_tasks:
                if start_task not in enabled_requested:
                    self._mark_task_enabled(start_task)

            og.executor.start()
            communicate.starting_emulator.emit(True, None, 0)
            return True
        except Exception as exc:
            if logger is not None:
                logger.error(f"do_start exception: {exc}", exc)
            communicate.starting_emulator.emit(True, self.tr("Start failed: {error}").format(error=exc), 0)
            return False

    @wraps(original_inner_do_start)
    def _do_start(self, task=None, exit_after=False):
        cloud_gate = (
            _cloud_launch_context()
            if getattr(original_inner_do_start, "_ef_cloud_launch_gate", False)
            else contextlib.nullcontext()
        )
        with cloud_gate:
            return _run_inner_do_start(self, task, exit_after)

    @wraps(original_do_start)
    def do_start(self, task=None, exit_after=False, from_queue=False):
        queued = getattr(_QUEUED_GEN, "value", None)
        if queued is not None and queued[0] is self:
            request_gen = queued[1]
            _QUEUED_GEN.value = None
        else:
            request_gen = 0

        lock, pending = self._pending
        if from_queue:
            with lock:
                state = _launch_state(self)
                skip_launch = False
                should_emit = False
                if task is None:
                    if request_gen > 0 and request_gen <= state["cancelled_all_up_to"]:
                        skip_launch = True
                elif not isinstance(task, int) and request_gen > 0:
                    cancelled_up_to = max(
                        state["cancelled_up_to"].get(task, 0),
                        state["cancelled_all_up_to"],
                    )
                    if state["pending_gens"].get(task) != request_gen or request_gen <= cancelled_up_to:
                        skip_launch = True
                if skip_launch and not _has_queued_starts_locked(self, pending):
                    self.starting = False
                    should_emit = True
            if skip_launch:
                if should_emit:
                    communicate.starting_emulator.emit(True, None, 0)
                return False

        prev_cleanup = getattr(_CLEANUP_GEN, "value", None)
        with lock:
            state = _launch_state(self)
            state["active_task"] = task
            state["active_gen"] = request_gen
            state["handoff_gens"].clear()
        _CLEANUP_GEN.value = (self, task, request_gen) if request_gen > 0 else None
        emit_done = False
        try:
            result = original_do_start(self, task, exit_after, from_queue=from_queue)
        finally:
            _CLEANUP_GEN.value = prev_cleanup
            with lock:
                state = _launch_state(self)
                state["active_task"] = None
                state["active_gen"] = 0
                state["handoff_gens"].clear()
                active_pending = set(pending)
                for tracked in list(state["in_flight_gens"]):
                    if tracked not in active_pending:
                        state["in_flight_gens"].pop(tracked, None)
                if _has_queued_starts_locked(self, pending):
                    self.starting = True
                elif self.starting:
                    self.starting = False
                    emit_done = True
        if emit_done:
            communicate.starting_emulator.emit(True, None, 0)
        return result

    do_start._endfield_pending_cleanup = True
    StartController.start = start
    StartController._add_pending = _add_pending
    StartController._discard_pending = _discard_pending
    StartController.is_task_pending = is_task_pending
    StartController.cancel_task = cancel_task
    StartController.cancel_start = cancel_start
    StartController._mark_task_enabled = _SyncedMarkTaskEnabled()
    StartController._do_start = _do_start
    StartController.do_start = do_start

"""Complete skipped queued launches in ok-script 3.0.18."""

from functools import wraps


def install_pending_start_patch():
    from ok.core.events import communicate
    from ok.core.start_controller import StartController

    original = StartController.do_start
    if getattr(original, "_endfield_pending_cleanup", False):
        return

    @wraps(original)
    def do_start(self, task=None, exit_after=False, from_queue=False):
        result = original(self, task, exit_after, from_queue=from_queue)
        # start() sets starting=True before posting. Cancelling before the
        # worker runs takes an early return outside do_start's try/finally.
        if from_queue and task is not None and result is False and self.starting:
            lock, pending = self._pending
            with lock:
                # The controller's handler is serial. A queued game-only
                # start has no entry in pending, so check its queue too.
                if pending or len(getattr(self.handler, "task_queue", ())):
                    return result
                self.starting = False
            communicate.starting_emulator.emit(True, None, 0)
        return result

    do_start._endfield_pending_cleanup = True
    StartController.do_start = do_start

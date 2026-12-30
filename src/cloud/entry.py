"""Cloud entry buttons use the task's standard stability wait."""


def wait_entry_button(task, feature, box, *, time_out=10):
    """Wait for a continuously recognized entry button at the cloud threshold."""
    return task.wait_until(
        lambda: task.find_one(feature, box=box, threshold=0.72, frame=task.frame),
        time_out=time_out,
        settle_time=1,
        raise_if_not_found=False,
    )

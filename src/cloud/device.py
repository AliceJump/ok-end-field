"""Resolve the selected device at the time of an operation."""


def browser_selected(executor) -> bool:
    manager = executor if hasattr(executor, "get_preferred_device") else getattr(executor, "device_manager", None)
    preferred = manager.get_preferred_device() if manager is not None else None
    return bool(preferred and preferred.get("device") == "browser")

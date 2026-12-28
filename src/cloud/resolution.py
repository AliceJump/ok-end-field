"""Saved browser viewport sizes for cloud games."""

import os
import tempfile

from ok import Config, Logger
from ok.util.file import write_json_file

logger = Logger.get_logger(__name__)
RESOLUTIONS = ((1920, 1080), (1600, 900), (1280, 720))
DEFAULT_RESOLUTION = RESOLUTIONS[0]
VIEWPORT_TIMEOUT_MESSAGE = "云游戏分辨率调整超时，请重新选择分辨率"


def resolution_key(size):
    return f"{size[0]}x{size[1]}"


def saved_resolution(config):
    value = config.get("resolution")
    return next((size for size in RESOLUTIONS if resolution_key(size) == value), DEFAULT_RESOLUTION)


def load_resolution():
    return Config("Cloud Browser", {"resolution": resolution_key(DEFAULT_RESOLUTION)})


def save_resolution(config, size):
    """Persist first, then update Config's in-memory value without its silent save handler."""
    values = dict(config)
    values["resolution"] = resolution_key(size)
    directory = os.path.dirname(os.path.abspath(config.config_file))
    os.makedirs(directory, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=os.path.basename(config.config_file) + ".", suffix=".tmp", dir=directory)
    try:
        os.close(fd)
        write_json_file(temporary, values)
        os.replace(temporary, config.config_file)
    finally:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        except OSError as exc:
            logger.warning(f"Could not remove temporary cloud resolution settings: {exc}")
    dict.__setitem__(config, "resolution", values["resolution"])


def apply_cloud_resolution(saved, size, browser_config, manager):
    """Keep the applied size in memory even if saving or refreshing the device fails."""
    browser_config["resolution"] = size
    if manager is not None:
        manager.browser_config["resolution"] = size

    save_error = None
    try:
        save_resolution(saved, size)
    except Exception as exc:
        save_error = exc
        logger.error(f"Cloud resolution settings could not be saved: {exc}")

    if manager is not None:
        try:
            manager.update_browser_device()
        except Exception as exc:
            logger.warning(f"Cloud browser device refresh failed: {exc}")
    return save_error

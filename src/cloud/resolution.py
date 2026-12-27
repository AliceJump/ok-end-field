"""Saved browser viewport sizes for cloud games."""

from ok import Config

RESOLUTIONS = ((1920, 1080), (1600, 900), (1280, 720))
DEFAULT_RESOLUTION = RESOLUTIONS[0]


def resolution_key(size):
    return f"{size[0]}x{size[1]}"


def saved_resolution(config):
    value = config.get("resolution")
    return next((size for size in RESOLUTIONS if resolution_key(size) == value), DEFAULT_RESOLUTION)


def load_resolution():
    return Config("Cloud Browser", {"resolution": resolution_key(DEFAULT_RESOLUTION)})

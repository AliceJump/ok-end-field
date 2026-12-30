from ok import Logger
from PySide6.QtCore import QObject

logger = Logger.get_logger(__name__)


class Globals(QObject):
    def __init__(self, exit_event):
        super().__init__()
        from src.config import config

        if config.get("browser"):
            from src.cloud.window import monitor_cloud_window

            monitor_cloud_window(exit_event)

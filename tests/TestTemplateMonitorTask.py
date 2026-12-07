import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok import Config

from src.tasks.trigger.TemplateMonitorTask import TemplateMonitorTask


class TestTemplateMonitorTask(unittest.TestCase):
    @staticmethod
    def _make_executor(*, debug: bool):
        return SimpleNamespace(
            scene=None,
            pause_start=None,
            debug=debug,
            exclusive_owner=None,
            interaction=SimpleNamespace(on_run=Mock()),
            enqueue_onetime_task=Mock(),
            remove_onetime_task=Mock(),
            _wake_executor=Mock(),
        )

    def test_normal_mode_disables_persisted_enabled_state_and_blocks_enable(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(Config, "config_folder", directory),
            patch("ok.task.task.communicate.task.emit"),
        ):
            # Simulate a user who enabled TemplateMonitorTask before upgrading
            seed_config = Config("TemplateMonitorTask", {"_enabled": False})
            seed_config["_enabled"] = True

            normal_executor = self._make_executor(debug=False)
            task = TemplateMonitorTask(normal_executor, SimpleNamespace())
            task.ensure_capture = Mock()
            task.after_init(executor=normal_executor, scene=None)

            self.assertFalse(task.visible)
            self.assertFalse(task.enabled)
            self.assertFalse(task.config.get("_enabled"))

            # Attempting to enable while hidden in normal mode must remain disabled
            task.enable()
            self.assertFalse(task.enabled)
            self.assertFalse(task.config.get("_enabled"))

            # Restarting in normal mode still stays disabled
            reloaded = TemplateMonitorTask(normal_executor, SimpleNamespace())
            reloaded.after_init(executor=normal_executor, scene=None)
            self.assertFalse(reloaded.enabled)
            self.assertFalse(reloaded.config.get("_enabled"))

    def test_debug_mode_preserves_visibility_and_persisted_enable_state(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.object(Config, "config_folder", directory),
            patch("ok.task.task.communicate.task.emit"),
        ):
            debug_executor = self._make_executor(debug=True)
            task = TemplateMonitorTask(debug_executor, SimpleNamespace())
            task.ensure_capture = Mock()
            task.after_init(executor=debug_executor, scene=None)

            self.assertTrue(task.visible)
            self.assertFalse(task.enabled)

            task.enable()
            self.assertTrue(task.enabled)
            self.assertTrue(task.config.get("_enabled"))

            reloaded_debug = TemplateMonitorTask(debug_executor, SimpleNamespace())
            reloaded_debug.after_init(executor=debug_executor, scene=None)
            self.assertTrue(reloaded_debug.visible)
            self.assertTrue(reloaded_debug.enabled)
            self.assertTrue(reloaded_debug.config.get("_enabled"))


if __name__ == "__main__":
    unittest.main()

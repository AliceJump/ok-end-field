# Test case
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from ok.task.TaskExecutor import TaskExecutor
from ok.test.TaskTestCase import TaskTestCase
from ok.ui.qt.common.config import cfg
from ok.util.config import Config

from src.config import config
from src.core.base_mixin.runtime_mixin import RuntimeMixin
from src.image.enemy_health_probe import KEY_SAVE_ENEMY_PRESENCE_FRAMES
from src.tasks.onetime.AutoCombatLogic import AutoCombatLogic
from src.tasks.trigger.AutoCombatTask import AutoCombatTask


class TestMyOneTimeTask(TaskTestCase):
    task_class = AutoCombatTask

    config = config

    @classmethod
    def setUpClass(cls):
        # TaskTestCase replaces the language setting with an enum.
        cls.addClassCleanup(setattr, cfg, "language", cfg.language)
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.addClassCleanup(setattr, Config, "config_folder", Config.config_folder)
        Config.config_folder = folder.name
        cls.config = dict(cls.config, config_folder=folder.name)
        super().setUpClass()

    def set_image(self, image):
        if not Path(image).exists():
            self.skipTest(f"Missing image: {image}")
        super().set_image(image)

    def test_enemy_presence_capture_option_defaults_off(self):
        self.assertIn(KEY_SAVE_ENEMY_PRESENCE_FRAMES, self.task.default_config)
        self.assertFalse(self.task.default_config[KEY_SAVE_ENEMY_PRESENCE_FRAMES])
        self.assertIn(KEY_SAVE_ENEMY_PRESENCE_FRAMES, self.task.config_description)
        description = self.task.config_description[KEY_SAVE_ENEMY_PRESENCE_FRAMES]
        self.assertIn(".inform.json", description)
        self.assertIn("screenshots/enemy_presence", description)

    def test_parse_skill_sequence_unified_for_comma_style(self):
        self.assertEqual(
            self.task._parse_skill_sequence(" ult_2， 1, , e , sleep_1 "),
            ["ult_2", "1", "e", "sleep_1"],
        )

    def test_parse_skill_sequence_normal_token(self):
        # 正常 normal_[n] 应被接受
        self.assertEqual(
            self.task._parse_skill_sequence("1, normal_5, ult_2"),
            ["1", "normal_5", "ult_2"],
        )
        # 浮点秒数
        self.assertEqual(
            self.task._parse_skill_sequence("normal_0.5"),
            ["normal_0.5"],
        )
        # n<=0 应被忽略（返回默认序列）
        self.assertEqual(
            self.task._parse_skill_sequence("normal_0"),
            ["1", "2", "3"],
        )
        self.assertEqual(
            self.task._parse_skill_sequence("normal_-1"),
            ["1", "2", "3"],
        )
        # 非数字参数应被忽略
        self.assertEqual(
            self.task._parse_skill_sequence("normal_abc"),
            ["1", "2", "3"],
        )


class TestAutoCombatSchedule(unittest.TestCase):
    @patch("src.tasks.trigger.AutoCombatTask.time")
    def test_idle_yields_to_next_task_and_schedules_only_remaining_delay(self, clock):
        task = AutoCombatTask.__new__(AutoCombatTask)
        task._enabled = True
        task.trigger_interval = task.last_trigger_time = 0
        task.get_battle_config = Mock(return_value=True)
        task._combat_720p_retry_at = 10.1
        clock.monotonic.return_value = 10.04
        clock.time.return_value = 1700000000.0
        other = SimpleNamespace(enabled=True, trigger_interval=0, should_trigger=Mock(return_value=True))
        executor = SimpleNamespace(
            exit_event=threading.Event(),
            lock=threading.Lock(),
            onetime_task_queue=[],
            onetime_tasks=[],
            trigger_tasks=[task, other],
            trigger_task_index=-1,
        )
        self.assertEqual(TaskExecutor.next_task(executor), (other, False, True))
        with patch("ok.task.TaskExecutor.time", clock):
            self.assertAlmostEqual(TaskExecutor.next_trigger_delay(executor), 0.06)
        clock.monotonic.return_value = 10.1
        self.assertTrue(task.should_trigger())
        self.assertEqual((task.trigger_interval, task.last_trigger_time), (0, 0))

    @patch("src.tasks.trigger.AutoCombatTask.time")
    def test_error_backoff_respects_mode_and_monotonic_deadline(self, clock):
        task = AutoCombatTask.__new__(AutoCombatTask)
        task.trigger_interval = 0
        task.last_trigger_time = 42
        task.get_battle_config = Mock(return_value=True)
        task._combat_720p_retry_at = 40
        clock.monotonic.return_value = 10
        clock.time.return_value = 1700000000.0
        self.assertFalse(task.should_trigger())
        self.assertEqual(task.trigger_interval, 1)
        task.get_battle_config.return_value = False
        self.assertTrue(task.should_trigger())
        self.assertEqual((task.trigger_interval, task.last_trigger_time), (0, 42))
        task.get_battle_config.return_value = True
        clock.time.return_value += 3600
        clock.monotonic.return_value = 39.75
        self.assertFalse(task.should_trigger())
        self.assertEqual(task.trigger_interval, 0.25)
        clock.monotonic.return_value = 40
        self.assertTrue(task.should_trigger())
        self.assertEqual(task._combat_720p_retry_at, 0)


class TestResolutionMinimum(unittest.TestCase):
    def test_supported_resolution_minimum_is_720p(self):
        self.assertEqual(config["supported_resolution"]["min_size"], (1280, 720))

    def test_runtime_accepts_720p_and_higher_without_warning(self):
        for size in ((1280, 720), (1600, 900)):
            with self.subTest(size=size), patch.object(RuntimeMixin, "_resolution_warned", False):
                task = SimpleNamespace(_wait_for_stable_resolution=Mock(return_value=size), log_info=Mock())
                RuntimeMixin.check_resolution(task)
                task.log_info.assert_not_called()

    def test_runtime_warns_below_720p(self):
        for size in ((1280, 719), (1279, 720)):
            with self.subTest(size=size), patch.object(RuntimeMixin, "_resolution_warned", False):
                task = SimpleNamespace(_wait_for_stable_resolution=Mock(return_value=size), log_info=Mock())
                RuntimeMixin.check_resolution(task)
                task.log_info.assert_called_once()
                self.assertIn("1280x720", task.log_info.call_args.args[0])
                self.assertTrue(task.log_info.call_args.kwargs["notify"])

    def test_auto_combat_warns_only_below_minimum(self):
        task = SimpleNamespace(width=1280, height=720, active_time=lambda: 10.0, log_warning=Mock())
        logic = AutoCombatLogic.__new__(AutoCombatLogic)
        logic.task = task
        logic._warn_low_resolution_if_due()
        task.log_warning.assert_not_called()
        task.height = 719
        logic._warn_low_resolution_if_due()
        task.log_warning.assert_called_once()
        self.assertIn("1280x720", task.log_warning.call_args.args[0])
        self.assertTrue(task.log_warning.call_args.kwargs["notify"])


if __name__ == "__main__":
    unittest.main()

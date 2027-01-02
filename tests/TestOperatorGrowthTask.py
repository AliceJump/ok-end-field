import unittest
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import numpy as np
from ok.feature.Box import Box

from src.data.world_map_utils import get_stage_category
from src.tasks.mixin.CustomPipelineMixin import CustomPipelineMixin
from src.tasks.onetime.BattleTask import BattleTask
from src.tasks.onetime.OperatorGrowthTask import _STAGES, OperatorGrowthTask


class TestOperatorGrowthTask(unittest.TestCase):
    def setUp(self):
        self.task = OperatorGrowthTask(MagicMock(), MagicMock())
        self.task.config = {}

    def test_only_material_with_red_quantity_matches(self):
        task = self.task
        entry = "OperatorGrowthMaterialTemplates"
        files = task._maa_nodes[entry]["recognition"]["param"]["template"]
        self.assertEqual({Path(name).stem for name in files}, set(_STAGES))
        for stage, _ in _STAGES.values():
            self.assertTrue(get_stage_category(stage))
        frame = np.zeros((720, 1280, 3), np.uint8)
        for x in (760, 900):
            frame[300:344, x : x + 64] = task._template(files[0])
        frame[366:369, 905:907] = (0, 0, 255)
        frame[366:369, 913:915] = (8, 0, 255)
        result = task.run_recognition("OperatorGrowthClickInsufficientMaterial", frame)
        self.assertEqual(result.template, files[0])
        self.assertEqual(result.box.x, 905)

    def test_pipeline_scans_all_pages_and_stops_before_click(self):
        class Host(CustomPipelineMixin, Mock):
            pass

        host = Host(width=1280, height=720)
        host.wait_until.side_effect = lambda condition, **_: condition()
        host._wait_freezes = Mock()
        frame = np.zeros((720, 1280, 3), np.uint8)
        host.frame = frame
        frame[153:178, 444:628] = 255
        host.ocr.side_effect = lambda **kw: [] if kw["box"].x == 430 else [Box(500, 160, 20, 20)]
        options = self.task._growth_overrides("佩丽卡")
        options["InOperator"] = {"recognition": "DirectHit"}

        def switch(x, y):
            if host.click.call_count == 3:
                frame[153:178, 640:824] = 255
            if host.click.call_count == 4:
                frame[153:178, 836:1020] = 255
                frame[300:344, 800:864] = host._template("OperatorGrowth/Materials/item_gold.png")
                frame[366:369, 805:812] = (0, 0, 255)

        host.click.side_effect = switch
        result = host.run_task("OperatorGrowthOpenOverview", options)
        self.assertEqual(result.nodes[-1].recognition.template, "OperatorGrowth/Materials/item_gold.png")
        self.assertEqual(host.click.call_count, 4)
        self.assertEqual(host.swipe.call_count, 3)
        self.assertIn("OperatorGrowthClickSkills", [step.name for step in result.nodes])

    def test_unavailable_overview_does_not_treat_operator_icon_as_material(self):
        task = self.task
        task.ensure_main = Mock()
        task.log_info = Mock()
        node = Mock()
        node.name = "OperatorGrowthOverviewUnavailable"
        node.recognition.template = "SceneManager/MenuInOperator.png"
        task.run_task = Mock(return_value=Mock(nodes=[node]))
        self.assertIsNone(task._demand("佩丽卡"))

    def test_recheck_after_claim(self):
        task = self.task
        task.log_info = Mock()
        task._open_index = Mock()
        task.detect_ticket_number = Mock(return_value=360)
        task.to_stage = Mock(return_value=True)
        task.battle_space = Mock(side_effect=lambda: task.get_claim() == 0)
        task._demand = Mock(side_effect=["item_char_break_stage_3_4", None])
        with patch.object(BattleTask, "get_claim", return_value=240):
            self.assertTrue(task._farm("佩丽卡"))
        self.assertEqual(task._demand.call_count, 2)
        task.battle_space.assert_called_once()
        self.assertEqual(task.battle_ctx.stage_reward_tier_override, "高阶")

    def test_low_sanity_stops_without_rescanning(self):
        task = self.task
        task.log_info = Mock()
        task._open_index = Mock()
        task.detect_ticket_number = Mock(return_value=0)
        task.to_stage = Mock()
        task._demand = Mock(side_effect=["item_gold"])
        self.assertTrue(task._farm("佩丽卡"))
        task.to_stage.assert_not_called()

    def test_leave_after_one_claim(self):
        with patch.object(BattleTask, "get_claim", side_effect=[240, None]):
            self.assertEqual(self.task.get_claim(), 0)
            self.assertIsNone(self.task.get_claim())

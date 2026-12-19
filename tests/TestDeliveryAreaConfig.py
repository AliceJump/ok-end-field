import unittest
from unittest.mock import Mock, call, patch

from src.core.base_mixin.game_flow_mixin import GameFlowMixin
from src.data.delivery_area import DELIVERY_AREA_CONFIG
from src.data.delivery_area_service import (
    get_delivery_location_coordinate,
    get_delivery_locations,
    get_delivery_target_coordinate,
    get_delivery_targets,
)
from src.tasks.onetime.DeliveryTask import DeliveryTask


class TestDeliveryAreaConfig(unittest.TestCase):
    @patch("src.core.base_mixin.game_flow_mixin.get_world_map_text", return_value="武陵")
    @patch("src.core.base_mixin.game_flow_mixin.get_world_map_matcher", side_effect=lambda lang, area: area)
    def test_region_switch_retries_open_menu_and_confirms_current_area(self, _matcher, _text):
        task = Mock()
        task.box_of_screen.side_effect = ["current", "menu"]
        valley = Mock(name="valley")
        valley.name = "四号谷地"
        wuling = Mock(name="wuling")
        wuling.name = "武陵"
        task.wait_ocr.side_effect = [[valley], [valley], [valley], [wuling]]
        task.wait_click_ocr.side_effect = [None, [wuling], [wuling]]
        task.ocr.return_value = []
        task.wait_until.side_effect = lambda condition, **kwargs: next((True for _ in range(4) if condition()), None)
        self.assertTrue(GameFlowMixin.switch_to_area_delivery_list(task, "武陵"))
        task.click.assert_called_once_with(valley, after_sleep=5)
        self.assertEqual(task.wait_click_ocr.call_count, 3)

    @patch("src.core.base_mixin.game_flow_mixin.get_world_map_text", return_value="武陵")
    @patch("src.core.base_mixin.game_flow_mixin.get_world_map_matcher", side_effect=lambda lang, area: area)
    def test_region_switch_keeps_open_menu_when_target_ocr_misses(self, _matcher, _text):
        task = Mock()
        valley = Mock()
        valley.name = "四号谷地"
        task.wait_ocr.return_value = [valley]
        task.wait_click_ocr.return_value = None
        task.ocr.return_value = [valley]
        task.wait_until.side_effect = lambda condition, **kwargs: condition()
        self.assertFalse(GameFlowMixin.switch_to_area_delivery_list(task, "武陵"))
        task.click.assert_not_called()

    @patch("src.core.base_mixin.game_flow_mixin.get_world_map_text", return_value="武陵")
    @patch("src.core.base_mixin.game_flow_mixin.get_world_map_matcher", side_effect=lambda lang, area: area)
    def test_region_switch_times_out_without_clicking_when_current_area_missing(self, _matcher, _text):
        task = Mock()
        task.wait_ocr.return_value = []
        task.wait_until.side_effect = lambda condition, **kwargs: condition()
        self.assertFalse(GameFlowMixin.switch_to_area_delivery_list(task, "武陵"))
        task.click.assert_not_called()

    def test_delivery_location_records_preserve_names_and_coordinates(self):
        self.assertEqual(get_delivery_locations("武陵"), ["武陵城", "试验园区"])
        self.assertIsNotNone(get_delivery_location_coordinate("武陵", "武陵城"))

    def test_delivery_location_coordinate_reads_manual_xyz(self):
        location_config = {
            "delivery_locations": [
                {
                    "name": "武陵城",
                    "coordinate": {"x": 1.5, "y": 27, "z": -38.25},
                }
            ],
            "delivery_targets_by_location": {},
        }

        with patch.dict(DELIVERY_AREA_CONFIG, {"武陵": location_config}):
            self.assertEqual(
                get_delivery_location_coordinate("武陵", "武陵城"),
                (1.5, 27.0, -38.25),
            )

    def test_delivery_target_records_preserve_names_and_empty_coordinates(self):
        self.assertEqual(
            get_delivery_targets("武陵"),
            ["常沄", "资源", "彦宁", "齐纶", "于施", "苏白易", "普里莫", "赵昭", "裴令容", "阿禾"],
        )
        self.assertIsNone(get_delivery_target_coordinate("武陵", "常沄"))
        self.assertEqual(
            get_delivery_target_coordinate("武陵", "资源"),
            (-1363.610, 325.989, -410.345),
        )

    def test_delivery_target_coordinate_reads_manual_xyz(self):
        target_config = {
            "delivery_locations": ["武陵城"],
            "delivery_targets_by_location": {
                "武陵城": [
                    {
                        "name": "常沄",
                        "coordinate": {"x": 12.5, "y": 34, "z": -56.25},
                    }
                ]
            },
        }

        with patch.dict(DELIVERY_AREA_CONFIG, {"武陵": target_config}):
            self.assertEqual(
                get_delivery_target_coordinate("武陵", "常沄"),
                (12.5, 34.0, -56.25),
            )

    def test_accept_order_ticket_priority_stops_after_first_match(self):
        task = object.__new__(DeliveryTask)
        task.delivery_area = "武陵"
        preferred_result = object()
        task.find_feature = Mock(return_value=[preferred_result])
        box = object()

        results, configured = task._find_accept_order_results([73100, 119000], box)

        self.assertTrue(configured)
        self.assertEqual(results, [preferred_result])
        task.find_feature.assert_called_once_with(
            feature="wuling_7_31w",
            box=box,
            threshold=0.98,
        )

    def test_accept_order_ticket_priority_falls_back_in_order(self):
        task = object.__new__(DeliveryTask)
        task.delivery_area = "武陵"
        fallback_result = object()
        task.find_feature = Mock(side_effect=[[], [fallback_result]])
        box = object()

        results, configured = task._find_accept_order_results([73100, 119000], box)

        self.assertTrue(configured)
        self.assertEqual(results, [fallback_result])
        self.assertEqual(
            task.find_feature.call_args_list,
            [
                call(feature="wuling_7_31w", box=box, threshold=0.98),
                call(feature="wuling_11_9w", box=box, threshold=0.98),
            ],
        )

    def test_accept_order_ticket_priority_rejects_unconfigured_values(self):
        task = object.__new__(DeliveryTask)
        task.delivery_area = "武陵"
        task.find_feature = Mock()

        results, configured = task._find_accept_order_results([0, 999999], object())

        self.assertFalse(configured)
        self.assertEqual(results, [])
        task.find_feature.assert_not_called()

    def test_accept_order_skips_legacy_relative_mouse_delta(self):
        delivery_entry = Mock()
        matched = Mock(x=1250, y=300, width=80, height=30)
        lang = Mock()
        lang.DeliveryTask.k_ae8fb114 = "运送委托列表"
        task = Mock(
            CFG_DELIVERY_AREA=DeliveryTask.CFG_DELIVERY_AREA,
            CFG_TARGET_TICKET_NUM=DeliveryTask.CFG_TARGET_TICKET_NUM,
            delivery_area="武陵",
            config={
                DeliveryTask.CFG_DELIVERY_AREA: "武陵",
                DeliveryTask.CFG_TARGET_TICKET_NUM: ["119000"],
            },
            lang=lang,
            width=1920,
            height=1080,
            active_time=Mock(return_value=0.0),
            wait_ocr=Mock(return_value=[delivery_entry]),
            switch_to_area_delivery_list=Mock(return_value=True),
            box_of_screen=Mock(return_value="order_box"),
            _find_accept_order_results=Mock(return_value=([matched], True)),
            wait_click_feature=Mock(return_value=True),
            wait_feature=Mock(return_value=None),
        )

        self.assertTrue(DeliveryTask.accept_order(task))
        task.active_and_send_mouse_delta.assert_not_called()


if __name__ == "__main__":
    unittest.main()

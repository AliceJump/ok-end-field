import unittest
from unittest.mock import Mock, patch

from src.core.global_config_store import KEY_CONFIG_NAME
from src.data.FeatureList import FeatureList as fL
from src.data.world_map import STAGE_CATEGORY_ENERGY_POOLING
from src.tasks.navigation.mixin.map_mixin import MapMixin
from src.tasks.onetime.FarmRelatedTask import CollectResult, FarmRelatedTask
from tests.TestAccountKeyConfig import BASE_KEYS, _PressTask


class TestFarmRelatedTask(unittest.TestCase):
    def test_empty_farmer_slot_stops_before_next_click(self):
        task = Mock()
        task._collect_once.return_value = CollectResult.SUCCESS
        task.find_one.side_effect = lambda *args, **kwargs: task.wait_ui_stable.call_count == 2
        self.assertTrue(FarmRelatedTask._collect_to_wuling_warehouse(task, "自动农植机", fL.farm_empty_slot))
        task._collect_once.assert_called_once_with("自动农植机", 2)

    def test_unstable_farmer_after_collection_stops_before_retry(self):
        task = Mock()
        task.find_one.return_value = None
        task._collect_once.return_value = CollectResult.SUCCESS
        task.wait_ui_stable.side_effect = [True, False]
        self.assertFalse(FarmRelatedTask._collect_to_wuling_warehouse(task, "自动农植机", fL.farm_empty_slot))
        task._collect_once.assert_called_once()
        task.mark_task_failure.assert_called_once()

    def test_empty_ranch_skips_collection(self):
        task = Mock()
        task.find_one.return_value = True
        self.assertTrue(FarmRelatedTask._collect_to_wuling_warehouse(task, "牧场", fL.ranch_empty, max_batches=1))
        self.assertEqual(task.find_one.call_args.args[0], fL.ranch_empty)
        task._collect_once.assert_not_called()

    def make_task(self):
        task = Mock()
        battle = Mock()
        task.current_user = "current user"
        task.current_account_id = "current account"
        task._is_account_override_enabled.return_value = True
        battle.running = False
        battle.current_user = "old user"
        battle.current_account_id = "old account"
        battle._daily_host_account_overrides_enabled = False

        def bind_account(user, account_id):
            battle.current_user = user
            battle.current_account_id = account_id

        battle.set_current_account.side_effect = bind_account
        old_context = object()
        battle.battle_ctx = old_context
        task.get_task_by_class.return_value = battle
        task._click_farm_related.return_value = True
        task.wait_ui_stable.return_value = True
        task.find_color.return_value = True
        task.open_energy_pooling_map.side_effect = lambda name: MapMixin.open_energy_pooling_map(task, name)
        task.zoom_map_out.side_effect = lambda: MapMixin.zoom_map_out(task)
        task.wait_click_feature.return_value = object()
        task.wait_feature.return_value = object()
        task._collect_to_wuling_warehouse.return_value = True
        return task, battle, old_context

    def test_wuling_farm_reuses_stage_and_collects_direct_details(self):
        task, battle, old_context = self.make_task()

        def locate():
            self.assertEqual(battle.battle_ctx.stage_name, "武陵城")
            self.assertEqual(battle.battle_ctx.category_name, STAGE_CATEGORY_ENERGY_POOLING)
            self.assertTrue(battle.running)
            self.assertEqual(battle.current_account_id, "current account")
            self.assertEqual(battle.current_user, "current user")
            self.assertTrue(battle._daily_host_account_overrides_enabled)
            return True

        battle.to_stage.side_effect = locate
        self.assertTrue(FarmRelatedTask._collect_wuling_farmer(task))
        self.assertIs(battle.battle_ctx, old_context)
        self.assertFalse(battle.running)
        self.assertEqual(battle.current_account_id, "old account")
        self.assertEqual(battle.current_user, "old user")
        self.assertFalse(battle._daily_host_account_overrides_enabled)
        battle._open_index.assert_called_once()
        task._click_farm_related.assert_called_once()
        task.click_relative.assert_called_once_with(0.966, 0.565)
        task.wait_ui_stable.assert_called_once()
        task._collect_to_wuling_warehouse.assert_called_once_with("武陵城自动农植机", fL.farm_empty_slot)

    def test_existing_painting_collection_runs_before_wuling(self):
        task = Mock()
        task.config = {"祀的画": True, "武陵城": True}
        self.assertTrue(FarmRelatedTask.run.__wrapped__(task))
        task._collect_painting.assert_called_once()
        task._collect_wuling_farmer.assert_called_once()

    def test_region_switches(self):
        for painting, wuling in ((True, False), (False, True), (False, False)):
            with self.subTest(painting=painting, wuling=wuling):
                task = Mock()
                task.config = {"祀的画": painting, "武陵城": wuling}
                self.assertTrue(FarmRelatedTask.run.__wrapped__(task))
                self.assertEqual(task._collect_painting.call_count, int(painting))
                self.assertEqual(task._collect_wuling_farmer.call_count, int(wuling))

    def test_painting_failure_stops_wuling(self):
        task = Mock()
        task.config = {"祀的画": True, "武陵城": True}
        task._collect_painting.return_value = False
        self.assertFalse(FarmRelatedTask.run.__wrapped__(task))
        task._collect_wuling_farmer.assert_not_called()

    def test_stage_failure_restores_context_and_never_collects(self):
        task, battle, old_context = self.make_task()
        battle.to_stage.return_value = False
        self.assertFalse(FarmRelatedTask._collect_wuling_farmer(task))
        task.mark_task_failure.assert_called_once_with("未找到武陵城能量淤积点")
        self.assertIs(battle.battle_ctx, old_context)
        self.assertEqual(battle.current_account_id, "old account")
        self.assertFalse(battle._daily_host_account_overrides_enabled)
        task._collect_to_wuling_warehouse.assert_not_called()

    def test_stage_exception_restores_context(self):
        task, battle, old_context = self.make_task()
        battle.to_stage.side_effect = RuntimeError("index error")
        with self.assertRaisesRegex(RuntimeError, "index error"):
            FarmRelatedTask._collect_wuling_farmer(task)
        self.assertIs(battle.battle_ctx, old_context)
        self.assertFalse(battle.running)
        self.assertEqual(battle.current_account_id, "old account")
        self.assertFalse(battle._daily_host_account_overrides_enabled)

    @patch("src.core.base_mixin.account_override_mixin.get_account_task_overrides")
    @patch("src.core.base_mixin.runtime_mixin.get_global_config", return_value=BASE_KEYS)
    def test_wuling_index_uses_current_account_key(self, _get_config, get_overrides):
        task, _, _ = self.make_task()
        battle = _PressTask(running=False, account_id="old account", account_name="old user")
        battle.battle_ctx = None

        def bind_account(user, account_id):
            battle.current_user = user
            battle.current_account_id = account_id

        battle.set_current_account = bind_account
        battle._open_index = lambda: battle.press_key("f8")
        battle.to_stage = Mock(return_value=True)
        task.get_task_by_class.return_value = battle
        get_overrides.return_value = {"Handbook Key": "f6"}

        self.assertTrue(FarmRelatedTask._collect_wuling_farmer(task))
        self.assertEqual(battle.sent_keys, ["f6"])
        get_overrides.assert_called_with("current account", KEY_CONFIG_NAME, account_name="current user")
        self.assertEqual(battle.current_account_id, "old account")
        self.assertFalse(battle.running)

    def test_missing_map_icon_stops_without_collecting(self):
        task, battle, old_context = self.make_task()
        task.wait_click_feature.return_value = None
        self.assertFalse(FarmRelatedTask._collect_wuling_farmer(task))
        task.click_relative.assert_called_once_with(0.966, 0.565)
        task._collect_to_wuling_warehouse.assert_not_called()
        self.assertIs(battle.battle_ctx, old_context)

    def test_map_zoom_not_stable_stops_without_collecting(self):
        task, _, _ = self.make_task()
        task.wait_ui_stable.return_value = False
        self.assertFalse(FarmRelatedTask._collect_wuling_farmer(task))
        task.find_color.assert_not_called()
        task.wait_click_feature.assert_not_called()
        task._collect_to_wuling_warehouse.assert_not_called()

    def test_map_zoom_without_slider_color_stops_without_collecting(self):
        task, _, _ = self.make_task()
        task.find_color.return_value = False
        self.assertFalse(FarmRelatedTask._collect_wuling_farmer(task))
        task.wait_ui_stable.assert_called_once()
        task.find_color.assert_called_once()
        task.wait_click_feature.assert_not_called()
        task._collect_to_wuling_warehouse.assert_not_called()

    def test_missing_farm_detail_stops_without_collecting(self):
        task, _, _ = self.make_task()
        task.wait_feature.side_effect = [object(), None]
        self.assertFalse(FarmRelatedTask._collect_wuling_farmer(task))
        task._collect_to_wuling_warehouse.assert_not_called()

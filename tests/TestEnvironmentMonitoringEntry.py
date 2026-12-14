"""Environment monitoring must select one matching card and verify transfer completion."""

import json
import re
import threading
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

import numpy as np
from ok import Box
from ok.util.color import calculate_color_percentage

from src.data.FeatureList import FeatureList as fL
from src.localization.position_service import WorldPoseService
from src.tasks.onetime.EnvironmentMonitoringPhotoTask import EnvironmentMonitoringPhotoTask
from src.tasks.onetime.EnvironmentMonitoringRoute import (
    AutumnGoldRoute,
    CisternOriginiumSlugsRoute,
    EnvironmentMonitoringRoute,
    EternalSunsetRoute,
    HangingVinesRoute,
    IndoorCropsRoute,
    NavigatedObservationRoute,
    PoolLotusRoute,
    TianshiPillarRoute,
)


class TestEnvironmentMonitoringEntry(unittest.TestCase):
    SCREEN_SIZES = ((1280, 720), (1920, 1080), (2560, 1440))

    def test_navigation_uses_route_search_entries_and_exits_on_failure(self):
        task = self.task()
        layers = {"map02": ("__main__", "floor_a")}
        task.navigation = NavigatedObservationRoute(task)
        task.navigation.search_entries = layers
        task.navigation.goal = (1.0, 2.0)
        task.observation_route = Mock(return_value=EnvironmentMonitoringRoute)
        previous = None
        locator = SimpleNamespace(search_entries=previous, search_map_ids=("map01", "map02"))

        def select(layers, **_):
            locator.search_entries = layers
            return True

        locator.set_search_entries = Mock(side_effect=select)
        service = WorldPoseService.__new__(WorldPoseService)
        service._visual_source = SimpleNamespace(locator=locator, has_absolute_anchor=False)
        service._visual_sample_lock = threading.RLock()
        service._visual_preselection = None
        service.active_time = Mock(return_value=0)
        task.ensure_runtime_position_service = Mock(return_value=service)

        def fail(*args, **kwargs):
            self.assertEqual(locator.search_entries, layers)
            raise RuntimeError("route failed")

        task.navigate_grid_to = Mock(side_effect=fail)
        with self.assertRaisesRegex(RuntimeError, "route failed"):
            task.navigation.navigate_to_observation()
        self.assertIs(locator.search_entries, previous)

    def test_navigation_without_search_entries_does_not_start_position_service(self):
        task = self.task()
        task.navigation = EnvironmentMonitoringRoute(task)
        task.ensure_runtime_position_service = Mock()
        task.navigate_grid_to = Mock()
        task.navigation.navigate_to_observation()
        task.navigate_grid_to.assert_not_called()
        task.ensure_runtime_position_service.assert_not_called()

    def test_grid_route_without_visual_source_still_delegates_to_navigation(self):
        for service in (None, SimpleNamespace(visual_cold_start_preselection=nullcontext)):
            for success in (True, False):
                with self.subTest(service=service, success=success):
                    task = self.task()
                    task.ensure_runtime_position_service.return_value = service
                    task.navigate_grid_to = Mock(return_value=success)
                    route = NavigatedObservationRoute(task)
                    route.goal = (1.0, 2.0)
                    if success:
                        route.navigate_to_observation()
                    else:
                        with self.assertRaisesRegex(RuntimeError, "环境监测导航失败"):
                            route.navigate_to_observation()
                    task.navigate_grid_to.assert_called_once_with((1.0, 2.0), map_id="map02")

    @staticmethod
    def card_area():
        return Box(678, 918, 562, 81)

    @staticmethod
    def language_data():
        path = Path(__file__).resolve().parents[1] / "assets/lang/environment_monitoring.json"
        return json.loads(path.read_text(encoding="utf-8"))

    def assert_localized_routes(self, key, titles, route):
        names = self.language_data()[key]
        for locale, examples in titles.items():
            if isinstance(examples, str):
                examples = (examples,)
            for title in examples:
                with self.subTest(point=key, locale=locale, title=title):
                    task = self.task()
                    node = names[locale]
                    setattr(
                        task.lang.environment_monitoring,
                        key,
                        re.compile(node["pattern"]) if "pattern" in node else node["string"],
                    )
                    self.assertIs(task.observation_route(title), route)

    def task(self, width=1920, height=1080):
        task = object.__new__(EnvironmentMonitoringPhotoTask)
        task._executor = SimpleNamespace(frame=np.zeros((height, width, 3), dtype=np.uint8))
        task.lang = SimpleNamespace(
            environment_monitoring=SimpleNamespace(
                pool_lotus="小池荷",
                peach_tree="桃树",
            )
        )
        task.box = SimpleNamespace(bottom_right=Box(width // 2, height // 2, width // 2, height // 2))
        task.box.right = Box(width // 2, 0, width // 2, height)
        task.box.top = Box(0, 0, width, height // 2)
        task.box.top_left = Box(0, 0, width // 2, height // 2)
        task.box_of_screen = lambda x1, y1, x2, y2: Box(
            round(width * x1), round(height * y1), round(width * (x2 - x1)), round(height * (y2 - y1))
        )
        task.ocr = Mock(return_value=[])
        task.ensure_main = Mock()
        task.to_model_area = Mock(return_value=True)
        task.click = Mock()
        task.click_relative = Mock()
        task.wait_ocr = Mock(return_value=[Box(1200, 100, 200, 40)])
        task.wait_click_ocr = Mock(return_value=True)
        task.wait_click_feature = Mock(return_value=True)
        task.click_until_color = Mock(return_value=True)
        task.find_one = Mock(return_value=None)
        task._monitoring_page = Mock(return_value=True)
        task._task_detail_page = Mock(return_value=True)
        task.wait_feature = Mock(return_value=True)
        task.wait_ui_stable = Mock(return_value=True)
        task.wait_until = Mock(side_effect=lambda condition, **kwargs: condition())
        task.to_near_transfer_point = Mock(return_value=True)
        task._wait_for_transfer_arrival = Mock(return_value=True)
        task.log_info = Mock()
        service = SimpleNamespace(visual_cold_start_preselection=nullcontext, invalidate_visual_position=Mock())
        task.ensure_runtime_position_service = Mock(return_value=service)
        task.get_runtime_position_service = Mock(return_value=service)
        task.selected_observation = {"name": "previous run"}
        task.completed_observations = set()
        return task

    def test_peach_tree_uses_stationary_navigation(self):
        task = self.task()
        self.assertIs(task.observation_route("念念家的桃树"), EnvironmentMonitoringRoute)
        self.assertIs(task.observation_route("桃树"), EnvironmentMonitoringRoute)

    def test_cleansing_jade_uses_stationary_route_in_all_locales(self):
        self.assert_localized_routes(
            "cleansing_jade",
            {
                "zh_CN": "“漱玉”",
                "zh_TW": "「漱玉」",
                "en_US": "Cleansing Jade",
                "ja_JP": "「漱玉」",
                "ko_KR": "수옥",
                "es_ES": "Jade purificador",
            },
            EnvironmentMonitoringRoute,
        )
        self.assertEqual(EnvironmentMonitoringRoute.photo_direction, "right")

    def test_stationary_points_match_localized_titles(self):
        titles = {
            "pier_waterwheel": ("码头水车", "碼頭水車", "Pier Waterwheel", "渡し場の水車", "부두 물레방아"),
            "peach_tree": (
                "念念家的桃树",
                "念念家的桃樹",
                "Peach Tree at Babbles's Home",
                "ネンネンの家にある桃の木",
                "염념이네 복숭아나무",
            ),
            "feranmut_heart": ("巨兽心脏", "巨獸心臟", "Feranmut Heart", "巨獣の心臓", "베헤모스의 심장"),
            "observant_fowlbeast": (
                "东张西望的黑腹雉羽兽",
                "東張西望的黑腹雉羽獸",
                "Observant Sable-chested Fowlbeast",
                "キョロキョロする黒腹羽獣",
                "두리번거리는 세이블체스티드 파울비스트",
            ),
        }
        locales = ("zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR")
        for key, localized in titles.items():
            self.assert_localized_routes(key, dict(zip(locales, localized, strict=True)), EnvironmentMonitoringRoute)

    def test_observant_fowlbeast_matches_short_chinese_title(self):
        task = self.task()
        task.lang.environment_monitoring.observant_fowlbeast = "东张西望"
        self.assertIs(task.observation_route("东张西望"), EnvironmentMonitoringRoute)

    def color_task(self, frame):
        height, width = frame.shape[:2]
        task = self.task(width, height)
        task.executor.frame = frame
        task.calculate_color_percentage = Mock(
            side_effect=lambda color, box: calculate_color_percentage(frame, color, box)
        )
        return task

    def test_completed_card_is_skipped_across_terminals(self):
        task = self.task()
        task.completed_observations = {"pool_lotus"}
        task.open_monitoring = Mock()
        task.select_terminal = Mock()
        task.available_observations = Mock(
            side_effect=[
                [{"name": "“小池荷”", "action_box": Box(0, 0, 1, 1)}],
                [{"name": "小池荷", "action_box": Box(1, 0, 1, 1)}],
            ]
        )
        task.enter_observation = Mock()
        task.open_observation_map = Mock()
        result = task.prepare_observation()
        self.assertIsNone(result)
        task.enter_observation.assert_not_called()

    def test_failed_tianshi_title_variant_is_skipped(self):
        task = self.task()
        task.lang.environment_monitoring.collapsed_tianshi_pillar = "倒塌的天师桩"
        task.completed_observations = {task.observation_key("倒的天师桩")}
        task.open_monitoring = Mock()
        task.select_terminal = Mock()
        task.available_observations = Mock(side_effect=[[{"name": "倒塌的天师桩"}], []])
        task.enter_observation = Mock()
        self.assertIsNone(task.prepare_observation())
        task.enter_observation.assert_not_called()

    def test_failed_navigation_skips_same_point_with_corrected_title(self):
        task = self.task()
        task.lang.environment_monitoring.collapsed_tianshi_pillar = "倒塌的天师桩"
        task.open_monitoring = Mock()
        task.select_terminal = Mock()
        task.available_observations = Mock(
            side_effect=[
                [{"name": "倒的天师桩"}],
                [{"name": "倒塌的天师桩"}],
                [],
            ]
        )
        task.enter_observation = Mock()
        task.photograph_observation = Mock()
        task.mark_task_failure = Mock()
        task.tr = lambda text: text
        with (
            patch.object(TianshiPillarRoute, "transfer") as transfer,
            patch.object(
                TianshiPillarRoute, "navigate_to_observation", side_effect=RuntimeError("导航失败")
            ) as navigate,
        ):
            self.assertFalse(EnvironmentMonitoringPhotoTask.run.__wrapped__(task))
        navigate.assert_called_once()
        transfer.assert_called_once()
        task.enter_observation.assert_called_once()
        task.photograph_observation.assert_not_called()
        self.assertEqual(task.completed_observations, {"collapsed_tianshi_pillar"})
        self.assertIn("导航失败", task.mark_task_failure.call_args.args[0])

    def test_available_cards_bind_buttons_to_their_own_titles_at_multiple_sizes(self):
        for width, height in self.SCREEN_SIZES:
            with self.subTest(size=(width, height)):
                task = self.task(width, height)
                titles = [
                    Box(round(width * x), round(height * 0.30), 100, 20, name=name)
                    for x, name in ((0.06, "古树"), (0.37, "“小池荷”"), (0.68, "枯枝"))
                ]

                # The completed first card has a title but no action; the second and third are actionable.
                task.ocr.return_value = [*titles, Box(10, 10, 100, 20, name="环境监测终端")]
                task._observation_action = Mock(side_effect=[None, "accept", "go"])
                candidates = task.available_observations()
                task.ocr.assert_called_once_with()
                self.assertEqual([item["name"] for item in candidates], ["“小池荷”", "枯枝"])
                for candidate, title in zip(candidates, titles[1:], strict=True):
                    area = candidate["action_box"]
                    self.assertLessEqual(area.x, title.x)
                    self.assertGreater(area.x + area.width, title.x)
                    self.assertGreater(area.y, title.y)

    def test_title_is_selected_above_description(self):
        cases = (
            [Box(104, 318, 160, 40, name="环形瀑布"), Box(110, 361, 280, 25, name="拍摄祖泉周边的环形瀑布")],
            [Box(110, 350, 200, 10, name="说明"), Box(104, 318, 160, 28, name="环形瀑布")],
        )
        for texts in cases:
            with self.subTest(texts=texts):
                task = self.task()
                task._observation_action = Mock(side_effect=["go", None, None])
                task.ocr.return_value = texts
                self.assertEqual([item["name"] for item in task.available_observations()], ["环形瀑布"])

    def test_pool_lotus_title_selects_its_own_column(self):
        for width, height in self.SCREEN_SIZES:
            for target_column in range(3):
                with self.subTest(size=(width, height), target_column=target_column):
                    task = self.task(width, height)
                    task.ocr.return_value = [
                        Box(
                            round(width * (0.06 + i * 0.304)),
                            round(height * 0.30),
                            100,
                            20,
                            name="“小池荷”" if i == target_column else "其他观察点",
                        )
                        for i in range(3)
                    ]
                    task._observation_action = Mock(return_value="go")
                    candidates = task.available_observations()
                    task.ocr.assert_called_once_with()
                    matches = [item for item in candidates if task.normalize_title(item["name"]) == "小池荷"]
                    self.assertEqual(len(matches), 1)
                    expected_left = round(width * (0.049 + target_column * 0.304))
                    self.assertEqual(matches[0]["action_box"].x, expected_left)

    def test_terminal_highlight_identifies_only_the_selected_tab_at_multiple_sizes(self):
        for width, height in self.SCREEN_SIZES:
            for selected in ("outskirts", "marker_stone"):
                with self.subTest(size=(width, height), selected=selected):
                    frame = np.full((height, width, 3), 40, dtype=np.uint8)
                    x1, x2 = (0.046, 0.246) if selected == "outskirts" else (0.25, 0.45)
                    frame[int(height * 0.1) : int(height * 0.172), int(width * x1) : int(width * x2)] = 235
                    task = self.color_task(frame)
                    for terminal in ("outskirts", "marker_stone"):
                        self.assertEqual(
                            EnvironmentMonitoringPhotoTask._terminal_selected(task, terminal), terminal == selected
                        )

    def test_colored_tab_or_sparse_white_text_is_not_a_selected_background(self):
        for color in ((255, 255, 50), (255, 50, 50), (180, 180, 180)):
            with self.subTest(color=color):
                frame = np.full((1080, 1920, 3), color, dtype=np.uint8)
                frame[::3, ::3] = 255
                task = self.color_task(frame)
                self.assertFalse(EnvironmentMonitoringPhotoTask._terminal_selected(task, "outskirts"))

    def monitoring_frame(self, width, height, selected=("outskirts",)):
        frame = np.full((height, width, 3), 40, dtype=np.uint8)
        for terminal, left in (("outskirts", 0.06), ("marker_stone", 0.27)):
            if terminal in selected:
                frame[int(height * 0.145) : int(height * 0.16), int(width * left) : int(width * (left + 0.07))] = 235
        for left in (0.046, 0.25):
            x, y = round(width * left), round(height * 0.105)
            frame[y : y + round(height * 0.062), x : x + round(width * 0.003)] = (180, 180, 0)
        return frame

    def test_monitoring_page_requires_templates_two_stripes_and_one_selected_tab(self):
        for width, height in self.SCREEN_SIZES:
            for selected in ((), ("outskirts",), ("marker_stone",), ("outskirts", "marker_stone")):
                with self.subTest(size=(width, height), selected=selected):
                    task = self.color_task(self.monitoring_frame(width, height, selected))
                    del task._monitoring_page
                    task.find_one.return_value = Box(0, 0, 10, 10)
                    self.assertEqual(task._monitoring_page(), len(selected) == 1)
                    self.assertEqual([c.args[0] for c in task.find_one.call_args_list], [fL.q, fL.e])
                    for matched in task.find_one.call_args_list:
                        self.assertTrue(matched.kwargs["use_gray_scale"])
                        self.assertNotIn("threshold", matched.kwargs)

    def test_monitoring_page_rejects_missing_controls_or_stripe_even_with_white_tab(self):
        for missing in (fL.q, fL.e, "left_stripe", "right_stripe"):
            with self.subTest(missing=missing):
                frame = self.monitoring_frame(1920, 1080)
                if missing in ("left_stripe", "right_stripe"):
                    left = 0.046 if missing == "left_stripe" else 0.25
                    x = round(1920 * left)
                    frame[:, x : x + round(1920 * 0.003)] = 40
                task = self.color_task(frame)
                del task._monitoring_page
                task.find_one.side_effect = lambda feature, missing=missing, **kwargs: (
                    None if feature == missing else Box(0, 0, 10, 10)
                )
                self.assertFalse(task._monitoring_page())

    def test_card_button_colors_reject_dark_gray_and_sparse_white_at_multiple_sizes(self):
        for width, height in self.SCREEN_SIZES:
            for color, state in (
                ((0, 240, 255), "accept"),
                ((236, 236, 236), "go"),
                ((219, 219, 219), None),
                ((40, 40, 40), None),
            ):
                with self.subTest(size=(width, height), color=color):
                    frame = np.full((height, width, 3), 40, dtype=np.uint8)
                    task = self.color_task(frame)
                    for index in range(3):
                        left = 0.049 + index * 0.304
                        area = task.box_of_screen(left, 0.85, left + 0.293, 0.925)
                        frame[area.y : area.y + area.height, area.x : area.x + area.width] = color
                        self.assertEqual(task._observation_action(area), state)
                        frame[area.y : area.y + area.height, area.x : area.x + area.width] = 40
                        frame[area.y : area.y + area.height : 3, area.x : area.x + area.width : 3] = 255
                        self.assertIsNone(task._observation_action(area))

    def test_unselected_or_unstable_terminal_cannot_scan_old_cards(self):
        for selected, stable in ((False, True), (True, False)):
            with self.subTest(selected=selected, stable=stable):
                task = self.prepare_task([{"name": "小池荷"}], [])
                del task.select_terminal
                task._terminal_selected = Mock(return_value=selected)
                task.wait_ui_stable.return_value = stable
                with self.assertRaisesRegex(RuntimeError, "终端切换未完成"):
                    task.prepare_observation()
                task.wait_click_ocr.assert_not_called()
                task.available_observations.assert_not_called()
                task.enter_observation.assert_not_called()
                task.open_observation_map.assert_not_called()
                self.assertIsNone(task.selected_observation)

    def test_terminal_selection_waits_for_color_before_scanning(self):
        task = self.prepare_task([{"name": "小池荷"}], [])
        del task.select_terminal
        task._terminal_selected = Mock(return_value=True)
        self.assertEqual(task.prepare_observation()["name"], "小池荷")
        task.click_until_color.assert_called_once()
        task.wait_click_ocr.assert_not_called()
        task.wait_ui_stable.assert_called_once_with()

    def test_already_selected_stable_terminal_skips_click_and_ocr(self):
        task = self.task()
        task._terminal_selected = Mock(return_value=True)
        task.select_terminal("marker_stone")
        task.click.assert_not_called()
        task.ocr.assert_not_called()
        task.wait_click_ocr.assert_not_called()
        task.wait_ui_stable.assert_called_once_with()

    def test_terminal_selection_requires_monitoring_page_before_fixed_click(self):
        task = self.task()
        task._monitoring_page.return_value = False
        with self.assertRaisesRegex(RuntimeError, "切换终端时未处于环境监测终端列表"):
            task.select_terminal("marker_stone")
        task.click.assert_not_called()

    def test_terminal_page_disappearing_during_wait_prevents_scanning(self):
        task = self.task()
        task._monitoring_page.side_effect = [True, False]
        task._terminal_selected = Mock(return_value=False)
        with self.assertRaisesRegex(RuntimeError, "终端切换未完成"):
            task.select_terminal("marker_stone")
        task.click_until_color.assert_called_once()

    def test_invalid_monitoring_page_stops_before_terminal_selection(self):
        for failure, error in (("unstable", "页面未稳定"), ("missing", "终端列表")):
            with self.subTest(failure=failure):
                task = self.prepare_task([{"name": "小池荷"}], [])
                del task.open_monitoring
                task.find_one.return_value = Box(10, 10, 20, 20)
                if failure == "unstable":
                    task.wait_ui_stable.side_effect = [True, False]
                else:
                    task._monitoring_page.return_value = False
                with self.assertRaisesRegex(RuntimeError, error):
                    task.prepare_observation()
                task.select_terminal.assert_not_called()
                task.available_observations.assert_not_called()
                task.wait_ocr.assert_not_called()
                self.assertIsNone(task.selected_observation)

    def test_monitoring_entry_template_is_clicked_without_ocr(self):
        task = self.task()
        task.open_monitoring()
        task.to_model_area.assert_called_once_with("武陵")
        task.wait_click_feature.assert_called_once_with(
            fL.environment_monitoring_enter, box=task.box.right, time_out=5, raise_if_not_found=False
        )
        task.click_relative.assert_not_called()
        task.wait_click_ocr.assert_not_called()
        task.wait_ocr.assert_not_called()
        self.assertEqual(task.wait_ui_stable.call_count, 2)

    def test_monitoring_entry_failure_does_not_click_blindly(self):
        for condition, error in (
            ("wait_click_feature", "未找到环境监测入口"),
            ("wait_ui_stable", "地区建设页面未稳定"),
        ):
            with self.subTest(condition=condition):
                task = self.task()
                getattr(task, condition).return_value = False
                with self.assertRaisesRegex(RuntimeError, error):
                    task.open_monitoring()
                task.click.assert_not_called()
                task.click_relative.assert_not_called()
                task.wait_click_ocr.assert_not_called()

    def test_completed_terminal_logs_titles_without_action_buttons(self):
        task = self.task()
        task._observation_action = Mock(return_value=None)
        self.assertEqual(task.available_observations(), [])
        task.ocr.assert_called_once()

    def test_split_short_title_uses_one_character_edit_distance(self):
        task = self.task()
        task.ocr.return_value = [Box(120, 325, 100, 20, name="小池"), Box(240, 325, 40, 20, name="荷")]
        task._observation_action = Mock(side_effect=["accept", None, None])
        candidate = task.available_observations()[0]
        self.assertIs(task.observation_route(candidate["name"]), PoolLotusRoute)

    def test_accept_and_go_remain_inside_the_selected_card(self):
        task = self.task()
        area = self.card_area()
        task._observation_action = Mock(side_effect=["accept", "go"])
        task.enter_observation({"name": "“小池荷”", "action_box": area})
        task.ocr.assert_not_called()
        self.assertEqual(task.click.call_args_list, [call(area), call(area)])
        self.assertEqual(task._observation_action.call_args_list, [call(area), call(area)])
        self.assertEqual(task.wait_until.call_args_list[0].kwargs["settle_time"], 0.3)
        task.wait_ocr.assert_not_called()
        task._task_detail_page.assert_called_once_with()

    def test_task_detail_page_requires_both_existing_templates(self):
        for q_found, e_found in ((False, False), (True, False), (False, True), (True, True)):
            with self.subTest(q=q_found, e=e_found):
                task = self.task()
                task.find_one.side_effect = lambda feature, q_found=q_found, e_found=e_found, **kwargs: {
                    fL.q: Box(660, 25, 25, 25) if q_found else None,
                    fL.e: Box(1230, 25, 25, 25) if e_found else None,
                }[feature]
                self.assertEqual(EnvironmentMonitoringPhotoTask._task_detail_page(task), q_found and e_found)

    def test_invalid_mission_details_stop_before_tracking_or_transfer(self):
        for condition, error in (("_task_detail_page", "未进入任务详情"), ("wait_ui_stable", "任务详情未稳定")):
            with self.subTest(condition=condition):
                task = self.prepare_task([{"name": "小池荷", "action_box": self.card_area()}], [])
                del task.enter_observation
                task._observation_action = Mock(return_value="go")
                getattr(task, condition).return_value = False
                with self.assertRaisesRegex(RuntimeError, error):
                    task.prepare_observation()
                task.open_observation_map.assert_not_called()
                task.wait_ocr.assert_not_called()
                self.assertEqual(task.selected_observation["name"], "小池荷")

    def test_already_accepted_card_goes_to_mission_without_accepting_again(self):
        task = self.task()
        area = self.card_area()
        task._observation_action = Mock(return_value="go")
        task.enter_observation({"name": "小池荷", "action_box": area})
        task.click.assert_called_once_with(area)
        task.wait_click_ocr.assert_not_called()

    def test_incomplete_card_transition_never_clicks_go(self):
        for action, page_lost, expected_clicks in (("accept", False, 1), ("accept", True, 1), (None, False, 0)):
            with self.subTest(action=action, page_lost=page_lost):
                task = self.task()
                task._observation_action = Mock(return_value=action)
                if page_lost:
                    task._monitoring_page.side_effect = [True, False]
                area = self.card_area()
                with self.assertRaisesRegex(RuntimeError, "前往任务"):
                    task.enter_observation({"name": "小池荷", "action_box": area})
                self.assertEqual(task.click.call_args_list, [call(area)] * expected_clicks)
                task.wait_ocr.assert_not_called()

    def test_button_color_on_another_page_cannot_be_clicked(self):
        task = self.task()
        task._monitoring_page.return_value = False
        task._observation_action = Mock(return_value="go")
        area = self.card_area()
        with self.assertRaisesRegex(RuntimeError, "打开观察点前未处于环境监测终端列表"):
            task.enter_observation({"name": "小池荷", "action_box": area})
        task.click.assert_not_called()
        task._observation_action.assert_not_called()

    def test_already_tracked_task_explicitly_locates_map_before_transfer(self):
        task = self.task()
        cancel = Box(1815, 975, 38, 39)
        locator = Box(1487, 961, 62, 61)
        task.find_one.side_effect = [cancel, locator]
        EnvironmentMonitoringRoute(task).transfer()
        task.ocr.assert_not_called()
        task.click.assert_called_once_with(locator)
        self.assertTrue(task.find_one.call_args_list[0].kwargs["use_gray_scale"])
        task.find_one.assert_any_call(fL.one_task_to_map, box=task.box.bottom_right)
        task.wait_click_feature.assert_not_called()
        task.to_near_transfer_point.assert_called_once_with(need_track=False)
        task._wait_for_transfer_arrival.assert_not_called()

    def test_only_confirmed_transfer_invalidates_previous_visual_anchor(self):
        task = self.task()
        service = Mock()
        task.get_runtime_position_service = Mock(return_value=service)
        task._wait_for_transfer_arrival.return_value = False
        with self.assertRaisesRegex(RuntimeError, "未确认到达"):
            NavigatedObservationRoute(task).confirm_arrival()
        service.invalidate_visual_position.assert_not_called()
        task._wait_for_transfer_arrival.return_value = True
        EnvironmentMonitoringRoute(task).confirm_arrival()
        task.get_runtime_position_service.assert_not_called()
        NavigatedObservationRoute(task).confirm_arrival()
        service.invalidate_visual_position.assert_called_once_with()

    def test_generic_cancel_or_locator_alone_cannot_confirm_tracking(self):
        for cancel, locator in ((None, None), (Box(1815, 975, 38, 39), None), (None, Box(1487, 961, 62, 61))):
            with self.subTest(cancel=cancel, locator=locator):
                task = self.task()
                task.find_one.side_effect = lambda feature, cancel=cancel, locator=locator, **kwargs: {
                    fL.skip_dialog_cancel: cancel,
                    fL.one_task_to_map: locator,
                }.get(feature)
                route = EnvironmentMonitoringRoute(task)
                with self.assertRaisesRegex(RuntimeError, "追踪状态"):
                    route.transfer()
                task.click.assert_not_called()
                task.ocr.assert_not_called()
                task.wait_click_feature.assert_not_called()
                task.wait_feature.assert_not_called()
                task.to_near_transfer_point.assert_not_called()
                task._wait_for_transfer_arrival.assert_not_called()

    def test_close_icon_elsewhere_cannot_confirm_tracking_at_multiple_sizes(self):
        for width, height in self.SCREEN_SIZES:
            with self.subTest(size=(width, height)):
                task = self.task(width, height)
                close = Box(round(width * 0.95), round(height * 0.06), 20, 20)
                locator = Box(round(width * 0.78), round(height * 0.90), 30, 30)

                def find_icon(feature, *, box, close=close, locator=locator, **kwargs):
                    icon = {fL.skip_dialog_cancel: close, fL.one_task_to_map: locator}.get(feature)
                    return (
                        icon
                        if icon and box.x <= icon.x < box.x + box.width and box.y <= icon.y < box.y + box.height
                        else None
                    )

                task.find_one.side_effect = find_icon
                route = EnvironmentMonitoringRoute(task)
                with self.assertRaisesRegex(RuntimeError, "追踪状态"):
                    route.transfer()
                cancel_area = task.find_one.call_args_list[0].kwargs["box"]
                self.assertEqual((cancel_area.x, cancel_area.y), (round(width * 0.93), round(height * 0.89)))
                self.assertAlmostEqual(cancel_area.width / width, 0.04, delta=1 / width)
                self.assertAlmostEqual(cancel_area.height / height, 0.06, delta=1 / height)
                task.click.assert_not_called()
                task.to_near_transfer_point.assert_not_called()

    def test_tracking_icons_seen_in_different_frames_do_not_combine_into_confirmation(self):
        task = self.task()
        current_icons = {}
        frames = ({fL.skip_dialog_cancel: Box(1815, 975, 38, 39)}, {fL.one_task_to_map: Box(1487, 961, 62, 61)})
        task.find_one.side_effect = lambda feature, **kwargs: current_icons.get(feature)

        def wait_frames(condition, **kwargs):
            for frame_icons in frames:
                current_icons.clear()
                current_icons.update(frame_icons)
                result = condition()
                if result:
                    return result
            return None

        task.wait_until.side_effect = wait_frames
        route = EnvironmentMonitoringRoute(task)
        with self.assertRaisesRegex(RuntimeError, "追踪状态"):
            route.transfer()
        task.click.assert_not_called()
        task.wait_feature.assert_not_called()
        task.to_near_transfer_point.assert_not_called()

    def test_missing_map_stops_after_locator_without_teleporting(self):
        task = self.task()
        locator = Box(1487, 961, 62, 61)
        task.find_one.side_effect = [Box(1815, 975, 38, 39), locator]
        task.wait_feature.return_value = False
        route = EnvironmentMonitoringRoute(task)
        with self.assertRaisesRegex(RuntimeError, "任务地图未打开"):
            route.transfer()
        task.click.assert_called_once_with(locator)
        task.to_near_transfer_point.assert_not_called()
        task._wait_for_transfer_arrival.assert_not_called()

    def test_untracked_task_clicks_transfer_go_without_ocr(self):
        task = self.task()
        track = Box(1817, 976, 34, 34)
        task.find_one.side_effect = lambda feature, **kwargs: track if feature == fL.to_max_produce_num else None
        EnvironmentMonitoringRoute(task).transfer()
        task.click.assert_called_once_with(track)
        task.ocr.assert_not_called()
        track_area = task.find_one.call_args.kwargs["box"]
        self.assertEqual((track_area.x, track_area.y), (round(1920 * 0.81), round(1080 * 0.89)))
        task.to_near_transfer_point.assert_called_once_with(need_track=False)

    def test_unstable_map_stops_before_clicking_teleport(self):
        task = self.task()
        track = Box(1817, 976, 34, 34)
        task.find_one.side_effect = lambda feature, **kwargs: track if feature == fL.to_max_produce_num else None
        task.wait_ui_stable.return_value = False
        route = EnvironmentMonitoringRoute(task)
        with self.assertRaisesRegex(RuntimeError, "任务地图未稳定"):
            route.transfer()
        task.to_near_transfer_point.assert_not_called()
        task._wait_for_transfer_arrival.assert_not_called()

    def prepare_task(self, first, second):
        task = self.task()
        task.open_monitoring = Mock()
        task.select_terminal = Mock()
        task.available_observations = Mock(side_effect=[first, second])
        task.enter_observation = Mock()
        task.open_observation_map = Mock()
        return task

    def test_unsupported_tasks_are_never_selected_when_no_supported_task_is_available(self):
        task = self.prepare_task([{"name": "古树"}], [{"name": "枯枝"}])
        self.assertIsNone(task.prepare_observation())
        task.enter_observation.assert_not_called()
        task.open_observation_map.assert_not_called()
        self.assertIsNone(task.selected_observation)

    def test_supported_title_can_be_found_in_the_second_terminal(self):
        requested = {"name": "“小池荷”"}
        task = self.prepare_task([{"name": "古树"}], [requested, {"name": "枯枝"}])
        result = task.prepare_observation()
        task.enter_observation.assert_called_once_with(requested)
        task.open_observation_map.assert_not_called()
        self.assertEqual(result["name"], "“小池荷”")
        self.assertEqual(result["terminal"], "marker_stone")
        self.assertEqual(
            task.select_terminal.call_args_list,
            [call("outskirts"), call("marker_stone")],
        )

    def test_eternal_sunset_card_selects_its_registered_route(self):
        names = json.loads(
            (Path(__file__).resolve().parents[1] / "assets/lang/environment_monitoring.json").read_text(
                encoding="utf-8"
            )
        )["eternal_sunset"]
        for locale, title in (
            ("zh_CN", "“栖霞驻影”"),
            ("zh_TW", "棲霞駐影"),
            ("en_US", "Eternal Sunset"),
            ("ja_JP", "棲霞留影"),
            ("ko_KR", "노을의 그림자"),
            ("es_ES", "Puesta de sol eterna"),
        ):
            with self.subTest(locale=locale):
                task = self.prepare_task([{"name": title}], [])
                task.lang.environment_monitoring.eternal_sunset = names[locale]["string"]
                with patch.object(EternalSunsetRoute, "transfer"):
                    result = task.prepare_observation()
                self.assertEqual(result["name"], title)
                self.assertIsInstance(task.navigation, EternalSunsetRoute)

    def test_unsupported_cards_are_skipped_before_supported_card_in_same_terminal(self):
        supported = {"name": "小池荷"}
        task = self.prepare_task([{"name": "古树"}, supported, {"name": "枯枝"}], [])
        self.assertEqual(task.prepare_observation()["name"], "小池荷")
        task.enter_observation.assert_called_once_with(supported)
        self.assertEqual(task.select_terminal.call_count, 1)

    def test_registered_route_is_available_without_changing_entry_logic(self):
        supported = {"name": "古树"}
        task = self.prepare_task([supported], [])
        task.lang.environment_monitoring.ancient_tree = "古树"
        with patch.dict(
            EnvironmentMonitoringPhotoTask.OBSERVATIONS,
            {"ancient_tree": (PoolLotusRoute, "contains")},
        ):
            self.assertEqual(task.prepare_observation()["name"], "古树")
        task.enter_observation.assert_called_once_with(supported)

    def test_route_matches_localized_names_without_relying_on_punctuation(self):
        examples = (
            ("zh_CN", "“小池荷”"),
            ("zh_TW", "「小池荷」"),
            ("en_US", '"pOoL   loTUs"'),
            ("ja_JP", "「池の蓮」"),
            ("ko_KR", "'작은 연못의 연꽃'"),
        )
        titles = dict(examples)
        self.assert_localized_routes("pool_lotus", titles, PoolLotusRoute)

    def test_full_title_uses_one_character_distance_without_substring_fallback(self):
        task = self.task()
        self.assertIs(task.observation_route("小池"), PoolLotusRoute)
        self.assertIs(task.observation_route("小池何"), PoolLotusRoute)
        self.assertIsNone(task.observation_route("小池荷其他"))

    def test_indoor_crops_localized_route_and_navigation(self):
        self.assert_localized_routes(
            "indoor_crops",
            {
                "zh_CN": "室内作物",
                "zh_TW": "室內作物",
                "en_US": "Indoor Crops",
                "ja_JP": "室内の作物",
                "ko_KR": "실내 작물",
                "es_ES": "Cultivos de interior",
            },
            IndoorCropsRoute,
        )
        task = self.task()
        task.navigate_grid_to = Mock(return_value=True)
        route = IndoorCropsRoute(task)
        self.assertEqual(route.photo_direction, "left")
        route.navigate_to_observation()
        task.navigate_grid_to.assert_called_once_with((-1371.23, -540.71), map_id="map02")
        task.navigate_grid_to.return_value = False
        with self.assertRaisesRegex(RuntimeError, "室内作物导航失败"):
            route.navigate_to_observation()

    def test_hanging_vines_transfer_uses_lower_right_map_region(self):
        task = Mock()
        task._wait_for_transfer_arrival.return_value = True
        route = HangingVinesRoute(task)
        route.transfer()
        task.box_of_screen.assert_called_once_with(0.5, 0.5, 1.0, 1.0)
        task.open_observation_map.assert_called_once()
        task.clear_icon_in_map.assert_called_once()
        task.zoom_map_out.assert_called_once()
        task.to_near_transfer_point.assert_not_called()
        task._wait_click_transfer_go.assert_called_once()

    def test_autumn_gold_localized_titles_and_navigation(self):
        self.assert_localized_routes(
            "autumn_gold",
            {
                "zh_CN": "金秋时",
                "zh_TW": "金秋時",
                "en_US": "Autumn Gold",
                "ja_JP": "錦秋時",
                "ko_KR": "황금빛 가을이 찾아올 때",
                "es_ES": "Oro otoñal",
            },
            AutumnGoldRoute,
        )
        for success in (True, False):
            with self.subTest(success=success):
                task = self.task()
                task.navigate_grid_to = Mock(return_value=success)
                route = AutumnGoldRoute(task)
                self.assertEqual(route.photo_direction, "right")
                if success:
                    route.navigate_to_observation()
                else:
                    with self.assertRaisesRegex(RuntimeError, "金秋时导航失败"):
                        route.navigate_to_observation()
                task.navigate_grid_to.assert_called_once_with((-1628.62, -1267.79), map_id="map02")

    def test_tianshi_pillar_matches_title_with_missing_character(self):
        self.assert_localized_routes(
            "collapsed_tianshi_pillar",
            {
                "zh_CN": ("倒塌的天师桩", "倒的天师桩", "倒塌的天师庄"),
                "zh_TW": ("倒塌的天師樁", "倒的天師樁"),
            },
            TianshiPillarRoute,
        )
        task = self.task()
        task.lang.environment_monitoring.collapsed_tianshi_pillar = self.language_data()["collapsed_tianshi_pillar"][
            "zh_CN"
        ]["string"]
        self.assertIsNone(task.observation_route("天师桩"))
        self.assertIsNone(task.observation_route("完好的天师桩"))
        self.assertIsNone(task.observation_route("安思园的天师桩"))

    def test_registered_points_match_resources_without_cross_matches(self):
        data = self.language_data()
        for locale in ("zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR"):
            task = self.task()
            task.lang.environment_monitoring = SimpleNamespace()
            for key in EnvironmentMonitoringPhotoTask.OBSERVATIONS:
                node = data[key][locale]
                value = re.compile(node["pattern"]) if "pattern" in node else node["string"]
                setattr(task.lang.environment_monitoring, key, value)
            for key in EnvironmentMonitoringPhotoTask.OBSERVATIONS:
                node = data[key][locale]
                title = node.get("string", node.get("pattern"))
                for example in (title, f"“{title}”"):
                    with self.subTest(locale=locale, point=key, title=example):
                        self.assertEqual(task.observation_key(example), key)
        self.assert_localized_routes("thillu", {"es_ES": ("Éthillu", "“Éthillu”")}, EnvironmentMonitoringRoute)

    def test_normal_slug_matches_without_accepting_vigorous_title_in_all_locales(self):
        data = self.language_data()
        vigorous_titles = {
            "zh_CN": "充满活力的蓄水源石虫",
            "zh_TW": "充滿活力的蓄水源石蟲",
            "en_US": "Vigorous Cistern Originium Slug",
            "ja_JP": "活発になっている貯水オリジムシ",
            "ko_KR": "활기찬 저수 원석충",
        }
        normal_key = "cistern_originium_slugs"
        for locale, vigorous_title in vigorous_titles.items():
            with self.subTest(locale=locale):
                task = self.task()
                normal_title = data[normal_key][locale]["string"]
                setattr(task.lang.environment_monitoring, normal_key, normal_title)
                self.assertIs(task.observation_route(f"“ {normal_title} ”"), CisternOriginiumSlugsRoute)
                self.assertIsNone(task.observation_key(vigorous_title))
                self.assertIsNone(task.observation_key(normal_title + "其他"))

    def test_short_names_match_only_their_point_in_every_locale(self):
        data = self.language_data()
        points = data
        short_names = {key: value for key, value in points.items() if "pattern" in value["zh_CN"]}
        for locale in ("zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR"):
            for key, names in short_names.items():
                with self.subTest(locale=locale, point=key):
                    task = self.task()
                    node = names[locale]
                    value = re.compile(node["pattern"]) if "pattern" in node else node["string"]
                    setattr(task.lang.environment_monitoring, key, value)
                    with patch.dict(
                        EnvironmentMonitoringPhotoTask.OBSERVATIONS,
                        {key: (PoolLotusRoute, "pattern" if "pattern" in node else "contains")},
                        clear=True,
                    ):
                        sample = node.get("pattern", node.get("string")).split("|")[0]
                        self.assertEqual(task.observation_route(sample), PoolLotusRoute)
                        for other, titles in points.items():
                            node = titles[locale]
                            actual = task.observation_route(node.get("string", node.get("pattern")).split("|")[0])
                            self.assertEqual(actual, PoolLotusRoute if other == key else None, other)

    def test_ambiguous_short_name_never_selects_a_route(self):
        task = self.task()
        task.lang.environment_monitoring.first = re.compile("小池")
        task.lang.environment_monitoring.second = re.compile("池荷")
        with patch.dict(
            EnvironmentMonitoringPhotoTask.OBSERVATIONS,
            {"first": (PoolLotusRoute, "pattern"), "second": (PoolLotusRoute, "pattern")},
            clear=True,
        ):
            self.assertIsNone(task.observation_route("小池荷"))

    def test_short_pattern_matches_a_complete_title(self):
        task = self.task()
        task.lang.environment_monitoring.ecology_near_the_field_logistics_depot = re.compile("储备站")
        with patch.dict(
            EnvironmentMonitoringPhotoTask.OBSERVATIONS,
            {"ecology_near_the_field_logistics_depot": (PoolLotusRoute, "pattern")},
            clear=True,
        ):
            self.assertEqual(task.observation_route("储备站周围的生态环境"), PoolLotusRoute)
            self.assertIsNone(task.observation_route("古树"))

    def test_transfer_arrival_failure_clears_previous_result_and_never_reports_success(self):
        task = self.prepare_task([{"name": "小池荷"}], [])
        del task.open_observation_map
        track = Box(1817, 976, 34, 34)
        task.find_one.side_effect = lambda feature, **kwargs: track if feature == fL.to_max_produce_num else None
        task._wait_for_transfer_arrival.return_value = False
        task.prepare_observation()
        with self.assertRaisesRegex(RuntimeError, "未确认到达"):
            task.navigation.run()
        task.to_near_transfer_point.assert_called_once_with(need_track=False)
        self.assertEqual(task.selected_observation["name"], "小池荷")
        self.assertFalse(any("arrived:" in str(c) for c in task.log_info.call_args_list))

    def test_old_courtyard_tree_localized_titles(self):
        from src.tasks.onetime.EnvironmentMonitoringRoute import TreeOfTheOldCourtyardRoute

        self.assert_localized_routes(
            "tree_of_the_old_courtyard",
            {
                "zh_CN": "“旧庭树”",
                "zh_TW": "「舊庭樹」",
                "en_US": "Tree of the Old Courtyard",
                "ja_JP": "「旧庭の木」",
                "ko_KR": "옛 정원의 나무",
            },
            TreeOfTheOldCourtyardRoute,
        )

    def test_old_courtyard_tree_moves_before_layered_navigation(self):
        from src.tasks.onetime.EnvironmentMonitoringRoute import TreeOfTheOldCourtyardRoute

        for success in (True, False):
            with self.subTest(success=success):
                task = self.task()
                route = TreeOfTheOldCourtyardRoute(task)
                route.run_route = Mock()
                preselection = Mock(side_effect=nullcontext)
                task.ensure_runtime_position_service.return_value.visual_cold_start_preselection = preselection

                def navigate(*args, route=route, success=success, **kwargs):
                    route.run_route.assert_called_once_with("旧庭树", (("w", 1), ("a", 3)), sprint=True)
                    return success

                task.navigate_grid_to = Mock(side_effect=navigate)
                if success:
                    route.navigate_to_observation()
                else:
                    with self.assertRaisesRegex(RuntimeError, "旧庭树导航失败"):
                        route.navigate_to_observation()
                task.navigate_grid_to.assert_called_once_with(
                    (-1322.59, -1001.68),
                    map_id="map02",
                    goal_tier="scene_map02_lv004_layer_tips_2",
                )
                preselection.assert_called_once_with({"map02": ("__main__", "scene_map02_lv004_layer_tips_2")})
                self.assertEqual(route.photo_direction, "right")


if __name__ == "__main__":
    unittest.main()

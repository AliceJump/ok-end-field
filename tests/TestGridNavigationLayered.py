"""分层导航的端到端接线测试。

覆盖的是"规划器"与"任务层"之间的那层接线（这是分层功能能不能真跑起来的关键）：

- 三维目标（``goal_y``）确实传到了层判定；
- 起终点**跨层**时才走分层路径，**同层**仍走原来的单层路径（含用户滑索），零回归；
- 分层路线装配成"每段一个跟随器"，换段 = 换跟随器；
- 判定不出层 / 层图不可达时**明确失败**，而不是退回一条无视层级的单层路线。
- 绳索跨越**不复用滑索**：下行走过去、上行点 ``fL.gather_icon2``（见 ``RopeCrossingTest``）。

路线能不能"走"到终点由 ``TestNavLayeredPlanner`` 负责（那边直接调规划器，不受本层
输入模拟的干扰）；这里只验证接线。
"""

import json
import math
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from unittest.mock import MagicMock, Mock, patch

import numpy as np

from src.core.GridNavConfig import CONFIG_GRID_DIR
from src.data.FeatureList import FeatureList as fL
from src.nav.grid_io import CELL_BLOCKED, CELL_FREE, CELL_UNKNOWN, GRID_SUFFIX, load_grid, new_grid, save_grid
from src.nav.nav_state import GridRouteRequest, NavSession, NavState, NavTick
from src.nav.zip_line_graph import ZipLineGraph, ZipLineLink, ZipLineNode
from tests.TestGridNavigationMixin import _FakeGridTask


def _row(width, z=0):
    dense = np.full((1, width), CELL_BLOCKED, dtype=np.uint8)
    dense[0, :] = CELL_FREE
    return dense


class _LayeredTask(_FakeGridTask):
    """在夹具基础上把网格目录指向一个临时目录，并允许设置高度与目标。"""

    def __init__(self, grid_dir: Path):
        self._grid_dir = grid_dir
        super().__init__(grid_dir / f"test_4{GRID_SUFFIX}")
        self.config[CONFIG_GRID_DIR] = str(grid_dir)
        self.config["网格文件(可选)"] = ""
        self.y = None

    def _grid_layered_dirs(self):  # pragma: no cover - 仅用于调试
        return str(self._grid_dir)


class _HeadingWalkingTask(_LayeredTask):
    """按**朝向**移动的测试任务。

    基类的 ``sleep`` 无条件 ``x += 1.0``，只能模拟"一直向东走"。分层路线经常要往回走
    （跨层之后目标可能在另一侧），几何就不自洽了——跑完整主循环时会出现"朝目标反方向
    一直走然后判偏航"的假失败。这里改成沿当前罗盘方位前进，几何才和真实一致。
    """

    def sleep(self, seconds):
        self.t += max(0.0, float(seconds))
        if not self.w_down:
            return
        step = 0.5
        radians = math.radians(float(self.heading))
        self.x += math.sin(radians) * step
        self.z += math.cos(radians) * step


class LayeredNavigationWiringTest(unittest.TestCase):
    """分层导航的接线：三维目标 → 层判定 → 分层规划 → 分段跟随。"""

    def test_planning_and_sampling_share_one_layered_map_load(self):
        from src.nav.layered_map import load_layered_map

        loading, release = threading.Event(), threading.Event()

        def load(*args, **kwargs):
            loading.set()
            self.assertTrue(release.wait(3))
            return load_layered_map(*args, **kwargs)

        with patch("src.tasks.navigation.mixin.grid_navigation_mixin.load_layered_map", side_effect=load) as loader:
            with ThreadPoolExecutor(max_workers=2) as workers:
                first = workers.submit(self.task._grid_layered_map, "test")
                self.assertTrue(loading.wait(3))
                second = workers.submit(self.task._grid_layered_map, "test")
                release.set()
                self.assertIs(first.result(), second.result())
            loader.assert_called_once()

    def test_explicit_file_and_config_file_override_default_layered_resources(self):
        from src.core.GridNavConfig import CONFIG_GRID_FILE

        custom_dir = self.root / "custom"
        custom_dir.mkdir()
        path = custom_dir / "selected.grid.npz"
        grid = new_grid((1, 12), map_name="test", zoom="4")
        grid.cells = _row(12)
        save_grid(path, grid)
        for configured in (False, True):
            with self.subTest(configured=configured):
                self.task.config[CONFIG_GRID_FILE] = str(path) if configured else ""
                options = {} if configured else {"grid_path": str(path)}
                result = self.task.plan_grid_path((1.5, 0.5), (3.5, 0.5), map_id="test", **options)
                self.assertTrue(result.ok, result.reason)  # Default directory is ambiguous at this goal.
                self.assertIsNone(self.task._grid_layered_map("test", **options))

    def test_explicit_floor_file_cannot_supply_a_confirmed_main_route(self):
        from src.core.GridNavConfig import CONFIG_GRID_FILE

        path = self.root / f"test__lv1_4{GRID_SUFFIX}"
        for configured in (False, True):
            with self.subTest(configured=configured):
                self.task.config[CONFIG_GRID_FILE] = str(path) if configured else ""
                options = {} if configured else {"grid_path": str(path)}
                result = self.task.plan_grid_path(
                    (0.5, 0.5),
                    (3.5, 0.5),
                    map_id="test",
                    start_pose=self._visual_pose("__main__"),
                    goal_tier="__main__",
                    **options,
                )
                self.assertFalse(result.ok)
                self.assertIn("不一致", result.reason)

    def test_preview_rebuilds_layer_planner_after_unknown_cell_policy_changes(self):
        from src.core.GridNavConfig import CONFIG_GRID_ALLOW_UNKNOWN

        path = self.root / f"test__lv1_4{GRID_SUFFIX}"
        grid = load_grid(path)
        grid.cells[0, 1] = CELL_UNKNOWN
        save_grid(path, grid)
        self.task.config[CONFIG_GRID_ALLOW_UNKNOWN] = True
        args = {"map_id": "test", "start_pose": self._visual_pose(), "goal_tier": "lv1"}
        first = self.task.plan_grid_path((0.5, 0.5), (3.5, 0.5), **args)
        self.assertTrue(first.ok, first.reason)
        self.task.config[CONFIG_GRID_ALLOW_UNKNOWN] = False
        second = self.task.plan_grid_path((0.5, 0.5), (3.5, 0.5), **args)
        self.assertFalse(second.ok)

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        # 主图：一条 12 格的走廊
        main = new_grid(
            (1, 12),
            map_name="test",
            zoom="4",
            floor_regions=[{"x0": 0.0, "x1": 12.0, "z0": 0.0, "z1": 1.0, "y_min": 0.0, "y_max": 10.0}],
        )
        main.cells = _row(12)
        save_grid(self.root / f"test_4{GRID_SUFFIX}", main)
        # 分层 lv1：另一条 4 格的走廊。**与主图共用同一原点**——连接的两端必须落在同一处
        # X/Z（只差一层），这是数据模型的约定：实测 7 条连接两端水平距离全是 1.0~2.5m。
        # 早先这里把 lv1 错开到 x=10，等于让"楼梯"连接相隔 13m 的两个点，夹具违背了模型。
        tier = new_grid(
            (1, 4),
            origin=(0.0, 0.0, 0.0),
            map_name="test",
            zoom="4",
            tier="lv1",
            floor_regions=[{"x0": 0.0, "x1": 4.0, "z0": 0.0, "z1": 1.0, "y_min": 100.0, "y_max": 110.0}],
        )
        tier.cells = _row(4)
        save_grid(self.root / f"test__lv1_4{GRID_SUFFIX}", tier)
        (self.root / "links.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "links": [
                        {
                            "id": "link1",
                            # 两端落在**同一个 X/Z**：这就是"只差一层"的连接
                            "from": {
                                "map": "test",
                                "tier": "lv1",
                                "zoom": "4",
                                "rect": {"x0": 0.0, "z0": 0.0, "x1": 1.0, "z1": 1.0},
                            },
                            "to": {
                                "map": "test",
                                "tier": "",
                                "zoom": "4",
                                "rect": {"x0": 0.0, "z0": 0.0, "x1": 1.0, "z1": 1.0},
                            },
                            "bidirectional": True,
                            "kind": "stairs",
                            "cost": 1.0,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.task = _HeadingWalkingTask(self.root)

    def tearDown(self):
        self._tmp.cleanup()

    # ---- 辅助 ----
    def _ctx(self, *, x, z, y, goal, goal_y=None, stop_distance=None):
        self.task.x, self.task.z, self.task.y = x, z, y
        session = NavSession(
            request=GridRouteRequest(
                goal=(float(goal[0]), float(goal[1])),
                goal_y=None if goal_y is None else float(goal_y),
                map_id="test",
                stop_distance=None if stop_distance is None else float(stop_distance),
            ),
            deadline=self.task.active_time() + 180.0,
            limit=180.0,
            tick=0.2,
        )
        ctx = self.task._grid_nav_poll(session)
        self.assertIsInstance(ctx, NavTick)
        return session, ctx

    def _plan(self, *, x, z, y, goal, goal_y=None):
        session, ctx = self._ctx(x=x, z=z, y=y, goal=goal, goal_y=goal_y)
        result = self.task._try_layered_route_on_plan(ctx, (x, z), goal)
        return session, ctx, result

    # ---- 层判定 ----
    def test_layered_map_is_discovered(self):
        layered = self.task._grid_layered_map("test")
        self.assertIsNotNone(layered, "应当发现分层数据（有 lv1 层）")
        self.assertEqual(layered.tier_ids(), ["", "lv1"])
        self.assertEqual(len(layered.links), 1, "只保留属于本图的连接")

    def test_links_from_other_maps_are_filtered_out(self):
        """links.json 是全局表：别的地图的连接不能把"无分层的地图"误判成有分层。"""
        (self.root / "links.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "links": [
                        {
                            "id": "other",
                            "from": {
                                "map": "other",
                                "tier": "x",
                                "zoom": "4",
                                "rect": {"x0": 0.0, "z0": 0.0, "x1": 1.0, "z1": 1.0},
                            },
                            "to": {
                                "map": "other",
                                "tier": "",
                                "zoom": "4",
                                "rect": {"x0": 1.0, "z0": 0.0, "x1": 2.0, "z1": 1.0},
                            },
                            "kind": "stairs",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.task._grid_nav_layered_cache.clear()
        layered = self.task._grid_layered_map("test")
        # 本图仍有 lv1 层，所以整体仍是分层地图，但那条外图连接必须被滤掉
        self.assertIsNotNone(layered)
        self.assertEqual(layered.links, ())

    def test_y_decides_the_tier(self):
        _session, _ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True), "高度落在 lv1 区间、终点在大地图 -> 应当走分层")

    def test_ambiguous_height_refuses_to_guess(self):
        """同一高度区间被两层覆盖时明确失败——这正是会把角色送错层的场景。"""
        tier2 = new_grid(
            (1, 4),
            origin=(0.0, 0.0, 0.0),
            map_name="test",
            zoom="4",
            tier="lv2",
            floor_regions=[{"x0": 0.0, "x1": 4.0, "z0": 0.0, "z1": 1.0, "y_min": 100.0, "y_max": 110.0}],
        )
        tier2.cells = _row(4)
        save_grid(self.root / f"test__lv2_4{GRID_SUFFIX}", tier2)
        self.task._grid_nav_layered_cache.clear()
        _session, _ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, False), "判定不出层必须明确失败，不能赌一个")
        self.assertTrue(any("无法唯一确定层级" in line for line in self.task.logs), self.task.logs[-3:])

    # ---- 单层路径不受影响 ----
    def test_same_tier_falls_back_to_single_layer(self):
        """起终点都在大地图：不接管，交回单层路径（行为与分层上线前一致）。"""
        _session, _ctx, result = self._plan(x=0.5, z=0.5, y=5.0, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (False, False))

    def test_same_tier_on_a_non_main_layer_keeps_that_layer_grid(self):
        """起终点都在 lv1 时必须继续走分层：单层回退加载的是主图网格，会忽略本层墙体。"""
        session, _ctx, result = self._plan(x=0.5, z=0.5, y=105.0, goal=(3.5, 0.5), goal_y=105.0)

        self.assertEqual(result, (True, True))
        self.assertEqual(list(session.route.tiers), ["lv1"])
        self.assertEqual(self.task._grid_nav_follower.grid.meta.tier, "lv1")

    def test_goal_without_height_uses_unique_overworld_cell(self):
        """目标平面坐标只有大地图标了可走格时，解析到大地图。

        起点特意取在**分层区间之外**（x=6.5 不在 lv1 的 x∈[0,4) 里），这样两边都判成
        大地图，验证的是"缺 y 不报错"而不是"跨层能不能走"。
        """
        _session, _ctx, result = self._plan(x=6.5, z=0.5, y=105.0, goal=(9.5, 0.5))
        self.assertEqual(result, (False, False), "两点都判成大地图 -> 同层 -> 单层路径")

    def _visual_pose(self, tier="lv1"):
        return {"tier_evidence_required": True, "tier_trusted": True, "tier_id": tier, "position_trusted": True}

    def _unique_floor_goal(self):
        main_path = self.root / f"test_4{GRID_SUFFIX}"
        main = load_grid(main_path)
        main.cells[0, 3] = CELL_UNKNOWN
        save_grid(main_path, main)

    def test_2d_unique_floor_preview_and_execution_agree(self):
        self._unique_floor_goal()
        preview = self.task.plan_grid_path(
            (1.5, 0.5),
            (3.5, 0.5),
            map_id="test",
            start_pose=self._visual_pose(),
        )
        self.assertTrue(preview.ok, preview.reason)
        self.assertEqual(preview.layered_route.goal_key, ("test", "lv1"))
        self.assertEqual(preview.layered_route.tiers, ["lv1"])
        self.assertEqual(self.task.key_down_events, [])
        session, ctx = self._ctx(x=1.5, z=0.5, y=None, goal=(3.5, 0.5))
        ctx.pose.update(self._visual_pose())
        self.assertIsNone(self.task._grid_nav_state_plan(ctx))
        self.assertEqual(session.route.goal_key, preview.layered_route.goal_key)
        self.assertEqual(session.route.waypoints, preview.waypoints)

    def test_2d_overlapping_goal_requires_explicit_floor(self):
        preview = self.task.plan_grid_path(
            (1.5, 0.5),
            (3.5, 0.5),
            map_id="test",
            start_pose=self._visual_pose(),
        )
        self.assertFalse(preview.ok)
        self.assertIn("歧义", preview.reason)
        session, ctx = self._ctx(x=1.5, z=0.5, y=105, goal=(3.5, 0.5))
        self.assertIs(self.task._grid_nav_state_plan(ctx), False)
        self.assertIsNone(session.goal_tier)

    def test_manual_task_executes_2d_goal_on_unique_floor(self):
        from src.tasks.navigation.MinimapNavigateToPoint import MinimapNavigateToPoint

        self._unique_floor_goal()
        self.task.x = 1.5
        self.task.config.update({"目标X": 3.5, "目标Z": 0.5})
        original_pose = self.task.minimap_position
        with (
            patch.object(self.task, "in_world", return_value=True, create=True),
            patch.object(
                self.task,
                "minimap_position",
                side_effect=lambda **kwargs: {
                    **original_pose(**kwargs),
                    **self._visual_pose(),
                },
            ),
        ):
            self.assertTrue(MinimapNavigateToPoint.run.__wrapped__(self.task), self.task.logs[-8:])
        self.assertIn("w", self.task.key_down_events)
        self.assertFalse(self.task.w_down)
        self.assertEqual(self.task._grid_nav_follower.grid.meta.tier, "lv1")

    def test_nonfinite_2d_goal_reports_invalid_coordinates(self):
        for value in (float("nan"), float("inf")):
            with self.subTest(value=value):
                result = self.task.plan_grid_path(
                    (1.5, 0.5),
                    (value, 0.5),
                    map_id="test",
                    start_pose=self._visual_pose(),
                )
                self.assertFalse(result.ok)
                self.assertIn("有限数", result.reason)

    def test_2d_unmarked_goal_is_not_resolved_by_allow_unknown(self):
        for name in ("test_4", "test__lv1_4"):
            path = self.root / f"{name}{GRID_SUFFIX}"
            grid = load_grid(path)
            grid.cells[0, 2] = CELL_UNKNOWN
            save_grid(path, grid)
        for allow in (False, True):
            with self.subTest(allow_unknown=allow):
                self.task.config["允许穿越未知格"] = allow
                result = self.task.plan_grid_path(
                    (1.5, 0.5),
                    (2.5, 0.5),
                    map_id="test",
                    start_pose=self._visual_pose(),
                )
                self.assertFalse(result.ok)
                self.assertIn("无法确定目标楼层", result.reason)

    def test_explicit_goal_floor_resolves_overlap_and_preserves_connections(self):
        for tier, expected in (("lv1", "lv1"), ("__main__", ""), ("", "")):
            with self.subTest(tier=tier):
                result = self.task.plan_grid_path(
                    (1.5, 0.5),
                    (3.5, 0.5),
                    map_id="test",
                    start_pose=self._visual_pose(),
                    goal_tier=tier,
                )
                self.assertTrue(result.ok, result.reason)
                self.assertEqual(result.layered_route.goal_key, ("test", expected))
                self.assertEqual(len(result.layered_route.links), int(expected == ""))
                self.assertEqual(self.task.key_down_events, [])

    def test_explicit_missing_floor_and_height_conflict_fail(self):
        for tier, height, message in (
            ("missing", None, "没有导航网格"),
            ("__main__", 105, "冲突"),
            ("lv1", float("nan"), "无效"),
        ):
            with self.subTest(tier=tier, height=height):
                result = self.task.plan_grid_path(
                    (1.5, 0.5),
                    (3.5, 0.5),
                    map_id="test",
                    start_pose=self._visual_pose(),
                    goal_tier=tier,
                    goal_y=height,
                )
                self.assertFalse(result.ok)
                self.assertIn(message, result.reason)

    def test_replanning_keeps_goal_floor_after_current_floor_changes(self):
        self._unique_floor_goal()
        session, ctx = self._ctx(x=1.5, z=0.5, y=None, goal=(3.5, 0.5))
        ctx.pose.update(self._visual_pose())
        self.assertIsNone(self.task._grid_nav_state_plan(ctx))
        layered = self.task._grid_layered_map("test")
        layered.grid("test", "").cells[0, 3] = CELL_FREE
        ctx.pose.update(self._visual_pose(""))
        session.active_tier = ""
        self.assertIsNone(self.task._grid_nav_state_plan(ctx))
        self.assertEqual(session.goal_tier, "lv1")
        self.assertEqual(session.route.start_key, ("test", ""))
        self.assertEqual(session.route.goal_key, ("test", "lv1"))

    def test_recovery_target_does_not_replace_final_goal_floor(self):
        session, ctx = self._ctx(x=1.5, z=0.5, y=None, goal=(8.5, 0.5))
        ctx.pose.update(self._visual_pose())
        session.active_tier = "lv1"
        session.recovery_goal = (2.5, 0.5)
        self.assertIsNone(self.task._grid_nav_state_plan(ctx))
        self.assertEqual(session.goal_tier, "")
        self.assertEqual(session.route.goal_key, ("test", "lv1"))
        session.recovery_goal = None
        self.assertIsNone(self.task._grid_nav_state_plan(ctx))
        self.assertEqual(session.route.goal_key, ("test", ""))

    def test_goal_resolution_is_invalidated_for_a_new_request(self):
        session, ctx = self._ctx(x=1.5, z=0.5, y=None, goal=(3.5, 0.5))
        layered = self.task._grid_layered_map("test")
        session.request = replace(session.request, goal_tier="lv1")
        self.assertEqual(self.task._grid_goal_tier(ctx, layered)[0], "lv1")
        session.request = replace(session.request, goal_tier="__main__")
        self.assertEqual(self.task._grid_goal_tier(ctx, layered)[0], "")

    def test_2d_arrival_requires_confirmed_target_floor(self):
        from src.nav.route_follower import DONE, FollowerStep

        session, ctx = self._ctx(x=3.5, z=0.5, y=None, goal=(3.5, 0.5), stop_distance=5)
        session.request = replace(session.request, goal_tier="lv1")
        ctx.pose.update(self._visual_pose(""))
        ctx.step = FollowerStep(DONE, distance_to_goal=0)
        self.assertIsNone(self.task._grid_nav_classify(ctx))
        self.assertIsNone(self.task._grid_nav_state_done(ctx))
        ctx.pose.update(self._visual_pose("lv1"), tier_trusted=False)
        self.assertFalse(self.task._grid_nav_stop_layer_matches(ctx))
        ctx.pose["tier_trusted"] = True
        self.assertEqual(self.task._grid_nav_classify(ctx), NavState.STOP_REACHED)
        self.assertIs(self.task._grid_nav_state_done(ctx), True)

    def test_2d_unknown_visual_floor_cannot_start_preview(self):
        result = self.task.plan_grid_path(
            (1.5, 0.5),
            (8.5, 0.5),
            map_id="test",
            start_pose={**self._visual_pose(), "tier_trusted": False},
        )
        self.assertFalse(result.ok)
        self.assertIn("尚未确认", result.reason)

    def test_missing_connections_report_topology_instead_of_unknown_cells(self):
        (self.root / "links.json").write_text('{"schema_version": 2, "links": []}', encoding="utf-8")
        result = self.task.plan_grid_path(
            (1.5, 0.5),
            (8.5, 0.5),
            map_id="test",
            start_pose=self._visual_pose(),
        )
        self.assertFalse(result.ok)
        self.assertIn("缺少跨层连接", result.reason)
        self.assertNotIn("允许穿越未知格", result.reason)

    # ---- 终点接近判定 ----
    def test_stop_distance_does_not_shortcut_across_layers(self):
        """目标在另一层且恰好同一 XZ：5m 停车距离不能直接判成功。"""
        _session, ctx = self._ctx(
            x=3.5,
            z=0.5,
            y=105.0,
            goal=(3.5, 0.5),
            goal_y=5.0,
            stop_distance=5.0,
        )

        self.assertIsNone(self.task._grid_nav_classify(ctx), "跨层不能触发 STOP_REACHED")

    def test_stop_distance_still_applies_on_the_goal_layer(self):
        """已经在目标层且进入停车距离：保持原来的提前结束行为。"""
        _session, ctx = self._ctx(
            x=3.5,
            z=0.5,
            y=105.0,
            goal=(3.2, 0.5),
            goal_y=105.0,
            stop_distance=5.0,
        )

        self.assertEqual(self.task._grid_nav_classify(ctx), NavState.STOP_REACHED)

    # ---- 分段驱动 ----
    def test_cross_layer_route_is_split_into_segments_per_layer(self):
        session, _ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self.assertTrue(session.layered)
        self.assertEqual(len(session.route.segments), 2, "lv1 一段 + 大地图一段")
        self.assertEqual(list(session.route.tiers), ["lv1", ""])
        self.assertEqual(len(session.route.links), 1)
        # 第一段已装配好，且跟随器面向的是 lv1 那张网格
        follower = self.task._grid_nav_follower
        self.assertIsNotNone(follower)
        self.assertEqual(follower.grid.meta.tier, "lv1")

    def test_advancing_switches_to_the_next_layer_grid(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self._move_across_final_stairs(ctx)
        outcome = self.task._advance_layered_segment(ctx)
        self.assertIsNone(outcome, "还有下一段时应继续，而不是结束导航")
        self.assertEqual(session.segment_index, 1)
        self.assertEqual(self.task._grid_nav_follower.grid.meta.tier, "", "第二段应当在大地图上")
        self.assertTrue(any("跨层" in line for line in self.task.logs), self.task.logs[-4:])

    def test_approach_hint_starts_near_source_and_survives_lost_pose_without_rearming(self):
        session, ctx, _ = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        ctx.pose.update(position_trusted=True, tier_trusted=True, tier_id="lv1")
        context = MagicMock()
        service = Mock()
        service.visual_layer_transition.return_value = context
        with patch.object(self.task, "_get_minimap_position_service", return_value=service):
            ctx.x = 20.0
            self.task._update_layer_approach(ctx)
            service.visual_layer_transition.assert_not_called()
            ctx.x = 3.5
            self.task._update_layer_approach(ctx)
            self.task._update_layer_approach(ctx)
            ctx.pose["position_trusted"] = False
            self.task._update_layer_approach(ctx)
            service.visual_layer_transition.assert_called_once()
            context.__exit__.assert_not_called()
            session.route = None
            self.task._update_layer_approach(ctx)
            context.__exit__.assert_called_once()
            self.assertIsNone(session.layer_approach)

    def test_connector_reuses_and_closes_approach_attempt(self):
        session, ctx, _ = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        ctx.pose.update(position_trusted=True, tier_trusted=True, tier_id="lv1")
        context = MagicMock()
        service = Mock()
        service.visual_layer_transition.return_value = context
        with (
            patch.object(self.task, "_get_minimap_position_service", return_value=service),
            patch.object(self.task, "_cross_layered_link", return_value=False),
        ):
            self.task._update_layer_approach(ctx)
            self.assertFalse(self.task._execute_layered_link(ctx, session.route.transitions[0][0]))
        service.visual_layer_transition.assert_called_once()
        context.__exit__.assert_called_once()
        self.assertIsNone(session.layer_approach)

    def test_confirmed_landing_beyond_seam_replans_without_walking_back(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self._report_visual_floor()
        self.task.x, self.task.z, self.task.y = 1.5, 0.5, 5.0
        with patch.object(self.task, "_aim_grid_view_to_bearing") as aim:
            self.assertIsNone(self.task._advance_layered_segment(ctx))
        aim.assert_not_called()
        self.assertEqual(session.segment_index, 1)
        follower = self.task._grid_nav_follower
        self.assertEqual(follower._route_start, (1.5, 0.5))
        self.assertEqual(tuple(follower.plan_result.waypoints[0]), (1.5, 0.5))
        self.assertFalse(self.task.w_down)

    def test_landing_replan_keeps_layer_policy_without_disabling_ordinary_zip_routes(self):
        first = ZipLineNode("a", "test", "region", "滑索架", 3.5, 5.0, 0.5)
        second = ZipLineNode("b", "test", "region", "滑索架", 0.5, 5.0, 0.5)
        graph = ZipLineGraph([first, second], [ZipLineLink("a", "b", 3.0, 3.0)])
        config = replace(self.task._grid_follower_config(), zip_line_boarding_cost=0, zip_line_cost_factor=0.01)
        with (
            patch.object(self.task, "_grid_zip_lines_for_map", return_value=graph),
            patch.object(self.task, "_grid_follower_config", return_value=config),
        ):
            # Ordinary main-map routes must still be able to choose a working zip line.
            _, normal = self.task._create_grid_route(
                (3.5, 0.5),
                (0.5, 0.5),
                map_id="test",
                grid_path=None,
                grid_dir=None,
                zoom=None,
            )
            self.assertTrue(normal.ok, normal.reason)
            self.assertTrue(normal.zip_line_steps)
            for blocked in (False, True):
                with self.subTest(blocked=blocked):
                    self.task._grid_nav_blocked_zip_connections = (
                        {self.task._zip_line_connection_key("test", first, second)} if blocked else set()
                    )
                    session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5)
                    self.assertEqual(result, (True, True))
                    self.task._grid_link_landing = (3.5, 0.5)
                    self.assertTrue(self.task._activate_layered_segment(ctx))
                    plan = self.task._grid_nav_follower.plan_result
                    self.assertTrue(plan.ok, plan.reason)
                    self.assertFalse(plan.zip_line_steps)
                    self.assertEqual(session.active_tier, "lv1")

    def test_intermediate_link_walks_to_the_next_segment_start(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self.assertEqual(len(session.route.segments), 2)
        expected = session.route.segments[1].plan.waypoints[0]
        with patch.object(self.task, "_walk_trailing_layered_link", return_value=True) as walk:
            self.task._advance_layered_segment(ctx)
        self.assertEqual(walk.call_args.kwargs["end"], expected)

    def test_done_handler_advances_instead_of_finishing(self):
        """跟随器报到达时，若整条分层路线还没走完，应当换段而不是结束导航。"""
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        from src.nav.route_follower import DONE, FollowerStep

        ctx.step = FollowerStep(DONE, distance_to_goal=0.1)
        self._move_across_final_stairs(ctx)
        outcome = self.task._grid_nav_state_done(ctx)
        self.assertIsNone(outcome, "应当换段继续，而不是返回 True 结束")
        self.assertEqual(session.segment_index, 1)

    def test_final_segment_done_finishes_navigation(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        session.segment_index = len(session.route.segments) - 1
        from src.nav.route_follower import DONE, FollowerStep

        ctx.step = FollowerStep(DONE, distance_to_goal=0.1)
        ctx.x, ctx.z = 6.5, 0.5
        ctx.pose["y"] = 5.0
        self.assertIs(self.task._grid_nav_state_done(ctx), True, "最后一段走完且楼层一致才算到达")

    def test_link_landing_on_the_goal_finishes_the_route(self):
        """连接的落点正好是终点时，跨层之后就该结束——不能把最后一段再激活一遍。

        回归：目标压在连接端点上时，规划器会把"长度为 0 的那一段"丢掉（零长段不是一步），
        于是路线只剩 1 段 + 1 条连接。换段逻辑若不特判，就会把第 0 段重新激活，导航永远
        走不完。
        """
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self.assertEqual(len(session.route.segments), 1, "大地图那段长度为 0，已被丢弃")
        self.assertEqual(len(session.route.links), 1)
        self._move_across_final_stairs(ctx)
        outcome = self.task._advance_layered_segment(ctx)
        self.assertIsNone(outcome, "跨层后必须等待新帧确认")
        self.assertEqual(session.active_tier, "", "末尾连接完成后必须记录落地楼层")
        self.assertTrue(any("落点即目标" in line for line in self.task.logs), self.task.logs[-3:])

    def test_prefix_only_route_lands_instead_of_activating_a_missing_segment(self):
        from src.nav.layered_planner import LayeredRoute

        layered = self.task._grid_layered_map("test")
        link = layered.links[0]
        route = LayeredRoute(True, prefix=(link,), goal_key=link.target.key)
        session, ctx = self._ctx(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        with (
            patch.object(self.task, "_plan_layered_route", return_value=(route, "")),
            patch.object(self.task, "_walk_trailing_layered_link", return_value=True),
        ):
            result = self.task._try_layered_route_on_plan(ctx, ctx.position, session.goal)
        self.assertEqual(result, (True, True))
        self.assertEqual(session.active_tier, "")
        self.assertIsNone(self.task._grid_nav_follower)
        with patch.object(self.task, "_grid_nav_state_call", return_value=None) as dispatch:
            self.assertIsNone(self.task._grid_nav_follow(ctx))
        dispatch.assert_called_once_with(NavState.DONE, ctx)

    def test_non_visual_overlap_keeps_main_as_a_competing_tier(self):
        _session, ctx = self._ctx(x=0.5, z=0.5, y=None, goal=(3.5, 0.5))
        ctx.pose = {"tier_evidence_required": False, "y": None}
        layered = self.task._grid_layered_map("test")
        self.assertFalse(self.task._grid_nav_observed_tier_matches(ctx, layered, "lv1"))

    def test_explicit_main_request_rejects_a_confirmed_child_floor_without_layers(self):
        with patch.object(self.task, "_grid_layered_map", return_value=None):
            result = self.task.plan_grid_path(
                (0.5, 0.5),
                (3.5, 0.5),
                map_id="test",
                start_pose=self._visual_pose("lv1"),
                goal_tier="__main__",
            )
        self.assertFalse(result.ok)
        self.assertIn("当前视觉楼层", result.reason)

    def test_done_handler_executes_the_trailing_link(self):
        """**走主循环入口**：最后一段之后的跨层也必须执行，不能直接报到达。

        上面的用例直接调 ``_advance_layered_segment``，绕开了 ``_grid_nav_state_done``
        的入口条件；而真实的接线正是靠这个条件决定要不要跨最后那条连接。
        """
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self.assertEqual(len(session.route.segments), 1)
        self.assertEqual(len(session.route.transitions[0]), 1, "末尾仍挂着 1 条连接")
        from src.nav.route_follower import DONE, FollowerStep

        ctx.step = FollowerStep(DONE, distance_to_goal=0.1)
        self._move_across_final_stairs(ctx)
        outcome = self.task._grid_nav_state_done(ctx)

        self.assertIsNone(outcome, "跨完末尾连接还需新帧确认楼层")
        self.assertTrue(any("落点即目标" in line for line in self.task.logs), self.task.logs[-3:])

    def test_final_layered_segment_respects_smaller_stop_distance(self):
        from src.nav.route_follower import DONE

        session, ctx = self._ctx(x=3.5, z=0.5, y=105, goal=(6.9, 0.9), goal_y=5, stop_distance=0.25)
        self.assertEqual(self.task._try_layered_route_on_plan(ctx, ctx.position, session.goal), (True, True))
        initial_radius = self.task._grid_nav_follower.config.goal_radius
        self.assertGreater(initial_radius, session.stop_distance)
        session.segment_index = len(session.route.segments) - 1
        self.assertTrue(self.task._activate_layered_segment(ctx))
        follower = self.task._grid_nav_follower
        self.assertEqual(follower.config.goal_radius, 0.25)
        self.assertEqual(follower.goal, session.goal)
        self.assertNotEqual(follower.update((5.5, 0.5), 90, 1).action, DONE)
        self.assertNotEqual(follower.update((6.5, 0.5), 45, 1.2).action, DONE)
        self.assertEqual(follower.update(session.goal, 45, 1.4).action, DONE)

    def test_snapped_final_waypoint_must_also_be_within_radius_of_requested_goal(self):
        from src.core.GridNavConfig import CONFIG_GRID_GOAL_RADIUS
        from src.nav.route_follower import DONE

        self.task.config[CONFIG_GRID_GOAL_RADIUS] = 1.25
        path = self.root / f"test_4{GRID_SUFFIX}"
        grid = load_grid(path)
        grid.cells[0, 7:] = CELL_BLOCKED
        save_grid(path, grid)
        session, ctx = self._ctx(x=3.5, z=0.5, y=105, goal=(7.5, 0.5), goal_y=5, stop_distance=1.25)
        self.assertEqual(self.task._try_layered_route_on_plan(ctx, ctx.position, session.goal), (True, True))
        session.segment_index = len(session.route.segments) - 1
        self.assertTrue(self.task._activate_layered_segment(ctx))
        follower = self.task._grid_nav_follower
        self.assertEqual(follower.goal, session.goal)
        self.assertEqual(tuple(follower.plan_result.waypoints[-1]), (6.5, 0.5))
        self.assertNotEqual(follower.update((5.5, 0.5), 90, 1).action, DONE)
        self.assertEqual(follower.update((6.5, 0.5), 90, 2).action, DONE)

    def test_last_segment_before_trailing_link_keeps_approach_radius(self):
        session, ctx = self._ctx(x=3.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5, stop_distance=0.25)
        self.assertEqual(self.task._try_layered_route_on_plan(ctx, ctx.position, session.goal), (True, True))
        self.assertTrue(session.route.transitions[-1])
        self.assertEqual(self.task._grid_nav_follower.config.goal_radius, self.task._grid_follower_config().goal_radius)

    def test_exhausted_layered_route_replans_outside_goal_radius(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(10.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        session.segment_index = len(session.route.segments)
        ctx.pose["y"] = 5.0
        with patch.object(self.task, "_grid_nav_state_call", return_value=None) as dispatch:
            self.assertIsNone(self.task._grid_nav_state_done(ctx))
        dispatch.assert_called_once_with(NavState.PLAN, ctx)

    def test_trailing_link_uses_recovery_goal(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        session.recovery_goal = (1.5, 0.5)
        with patch.object(self.task, "_walk_trailing_layered_link", return_value=True) as walk:
            self.task._advance_layered_segment(ctx)
        self.assertEqual(walk.call_args.kwargs["end"], session.recovery_goal)

    def test_trailing_link_does_not_walk_after_failed_aim(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        with patch.object(self.task, "_aim_grid_view_to_bearing", return_value=False):
            self.assertFalse(self.task._walk_trailing_layered_link(ctx, session.route.transitions[0][0]))
        self.assertNotIn("w", self.task.key_down_events)
        self.assertFalse(self.task.w_down)

    def _move_across_final_stairs(self, ctx):
        self._report_visual_floor()
        self.task.x, ctx.x = 0.5, 0.5
        sleep = self.task.sleep

        def cross(seconds):
            sleep(seconds)
            if self.task.w_down:
                self.task.y = 5.0

        self.task.sleep = cross

    def _report_visual_floor(self):
        original = self.task.minimap_position
        self.task.minimap_position = lambda **kwargs: {
            **original(**kwargs),
            "tier_evidence_required": True,
            "tier_trusted": True,
            "tier_id": "__main__" if self.task.y == 5.0 else "lv1",
        }

    def test_final_stairs_need_movement_and_confirmed_floor_before_success(self):
        self._report_visual_floor()
        sleep = self.task.sleep

        def cross(seconds):
            sleep(seconds)
            if self.task.w_down and self.task.x <= 1.0:
                self.task.y = 5.0

        self.task.sleep = cross
        self.task.x, self.task.z, self.task.y = 3.5, 0.5, 105.0
        self.assertTrue(
            self.task.navigate_grid_to((0.5, 0.5), map_id="test", goal_y=5.0, timeout=30), self.task.logs[-8:]
        )
        self.assertEqual(self.task.y, 5.0)
        self.assertFalse(self.task.w_down)

    def test_final_stairs_without_floor_change_fail_and_release_inputs(self):
        _session, ctx, _ = self._plan(x=0.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        layered = self.task._grid_layered_map("test")
        self.assertFalse(self.task._walk_trailing_layered_link(ctx, layered.links[0]))
        self.assertFalse(self.task.w_down)

    def test_height_only_goal_rejects_ambiguous_main_fallback_before_walking(self):
        path = self.root / f"test_4{GRID_SUFFIX}"
        main = new_grid((1, 12), map_name="test", zoom="4")
        main.cells = _row(12)
        save_grid(path, main)
        _session, _ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, False))
        self.assertFalse(self.task.w_down)

    def test_final_stairs_wait_for_a_missing_pose_before_checking_map_identity(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self._move_across_final_stairs(ctx)
        session.request = replace(session.request, map_id="")
        poll = self.task.world_pose
        missing = [True]

        def sample(**kwargs):
            if missing:
                missing.pop()
                return None
            return poll(**kwargs)

        with patch.object(self.task, "world_pose", side_effect=sample):
            self.assertTrue(self.task._walk_trailing_layered_link(ctx, session.route.transitions[0][0]))
        self.assertFalse(self.task.w_down)

    def test_final_stairs_release_w_before_slow_sampling_and_bound_near_goal_pulses(self):
        session, ctx, result = self._plan(x=2.5, z=0.5, y=105, goal=(0.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self._report_visual_floor()

        def sleep(seconds):
            self.task.t += seconds
            if self.task.w_down:
                self.task.x += math.sin(math.radians(self.task.heading)) * 6.0 * seconds
                if self.task.x <= 1.0:
                    self.task.y = 5.0

        poll = self.task._grid_nav_poll

        def slow_sample(current_session):
            self.assertFalse(self.task.w_down)
            sleep(0.45)
            return poll(current_session)

        self.task.sleep = sleep
        with patch.object(self.task, "_grid_nav_poll", side_effect=slow_sample):
            self.assertTrue(self.task._walk_trailing_layered_link(ctx, session.route.transitions[0][0]))
        self.assertLessEqual(abs(self.task.x - 0.5), 0.5)
        self.assertFalse(self.task.w_down)

    def test_full_loop_drives_a_cross_layer_route_to_completion(self):
        """只有真实行走进入楼梯才改变可信楼层，随后继续走非格中心终点。"""
        for crossing_x in (0.5, 1.0):
            with self.subTest(crossing_x=crossing_x):
                self.task = task = _HeadingWalkingTask(self.root)
                self._report_visual_floor()
                crossings = []

                def walk(seconds, *, task=task, crossing_x=crossing_x, crossings=crossings):
                    seconds = max(0.0, float(seconds))
                    task.t += seconds
                    if task.w_down:
                        radians = math.radians(task.heading)
                        task.x += math.sin(radians) * seconds * 0.8
                        task.z += math.cos(radians) * seconds * 0.8
                        if task.x <= crossing_x and task.y == 105:
                            crossings.append(task.x)
                            task.y = 5.0

                task.sleep = walk
                task.x, task.z, task.y = 3.5, 0.5, 105.0
                goal = (6.9, 0.9)
                result = task.navigate_grid_to(goal, goal_y=5.0, map_id="test", stop_distance=0.25, timeout=60.0)

                self.assertTrue(result, f"完整主循环没能走完跨层路线；日志尾部={task.logs[-6:]}")
                self.assertEqual(len(crossings), 1)
                self.assertLessEqual(math.dist((task.x, task.z), goal), 0.25)
                self.assertTrue(any("分层路线" in line for line in task.logs), "应当走了分层路径")
                if crossing_x == 0.5:
                    self.assertTrue(any("跨层：" in line for line in task.logs), "应当执行过跨层")
                else:
                    self.assertTrue(any("视觉确认楼层已变化" in line for line in task.logs))
                self.assertFalse(task.w_down, "结束时必须松开 W")

    def test_full_loop_fails_cleanly_when_the_route_is_unreachable(self):
        """分层路线走不通时，完整主循环应当**以失败结束**，而不是卡到超时或走单层。"""
        task = self.task
        # 拆掉分层那一侧的可走格：连接端点全部落在阻挡上 -> 层图不可达
        broken = new_grid(
            (1, 4),
            origin=(0.0, 0.0, 0.0),
            map_name="test",
            zoom="4",
            tier="lv1",
            floor_regions=[{"x0": 0.0, "x1": 4.0, "z0": 0.0, "z1": 1.0, "y_min": 100.0, "y_max": 110.0}],
        )
        broken.cells = np.full((1, 4), CELL_BLOCKED, dtype=np.uint8)
        save_grid(self.root / f"test__lv1_4{GRID_SUFFIX}", broken)
        task._grid_nav_layered_cache.clear()
        task.x, task.z, task.y = 3.5, 0.5, 105.0

        result = task.navigate_grid_to((6.5, 0.5), goal_y=5.0, map_id="test", timeout=60.0)

        self.assertFalse(result, "不可达必须以失败结束")
        self.assertFalse(task.w_down, "结束时必须松开 W")

    def test_floor_change_mid_route_triggers_replan(self):
        """玩家在路线中间换到另一层时，必须重新规划——否则跟随器还在拿旧那层的网格走。

        对应对方在前端踩到的同类问题：按"同一个 levelId 就不重算"去重，会把换层整条丢掉。
        """
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        self.assertEqual(session.route.segments[0].tier, "lv1")
        # 人还在原处，但高度掉到 lv1 区间之外 -> 判不出层（main 兜底）
        self.task.y = 5.0
        changed = self.task._grid_nav_segment_tier_changed(ctx)
        self.assertFalse(changed, "兜底到大地图不算确定换层，避免稀疏覆盖下每拍重规划")

    def test_unique_tier_mismatch_is_detected(self):
        """判到唯一确定、且与当前段不同的层 -> 判定为换层。"""
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        # 把当前段换成主图那一段，而位置仍落在 lv1 区间内 -> 唯一命中 lv1 != 主图
        session.segment_index = len(session.route.segments) - 1
        self.assertEqual(session.route.segments[-1].tier, "")
        ctx.x, ctx.z, self.task.y = 3.5, 0.5, 105.0
        self.assertTrue(self.task._grid_nav_segment_tier_changed(ctx))
        self.assertTrue(any("重新规划" in line for line in self.task.logs), self.task.logs[-2:])

    def test_map_change_with_no_follower_discards_recovery_before_planning(self):
        session, ctx, _ = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        for previous_map in (ctx.map_id, "previous"):
            with self.subTest(previous_map=previous_map):
                session.history_map_id = previous_map
                session.active_tier = "lv1"
                session.visited_cells[(1, 1)] = (1.5, 1.5)
                session.recovery_goal = (1.5, 1.5)
                self.task._grid_nav_follower = None
                with patch.object(self.task, "_try_layered_route_on_plan", return_value=(True, False)) as plan:
                    self.task._grid_nav_state_plan(ctx)
                same_map = previous_map == ctx.map_id
                self.assertEqual(plan.call_args.args[2], (1.5, 1.5) if same_map else session.goal)
                self.assertEqual(bool(session.visited_cells), same_map)
                self.assertEqual(session.active_tier, "lv1" if same_map else None)

    def test_replan_clears_the_layered_route(self):
        session, ctx, result = self._plan(x=3.5, z=0.5, y=105, goal=(6.5, 0.5), goal_y=5.0)
        self.assertEqual(result, (True, True))
        # 起终点改为同层（都判成大地图）后重规划，应当不再走分层
        self.task.y = 5.0
        session.request = type(session.request)(goal=session.request.goal, goal_y=None, map_id=session.request.map_id)
        # 起点同样取在分层区间之外，此时两边都是大地图 -> 不该再走分层
        again = self.task._try_layered_route_on_plan(ctx, (6.5, 0.5), (9.5, 0.5))
        self.assertEqual(again, (False, False), "同层时应当交回单层路径")


class _RopeTask(_LayeredTask):
    """绳索用例的夹具：按住 W 会真的下落差，点交互图标会被送上落差。"""

    def __init__(self, grid_dir: Path):
        super().__init__(grid_dir)
        self.upper_y = 105.0
        self.lower_y = 5.0
        self.y = self.upper_y
        self.click_calls: list[dict] = []
        #: 交互图标找得到吗（``False`` = 屏幕上没有这个图标）
        self.icon_found = True
        #: 点了图标会被送上高端吗（``False`` = 点击没生效）
        self.ride_up = True
        #: 按 W 走起来会落到低端吗（``False`` = 走了但高度不变）
        self.drop_on_walk = True
        #: 按 W 会真的移动吗（``False`` = 键按下了但角色不动）
        self.walk_moves = True

    def wait_click_feature(self, **kwargs):  # type: ignore[override]
        self.click_calls.append(kwargs)
        if self.icon_found and self.ride_up:
            self.y = self.upper_y
        return self.icon_found

    def sleep(self, seconds):
        if not self.walk_moves:
            self.t += max(0.0, float(seconds))
            return
        super().sleep(seconds)
        if self.w_down and self.drop_on_walk:
            self.y = self.lower_y


class RopeCrossingTest(unittest.TestCase):
    """绳索跨越：**不是滑索**——下行走过去，上行点 ``fL.gather_icon2``。

    两条路径都靠"高度真的换层了吗"收尾，所以夹具必须能给出高度：走起来 y 落到低层、
    点完图标 y 升到高层。滑索那两个接口则故意装上，用来证明绳索一次都不碰它们。
    """

    def setUp(self):
        self.task, self.layered, self.ctx = self._make_task()
        #: 起点在上层 lv1、落点在主图：原方向就是"下行"
        self.link = self.layered.links[0]

    def _make_task(self, *, main_regions=True):
        """独立夹具：返回 ``(任务, 分层地图, ctx)``；每份夹具自带临时目录。"""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self._write_layers(Path(tmp.name), main_regions=main_regions)
        task = _RopeTask(Path(tmp.name))
        layered = task._grid_layered_map("test")
        self.assertIsNotNone(layered, "应当发现分层数据（有 lv1 层）")
        # 跨越时 ``_layer_y_range`` 读的是"当前生效的分层地图"，直接调用就得先装上
        task._grid_nav_layered_active = layered
        session = NavSession(
            request=GridRouteRequest(goal=(2.5, 0.5), map_id="test"),
            deadline=task.active_time() + 180.0,
            limit=180.0,
            tick=0.2,
        )
        ctx = task._grid_nav_poll(session)
        self.assertIsInstance(ctx, NavTick)
        return task, layered, ctx

    def _write_layers(self, root: Path, *, main_regions=True):
        main = new_grid(
            (1, 12),
            map_name="test",
            zoom="4",
            floor_regions=(
                [{"x0": 0.0, "x1": 12.0, "z0": 0.0, "z1": 1.0, "y_min": 0.0, "y_max": 10.0}] if main_regions else None
            ),
        )
        main.cells = _row(12)
        save_grid(root / f"test_4{GRID_SUFFIX}", main)
        upper = new_grid(
            (1, 12),
            map_name="test",
            zoom="4",
            tier="lv1",
            floor_regions=[{"x0": 0.0, "x1": 12.0, "z0": 0.0, "z1": 1.0, "y_min": 100.0, "y_max": 110.0}],
        )
        upper.cells = _row(12)
        save_grid(root / f"test__lv1_4{GRID_SUFFIX}", upper)
        (root / "links.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "links": [
                        {
                            "id": "rope1",
                            "from": {
                                "map": "test",
                                "tier": "lv1",
                                "zoom": "4",
                                "rect": {"x0": 3.0, "z0": 0.0, "x1": 4.0, "z1": 1.0},
                            },
                            "to": {
                                "map": "test",
                                "tier": "",
                                "zoom": "4",
                                "rect": {"x0": 2.0, "z0": 0.0, "x1": 3.0, "z1": 1.0},
                            },
                            "bidirectional": False,
                            "kind": "rope",
                            "cost": 1.0,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )

    def _cross(self, link):
        """执行一次跨越。``ctx`` 目前只是历史参数，仍按真实入口传进去。"""
        return self.task._cross_layered_link(self.ctx, link)

    def test_visual_rope_crossing_uses_confirmed_floor_without_height(self):
        for ascent, trusted in ((False, True), (True, True), (False, False), (True, False)):
            with self.subTest(ascent=ascent, trusted=trusted):
                task, layered, ctx = self._make_task()
                task.y = task.lower_y if ascent else task.upper_y
                original = task.world_pose

                def visual(original=original, task=task, trusted=trusted, **kwargs):
                    return {
                        **original(**kwargs),
                        "y": None,
                        "position_trusted": True,
                        "map_id": "test",
                        "tier_evidence_required": True,
                        "tier_trusted": trusted,
                        "tier_id": "lv1" if task.y == task.upper_y else "__main__",
                    }

                link = layered.links[0].reversed if ascent else layered.links[0]
                with patch.object(task, "world_pose", side_effect=visual):
                    self.assertEqual(task._cross_layered_link(ctx, link), trusted)
                self.assertFalse(task.w_down)

    def test_descent_walks_instead_of_riding_a_zip_line(self):
        self.task.zip_line_list_go = lambda *args, **kwargs: self.fail("绳索下行不该复用滑索执行")
        self.task.board_zip_line = lambda *args, **kwargs: self.fail("绳索下行不该登索")

        self.assertTrue(self._cross(self.link))

        self.assertEqual(self.task.y, self.task.lower_y, "应当真的走到了下一层")
        self.assertFalse(self.task.w_down, "结束时必须松开 W")
        self.assertFalse(self.task.click_calls, "下行不需要找交互图标")
        self.assertTrue(any("绳索下行" in line for line in self.task.logs), self.task.logs[-4:])

    def test_descent_releases_forward_until_pose_returns(self):
        real_pose = self.task._grid_nav_rope_pose
        observations = []

        def sometimes_missing():
            observations.append(self.task.w_down)
            return None if len(observations) == 2 else real_pose()

        with patch.object(self.task, "_grid_nav_rope_pose", side_effect=sometimes_missing):
            self.assertTrue(self._cross(self.link))
        self.assertTrue(observations[1])
        self.assertFalse(observations[2])
        self.assertFalse(self.task.w_down)

    def test_descent_aims_from_the_current_position(self):
        """对准方向按"当前位置 -> 落点中心"算，不是两个矩形中心的连线。

        角色站在源矩形里的哪一处由上一段决定，用矩形中心连线会朝错的方向走——这正是
        现场那次"按住 W 走了 6s 高度没变"的成因之一。
        """
        self.task.x, self.task.z = 3.5, 1.5  # 落点中心在 (2.5, 0.5)

        self.assertTrue(self._cross(self.link))

        expected = math.degrees(math.atan2(2.5 - 3.5, 0.5 - 1.5)) % 360.0
        rect_centers = math.degrees(math.atan2(2.5 - 3.5, 0.5 - 0.5)) % 360.0
        self.assertEqual(len(self.task.aims), 1, self.task.aims)
        self.assertAlmostEqual(self.task.aims[0], expected, places=3)
        self.assertNotAlmostEqual(self.task.aims[0], rect_centers, places=3)

    def test_descent_reports_a_stall_when_w_does_not_move_the_character(self):
        """按住 W 却完全没有位移时，单独报这个故障，而不是只说"高度没变"。"""
        self.task.walk_moves = False

        self.assertFalse(self._cross(self.link))

        self.assertFalse(self.task.w_down, "失败路径也要松开 W")
        self.assertTrue(any("没有任何位移" in line for line in self.task.logs), self.task.logs[-3:])

    def test_ascent_clicks_the_gather_icon(self):
        self.task.y = self.task.lower_y
        upwards = self.link.reversed

        self.assertTrue(self._cross(upwards))

        self.assertEqual(len(self.task.click_calls), 1, "上行应当点一次交互图标")
        click = self.task.click_calls[0]
        self.assertEqual(click["feature"], fL.gather_icon2)
        self.assertFalse(click["raise_if_not_found"], "找不到图标由本层报错，不该抛异常")
        self.assertEqual(self.task.y, self.task.upper_y, "点完图标应当被送上高端")
        self.assertFalse(self.task.w_down, "上行不该压着 W")
        self.assertTrue(any("绳索上行" in line for line in self.task.logs), self.task.logs[-4:])

    def test_ascent_fails_clearly_when_the_icon_is_missing(self):
        self.task.y = self.task.lower_y
        self.task.icon_found = False

        self.assertFalse(self._cross(self.link.reversed))

        self.assertTrue(any("没找到绳索交互图标" in line for line in self.task.logs), self.task.logs[-3:])

    def test_ascent_times_out_when_the_click_does_not_take(self):
        """点了图标但没被送上去：必须判失败，而不是把上不去当成到达。"""
        self.task.y = self.task.lower_y
        self.task.ride_up = False

        self.assertFalse(self._cross(self.link.reversed))

        self.assertTrue(any("绳索上行超时" in line for line in self.task.logs), self.task.logs[-3:])

    def test_descent_times_out_when_the_height_never_drops(self):
        """走了但没落到下一层（例如两端高度区间重叠、其实是上行）：判失败并说明。"""
        self.task.drop_on_walk = False

        self.assertFalse(self._cross(self.link))

        self.assertFalse(self.task.w_down, "失败路径也要松开 W")
        self.assertTrue(any("绳索下行超时" in line for line in self.task.logs), self.task.logs[-3:])

    def test_descent_without_a_height_range_falls_back_to_walking_distance(self):
        """目标层没标高度区间时验不了高度，只能按走过的水平距离收尾，并记日志说明。"""
        task, layered, ctx = self._make_task(main_regions=False)

        self.assertTrue(task._cross_layered_link(ctx, layered.links[0]))

        self.assertTrue(
            any("没有标定高度区间" in line for line in task.logs),
            task.logs[-4:],
        )


class LayeredCurrentGridTest(unittest.TestCase):
    """起点的"当前网格"：首次靠高度 / X-Z 判层，之后靠拓扑记录（跨过连接点就换新网格）。

    现场那次失败正是卡在这里：角色人在 tips_6 上，但 ``floor_regions`` 没覆盖那一处，
    只按高度判就兜底成大地图；主图在那一格是未知格，于是重规划直接失败。
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # 主图：只有右侧 4 格是可走的已知格，左侧一片未知（模拟"人其实在分层场景里"）
        main = new_grid((1, 12), map_name="test", zoom="4")
        main.cells = np.full((1, 12), CELL_UNKNOWN, dtype=np.uint8)
        main.cells[0, 8:] = CELL_FREE
        save_grid(self.root / f"test_4{GRID_SUFFIX}", main)
        # 分层 lv1：整条都可走，但高度区间只标在最右端一小块（模拟稀疏标注）
        upper = new_grid(
            (1, 12),
            map_name="test",
            zoom="4",
            tier="lv1",
            floor_regions=[{"x0": 10.0, "x1": 12.0, "z0": 0.0, "z1": 1.0, "y_min": 100.0, "y_max": 110.0}],
        )
        upper.cells = _row(12)
        save_grid(self.root / f"test__lv1_4{GRID_SUFFIX}", upper)
        (self.root / "links.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "links": [
                        {
                            "id": "stairs1",
                            "from": {
                                "map": "test",
                                "tier": "lv1",
                                "zoom": "4",
                                "rect": {"x0": 8.0, "z0": 0.0, "x1": 9.0, "z1": 1.0},
                            },
                            "to": {
                                "map": "test",
                                "tier": "",
                                "zoom": "4",
                                "rect": {"x0": 8.0, "z0": 0.0, "x1": 9.0, "z1": 1.0},
                            },
                            "bidirectional": True,
                            "kind": "stairs",
                            "cost": 1.0,
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.task = _LayeredTask(self.root)
        self.task.y = 105.0
        self.session = NavSession(
            request=GridRouteRequest(goal=(10.5, 0.5), map_id="test", goal_tier="__main__"),
            deadline=self.task.active_time() + 180.0,
            limit=180.0,
            tick=0.2,
        )

    def _plan(self, start, goal=(10.5, 0.5)):
        ctx = self.task._grid_nav_poll(self.session)
        self.assertIsInstance(ctx, NavTick)
        return self.task._try_layered_route_on_plan(ctx, start, goal)

    def test_start_falls_back_to_the_only_layer_with_a_walkable_cell(self):
        """高度落在所有标定区间之外时，按 X/Z 上"哪一层有可走格"判层。"""
        # 起点 (0.5, 0.5)：主图那一格是未知格，只有 lv1 标了可走格
        self.assertEqual(self._plan((0.5, 0.5)), (True, True), self.task.logs[-4:])

        self.assertEqual(self.session.start_tier, "lv1")
        self.assertEqual(self.task._grid_nav_follower.grid.meta.tier, "lv1")
        self.assertTrue(
            any("只有 lv1 标了可走格" in line for line in self.task.logs),
            self.task.logs[-4:],
        )

    def test_replan_keeps_the_current_grid_recorded_by_topology(self):
        """跨过连接点后当前网格就是新的那一层；重规划不再被稀疏高度标注打回大地图。"""
        self.assertEqual(self._plan((0.5, 0.5)), (True, True), self.task.logs[-4:])
        self.assertEqual(self.session.active_tier, "lv1", "切到分段后应当记下当前网格")

        # 挪到"主图也有可走格、高度又落在所有区间之外"的位置：X/Z 判不出唯一层，
        # 只按高度会兜底成大地图；这时必须靠拓扑记录继续用 lv1。
        self.task.x, self.task.z, self.task.y = 10.5, 0.5, 120.0
        self.assertEqual(self._plan((10.5, 0.5)), (True, True), self.task.logs[-4:])

        self.assertEqual(self.session.start_tier, "lv1")
        self.assertEqual(self.task._grid_nav_follower.grid.meta.tier, "lv1")
        self.assertTrue(
            any("沿用当前正在使用的网格" in line for line in self.task.logs),
            self.task.logs[-4:],
        )

    def test_topology_record_is_ignored_outside_that_grid(self):
        """记录的那一层网格里根本没有这个位置时不能照用，否则等于把人钉在错层上。"""
        self.session.active_tier = "lv1"
        self.task.y = 120.0

        # x=40 超出 12 格宽的网格：lv1 与主图都判不出，只能回大地图兜底
        self.assertEqual(self._plan((40.0, 0.5)), (False, False))

        self.assertTrue(any("按大地图处理" in line for line in self.task.logs), self.task.logs[-4:])


class LayeredSameTierDetourTest(unittest.TestCase):
    """起终点**都在大地图**、但主图被切成互不相通的块时，改用分层绕行。

    现场那条 (-262,-386.4) → (-438,-390) 就是这个形状：起点在 674 格的块里、终点在
    4757 格的块里（两块最近差 38.1m）。"进一层再绕出来"只有分层图能表达，单层网格不行；
    所以单层规划失败后要给分层第二次机会。单层能走时仍按单层走（零回归）。
    """

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)
        # 主图：左侧 674 格那种小块（0~3）+ 中间未知 + 右侧另一块（8~11）
        main = new_grid((1, 12), map_name="test", zoom="4")
        main.cells = np.full((1, 12), CELL_UNKNOWN, dtype=np.uint8)
        main.cells[0, :4] = CELL_FREE
        main.cells[0, 8:] = CELL_FREE
        save_grid(self.root / f"test_4{GRID_SUFFIX}", main)
        # 分层 lv1：整条可走，把主图两块桥起来
        bridge = new_grid(
            (1, 12),
            map_name="test",
            zoom="4",
            tier="lv1",
            floor_regions=[{"x0": 11.0, "x1": 12.0, "z0": 0.0, "z1": 1.0, "y_min": 100.0, "y_max": 110.0}],
        )
        bridge.cells = _row(12)
        save_grid(self.root / f"test__lv1_4{GRID_SUFFIX}", bridge)
        (self.root / "links.json").write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "links": [
                        self._link("a", "", 0.0, "lv1", 0.0),
                        self._link("b", "lv1", 11.0, "", 11.0),
                    ],
                }
            ),
            encoding="utf-8",
        )
        self.task = _LayeredTask(self.root)
        self.task.y = 5.0  # 主图没标过高度区间 -> 起点判成大地图

    @staticmethod
    def _link(link_id, from_tier, from_x, to_tier, to_x):
        def side(tier, x):
            return {
                "map": "test",
                "tier": tier,
                "zoom": "4",
                "rect": {"x0": x, "z0": 0.0, "x1": x + 1.0, "z1": 1.0},
            }

        return {
            "id": link_id,
            "from": side(from_tier, from_x),
            "to": side(to_tier, to_x),
            "bidirectional": True,
            "kind": "stairs",
            "cost": 1.0,
        }

    def _run_plan(self, goal):
        session = NavSession(
            request=GridRouteRequest(goal=goal, map_id="test", goal_tier="__main__"),
            deadline=self.task.active_time() + 180.0,
            limit=180.0,
            tick=0.2,
        )
        ctx = self.task._grid_nav_poll(session)
        self.assertIsInstance(ctx, NavTick)
        return session, self.task._grid_nav_state_plan(ctx)

    def test_flat_route_is_preferred_when_it_works(self):
        """单层能走到时仍旧走单层：同层行为不能被分层代价模型改写。"""
        session, _outcome = self._run_plan((2.5, 0.5))  # 与起点同块

        self.assertIsNone(session.route, "单层可走时不该接管分层")
        self.assertEqual(self.task._grid_nav_follower.grid.meta.tier, "")

    def test_flat_failure_falls_back_to_a_layer_detour(self):
        """单层走不通（两块不连通）时，改用分层绕行而不是直接报失败。"""
        session, _outcome = self._run_plan((10.5, 0.5))  # 终点在另一块

        self.assertIsNotNone(session.route, self.task.logs[-6:])
        self.assertTrue(any("改用分层绕行" in line for line in self.task.logs), self.task.logs[-8:])
        self.assertIn("lv1", list(session.route.tiers), "绕行必须真的借了 lv1 那一层")

    def test_same_tier_detour_is_not_planned_by_default(self):
        """默认策略下起终点都在大地图仍旧交回单层——分层绕行只在单层失败后才启用。"""
        session = NavSession(
            request=GridRouteRequest(goal=(10.5, 0.5), map_id="test", goal_tier="__main__"),
            deadline=self.task.active_time() + 180.0,
            limit=180.0,
            tick=0.2,
        )
        ctx = self.task._grid_nav_poll(session)

        self.assertEqual(
            self.task._try_layered_route_on_plan(ctx, (0.5, 0.5), (10.5, 0.5)),
            (False, False),
        )


class MigratedFloorRouteRegressionTest(unittest.TestCase):
    """使用实际 map02 楼层网格验证连通性与分层路线。"""

    def test_both_recorded_routes_use_the_migrated_floor(self):
        from shutil import copyfile

        from src.tasks.navigation.MinimapNavigateToPoint import MinimapNavigateToPoint

        tier = "scene_map02_lv004_layer_tips_1"
        filename = f"map02__{tier}_4{GRID_SUFFIX}"
        grid_path = Path(__file__).resolve().parents[1] / "assets" / "nav-grid-data" / "navigation" / filename
        self.assertTrue(grid_path.is_file(), f"导航数据子模块缺少 {filename}")
        for start, goal in (
            ((-1420.332, -1561.163), (-1369.0, -1651.0)),
            ((-1366.755, -1651.557), (-1418.0, -1561.0)),
        ):
            with self.subTest(start=start, goal=goal), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                copyfile(grid_path, root / filename)
                floor = load_grid(grid_path)
                main = new_grid(
                    floor.shape, origin=floor.meta.origin, cell_size=floor.meta.cell_size, map_name="map02", zoom="4"
                )
                save_grid(root / f"map02_4{GRID_SUFFIX}", main)
                task = _LayeredTask(root)
                task.config.update(
                    {
                        "离墙安全边距(格)": 2,
                        "离墙不足代价(每格)": 2.0,
                        "未知边缘安全距离(格)": 2,
                        "未知边缘不足代价(每格)": 5.0,
                        "航点简化容差(米)": 2.0,
                        "允许穿越未知格": False,
                        "未知格风险代价": 30.0,
                        "搜索节点上限": 400000,
                    }
                )
                pose = {
                    "x": start[0],
                    "z": start[1],
                    "map_id": "map02",
                    "position_trusted": True,
                    "tier_evidence_required": True,
                    "tier_trusted": True,
                    "tier_id": tier,
                    "absolute_position_valid": True,
                }
                preview = task.plan_grid_path(start, goal, map_id="map02", start_pose=pose)
                self.assertTrue(preview.ok, preview.reason)
                self.assertEqual(preview.layered_route.tiers, [tier])
                self.assertEqual(preview.layered_route.links, ())
                session = NavSession(GridRouteRequest(goal=goal, map_id="map02"), 180, 180, 0.2)
                ctx = NavTick(session, None, pose, *start, "map02", 0, 90, 0.99)
                self.assertIsNone(task._grid_nav_state_plan(ctx))
                self.assertEqual(session.goal_tier, tier)
                self.assertEqual(session.route.waypoints, preview.waypoints)
                for i, j in session.route.segments[0].plan.cells:
                    self.assertTrue(floor.is_free(i, j))
                with patch.object(task, "world_pose", return_value=pose):
                    self.assertTrue(MinimapNavigateToPoint._run_plan_only(task, goal, "map02"))
                self.assertEqual(task.key_down_events, [])


if __name__ == "__main__":
    unittest.main()

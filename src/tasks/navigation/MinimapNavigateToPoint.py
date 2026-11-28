"""小地图网格导航领域任务：规划并移动到目标世界坐标。"""

from __future__ import annotations

import math
import json

from qfluentwidgets import FluentIcon

from src.core.BaseEfTask import BaseEfTask
from src.core.NavConfig import (
    NAV_MAP_ID_KEY,
    NAV_PLAN_ONLY_KEY,
    NAV_WAIT_POSITION_TIMEOUT_KEY,
)
from src.icons import Icons
from src.tasks.navigation.mixin.grid_navigation_mixin import GridNavigationMixin
from src.tasks.navigation.mixin.zip_line_mixin import ZipLineMixin


class MinimapNavigateToPoint(ZipLineMixin, GridNavigationMixin, BaseEfTask):
    """用于验证网格加载、路径规划和自动移动的调试任务。"""

    requires_foreground = True  # 移动与转视角依赖前台输入

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "小地图网格导航"
        self.group_name = "工具与调试"
        self.group_icon = FluentIcon.DEVELOPER_TOOLS
        self.description = "使用二维导航网格与用户滑索规划路径，并自动控制角色走到目标世界坐标"
        self.icon = Icons.Navigation
        self.visible = self.debug

        self._init_grid_navigation_mixin()
        self.default_config = {
            "目标X": 0.0,
            "目标Z": 0.0,
            "目标楼层(可选)": "",
            "待搜索分层(可选)": "",
        }
        self.config_description = {
            "目标X": "目标世界坐标 X（米；导航网格列方向）",
            "目标Z": "目标世界坐标 Z（米；导航网格行方向）",
            "目标楼层(可选)": "留空按目标坐标自动判层；填写楼层 ID，或 __main__ 指定大地图",
            "待搜索分层(可选)": '留空搜索全部；填写 JSON，例如 {"map02":["__main__","tier_id"]}，支持多个候选层',
        }
        self.default_config_group.update(
            {
                "目标坐标": [
                    "目标X",
                    "目标Z",
                    "目标楼层(可选)",
                    "待搜索分层(可选)",
                ],
            }
        )

    def run(self):
        raw = str(self.config.get("待搜索分层(可选)", "") or "").strip()
        if not raw:
            return MinimapNavigateToPoint._run_navigation(self)
        layers = json.loads(raw)
        if not isinstance(layers, dict) or not layers or any(
            not isinstance(mid, str) or not mid or not isinstance(tiers, list) or not tiers
            or any(not isinstance(tier, str) or not tier.strip() for tier in tiers)
            for mid, tiers in layers.items()
        ):
            raise ValueError("待搜索分层必须是地图 ID 到非空楼层 ID 列表的 JSON 对象")
        service = self.ensure_runtime_position_service(force_start=True)
        if service is None:
            return False
        with service.search_layers(layers):
            return MinimapNavigateToPoint._run_navigation(self)

    def _run_navigation(self):
        if not self.in_world():
            self.log_warning("当前不在大世界画面，无法读取小地图位置与朝向", notify=True)
            return False

        goal = (
            float(self.config.get("目标X", 0.0)),
            float(self.config.get("目标Z", 0.0)),
        )
        map_id = str(self._grid_config_get(NAV_MAP_ID_KEY, "") or "").strip()
        self.log_info(f"开始网格导航: 目标=({goal[0]:.2f}, {goal[1]:.2f})", notify=True)

        if self._grid_cfg_bool(NAV_PLAN_ONLY_KEY, False):
            return self._run_plan_only(goal, map_id)

        goal_tier = str(self.config.get("目标楼层(可选)", "") or "").strip() or None
        result = self.navigate_grid_to(goal, map_id=map_id, goal_tier=goal_tier)
        if result:
            self.log_info("网格导航完成", notify=True)
        else:
            self.log_warning("网格导航失败", notify=True)
        return result

    def _run_plan_only(self, goal: tuple[float, float], map_id: str) -> bool:
        """只采样一次实时位置并输出规划结果，不发送移动输入。"""
        position_service = self.ensure_runtime_position_service(force_start=True)
        if position_service is None:
            return False
        timeout = max(
            1.0,
            self._grid_cfg_float(NAV_WAIT_POSITION_TIMEOUT_KEY, 30.0),
        )
        started = self.active_time()
        while self.active_time() - started < timeout:
            frame = self.next_frame()
            state = self.world_pose(
                frame=frame,
                max_age=0.6,
            )
            if state is None:
                self.sleep(0.2)
                continue
            x, z = state.get("x"), state.get("z")
            if x is None or z is None:
                self.sleep(0.2)
                continue
            if not state.get("position_trusted", True):
                self.sleep(0.2)
                continue
            if state.get("tier_evidence_required") and (not state.get("tier_trusted") or state.get("tier_id") is None):
                self.sleep(0.2)
                continue

            actual_map = str(state.get("map_id") or map_id or "")
            result = self.plan_grid_path(
                (float(x), float(z)),
                goal,
                map_id=actual_map,
                start_pose=state,
                goal_tier=str(self.config.get("目标楼层(可选)", "") or "").strip() or None,
            )
            if not result.ok:
                self._log_grid_plan_failure(result)
                return False

            endpoint = goal if result.layered_route is not None or not result.waypoints else result.waypoints[-1]
            distance = math.hypot(endpoint[0] - x, endpoint[1] - z)
            self.log_info(
                f"规划完成：当前位置=({x:.2f}, {z:.2f})，"
                f"目标=({endpoint[0]:.2f}, {endpoint[1]:.2f})，"
                f"直线距离={distance:.2f}m",
                notify=True,
            )
            return True

        self.log_warning(f"等待定位超过 {timeout:.1f}s，无法规划", notify=True)
        return False

    def on_destroy(self):
        try:
            self._set_grid_walking(False)
        finally:
            parent = getattr(super(), "on_destroy", None)
            if callable(parent):
                parent()

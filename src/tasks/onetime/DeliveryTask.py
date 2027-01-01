import math
import shutil
import webbrowser
from enum import Enum, auto
from pathlib import Path
from typing import ClassVar

from ok import TaskDisabledException
from qfluentwidgets import FluentIcon

from src.core.config_migration import _NO_MIGRATION
from src.core.paths import config_path
from src.core.sequence_parser import parse_int_sequence
from src.data.delivery_area import (
    DEFAULT_DELIVERY_AREA,
    DELIVERY_AREA_CONFIG,
    DELIVERY_TARGET_TICKET_NUM_OPTIONS,
)
from src.data.delivery_area_service import (
    extract_delivery_location,
    get_accept_feature_labels,
    get_delivery_location_coordinate,
    get_delivery_locations,
    get_delivery_target_coordinate,
    get_delivery_target_ocr_pattern,
    get_delivery_targets,
    get_full_cycle_targets,
)
from src.data.FeatureList import FeatureList as fL
from src.data.navigation_contexts import DELIVERY_DISPATCH_BOARD, DELIVERY_TRANSFER_BOARD
from src.icons import Icons
from src.nav.route_follower import bearing_to_point
from src.tasks.account.account_mixin import AccountMixin
from src.tasks.mixin.delivery_learning import delivery_learning_kwargs
from src.tasks.navigation.mixin.grid_navigation_mixin import GridNavigationMixin
from src.tasks.navigation.mixin.map_mixin import MapMixin
from src.tasks.navigation.mixin.zip_line_mixin import ZipLineMixin


def _legacy_delivery_run_mode(config, new_key):
    if config.get(new_key) in {"正常送货", "仅接取", "仅送货"}:
        return _NO_MIGRATION
    if config.get("仅接取") is True:
        return "仅接取"
    if config.get("仅送货") is True:
        return "仅送货"
    if "仅接取" in config or "仅送货" in config:
        return "正常送货"
    return _NO_MIGRATION


secondary_objective_direction_dot = [
    fL.secondary_objective_direction_dot,
    fL.secondary_objective_direction_dot_light,
    fL.secondary_objective_direction_dot_light_two,
    fL.secondary_objective_direction_dot_light_three,
    fL.secondary_objective_direction_dot_light_fourth,
]

DELIVERY_APPROACH_DISTANCE_M = 5.0
DELIVERY_APPROACH_STOP_DISTANCE_M = 0.6
DELIVERY_APPROACH_TIMEOUT_S = 10.0
DELIVERY_APPROACH_STEP_S = 0.18


class DeliveryNavigationMode(Enum):
    """取货和送达阶段的到达方式。"""

    LEGACY = auto()
    GRID = auto()


class DeliveryPhase(Enum):
    """网格导航送货状态机的阶段。"""

    NAVIGATE_TO_PICKUP = auto()
    PICKUP = auto()
    RECOGNIZE_DESTINATION = auto()
    NAVIGATE_TO_DESTINATION = auto()
    SUBMIT = auto()
    DONE = auto()
    FAILED = auto()


class DeliveryTask(AccountMixin, ZipLineMixin, GridNavigationMixin, MapMixin):
    """运输委托自动化任务类 - 处理游戏中的送货操作"""

    # 配置键名常量
    CFG_TARGET_TICKET_NUM = "目标券数"
    CFG_TEST_TARGET = "选择测试对象"
    CFG_RUN_MODE = "运行模式"
    CFG_ARRIVAL_MODE = "到达方式"
    CFG_ONLY_ACCEPT = "仅接取"
    CFG_ONLY_DELIVER = "仅送货"
    CFG_TUTORIAL = "教程"
    CFG_DELIVERY_AREA = "地区切换"
    CFG_TO_DELIVERY_POINT = "通向武陵城送货点"
    CFG_FULL_CYCLE_LOCATION = "完整循环测试区域"
    TUTORIAL_LINK = "https://www.bilibili.com/video/BV1LLc7zFEF9"
    TUTORIAL_TIPS = "游戏内开启全屏模式时请确保游戏内分辨率与你的屏幕分辨率一致"

    # 滑索配置键迁移：旧键 → 新键
    config_key_migrations: ClassVar[dict[str, str]] = {
        "通向送货点": "通向武陵城送货点",
        "通向送货点试验园区": "通向试验园区送货点",
    }
    config_value_migrations: ClassVar[dict[str, object]] = {
        CFG_RUN_MODE: _legacy_delivery_run_mode,
    }

    account_config_blacklist: ClassVar[set[str]] = {
        CFG_TEST_TARGET,
        CFG_RUN_MODE,
        CFG_ONLY_ACCEPT,
        CFG_ONLY_DELIVER,
        CFG_FULL_CYCLE_LOCATION,
        "发生异常时终止游戏",
        "Exit After Task",
    }

    # 配置值常量
    TEST_NONE = "无"
    TEST_FULL_CYCLE = "完整循环测试"
    RUN_NORMAL = "正常送货"
    RUN_ONLY_ACCEPT = "仅接取"
    RUN_ONLY_DELIVER = "仅送货"
    ARRIVAL_MODE_LEGACY = "仅滑索"
    ARRIVAL_MODE_GRID = "网格导航"

    def _configure_delivery_area(self, area_name: str):
        if area_name not in DELIVERY_AREA_CONFIG:
            area_name = DEFAULT_DELIVERY_AREA
        self.delivery_area = area_name
        self.full_cycle_locations = get_delivery_locations(self.delivery_area)
        self.ends = get_delivery_targets(self.delivery_area)
        self.to_delivery_point_config_keys = list(
            dict.fromkeys(
                [self._to_delivery_point_config_key(location_name) for location_name in self.full_cycle_locations]
            )
        )

    def _stop_position_service_for_transfer(self) -> bool:
        """传送前停掉定位服务，避免把场景切换误判成里程计位移。"""

        stopper = getattr(self, "stop_runtime_position_service", None)
        if not callable(stopper):
            return False
        try:
            return bool(stopper())
        except Exception as exc:
            if hasattr(self, "logger"):
                self.log_warning(f"传送前停止定位服务失败，继续原传送流程: {exc}")
            return False

    def _start_position_service_after_transfer(self) -> None:
        """传送到达后重建定位器，并等待稳定 WS 建立新场景锚点。"""

        starter = getattr(self, "start_runtime_position_service", None)
        if not callable(starter):
            return
        if not starter(wait_stable=True):
            self.log_warning("传送后定位服务未能用稳定 WS 重新锚定，网格导航将继续等待")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._init_grid_navigation_mixin()
        self._delivery_approach_walk_mode = False
        self._delivery_target_coordinate = None
        self.default_config.update({"_enabled": True})
        self.name = "自动送货"
        self.icon = Icons.Deliver
        self.group_name = "运输委托"
        self.description = "根据地区配置自动送货，教程视频 BV1LLc7zFEF9"

        self._configure_delivery_area(DEFAULT_DELIVERY_AREA)
        self.support_schedule_task = True
        self.support_multi_account = True
        self.config_description.update(
            {
                self.CFG_DELIVERY_AREA: "通过下拉框切换送货地区配置",
                self.CFG_TEST_TARGET: "默认是无，表示按「运行模式」执行任务\n也可以选择特定的滑索分叉序列来测试滑索功能\n选择完整循环测试则会依次测试每个送货目标的完整流程\n(需要锁定次要任务在送货任务上或附近)",
                self.CFG_RUN_MODE: "正常送货会接取并完成委托；仅接取只抢单；仅送货从游戏当前已接取的运送委托继续。",
                self.CFG_ARRIVAL_MODE: (
                    "选择取货和送达阶段的到达方式。\n"
                    "仅滑索：使用原有滑索距离序列和蓝色标记搜索。\n"
                    "网格导航：按取货点/终点坐标调用小地图网格导航，自动组合滑索和寻路。"
                ),
                self.CFG_TARGET_TICKET_NUM: "目标券数优先级序列，用逗号分隔多个券数。按列表中顺序优先抢前面的券数。\n默认：119000。可选：73100、79800、119000、159000、163000",
                self.CFG_FULL_CYCLE_LOCATION: "仅在“完整循环测试”时生效，用于限定测试的小区域（当前地区可选地点）",
                self.CFG_TUTORIAL: self.TUTORIAL_TIPS,
                "发生异常时终止游戏": "勾选这个选项：如果「完成后退出」被选定，那么抛出异常也会退出游戏和App。",
            }
        )
        self.default_config.update(
            {
                self.CFG_TARGET_TICKET_NUM: ["119000"],
                self.CFG_DELIVERY_AREA: self.delivery_area,
                self.CFG_RUN_MODE: self.RUN_NORMAL,
                self.CFG_ARRIVAL_MODE: self.ARRIVAL_MODE_LEGACY,
                self.CFG_TEST_TARGET: self.TEST_NONE,
                self.CFG_FULL_CYCLE_LOCATION: self.full_cycle_locations[0],
                "发生异常时终止游戏": False,
            }
        )
        self.config_type[self.CFG_TUTORIAL] = {
            "type": "button",
            "text": "打开教程",
            "icon": FluentIcon.LINK,
            "callback": self.open_tutorial_link,
        }
        self.config_type[self.CFG_TEST_TARGET] = {
            "type": "drop_down",
            "options": [
                self.TEST_NONE,
                *self.to_delivery_point_config_keys,
                *self.ends,
                self.TEST_FULL_CYCLE,
            ],
            "sub_configs": {
                self.TEST_NONE: [self.CFG_RUN_MODE],
                self.TEST_FULL_CYCLE: [self.CFG_FULL_CYCLE_LOCATION],
            },
        }
        self.config_type[self.CFG_RUN_MODE] = {
            "type": "drop_down",
            "options": [self.RUN_NORMAL, self.RUN_ONLY_ACCEPT, self.RUN_ONLY_DELIVER],
        }
        self.config_type[self.CFG_ARRIVAL_MODE] = {
            "type": "drop_down",
            "options": [self.ARRIVAL_MODE_LEGACY, self.ARRIVAL_MODE_GRID],
        }
        self.config_type[self.CFG_DELIVERY_AREA] = {
            "type": "drop_down",
            "options": list(DELIVERY_AREA_CONFIG.keys()),
        }
        self.config_type[self.CFG_TARGET_TICKET_NUM] = {
            "options_available": DELIVERY_TARGET_TICKET_NUM_OPTIONS,
            "allow_duplication": False,
        }
        self.config_type[self.CFG_FULL_CYCLE_LOCATION] = {
            "type": "drop_down",
            "options": self.full_cycle_locations,
        }
        self._accepted_delivery_location = None
        self._last_refresh_ts = 0
        self.try_time = 0
        self._delivery_stage = "未开始"
        self._delivery_failure_recorded = False
        self._delivery_cargo_in_transit = False
        self._delivery_failure_requires_abort = False
        self.add_exit_after_config()
        self.validate_unique_sub_config_parents()

    def load_config(self):
        """首次迁移运行模式前备份独立自动送货配置，保留旧布尔值供回滚。"""
        if type(self) is DeliveryTask:
            config_file = Path(config_path("DeliveryTask.json"))
            backup_file = Path(config_path("delivery_run_mode_migration_backup", "DeliveryTask.json"))
            if config_file.is_file() and not backup_file.exists():
                backup_file.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(config_file, backup_file)
        super().load_config()

    def open_tutorial_link(self, *_):
        webbrowser.open(self.TUTORIAL_LINK)

    def _set_delivery_stage(self, stage: str) -> None:
        self._delivery_stage = str(stage)
        self.info_set("自动送货阶段", self._delivery_stage)

    def _delivery_fail(self, message: str) -> bool:
        if getattr(self, "_delivery_failure_recorded", False):
            return False
        self._delivery_failure_recorded = True
        self._delivery_failure_requires_abort = bool(self._delivery_cargo_in_transit)
        detail = f"自动送货失败 | 阶段={self._delivery_stage} | {message}"
        self.log_info(detail, notify=True)
        self.mark_task_failure(detail)
        return False

    def daily_failure_is_fatal(self) -> bool:
        """只有携货状态下发生的失败才应终止当前账号后续日常任务。"""
        return bool(self._delivery_failure_requires_abort)

    def _confirm_delivery_success(self, evidence: str) -> bool:
        """记录送达成功证据，并立即解除携货 fatal 状态。"""
        self._delivery_cargo_in_transit = False
        self._delivery_failure_requires_abort = False
        self.log_info(f"已确认送达成功：{evidence}")
        return True

    def _to_delivery_point_config_key(self, location_name: str | None) -> str:
        if location_name is None:
            return self.CFG_TO_DELIVERY_POINT
        default_location = self.full_cycle_locations[0] if self.full_cycle_locations else None
        if location_name == default_location:
            return self.CFG_TO_DELIVERY_POINT
        return f"通向{location_name}送货点"

    def _resolve_to_delivery_point_config_key(self) -> str | None:
        location_name = self._accepted_delivery_location
        if not location_name:
            self.log_info("未缓存委托地点，无法选择对应的送货点滑索配置")
            return None

        location_key = self._to_delivery_point_config_key(location_name)
        if self.get_zip_line_config_value(location_key):
            return location_key

        self.log_info(f"委托地点({location_name})未配置送货点滑索参数: {location_key}")
        return None

    def _find_accept_order_results(self, target_nums, box):
        has_configured_feature = False
        for target_num in target_nums:
            labels = get_accept_feature_labels(self.delivery_area, str(target_num))
            if labels:
                has_configured_feature = True
            for feature_name in labels:
                results = self.find_feature(
                    feature=feature_name,
                    box=box,
                    threshold=0.98,
                )
                if results:
                    return results, has_configured_feature
        return [], has_configured_feature

    def accept_order(self):
        """接取运输委托的主流程

        Returns:
            bool: 成功返回True，失败返回False
        """
        self.try_time = 0
        self.ensure_main(time_out=120)
        self.log_info("前置操作：按Y，点击‘仓储节点’，点击‘运送委托列表’")
        self.to_model_area(self.config.get(self.CFG_DELIVERY_AREA), "仓储节点")
        delivery_box = self.wait_ocr(match=self.lang.DeliveryTask.k_ae8fb114, time_out=5)
        if delivery_box:
            self.click(delivery_box[0])
            if not self.switch_to_area_delivery_list(self.delivery_area):  # 切换失败时不在错误地区刷新
                return False  # 结束本次接单
        else:
            self.log_info("未找到‘运送委托列表’，退出")
            return False
        self.wait_ui_stable(refresh_interval=1)
        self.active_and_send_mouse_delta(0, self.height // 2 - 20, activate=False)
        start_time = self.active_time()
        while True:
            if self.active_time() - start_time > 600:
                self.log_info("接单尝试时间过长，退出")
                return False
            target_nums = parse_int_sequence(self.config.get(self.CFG_TARGET_TICKET_NUM, ["119000"]))
            box = self.box_of_screen(0.654, 0.230, 0.699, 0.900)
            results, has_configured_feature = self._find_accept_order_results(target_nums, box)
            if not has_configured_feature:
                self.log_info(f"当前地区({self.delivery_area})未配置目标券数({target_nums})对应接单特征")
                return False
            if results:
                for result in results:
                    self.click(
                        (result.x + result.width) / self.width + (0.873 - 0.691),
                        (result.y + result.height) / self.height,
                        down_time=0.1,
                    )
                    self.log_info("疑似已经接取委托")
                    self.try_time += 1
                    if self.try_time > 5:
                        self.log_info("尝试次数过多，退出")
                        return False
                    accepted_successfully = self.wait_click_feature(
                        feature=fL.get_exchange_ticket,
                        time_out=3,
                        raise_if_not_found=False,
                    ) or (self.wait_feature(feature=fL.one_task_to_map))
                    if accepted_successfully:
                        self.log_info("接取成功")
                        return True
                    else:
                        self.log_info("接取失败，可能委托被抢了，继续寻找")
            self.log_info("未找到符合条件(金额+类型)的委托，准备刷新重试")
            refresh_btn_start = self.active_time()
            while True:
                if last_refresh_box := self.wait_feature(
                    feature=fL.refresh_order_list, vertical_variance=0.05, horizontal_variance=0.02
                ):
                    now = self.active_time()
                    last = getattr(self, "_last_refresh_ts", 0.0)
                    wait = max(0.0, 5.4 - (now - last))
                    if wait > 0:
                        self.sleep(wait)
                    self.click(last_refresh_box)
                    self._last_refresh_ts = self.active_time()
                    self.wait_ui_stable(
                        refresh_interval=1
                    )  # 刷新后界面稳定的时间可能会比平常长一些，尤其是网络较慢的时候
                    break
                if self.active_time() - refresh_btn_start > 10:
                    self.log_info("长时间未定位到刷新按钮，无法刷新，结束任务")
                    return False
                self.log_info("警告: 尚未定位到刷新按钮位置，无法刷新，重试...")
                self.sleep(1.0)

    def to_storage_point_and_back_zip_line(self, only_zip_line=False):
        """从仓储点出发，乘坐滑索到送货点

        Args:
            only_zip_line: True时仅乘坐出发滑索，False时乘至仓储点

        Returns:
            bool: 成功返回True，失败返回False
        """
        result = self._find_zip_line_board_button(
            total_time_out=120
        )  # 主界面确认 + 找登滑索架按钮（含踱步兜底），总超时沿用 120s
        if result:
            if self.wait_ocr(match=self.lang.DeliveryTask.k_96b876e3, box=self.box.top_left, time_out=2, log=True):
                self.press_key("tab")
                self.wait_until(
                    lambda: (
                        not self.ocr(
                            match=self.lang.DeliveryTask.k_96b876e3,
                            box=self.box.top_left,
                        )
                    ),
                    time_out=2,
                    raise_if_not_found=False,
                )
            self.click_with_alt(result, after_sleep=2)  # result 已是单个按钮 Box（踱步搜索返回值）
            to_delivery_point_key = self._resolve_to_delivery_point_config_key()
            if not to_delivery_point_key:
                return False
            zip_line_list = parse_int_sequence(self.get_zip_line_config_value(to_delivery_point_key))
            if not zip_line_list:
                self.log_info(f"送货点滑索配置为空: {to_delivery_point_key}")
                return False
            self.zip_line_list_go(
                zip_line_list,
                need_scroll=self.zip_line_scroll_enabled(),
                target=None if only_zip_line else (secondary_objective_direction_dot, "feature"),
                need_v=not only_zip_line,
                stay_on_zip_line=only_zip_line,
                **delivery_learning_kwargs(
                    self,
                    to_delivery_point_key,
                    DELIVERY_TRANSFER_BOARD,
                    phase=None if only_zip_line else "pickup_initial",
                    distances=zip_line_list,
                ),
            )  # 需要在配置里指定出发点的滑索距离,这里默认是36m的滑索
            if only_zip_line:
                return True
            return self._legacy_pickup_search()
        return False

    def to_end_and_submit(self, end_pattern, end_target_box=None):
        """从仓储点出发到目标点并提交委托，并以正向证据确认送达。

        Args:
            end_pattern: 目标点的正则匹配模式
            end_target_box: 取货后识别到的目标文本框；送达确认时复用它判断目标是否消失
        """
        end_pattern = self._resolve_delivery_submit_pattern(end_pattern)
        self.align_ocr_or_find_target_to_center(
            ocr_match_or_feature_name_list=secondary_objective_direction_dot,
            threshold=0.8,
            only_x=True,
            ocr=False,
            raise_if_fail=False,
        )
        self.send_key(
            "v", after_sleep=0.5
        )  # 确认使用send_key：v为追踪键，在导航循环中用于重置视野，属于高频重复操作避免经过KeyConfigManager
        if not self.navigate_until_target(
            target=end_pattern,
            target_is_ocr=True,
            nav=secondary_objective_direction_dot,
            box=self.box_of_screen(0.676, 0.576, 0.752, 0.746),
            need_v=True,
        ):
            return self._delivery_fail("未能导航到交付目标")

        if not self.wait_click_ocr(
            match=end_pattern,
            box=self.box.bottom_right,
            settle_time=1,
            time_out=2,
            log=True,
            alt=True,
        ):
            return self._delivery_fail("到达目标附近后未找到交付交互")

        if not self.skip_dialog(time_out=5):
            return self._delivery_fail("交付后的对话流程未正常结束")

        return self._confirm_delivery_submit_evidence(end_pattern, end_target_box)

    def _confirm_delivery_submit_evidence(self, end_pattern, end_target_box=None) -> bool:
        """提交后按正向证据确认送达；证据不足时记为失败。

        ``end_target_box`` 是取货后识别到的目标文本框：拿不到正向证据时用它判断目标是否
        已经消失。缺框又没有任何正向证据一律判失败——**点过提交按钮不等于送达成功**，
        忽略这一点会让状态机进入 DONE 并继续下一单。
        """
        if self.wait_feature(
            feature=fL.delivery_success_check,
            time_out=1,
            threshold=0.8,
            raise_if_not_found=False,
        ):
            self.ensure_main()
            return self._confirm_delivery_success("检测到送达成功对勾")

        if self.wait_click_feature(
            feature=fL.reward_ok,
            time_out=1.5,
            threshold=0.8,
            raise_if_not_found=False,
        ):
            self.ensure_main()
            return self._confirm_delivery_success("已点击交付奖励确认")

        self.ensure_main()
        if self.wait_feature(
            feature=fL.delivery_success_check,
            time_out=0.5,
            threshold=0.8,
            raise_if_not_found=False,
        ):
            return self._confirm_delivery_success("返回主界面后检测到送达成功对勾")

        if end_target_box is None:
            return self._delivery_fail("提交后未捕获送达成功证据，且缺少原送货目标识别框")

        target_disappear_start = self.active_time()
        while self.active_time() - target_disappear_start <= 5:
            if not self.ocr(match=end_pattern, box=end_target_box, frame=self.next_frame()):
                return self._confirm_delivery_success("原送货目标已从识别框消失")
            self.sleep(0.1)
        return self._delivery_fail("提交后原送货目标在原识别框内持续存在，无法确认送达成功")

    def _arrival_mode(self) -> DeliveryNavigationMode:
        value = str(
            self.config.get(
                self.CFG_ARRIVAL_MODE,
                self.ARRIVAL_MODE_LEGACY,
            )
            or ""
        ).strip()
        return DeliveryNavigationMode.GRID if value == self.ARRIVAL_MODE_GRID else DeliveryNavigationMode.LEGACY

    def _delivery_end_patterns(self) -> dict:
        return {get_delivery_target_ocr_pattern(self.delivery_area, end, self.lang): end for end in self.ends}

    def _navigate_delivery_coordinate(self, coordinate, label: str, stop_distance: float | None = None) -> bool:
        if coordinate is None:
            self.log_warning(f"缺少{label}坐标，无法使用网格导航")
            return False
        # 目标的高度（y）决定它在地图的哪一层，分层导航需要它；早先这里把 y 丢掉了。
        goal = (float(coordinate[0]), float(coordinate[2]))
        goal_y = float(coordinate[1]) if len(coordinate) > 2 and coordinate[1] is not None else None
        self.log_info(
            f"网格导航前往{label}: ({goal[0]:.2f}, {goal[1]:.2f})"
            + (f"，高度={goal_y:.1f}" if goal_y is not None else "")
        )
        if not self.navigate_grid_to(goal, stop_distance=stop_distance, goal_y=goal_y):
            self.log_warning(f"网格导航未能到达{label}")
            return False
        return True

    def _legacy_pickup_search(self) -> bool:
        """保留原蓝色标记对齐和前向搜索逻辑，作为取货直判失败后的回退。"""
        self.align_ocr_or_find_target_to_center(
            ocr_match_or_feature_name_list=secondary_objective_direction_dot,
            threshold=0.8,
            only_x=True,
            ocr=False,
            raise_if_fail=False,
        )
        self.send_key(
            "v", after_sleep=0.5
        )  # 确认使用send_key：v为追踪键，在导航循环中用于重置视野，属于高频重复操作避免经过KeyConfigManager
        if not self.navigate_until_target(
            target=fL.receive_good,
            target_is_ocr=False,
            target_vertical_variance=0.06,
        ):
            self.log_info("未能到达送货点，取货失败")
            return False
        if not self.wait_click_feature(feature=fL.receive_good, time_out=10, raise_if_not_found=False, alt=True):
            self.log_info("未能识别到取货界面，取货失败")
            return False
        self.strafe_search(
            lambda: self.wait_ocr(
                match=self.lang.DeliveryTask.k_b0e3a2da,
                box=self.box.bottom_right,
                time_out=2,
                log=True,
            ),
            keys=("s",),
            duration=0.5,
            passes=None,
        )
        return True

    def _pickup_receive_good_with_fallback(self) -> bool:
        direct = self.find_feature(
            feature=fL.receive_good,
            threshold=0.7,
            vertical_variance=0.06,
        )
        if direct:
            result = direct[0] if isinstance(direct, list) else direct
            self.click_with_alt(result, after_sleep=2)
            self.log_info("已直接点击取货")
            return True
        self.log_info("未直接找到取货模板，回退原取货搜索")
        return self._legacy_pickup_search()

    def _recognize_delivery_end(self, ends_pattern_dict: dict):
        results = self.wait_ocr(
            match=list(ends_pattern_dict.keys()),
            box=self.box.left,
            time_out=10,
            log=True,
        )
        if not results:
            self.log_warning("未识别到送货目标")
            return None, None
        for result in results:
            for pattern, end in ends_pattern_dict.items():
                if pattern.search(result.name):
                    return end, pattern
        self.log_warning("左侧目标文本未匹配配置的送货终点")
        return None, None

    def _enter_delivery_approach_walk_mode(self) -> None:
        """交货点附近只切换一次步行模式。"""
        if self._delivery_approach_walk_mode:
            return
        self.press_key("ctrl", after_sleep=0.05)
        self._delivery_approach_walk_mode = True
        self.log_info("距送货点约 5m，切换步行模式接近并搜索交货按钮")

    def _restore_delivery_approach_run_mode(self) -> None:
        """交货接近结束后恢复奔跑模式。"""
        if not self._delivery_approach_walk_mode:
            return
        self.press_key("ctrl", after_sleep=0.01)
        self._delivery_approach_walk_mode = False
        self.log_info("送货接近结束，恢复奔跑模式")

    def _find_delivery_submit_candidate(self, submit_pattern, frame=None):
        frame = self.next_frame() if frame is None else frame
        results = self.ocr(
            match=submit_pattern,
            box=self.box.bottom_right,
            frame=frame,
            log=False,
        )
        return results[0] if results else None

    def _click_delivery_submit(self, candidate, end_pattern, end_target_box=None) -> bool:
        """点击提交按钮，并复用旧的送达证据确认；没有证据就不算成功。"""
        self._set_grid_walking(False)
        self._restore_delivery_approach_run_mode()
        self.click_with_alt(candidate, after_sleep=2)
        if not self.skip_dialog(time_out=5):
            return self._delivery_fail("交付后的对话流程未正常结束")
        return self._confirm_delivery_submit_evidence(end_pattern, end_target_box)

    def _try_click_delivery_submit(self, submit_pattern, frame=None, end_target_box=None) -> bool | None:
        """找到提交按钮就点一次并返回送达确认结果；没找到按钮返回 ``None``。

        ``None`` 与 ``False`` 必须分开：``None`` 是"这里没有按钮，换别的方式找"，
        ``False`` 是"按钮点了但没拿到送达证据"，后者不能再去点第二次。
        """
        candidate = self._find_delivery_submit_candidate(submit_pattern, frame=frame)
        if candidate is None:
            return None
        return self._click_delivery_submit(candidate, submit_pattern, end_target_box)

    def _approach_delivery_destination_for_submit(self, submit_pattern, end_target_box=None) -> bool | None:
        """从终点前几米开始步行接近，并在移动中搜索交货按钮。

        返回 ``None`` 表示整个接近过程都没找到提交按钮（调用方可以走旧回退），
        找到后就由送达确认的结果说了算。
        """
        coordinate = getattr(self, "_delivery_target_coordinate", None)
        if coordinate is None:
            return None
        goal = (float(coordinate[0]), float(coordinate[2]))
        self._enter_delivery_approach_walk_mode()
        started = self.active_time()
        try:
            while self.active_time() - started < DELIVERY_APPROACH_TIMEOUT_S:
                frame = self.next_frame()
                outcome = self._try_click_delivery_submit(
                    submit_pattern,
                    frame=frame,
                    end_target_box=end_target_box,
                )
                if outcome is not None:
                    return outcome
                state = self.world_pose(frame=frame, max_age=1.0)
                if state is None or not state.get("position_trusted", True):
                    self._set_grid_walking(False)
                    self.sleep(DELIVERY_APPROACH_STEP_S)
                    continue
                x, z = state.get("x"), state.get("z")
                if x is None or z is None:
                    self._set_grid_walking(False)
                    self.sleep(DELIVERY_APPROACH_STEP_S)
                    continue
                distance = math.hypot(float(x) - goal[0], float(z) - goal[1])
                if distance > DELIVERY_APPROACH_STOP_DISTANCE_M:
                    target_bearing = bearing_to_point(
                        float(x),
                        float(z),
                        goal[0],
                        goal[1],
                    )
                    result = self.pose_aim_view_to_bearing(
                        target_bearing,
                        tolerance=self._grid_turn_tolerance(),
                        max_rounds=1,
                        min_score=self._grid_heading_min_score(),
                        verify_heading=False,
                    )
                    if result.get("ok"):
                        self._set_grid_walking(True)
                        self.sleep(
                            min(
                                DELIVERY_APPROACH_STEP_S,
                                max(0.05, distance / 4.0),
                            )
                        )
                        self._set_grid_walking(False)
                    else:
                        self._set_grid_walking(False)
                        self.log_warning(
                            f"向送货点调整视角失败：目标={target_bearing:.1f}°，实测={result.get('heading')}"
                        )
                else:
                    self._set_grid_walking(False)
                    self.sleep(DELIVERY_APPROACH_STEP_S)
            self.log_warning("接近送货点时未搜索到交货按钮")
            return None
        finally:
            self._set_grid_walking(False)
            if self._delivery_approach_walk_mode:
                self._restore_delivery_approach_run_mode()

    def _submit_at_destination(self, end_pattern, end_target_box=None) -> bool:
        """网格导航到达终点后提交委托；只有拿到送达证据才算成功。

        先试原地直接点提交，再试边走边找按钮；两处都没找到按钮时才回退旧的送达流程。
        已经点过提交的情况由 ``_try_click_delivery_submit`` 的 ``False`` 表达，不会再退回
        旧流程把导航和点击重走一遍。
        """
        submit_pattern = self._resolve_delivery_submit_pattern(end_pattern)
        outcome = self._try_click_delivery_submit(submit_pattern, end_target_box=end_target_box)
        if outcome is not None:
            return outcome
        outcome = self._approach_delivery_destination_for_submit(submit_pattern, end_target_box=end_target_box)
        if outcome is not None:
            return outcome
        self.log_info("网格导航到达后未直接找到提交按钮，回退原送达搜索")
        return self.to_end_and_submit(end_pattern, end_target_box=end_target_box)

    def _resolve_delivery_submit_pattern(self, end_pattern):
        """资源终点在提交阶段使用“交货”按钮，其他终点沿用目标文本。"""
        if end_pattern == self.lang.DeliveryTask.k_6536f6f1:
            return self.lang.DeliveryTask.k_0c1ef9f5
        return end_pattern

    def _run_legacy_delivery_leg(self, ends_pattern_dict: dict, stage_prefix: str = "") -> bool:
        """执行原滑索距离、蓝色标记和模板搜索组成的取货送达流程。

        Args:
            ends_pattern_dict: 左侧目标文本正则 -> 配置终点名的映射
            stage_prefix: 阶段前缀（如 ``第1单``），用于把细粒度阶段写进状态栏；
                由网格导航回退进来时留空，只写阶段本身
        """
        label = f"{stage_prefix}：" if stage_prefix else ""
        self._set_delivery_stage(f"{label}前往取货点并取货")
        if not self.to_storage_point_and_back_zip_line():
            return self._delivery_fail("未能完成取货路线或确认取货")

        # 取货动作完成后才进入携货 fatal 状态；成功送达证据会立即解除。
        self._delivery_cargo_in_transit = True
        self._set_delivery_stage(f"{label}已取货，识别交付目标")
        results = self.wait_ocr(
            match=list(ends_pattern_dict.keys()),
            box=self.box.left,
            time_out=10,
            log=True,
        )
        if not results:
            return self._delivery_fail("取货后未识别到送货目标")

        if not self.wait_click_ocr(
            match=self.lang.DeliveryTask.k_b0e3a2da,
            box=self.box.bottom_right,
            time_out=2,
            log=True,
            after_sleep=2,
            alt=True,
        ):
            return self._delivery_fail("取货后未找到登上滑索架交互")

        end_pattern = None
        end_name = None
        end_target_box = None
        for result in results:
            for pattern, target_name in ends_pattern_dict.items():
                if pattern.search(result.name):
                    end_pattern = pattern
                    end_name = target_name
                    end_target_box = result
                    break
            if end_pattern is not None:
                break

        if end_pattern is None or end_name is None or end_target_box is None:
            return self._delivery_fail("送货目标文本存在，但无法映射到已配置终点")

        self._set_delivery_stage(f"{label}已取货，滑索运送")
        self.on_zip_line_start(
            end_name,
            need_scroll=self.zip_line_scroll_enabled(),
            target=(secondary_objective_direction_dot, "feature"),
            **delivery_learning_kwargs(self, end_name, DELIVERY_DISPATCH_BOARD, phase="dropoff_initial"),
        )

        self._set_delivery_stage(f"{label}已取货，提交委托")
        return self.to_end_and_submit(end_pattern, end_target_box=end_target_box)

    def _run_grid_delivery_state_machine(self, ends_pattern_dict: dict) -> bool:
        """按坐标状态机执行取货和送达，移动由网格导航统一负责。"""
        self._delivery_target_coordinate = None
        self._delivery_approach_walk_mode = False
        pickup_coordinate = get_delivery_location_coordinate(
            self.delivery_area,
            self._accepted_delivery_location or "",
        )
        if pickup_coordinate is None:
            self.log_warning(f"取货点 {self._accepted_delivery_location!r} 缺少坐标，回退原取货送达流程")
            return self._run_legacy_delivery_leg(ends_pattern_dict)

        phase = DeliveryPhase.NAVIGATE_TO_PICKUP
        end_pattern = None
        while phase not in (DeliveryPhase.DONE, DeliveryPhase.FAILED):
            if phase == DeliveryPhase.NAVIGATE_TO_PICKUP:
                phase = (
                    DeliveryPhase.PICKUP
                    if self._navigate_delivery_coordinate(pickup_coordinate, "取货点")
                    else DeliveryPhase.FAILED
                )
            elif phase == DeliveryPhase.PICKUP:
                if self._pickup_receive_good_with_fallback():
                    # 取货动作完成后才进入携货 fatal 状态；成功送达证据会立即解除。
                    # 网格状态机漏掉这一步时，取货后的失败不会终止日常调度，会带着货物
                    # 继续跑后续任务。
                    self._delivery_cargo_in_transit = True
                    phase = DeliveryPhase.RECOGNIZE_DESTINATION
                else:
                    phase = DeliveryPhase.FAILED
            elif phase == DeliveryPhase.RECOGNIZE_DESTINATION:
                end, end_pattern = self._recognize_delivery_end(ends_pattern_dict)
                if end is None:
                    phase = DeliveryPhase.FAILED
                    continue
                target_coordinate = get_delivery_target_coordinate(
                    self.delivery_area,
                    end,
                    self._accepted_delivery_location,
                )
                if target_coordinate is None:
                    self.log_warning(f"送货终点 {end!r} 缺少坐标，回退原送达流程")
                    if not self.board_zip_line():
                        self.log_warning("回退原送达流程时未能登上滑索架")
                        return False
                    self.on_zip_line_start(
                        end,
                        need_scroll=self.zip_line_scroll_enabled(),
                        target=(secondary_objective_direction_dot, "feature"),
                    )
                    return self.to_end_and_submit(end_pattern)
                self._delivery_target_coordinate = target_coordinate
                pickup_coordinate = target_coordinate
                phase = DeliveryPhase.NAVIGATE_TO_DESTINATION
            elif phase == DeliveryPhase.NAVIGATE_TO_DESTINATION:
                phase = (
                    DeliveryPhase.SUBMIT
                    if self._navigate_delivery_coordinate(
                        pickup_coordinate,
                        "送货点",
                        stop_distance=DELIVERY_APPROACH_DISTANCE_M,
                    )
                    else DeliveryPhase.FAILED
                )
            elif phase == DeliveryPhase.SUBMIT:
                phase = DeliveryPhase.DONE if self._submit_at_destination(end_pattern) else DeliveryPhase.FAILED
        return phase == DeliveryPhase.DONE

    def _run_single_delivery_cycle(self):
        self._delivery_cargo_in_transit = False
        self._delivery_failure_requires_abort = False
        daily_mode = getattr(self, "_daily_delivery_mode", False)
        run_mode = self.RUN_NORMAL if daily_mode else self.config.get(self.CFG_RUN_MODE, self.RUN_NORMAL)
        if daily_mode or self.config.get(self.CFG_TEST_TARGET, self.TEST_NONE) == self.TEST_NONE:
            ends_list_pattern_dict = {}
            for end in self.ends:
                pattern = get_delivery_target_ocr_pattern(self.delivery_area, end, self.lang)
                ends_list_pattern_dict[pattern] = end
            for cycle_index in range(1, 4):
                self._accepted_delivery_location = None
                self.location = None
                self._set_delivery_stage(f"第{cycle_index}单：准备")
                if not self._logged_in:
                    self.ensure_main(time_out=600)
                else:
                    self.ensure_main()
                self.back()
                self.ensure_main()

                if not daily_mode and run_mode == self.RUN_ONLY_ACCEPT:
                    self._set_delivery_stage("仅接取：接取委托")
                    if not self.accept_order():
                        return self._delivery_fail("未能确认委托接取成功")
                    self._set_delivery_stage("仅接取：完成")
                    return True

                if daily_mode or run_mode != self.RUN_ONLY_DELIVER:
                    self._set_delivery_stage(f"第{cycle_index}单：接取委托")
                    if not self.accept_order():
                        return self._delivery_fail("未能确认委托接取成功")
                else:
                    self._set_delivery_stage("仅送货：读取当前已接取委托")

                self._set_delivery_stage(f"第{cycle_index}单：定位并传送至出发点")
                position_service_paused = self._stop_position_service_for_transfer()
                try:
                    success = None
                    for _attempt in range(3):
                        success = self.task_to_transfer_point(
                            need_location_list=get_delivery_locations(self.delivery_area, self.lang),
                        )
                        if success:
                            break
                finally:
                    if position_service_paused:
                        self._start_position_service_after_transfer()
                if not success:
                    return self._delivery_fail("未找到任务传送按钮或传送失败")

                # 缓存为空时用地图上记录的地区回填（覆盖仅送货模式等未接取委托的场景）
                if not self._accepted_delivery_location and self.location:
                    self._accepted_delivery_location = extract_delivery_location(
                        self.location, self.delivery_area, self.lang
                    )
                    if self._accepted_delivery_location:
                        self.log_info(f"通过地图自动回填送货地点: {self._accepted_delivery_location}")

                if self._arrival_mode() == DeliveryNavigationMode.GRID:
                    self._set_delivery_stage(f"第{cycle_index}单：前往取货点并送达")
                    if not self._run_grid_delivery_state_machine(ends_list_pattern_dict):
                        return self._delivery_fail("网格导航取货或送达流程未完成")
                elif not self._run_legacy_delivery_leg(
                    ends_list_pattern_dict,
                    stage_prefix=f"第{cycle_index}单",
                ):
                    return False

                self._set_delivery_stage(f"第{cycle_index}单：送达成功")
                if not daily_mode and run_mode == self.RUN_ONLY_DELIVER:
                    break
        elif self.config.get(self.CFG_TEST_TARGET) == self.TEST_FULL_CYCLE:
            test_location = self.config.get(self.CFG_FULL_CYCLE_LOCATION)
            full_cycle_targets = get_full_cycle_targets(self.delivery_area, test_location)
            if not full_cycle_targets:
                self.log_info(f"未配置测试区域({test_location})的送货目标")
                return False
            self._accepted_delivery_location = test_location
            all_routes_passed = True
            for end in full_cycle_targets:
                self._set_delivery_stage(f"完整循环测试：{test_location} → {end}")
                try:
                    if not parse_int_sequence(self.get_zip_line_config_value(end)):
                        all_routes_passed = False
                        self.log_info(f"测试目标({end})滑索配置为空，继续下一条路线")
                        continue
                    if not self.task_to_transfer_point():
                        all_routes_passed = False
                        self.log_info(f"测试目标({end})传送失败，继续下一条路线")
                        continue
                    if not self.to_storage_point_and_back_zip_line(only_zip_line=True):
                        all_routes_passed = False
                        self.log_info(f"测试目标({end})未能到达送货点，继续下一条路线")
                        continue
                    # 出发路线抵达后仍在滑索上，直接测试当前 NPC 路线。
                    self.on_zip_line_start(
                        end,
                        need_v=False,
                        need_scroll=self.zip_line_scroll_enabled(),
                        stay_on_zip_line=True,
                        **delivery_learning_kwargs(self, end, DELIVERY_DISPATCH_BOARD),
                    )
                    self.sleep(2)
                except TaskDisabledException:
                    raise
                except Exception as e:
                    all_routes_passed = False
                    self.log_info(f"测试目标({end})失败: {e}，继续下一条路线")
            return all_routes_passed
        else:
            zip_line_list_str = self.get_zip_line_config_value(self.config.get(self.CFG_TEST_TARGET))
            if zip_line_list_str:
                zip_line_list = parse_int_sequence(zip_line_list_str)
                self.zip_line_list_go(
                    zip_line_list,
                    need_scroll=self.zip_line_scroll_enabled(),
                )
        return True

    def _ensure_delivery_area_config(self):
        """校验并应用配置中的送货地区，必要时同步相关下拉选项。"""
        current_area = self.config.get(self.CFG_DELIVERY_AREA, DEFAULT_DELIVERY_AREA)
        if current_area not in DELIVERY_AREA_CONFIG:
            self.log_info(f"配置的地区({current_area})无效，回退为默认地区({DEFAULT_DELIVERY_AREA})")
            current_area = DEFAULT_DELIVERY_AREA
        if current_area != self.delivery_area:
            self._configure_delivery_area(current_area)
        # 地区未变时也要修正无效的完整循环测试区域（如地区数据更新后旧地点失效）
        if (
            self.CFG_FULL_CYCLE_LOCATION in self.config
            and self.config.get(self.CFG_FULL_CYCLE_LOCATION) not in self.full_cycle_locations
        ):
            self.config[self.CFG_FULL_CYCLE_LOCATION] = self.full_cycle_locations[0]
        # 当前实例的下拉选项与地区配置保持同步；独立任务和日常专属任务
        # 分别由 DeliveryTask / DailyDeliveryTask 实例保存自己的配置。
        if self.CFG_FULL_CYCLE_LOCATION in self.config_type and self.CFG_TEST_TARGET in self.config_type:
            self.config_type[self.CFG_TEST_TARGET]["options"] = [
                self.TEST_NONE,
                *self.to_delivery_point_config_keys,
                *self.ends,
                self.TEST_FULL_CYCLE,
            ]
            self.config_type[self.CFG_FULL_CYCLE_LOCATION]["options"] = self.full_cycle_locations

    def run_daily(self):
        """执行一轮日常自动送货；只有完整确认送达才返回 True。"""
        self._daily_delivery_mode = True
        self._delivery_failure_recorded = False
        self._delivery_cargo_in_transit = False
        self._delivery_failure_requires_abort = False
        self._set_delivery_stage("准备")
        try:
            self._ensure_delivery_area_config()
            result = self._run_single_delivery_cycle()
            if result is not True and not self._delivery_failure_recorded:
                self._delivery_fail("流程结束但未能确认自动送货成功")
            if result is True:
                self._set_delivery_stage("全部送达成功")
                self.log_info("自动送货已确认完成", notify=True)
            return result is True
        except TaskDisabledException:
            raise
        except Exception as e:
            if not self._delivery_failure_recorded:
                self._delivery_fail(f"异常: {e}")
            raise
        finally:
            self._daily_delivery_mode = False

    def run(self):
        """运输委托任务的主入口，支持与日常任务一致的多账号执行逻辑。"""
        try:
            self._ensure_delivery_area_config()
            allow_multi = (
                self.config.get(self.CFG_TEST_TARGET, self.TEST_NONE) == self.TEST_NONE
                and self.config.get(self.CFG_RUN_MODE, self.RUN_NORMAL) == self.RUN_NORMAL
            )
            for _repeat_idx, _repeat_times in self.iter_multi_account_context(
                repeat_times=1,
                empty_accounts_message="多账户模式已开启，但账号列表为空，自动送货任务结束",
                account_log_suffix=self.tr("自动送货"),
                allow_multi_account=allow_multi,
            ):
                result = self._run_single_delivery_cycle()
                if self.config.get(self.CFG_TEST_TARGET) == self.TEST_FULL_CYCLE and result is False:
                    self._set_delivery_stage("完整循环测试：未全部通过")
                    self._delivery_fail("完整循环测试已结束，存在未通过的路线，详见日志")

        except Exception as e:
            self.handle_task_exception(e, "DeliveryTask_Exception")

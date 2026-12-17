from contextlib import nullcontext
from typing import ClassVar

from src.data.FeatureList import FeatureList as fL  # 复用地图传送点模板


class EnvironmentMonitoringRoute:
    photo_direction = "right"  # 默认向右取景
    photo_step_scale = 1.0  # 默认使用完整取景步长

    def __init__(self, task):  # 复用所属任务的输入与生命周期
        self.task = task  # 不创建独立执行器

    def run(self):
        """Execute the selected observation from transfer through closing the photo preview."""
        self.transfer()
        self.confirm_arrival()
        self.task.log_info(f"[environment-monitoring] arrived: {self.task.selected_observation}")
        self.navigate_to_observation()
        if not self.task.photograph_observation():
            raise RuntimeError("未能调整到满足条件的取景角度")

    def navigate_to_observation(self):
        """The transfer destination is already the observation point."""

    def transfer(self):  # 默认使用委托的快捷传送
        self.task.open_observation_map()  # 共用任务追踪与地图检查
        if not self.task.to_near_transfer_point(need_track=False):  # 使用快捷传送
            raise RuntimeError("环境监测快捷传送失败")  # 不在传送失败后继续

    def transfer_from_map_region(self, region, region_name, open_map=True):  # 按指定地图区域选择传送点
        task = self.task  # 复用所属任务的地图操作
        if open_map:
            task.open_observation_map()
        if not task.clear_icon_in_map():  # 清空地图标记筛选
            raise RuntimeError("清空地图标记失败")  # 避免标记遮挡传送点
        if not task.zoom_map_out():  # 缩小地图并等待稳定
            raise RuntimeError("地图缩放后未稳定")  # 不在过渡画面识别
        if not task.wait_click_feature(
            fL.transfer_point,
            box=task.box_of_screen(*region),
            threshold=0.7,
            time_out=5,
            raise_if_not_found=False,
        ):  # 在指定区域查找传送点
            raise RuntimeError(f"未找到{region_name}传送点")  # 不盲目传送
        if not task._wait_click_transfer_go():  # 点击所选传送点的传送按钮
            raise RuntimeError("未找到传送按钮")  # 不把选中当成传送

    def confirm_arrival(self):  # 共用传送到达检查
        if not self.task._wait_for_transfer_arrival():  # 等待大世界稳定出现
            raise RuntimeError("环境监测传送后未确认到达")  # 不在异常界面继续

    def hold_route_key(self, key, duration, sprint=False):  # 执行可中止的移动操作
        task = self.task  # 使用所属任务输入
        task._require_input_focus()  # 每段移动前确认焦点
        actual_key = task._resolve_config_key(key, "common")  # 遵循用户移动键绑定
        task.send_key_down(actual_key)  # 开始保持移动方向
        try:  # 中止、冲刺输入或等待异常都必须松键
            if sprint:  # 仅需要冲刺的路线启动加速
                task.press_key("shift", after_sleep=0.05)  # 沿用网格导航的冲刺方式
            task.sleep(duration)  # 使用可响应任务停止的等待
        finally:  # 配对清理输入
            task.send_key_up(actual_key)  # 不留下按住的移动键

    def run_route(self, name, steps, sprint=False):  # 共用起步、分段移动和结束检查
        task = self.task  # 使用所属任务的大世界状态
        if not task.in_world():  # 必须从传送后的大世界起步
            raise RuntimeError(f"{name}路线未处于大世界")  # 不在菜单内发送移动
        for key, duration in steps:  # 各点位仅提供已确认的方向与时长
            self.hold_route_key(key, duration, sprint=sprint)  # 每段移动结束即松键
        if not task.wait_until(task.in_world, time_out=2, settle_time=0.5, raise_if_not_found=False):  # 等待大世界稳定
            raise RuntimeError(f"{name}路线结束后未恢复大世界")  # 不在异常状态进入相机


class NavigatedObservationRoute(EnvironmentMonitoringRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]] | None] = None
    map_id = "map02"
    name = "环境监测"
    goal_tier = None
    start_hint: tuple[float, float] | None = None

    def confirm_arrival(self):
        super().confirm_arrival()
        service = self.task.get_runtime_position_service()
        if service is not None:
            service.invalidate_visual_position()

    def navigate_to_observation(self):
        service = self.task.ensure_runtime_position_service(force_start=True)
        preselection = nullcontext()
        if service is not None:
            hints = {"start_hint": self.start_hint} if self.start_hint is not None else {}
            preselection = service.visual_cold_start_preselection(self.search_entries, **hints)
        with preselection:
            options = {"goal_tier": self.goal_tier} if self.goal_tier is not None else {}
            if not self.task.navigate_grid_to(self.goal, map_id=self.map_id, **options):
                raise RuntimeError(f"{self.name}导航失败")


class PoolLotusRoute(EnvironmentMonitoringRoute):  # 小池荷传送后短路线
    def navigate_to_observation(self):  # 向前一步，再向右走到竹子旁
        self.run_route("小池荷", (("w", 0.5), ("d", 3)))  # 保留已验证的移动时长


class MysteriousGraffitiRoute(EnvironmentMonitoringRoute):  # 谜之生物涂鸦传送后路线
    photo_direction = "down"  # 向下取景

    def navigate_to_observation(self):  # 传送后前进
        self.run_route("谜之生物的涂鸦", (("w", 2),), sprint=True)  # 向前冲刺两秒


class GlowingLankybeastRoute(EnvironmentMonitoringRoute):  # 吐虫长股兽传送后短路线
    def navigate_to_observation(self):  # 传送后向后、向右移动
        self.run_route("吐虫长股兽", (("s", 1), ("d", 3)), sprint=True)  # 已验证的冲刺路线


class BambooWaterChimesRoute(EnvironmentMonitoringRoute):
    photo_direction = "left"

    def navigate_to_observation(self):
        self.run_route("水竹铃", (("s", 7),), sprint=True)


class CisternOriginiumSlugsRoute(EnvironmentMonitoringRoute):  # 普通蓄水源石虫传送后短路线
    photo_direction = "left"  # 向左取景

    def navigate_to_observation(self):  # 保持传送后的朝向，向后冲刺到取景位置
        self.run_route("蓄水源石虫", (("s", 7),), sprint=True)  # 后退冲刺到取景位置


class VigorousCisternSlugRoute(NavigatedObservationRoute):  # 活力蓄水源石虫路线
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "left"  # 向左取景
    goal = (-1068.79, -559.33)
    name = "充满活力的蓄水源石虫"


class AncientTreeRoute(NavigatedObservationRoute):  # 古树世界坐标路线
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "up"  # 向上取景
    goal = (-957.16, -1636.97)
    name = "古树"


class AnnularWaterfallRoute(EnvironmentMonitoringRoute):  # 环形瀑布传送后路线
    photo_direction = "up"  # 向上取景

    def navigate_to_observation(self):  # 先左走一步，再按顺序冲刺
        self.run_route("环形瀑布", (("a", 0.5),))  # 一步暂按半秒估计
        self.run_route("环形瀑布", (("w", 5), ("d", 2), ("w", 1)), sprint=True)  # 按指定时间冲刺


class XiraniteNexusRoute(NavigatedObservationRoute):  # 枢壤仪世界坐标路线
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    goal = (-1433.03, -503.42)
    name = "枢壤仪"


class MiniShellbeastRoute(NavigatedObservationRoute):  # 小壳兽世界坐标路线
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "left"  # 向左取景
    goal = (-1454.48, -545.85)
    name = "小壳兽"


class TianshiPillarRoute(NavigatedObservationRoute):  # 天师桩世界坐标路线
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "right"  # 向右取景
    goal = (-1166.03, -1711.93)
    name = "天师桩"


class EternalSunsetRoute(NavigatedObservationRoute):  # 栖霞驻影世界坐标路线
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "up"  # 向上取景
    goal = (-908.95, -1179.31)
    name = "栖霞驻影"

    def transfer(self):  # 栖霞驻影使用左上方传送点
        self.transfer_from_map_region((0.05, 0.02, 0.5, 0.5), "左上方")  # 复用地图传送流程


class AutumnGoldRoute(NavigatedObservationRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "right"
    goal = (-1628.62, -1267.79)
    name = "金秋时"


class WaterTemperatureControllerRoute(NavigatedObservationRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "left"
    goal = (-1595.8, -1081.94)
    name = "净水温控装置"


class SevenColorScaleRoute(NavigatedObservationRoute):
    photo_step_scale = 0.5  # 缩小每步旋转幅度
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    goal = (-1102.26, -1765.04)
    name = "七彩鳞"


class HangingVinesRoute(NavigatedObservationRoute):  # 垂藤的地图传送入口
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "right"  # 向右搜索垂藤
    goal = (-1359.5, -1127.5)
    name = "垂藤"

    def transfer(self):  # 垂藤从地图右下半区寻找传送点
        self.transfer_from_map_region((0.5, 0.5, 1.0, 1.0), "右下方")


class PlantObservationRoute(HangingVinesRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {
        "map02": ("__main__", "scene_map02_lv004_layer_tips_2"),
    }
    goal = (-1334.3, -1101.3)
    goal_tier = "scene_map02_lv004_layer_tips_2"
    name = "植物观察点"


class SerenityGardenTianshiPillarRoute(NavigatedObservationRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "up"
    goal = (-1670.55, -1299.16)
    name = "安思园的天师桩"


class IndoorCropsRoute(NavigatedObservationRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "left"
    start_hint = (-1339.7, -535.0)
    goal = (-1371.23, -540.71)
    name = "室内作物"


class TreeOfTheOldCourtyardRoute(NavigatedObservationRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {
        "map02": ("__main__", "scene_map02_lv004_layer_tips_2"),
    }
    photo_direction = "right"
    goal = (-1322.59, -1001.68)
    goal_tier = "scene_map02_lv004_layer_tips_2"
    name = "旧庭树"

    def navigate_to_observation(self):
        self.run_route(self.name, (("w", 1), ("a", 3)), sprint=True)
        super().navigate_to_observation()


class QiyunEcologyRoute(NavigatedObservationRoute):
    search_entries: ClassVar[dict[str, tuple[str, ...]]] = {"map02": ("__main__",)}
    photo_direction = "left"
    goal = (-1466.77, -1393.27)
    name = "栖云生态点"

    def transfer(self):
        self.task.open_observation_map()
        self.task.ensure_main()
        self.task.open_energy_pooling_map("首墩")
        self.transfer_from_map_region((0.77, 0.23, 0.89, 0.36), "控制区", open_map=False)

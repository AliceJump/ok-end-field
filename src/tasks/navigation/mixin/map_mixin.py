import re

from src.core.BaseEfTask import BaseEfTask
from src.data.FeatureList import FeatureList as fL

TRANSFER_ARRIVAL_TIMEOUT_S = 90.0
TRANSFER_ARRIVAL_SETTLE_S = 2.0


class EnergyPoolingMapError(RuntimeError):
    """The requested energy pooling map could not be opened."""


class MapMixin(BaseEfTask):
    def open_energy_pooling_map(self, stage_name):
        """复用刷体力任务打开淤积点地图，不进入战斗。"""
        from src.data.world_map import STAGE_CATEGORY_ENERGY_POOLING
        from src.tasks.daily.daily_feature import DailyFeature
        from src.tasks.onetime.BattleTask import BattleContext, BattleTask

        battle = self.get_task_by_class(BattleTask)
        if battle is None:
            raise EnergyPoolingMapError(f"未找到刷体力任务，无法定位{stage_name}")
        previous = battle.battle_ctx
        battle.battle_ctx = BattleContext(stage_name=stage_name, category_name=STAGE_CATEGORY_ENERGY_POOLING)
        try:
            with DailyFeature(self, BattleTask, "")._account_context(battle):
                battle._open_index()
                if not battle.to_stage():
                    raise EnergyPoolingMapError(f"未找到{stage_name}能量淤积点")
        finally:
            battle.battle_ctx = previous
        if not self.wait_feature(fL.map_filter_icon, time_out=20, raise_if_not_found=False):
            raise EnergyPoolingMapError(f"未进入{stage_name}地图")

    def zoom_map_out(self):  # 缩小当前地图以显示更大范围
        self.click_relative(0.966, 0.565)  # 地图缩放条底端，坐标来自农牧地图截图
        if not self.wait_ui_stable():  # 等待地图与标记稳定
            return False  # 稳定超时不能判断缩放状态
        slider = dict.fromkeys(("r", "g", "b"), (175, 235))  # 缩到最小时滑块的浅灰色
        return bool(
            self.find_color(slider, self.box_of_screen(0.964, 0.559, 0.969, 0.57), threshold=0.7)
        )  # 检查底端滑块

    def task_to_transfer_point(self, need_location_list=None):
        """
        传送到运输委托对应的出发传送点。

        流程：
        1. 确保当前在主界面。
        2. 按 J 打开任务界面。
        3. 点击“任务定位到地图”的按钮。
        4. 等待地图稳定。
        5. 传送至附近传送点。

        Args:
            need_location_list: 需要记录的候选地名列表（本地化名称）；
                地图稳定后 OCR 右上角，命中则把当前地区名记录到 self.location

        Returns:
            bool:
                True  - 成功执行传送
                False - 任一步骤失败
        """
        # 确保当前处于主界面
        self.ensure_main()

        # 打开任务界面
        self.press_key("j")

        # 查找“任务定位到地图”按钮
        result = self.wait_feature(
            feature=fL.one_task_to_map,
            threshold=0.8,
            box=self.box.bottom_right,
            time_out=4,
            raise_if_not_found=False,
        )

        # 如果没有找到按钮，则流程失败
        if not result:
            return False

        # 点击按钮跳转到地图
        self.click(result)

        map_loaded = self.wait_until(
            lambda: (
                self.find_one(fL.in_map, box=self.box_of_screen(0.027, 0.531, 0.051, 0.896))
                or self.find_one(fL.transaction_icon)
                or self.find_one(fL.main_centre_icon)
            ),
            time_out=10,
            raise_if_not_found=False,
        )
        if not map_loaded:
            return False

        # 地图状态出现后，再等待本帧 UI 稳定。
        self.wait_ui_stable(refresh_interval=1)

        # 执行附近传送点传送
        if not self.to_near_transfer_point(need_track=False, need_location_list=need_location_list):
            return False
        return self._wait_for_transfer_arrival()

    def _wait_for_transfer_arrival(self):
        """确认主界面 ESC 模板稳定出现，避免传送加载期间提前开始导航。"""
        arrived = self.wait_until(
            self.in_world,
            time_out=TRANSFER_ARRIVAL_TIMEOUT_S,
            settle_time=TRANSFER_ARRIVAL_SETTLE_S,
            raise_if_not_found=False,
        )
        if not arrived:
            self.log_warning("传送后未检测到主界面 ESC 模板")
        return arrived

    def clear_icon_in_map(self, need_reserve_icon_name=None, ocr=False):
        """
        清理地图标记筛选，并可选择保留指定标记类型。

        Args:
            need_reserve_icon_name: 需要保留的标记名称(OCR文本或Feature名称)
            ocr: True使用OCR查找标记，False使用Feature匹配

        Returns:
            bool: 操作成功返回True，否则返回False
        """

        # 打开标记显示管理
        if not self.wait_click_feature(
            feature=fL.map_filter_icon,
            time_out=10,
            raise_if_not_found=False,
        ):
            return False

        # 点击清空选中，避免地图筛选导致传送点不显示
        if not self.wait_click_feature(
            feature=fL.to_max_produce_num,
            box=self.box_of_screen(0.117, 0.902, 0.141, 0.941),
            time_out=10,
            raise_if_not_found=False,
        ):
            return False

        # 如需保留特定标记，则尝试查找并勾选
        if need_reserve_icon_name:
            for _ in range(2):
                if ocr:
                    result = self.wait_click_ocr(
                        match=re.compile(need_reserve_icon_name),
                        box=self.box_of_screen(0.003, 0.063, 0.281, 0.993),
                        time_out=2,
                        log=True,
                    )
                else:
                    result = self.wait_click_feature(
                        feature=need_reserve_icon_name,
                        box=self.box_of_screen(0.003, 0.063, 0.281, 0.993),
                        time_out=2,
                        raise_if_not_found=False,
                    )

                if result:
                    break

                self.scroll_relative(0.1, 0.5, -1)

        # 退出标记管理界面
        self.back()
        return self.wait_ui_stable(refresh_interval=0.2)

    def to_near_transfer_point(self, need_track, need_location_list=None, need_reserve_icon_name=None):
        """
        在地图上寻找最近的传送点并执行传送。

        流程：
        1. 需要追踪时：查找『追踪』按钮。（淤积点/演武平台需要追踪，物资调度终端不需要）
           - 未找到『追踪』按钮
             - 应已追踪，由后续『前往传送』逻辑查看『传送』按钮是否存在。
           - 找到『追踪』按钮
             - 点击『追踪』按钮进入地图；
             - （可选）清空标记筛选；
             - 点击屏幕中心。
        2. 在地图上搜索传送点图标。若找到则点击『前往传送』按钮。
        3. 在地图上搜索传送点图标。若找到则点击『传送』按钮。

        Args:
            need_track: 调用函数前是否需要点击『追踪』按钮。需要时在函数内查找
                该按钮：找到则点击，并执行清空标记筛选、点击屏幕中心；
                未找到则跳过这些步骤（无需追踪时调用方应直接传 False）。
            need_location_list: 需要记录的候选地名列表（本地化名称）；
                命中则把地图右上角显示的当前地区名记录到 self.location，供调用方回填缓存

        Returns:
            bool:
                True  - 成功执行传送
                False - 未找到传送点或传送失败
        """

        # 地图右上角显示当前地区名，命中候选地名则记录到 self.location
        if need_location_list and (
            location := self.wait_ocr(
                match=need_location_list,
                box=self.box.top_right,
                time_out=4,
                log=True,
            )
        ):
            self.location = location[0].name

        if need_track:
            # 需要追踪时：点击『追踪』按钮
            tracked = self.wait_feature(
                feature=fL.start_follow,
                box=self.box.bottom_right,
                time_out=5,
                raise_if_not_found=False,
            )
            if not tracked:
                self.log_info("未找到『追踪』按钮，应该已追踪，尝试直接传送")
            else:
                # 点击追踪
                self.click(tracked, after_sleep=1)
                # 若需要清空标记筛选时，清空标记筛选并点击屏幕中心
                if need_reserve_icon_name and not self.clear_icon_in_map(need_reserve_icon_name=need_reserve_icon_name):
                    return False
                # 点击追踪后，需要重新点击屏幕中心激活按钮准备点击传送按钮
                self.click(0.5, 0.5, after_sleep=1)

        # 点击『前往传送』按钮（『前往传送』按钮与『传送』按钮一致但需要横向容差）
        if not self._wait_click_transfer_go(horizontal_variance=0.2):
            return False
        # 点击『传送』按钮
        return self._wait_click_transfer_go()

    def _wait_click_transfer_go(self, horizontal_variance=0):
        """
        查找并点击『传送』按钮。

        先普通匹配；未找到时再尝试一次轮廓（Canny）匹配，对按钮反色/主题变化不敏感。

        Args:
            horizontal_variance: 模板匹配的横向容差，默认 0（不启用）。

        Returns:
            bool: 找到并点击返回 True，否则 False。
        """
        # 查找『传送』按钮
        result = self.wait_feature(
            feature=fL.to_max_produce_num, box=self.box_of_screen(0.9463541667, 0.9027777778, 0.9640625000, 0.9342592593),
            time_out=10,
            raise_if_not_found=False,
            horizontal_variance=horizontal_variance,
        )
        # 未找到时再尝试一次轮廓（Canny）匹配，对按钮反色/主题变化不敏感
        if not result:
            result = self.wait_feature(
                feature=fL.to_max_produce_num, box=self.box_of_screen(0.9463541667, 0.9027777778, 0.9640625000, 0.9342592593),
                time_out=3,
                raise_if_not_found=False,
                horizontal_variance=horizontal_variance,
                canny_lower=50,
                canny_higher=150,
                threshold=0.8,
            )

        # 如果未找到传送按钮
        if not result:
            return False

        # 点击『传送』按钮
        self.click(result, after_sleep=1)

        return True

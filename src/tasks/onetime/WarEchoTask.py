from src.core.BattleConfig import KEY_COMBAT_720P
from src.data.FeatureList import FeatureList as fL  # 复用通用按钮和战场模板
from src.icons import Icons  # 复用战斗图标
from src.tasks.onetime.ActivityBattleTask import ActivityBattleError, ActivityBattleTask  # 共用活动入口和挑战


class WarEchoTask(ActivityBattleTask):  # 独立运行当轮战争回响
    combat_720p_pause_exit_node = "WarEchoFightFinished"
    BATTLE_DIALOG_CLOSE_REGION = (0.841, 0.274, 0.880, 0.350)  # 覆盖不同高度的关卡说明弹窗右上角
    BLUE = {"r": (0, 75), "g": (160, 255), "b": (175, 255)}  # 困难项左侧青蓝色条
    WHITE = dict.fromkeys(("r", "g", "b"), (220, 255))  # 实心星和选中标签的亮色
    STAGE_TABS = (0.10, 0.21, 0.32)  # 由截图估算三个关卡标签的中心
    STAGE_CARDS = (0.23, 0.50, 0.77)  # 总览的三个关卡卡片中心

    def __init__(self, *args, **kwargs):  # 初始化任务信息
        super().__init__(*args, **kwargs)  # 保留公用战斗配置
        self.name = "战争回响"  # 使用游戏界面名称
        self.description = "挑战本轮尚未通关的战争回响困难关卡"  # 每轮处理三个关卡
        self.group_name = "战斗"  # 放入战斗分组
        self.icon = Icons.Battle  # 使用通用战斗图标
        self.stage_skip_checks = [self._is_hard_cleared, self._has_difficulty_medal]  # 按顺序检查跳过条件
        self.stage_result_handlers = [
            self._handle_failed_result,
            self._handle_challenge_result,
        ]  # 各结算自行退出并核对落点

    def _activity_stages(self):  # 按位置遍历轮换关卡
        return range(1, len(self.STAGE_TABS) + 1)  # 兼容关卡名轮换

    def _select_stage_for_battle(self, index):  # 选择该关的困难难度
        if not self._select_stage(index):  # 进入并确认指定关卡
            raise ActivityBattleError("未能进入关卡详情")  # 无法确认关卡时停止
        self._select_hard_difficulty()  # 只打困难
        return True  # 可以进入编队页

    def _on_activity_completed(self):  # 本轮关卡已逐个处理
        self.log_info("本轮战争回响困难关卡已处理", notify=True)

    def _activity_entry_matcher(self):  # 提供活动中心列表的本地化匹配词
        return self.lang.war_echo.activity_name  # 活动条目可能随轮换换位

    def _open_stage_selection(self):  # 从已选中的活动进入本轮关卡总览
        if not self._click_challenge_button(fL.to_max_produce_num):  # 通过圆形箭头进入当轮关卡总览
            raise ActivityBattleError("未能进入战争回响")  # 避免在活动中心点击关卡坐标
        if not self.wait_until(
            self._is_overview, time_out=10, settle_time=0.3, raise_if_not_found=False
        ):  # 等待总览绘制完成
            raise ActivityBattleError("未识别到战争回响关卡总览")  # 页面未切换时停止

    def _select_hard_difficulty(self):  # 选择并确认困难
        self.click_relative(0.11, 0.33)  # 困难按钮位于第二行
        if not self.wait_color(
            self.BLUE, self.box_of_screen(0.017, 0.315, 0.024, 0.352), time_out=5
        ):  # 验证左侧青蓝色条
            raise ActivityBattleError("未能选中困难难度")  # 避免误开其他难度

    def _is_overview(self):  # 总览右上角有关闭按钮，底部有独立的战绩回顾按钮
        close_box = self.box_of_screen(0.94, 0.01, 0.98, 0.07)  # 限制通用关闭模板的搜索位置
        history_box = self.box_of_screen(0.792, 0.935, 0.801, 0.946)  # 取战绩回顾右下角空白底色
        light_gray = dict.fromkeys(("r", "g", "b"), (175, 255))  # 兼容按钮轻微亮度变化
        return self.find_color(light_gray, history_box) and self.find_one(
            fL.close, box=close_box
        )  # 活动中心和详情页没有该底色

    def _select_stage(self, index, time_out=10):  # 从总览或详情页选择并确认目标关卡
        entry_box = self.box_of_screen(*self.CHALLENGE_BUTTON_REGION)  # 详情页的挑战按钮区域
        page = self.wait_until(self._stage_page, time_out=time_out, settle_time=0.3, raise_if_not_found=False)
        if not page:  # 两种目标页面都未出现
            return False  # 页面未就绪
        if page == "overview":  # 从总览重开指定关卡
            self.click_relative(self.STAGE_CARDS[index - 1], 0.60)
            if not self.wait_feature(
                fL.to_max_produce_num,
                box=entry_box,
                time_out=10,
                settle_time=0.3,
                raise_if_not_found=False,
            ):
                return False  # 关卡详情未加载
        tab_x = self.STAGE_TABS[index - 1]  # 取对应标签中心
        self.click_relative(tab_x, 0.04)  # 选中当轮对应关卡
        tab = self.box_of_screen(tab_x + 0.018, 0.014, tab_x + 0.031, 0.023)  # 避开标签文字和左侧装饰
        if not self.wait_color(self.WHITE, tab, time_out=5):  # 先确认选中的确是目标关卡
            return False  # 等待稳定无法代替页面状态判断
        stars = self.box_of_screen(0.116, 0.149, 0.195, 0.182)  # 仅监测星数行，避开大面积动态背景
        return self.wait_ui_stable(
            method="pixel", threshold=3, box=stars, max_wait=5, refresh_interval=0.15
        )  # 等待新关卡的星数绘制稳定

    def _stage_page(self):  # 结算可能返回总览或关卡详情
        if self._is_overview():  # 总览有战绩回顾按钮
            return "overview"  # 需要再打开指定关卡
        entry_box = self.box_of_screen(*self.CHALLENGE_BUTTON_REGION)  # 详情页有挑战按钮
        if self.find_one(fL.to_max_produce_num, box=entry_box):  # 确认详情可用
            return "detail"  # 可以切换顶部关卡标签
        return None  # 转场期间继续等待

    def _is_hard_cleared(self, stage):  # 用第二颗星判断困难通关
        center = self.box_of_screen(0.154, 0.161, 0.159, 0.170)  # 1920×1080 下约为第二颗星中心 10×10 像素
        return self.find_color(self.WHITE, center)  # 空心星轮廓留在采样区外

    def _challenge_result_button(self, *, current_frame=False):  # 白色对勾只用于定位「完成」
        box = self.box_of_screen(0.844, 0.873, 0.875, 0.923)
        if current_frame:
            return self.find_one(fL.select_confirm, box=box)
        return self.wait_feature(
            fL.select_confirm,
            box=box,
            time_out=0.5,
            settle_time=0.2,
            raise_if_not_found=False,
        )

    def _handle_challenge_result(self, stage):
        if not self._challenge_result_button():
            return None  # 未匹配，让基类尝试后续结算处理器
        return self._click_until_transition(  # 共用演武的点击、重试和页面验证
            self._challenge_result_button,
            lambda wait: self.wait_until(self._stage_page, time_out=wait, settle_time=0.3, raise_if_not_found=False),
            point=(0.906, 0.898),
            timeout=60,  # 点按钮主体并确认返回
        )

    def _failed_leave_button(self, *, current_frame=False):
        # 轮询与点击前复核使用相同的区域、反色和阈值。
        match = {
            "box": self.box_of_screen(0.68, 0.90, 0.71, 0.94),
            "use_gray_scale": True,
            "frame_processor": lambda crop: 255 - crop,
            "threshold": 0.7,
        }
        if current_frame:
            return self.find_one(fL.skip_dialog_cancel, **match)
        return self.wait_feature(
            fL.skip_dialog_cancel, **match, time_out=0.5, settle_time=0.2, raise_if_not_found=False
        )

    def is_battle_settlement(self):
        # 720P 宿主已取新帧，避免每轮等待两次按钮稳定。结算处理器点击前仍会复核。
        combat_720p = self.get_battle_config(KEY_COMBAT_720P, False) is True
        if self._failed_leave_button(current_frame=combat_720p) or super().is_battle_settlement():
            return True
        return combat_720p and bool(self._challenge_result_button(current_frame=True))

    def _handle_failed_result(self, stage):  # 失败结算负责离开和核对返回页面
        if not self._failed_leave_button():  # 未出现离开叉号时交给后续处理器
            return None  # 尚未匹配失败结算
        returned = self._click_until_transition(  # 复用有界点击重试与转场确认
            self._failed_leave_button,
            lambda wait: self.wait_until(self._stage_page, time_out=wait, settle_time=0.3, raise_if_not_found=False),
            point=(0.63, 0.918),
            timeout=60,  # 根据截图估算离开按钮主体，避开重新挑战
        )
        if not returned:  # 未确认返回时明确停止，不尝试其他结算按钮
            raise ActivityBattleError("未能返回关卡详情页")  # 避免在未知页面继续选关
        return True  # 结算已处理并确认返回，继续下一关，不表示本关通关

    def _has_difficulty_medal(self, stage):  # 已领取当前难度奖牌时也跳过
        inside = self.box_of_screen(0.603, 0.907, 0.619, 0.926)  # 根据截图取奖牌内部，避开轮廓和下方文字
        gray = dict.fromkeys(("r", "g", "b"), (155, 210))  # 奖牌内部浅灰填充
        return self.find_color(gray, inside, threshold=0.8)  # 大部分采样区为浅灰时才确认奖牌

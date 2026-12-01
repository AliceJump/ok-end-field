from src.data.FeatureList import FeatureList as fL  # 复用通用按钮和战场模板
from src.icons import Icons  # 复用战斗图标
from src.tasks.mixin.battle_mixin import BattleMixin  # 复用入场和自动战斗
from src.tasks.mixin.search_mixin import SearchMixin  # 支持搜索触碰点


class WarEchoTask(SearchMixin, BattleMixin):  # 独立运行当轮战争回响
    BLUE = {"r": (0, 75), "g": (160, 255), "b": (175, 255)}  # 困难项左侧青蓝色条
    WHITE = {channel: (220, 255) for channel in ("r", "g", "b")}  # 实心星和选中标签的亮色
    STAGE_TABS = (0.10, 0.21, 0.32)  # 由截图估算三个关卡标签的中心

    def __init__(self, *args, **kwargs):  # 初始化任务信息
        super().__init__(*args, **kwargs)  # 保留公用战斗配置
        self.name = "战争回响"  # 使用游戏界面名称
        self.description = "挑战本轮尚未通关的战争回响困难关卡"  # 每轮处理三个关卡
        self.group_name = "战斗"  # 放入战斗分组
        self.icon = Icons.Battle  # 使用通用战斗图标

    def run(self):  # 从主界面逐关处理本轮挑战
        self.ensure_main()  # 确保可以进入活动中心
        self.press_key("f7")  # 打开活动中心
        if not self.wait_click_ocr(match=self.lang.war_echo.activity_name, box=self.box.left, time_out=8):  # 定位轮换的活动条目
            return self._fail("未找到战争回响活动入口")  # 活动不可用时停止
        if not self._click_button(fL.to_max_produce_num, self.lang.daily_routine_mixin.k_23926d61):  # 进入当轮关卡总览
            return self._fail("未能进入战争回响")  # 避免在活动中心点击关卡坐标
        if not self.wait_ocr(match=self.lang.war_echo.season_history, box=self.box.bottom_right, time_out=10):  # 确认关卡总览
            return self._fail("未识别到战争回响关卡总览")  # 页面未切换时停止
        self.click_relative(0.23, 0.60)  # 按截图估算第一张关卡卡片位置
        for index in range(1, len(self.STAGE_TABS) + 1):  # 按位置遍历，兼容关卡名轮换
            if not self._wait_stage(index):  # 确认已经进入详情页
                return self._fail("未能进入关卡详情")  # 无法确认关卡时停止
            if self._hard_cleared():  # 查看第二颗星的内部填充色
                continue  # 该关已通过困难
            self.click_relative(0.11, 0.33)  # 按截图估算困难按钮位置
            if not self.wait_color(self.BLUE, self.box_of_screen(0.017, 0.315, 0.024, 0.352), time_out=5):  # 验证困难左侧色条
                return self._fail("未能选中困难难度")  # 避免误开其他难度
            if not self._challenge():  # 进入并完成困难挑战
                return self._fail("困难挑战未完成")  # 保留已完成关卡的游戏进度
            if not self._wait_stage(index, time_out=90) or not self.wait_until(  # 等待结算退回同一个详情页
                self._hard_cleared, time_out=8, settle_time=0.3, raise_if_not_found=False  # 验证通关星已保存
            ):  # 只有实际写回进度才继续
                return self._fail("未确认困难通关")  # 下次执行重新读取星数
        self.log_info("本轮战争回响困难关卡已通关", notify=True)  # 三关都已确认
        return True  # 正常完成独立任务

    def _wait_stage(self, index, time_out=10):  # 在详情页选择并确认目标关卡
        stars_label = self.lang.war_echo.current_stars  # 区分详情页与总览和结算
        if not self.wait_ocr(match=stars_label, box=self.box_of_screen(0.027, 0.145, 0.104, 0.182), time_out=time_out):  # 等待详情页
            return False  # 页面未就绪
        tab_x = self.STAGE_TABS[index - 1]  # 取对应标签中心
        self.click_relative(tab_x, 0.04)  # 选中当轮对应关卡
        tab = self.box_of_screen(tab_x + 0.018, 0.014, tab_x + 0.031, 0.023)  # 避开标签文字和左侧装饰
        if not self.wait_color(self.WHITE, tab, time_out=5):  # 先确认选中的确是目标关卡
            return False  # 等待稳定无法代替页面状态判断
        stars = self.box_of_screen(0.116, 0.149, 0.195, 0.182)  # 仅监测星数行，避开大面积动态背景
        return self.wait_ui_stable(method="pixel", threshold=3, box=stars, max_wait=5, refresh_interval=0.15)  # 等待新关卡的星数绘制稳定

    def _hard_cleared(self):  # 用第二颗星判断困难通关
        center = self.box_of_screen(0.154, 0.161, 0.159, 0.170)  # 1920×1080 下约为第二颗星中心 10×10 像素
        return self.find_color(self.WHITE, center)  # 空心星轮廓留在采样区外

    def _click_button(self, feature, matcher, icon_region=(0.934, 0.881, 0.977, 0.965)):  # 优先复用同形按钮模板
        icon_box = self.box_of_screen(*icon_region)  # 右下角按钮图标范围
        if self.wait_click_feature(feature, box=icon_box, time_out=3, settle_time=0.3, raise_if_not_found=False):  # 先等图标稳定
            return True  # 已点击按钮
        text_box = self.box_of_screen(0.81, 0.86, 0.98, 0.96)  # 通用图标不匹配时仅扫描按钮文案
        return self.wait_click_ocr(match=matcher, box=text_box, time_out=5)  # 等待当前页面上的目标按钮

    def _challenge(self):  # 从详情页启动战斗并处理成功结算
        if not self._click_button(fL.to_max_produce_num, self.lang.war_echo.start_challenge):  # 详情页白色按钮
            return False  # 未进入编队
        if not self.wait_ocr(match=self.lang.war_echo.quick_formation, box=self.box_of_screen(0.65, 0.89, 0.80, 0.956), time_out=10):  # 确认编队界面已加载
            return False  # 避免把详情页上的同名按钮当作入场按钮
        if not self._click_button(fL.give_gift, self.lang.war_echo.start_challenge):  # 编队页黄色按钮
            return False  # 未启动挑战
        if not self.wait_battle_space(time_out=90):  # 复用战场识别
            return False  # 入场超时
        close_box = self.box_of_screen(0.841, 0.269, 0.881, 0.332)  # 关卡说明关闭按钮区域
        if self.wait_ocr(match=self.lang.war_echo.stage_info, box=self.box_of_screen(0.43, 0.265, 0.57, 0.328), time_out=2):  # 进入后可能弹出说明
            if not self.wait_click_feature(fL.close, box=close_box, time_out=2, raise_if_not_found=False):  # 优先查找通用关闭模板
                self.click_relative(0.86, 0.30, after_sleep=0.2)  # 确认说明已出现后点击截图所示关闭点
        if not self.start_touch_challenge() or not self.auto_battle():  # 复用影拓的触碰开战和自动战斗
            return False  # 启动或战斗异常
        if not self.wait_ocr(match=self.lang.war_echo.challenge_success, box=self.box_of_screen(0.065, 0.230, 0.30, 0.33), time_out=25):  # 独立确认胜利
            return False  # 自动战斗返回不能代表获胜
        return self._click_button(fL.battle_space_ok, self.lang.war_echo.finish, (0.844, 0.873, 0.875, 0.923))  # 结算页图标在按钮左侧

    def _fail(self, message):  # 在任务结果中记录失败原因
        self.mark_task_failure(message)  # 留下失败步骤供复测
        return False  # 结束本次任务

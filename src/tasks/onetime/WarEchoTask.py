from src.data.FeatureList import FeatureList as fL  # 复用通用按钮和战场模板
from src.icons import Icons  # 复用战斗图标
from src.tasks.onetime.ActivityBattleTask import ActivityBattleError, ActivityBattleTask  # 共用活动入口和挑战


class WarEchoTask(ActivityBattleTask):  # 独立运行当轮战争回响
    BATTLE_DIALOG_CLOSE_REGION = (0.841, 0.274, 0.880, 0.328)  # 关卡说明弹窗右上角
    BLUE = {"r": (0, 75), "g": (160, 255), "b": (175, 255)}  # 困难项左侧青蓝色条
    WHITE = {channel: (220, 255) for channel in ("r", "g", "b")}  # 实心星和选中标签的亮色
    STAGE_TABS = (0.10, 0.21, 0.32)  # 由截图估算三个关卡标签的中心
    STAGE_CARDS = (0.23, 0.50, 0.77)  # 总览的三个关卡卡片中心

    def __init__(self, *args, **kwargs):  # 初始化任务信息
        super().__init__(*args, **kwargs)  # 保留公用战斗配置
        self.name = "战争回响"  # 使用游戏界面名称
        self.description = "挑战本轮尚未通关的战争回响困难关卡"  # 每轮处理三个关卡
        self.group_name = "战斗"  # 放入战斗分组
        self.icon = Icons.Battle  # 使用通用战斗图标

    def run_activity_battle(self):  # 从活动中心逐关处理本轮挑战
        self.ensure_main(time_out=400)  # 沿用影拓的主界面恢复超时
        if not self._select_activity(self.lang.war_echo.activity_name):  # 定位可能换位的活动条目
            raise ActivityBattleError("未找到战争回响活动入口")  # 活动不可用时停止
        if not self._click_challenge_button(fL.to_max_produce_num):  # 通过圆形箭头进入当轮关卡总览
            raise ActivityBattleError("未能进入战争回响")  # 避免在活动中心点击关卡坐标
        if not self.wait_until(self._is_overview, time_out=10, settle_time=0.3, raise_if_not_found=False):  # 等待总览绘制完成
            raise ActivityBattleError("未识别到战争回响关卡总览")  # 页面未切换时停止
        for index in range(1, len(self.STAGE_TABS) + 1):  # 按位置遍历，兼容关卡名轮换
            if not self._wait_stage(index):  # 确认已经进入详情页
                raise ActivityBattleError("未能进入关卡详情")  # 无法确认关卡时停止
            if self._hard_cleared():  # 查看第二颗星的内部填充色
                continue  # 该关已通过困难
            self.click_relative(0.11, 0.33)  # 按截图估算困难按钮位置
            if not self.wait_color(self.BLUE, self.box_of_screen(0.017, 0.315, 0.024, 0.352), time_out=5):  # 验证困难左侧色条
                raise ActivityBattleError("未能选中困难难度")  # 避免误开其他难度
            if not self._challenge():  # 进入并完成困难挑战
                raise ActivityBattleError("困难挑战未完成")  # 保留已完成关卡的游戏进度
            if not self._wait_stage(index, time_out=60) or not self.wait_until(  # 沿用影拓结算返回详情的超时
                self._hard_cleared, time_out=8, settle_time=0.3, raise_if_not_found=False  # 验证通关星已保存
            ):  # 只有实际写回进度才继续
                raise ActivityBattleError("未确认困难通关")  # 下次执行重新读取星数
        self.log_info("本轮战争回响困难关卡已通关", notify=True)  # 三关都已确认
        return True  # 正常完成独立任务

    def _is_overview(self):  # 总览右上角有关闭按钮，底部有独立的战绩回顾按钮
        close_box = self.box_of_screen(0.94, 0.01, 0.98, 0.07)  # 限制通用关闭模板的搜索位置
        history_box = self.box_of_screen(0.792, 0.935, 0.801, 0.946)  # 取战绩回顾右下角空白底色
        light_gray = {channel: (175, 255) for channel in ("r", "g", "b")}  # 兼容按钮轻微亮度变化
        return self.find_color(light_gray, history_box) and self.find_one(fL.close, box=close_box)  # 活动中心和详情页没有该底色

    def _wait_stage(self, index, time_out=10):  # 在详情页选择并确认目标关卡
        entry_box = self.box_of_screen(*self.CHALLENGE_BUTTON_REGION)  # 详情页的挑战按钮区域
        page = self.wait_until(self._stage_page, time_out=time_out, raise_if_not_found=False)
        if not page:  # 两种目标页面都未出现
            return False  # 页面未就绪
        if page == "overview":  # 从总览重开指定关卡
            self.click_relative(self.STAGE_CARDS[index - 1], 0.60)
            if not self.wait_feature(fL.to_max_produce_num, box=entry_box, time_out=10, raise_if_not_found=False):
                return False  # 关卡详情未加载
        tab_x = self.STAGE_TABS[index - 1]  # 取对应标签中心
        self.click_relative(tab_x, 0.04)  # 选中当轮对应关卡
        tab = self.box_of_screen(tab_x + 0.018, 0.014, tab_x + 0.031, 0.023)  # 避开标签文字和左侧装饰
        if not self.wait_color(self.WHITE, tab, time_out=5):  # 先确认选中的确是目标关卡
            return False  # 等待稳定无法代替页面状态判断
        stars = self.box_of_screen(0.116, 0.149, 0.195, 0.182)  # 仅监测星数行，避开大面积动态背景
        return self.wait_ui_stable(method="pixel", threshold=3, box=stars, max_wait=5, refresh_interval=0.15)  # 等待新关卡的星数绘制稳定

    def _stage_page(self):  # 结算可能返回总览或关卡详情
        if self._is_overview():  # 总览有战绩回顾按钮
            return "overview"  # 需要再打开指定关卡
        entry_box = self.box_of_screen(*self.CHALLENGE_BUTTON_REGION)  # 详情页有挑战按钮
        if self.find_one(fL.to_max_produce_num, box=entry_box):  # 确认详情可用
            return "detail"  # 可以切换顶部关卡标签
        return None  # 转场期间继续等待

    def _hard_cleared(self):  # 用第二颗星判断困难通关
        center = self.box_of_screen(0.154, 0.161, 0.159, 0.170)  # 1920×1080 下约为第二颗星中心 10×10 像素
        return self.find_color(self.WHITE, center)  # 空心星轮廓留在采样区外

    def _challenge(self):  # 从详情页启动战斗并处理成功结算
        self._click_challenge_and_enter()  # 共用详情按钮与编队确认
        return self.battle_and_exit(transition_recovery=self._dismiss_battle_dialog)  # 加载期间也能关闭说明

    def _exit_activity_battle(self):  # 战争回响的结算采用白色对勾
        box = self.box_of_screen(0.844, 0.873, 0.875, 0.923)  # 对勾只用于定位「完成」
        if not self.wait_feature(  # 先确认结算按钮已稳定
            fL.select_confirm, box=box, time_out=10, settle_time=0.5, raise_if_not_found=False,
        ):  # 等待白色对勾
            return False  # 未确认结算按钮
        return self._click_until_transition(  # 共用演武的点击、重试和页面验证
            lambda: self.find_one(fL.select_confirm, box=box),  # 只在按钮可见时重试
            lambda wait: self.wait_until(self._stage_page, time_out=wait, raise_if_not_found=False),
            point=(0.906, 0.898), timeout=60,  # 点按钮主体并确认返回
        )

from src.core.BattleConfig import KEY_COMBAT_720P
from src.data.FeatureList import FeatureList as fL  # 复用副本按钮模板
from src.tasks.mixin.battle_mixin import BattleMixin  # 提供入场与自动战斗
from src.tasks.mixin.search_mixin import SearchMixin  # 提供触碰点搜索


class ActivityBattleError(RuntimeError):
    """活动或挑战未达到预期状态。"""


class ActivityBattleTask(SearchMixin, BattleMixin):
    """活动战斗流程。

    run_activity_battle()
    ├─ ensure_main()                         恢复主界面
    ├─ _open_activity_entry()                打开活动入口并检查状态
    ├─ _open_stage_selection()               打开关卡选择页
    └─ _run_activity_stages()                安排关卡与活动收尾
       └─ 遍历 stages
          ├─ _select_stage_for_battle(stage) 选择关卡和难度
          ├─ stage_skip_checks              顺序检查，任一满足则跳过
          └─ run_stage_battle(stage)         配队、入场、战斗
             └─ stage_result_handlers       首个匹配者退出结算并核对返回页面

    stage 由子类定义，可以是关卡编号、界面定位结果或包含难度的元组。
    两个列表由子类初始化赋值，回调均接收 stage。
    结算处理器返回 None 表示未匹配，True/False 表示结算处理成功/失败，不代表挑战胜负。
    """

    CHALLENGE_BUTTON_REGION = (0.934, 0.881, 0.977, 0.965)  # 详情和编队页共用的右下角图标区域
    BATTLE_DIALOG_CLOSE_REGION = None

    def __init__(self, *args, **kwargs):  # 为每个任务实例独立保存处理顺序
        super().__init__(*args, **kwargs)  # 初始化任务和战斗配置
        self.stage_skip_checks = []  # 子类提供接收 stage 的跳过条件
        self.stage_result_handlers = []  # 子类提供识别、退出和核对页面的处理器

    def run(self):
        try:
            return self.run_activity_battle()
        except ActivityBattleError as error:
            self.mark_task_failure(str(error))
            return False

    def run_activity_battle(self, *, stages=None, transition_recovery=None):
        """运行完整活动，或处理调用方已进入的一批关卡。"""
        if stages is None:
            self.ensure_main(time_out=400)
            if self._open_activity_entry() is False or self._open_stage_selection() is False:
                return None
            return self._run_activity_stages()
        for stage in stages:
            if not self._select_stage_for_battle(stage):
                continue
            if any(check(stage) for check in self.stage_skip_checks):  # 首个满足的条件跳过当前关卡
                continue  # 后续条件无需执行
            if not self.run_stage_battle(stage, transition_recovery=transition_recovery):
                return self._handle_stage_failure("战斗未正常完成")
        return True

    def _open_activity_entry(self):
        if not self._select_activity(self._activity_entry_matcher()):
            raise ActivityBattleError("未找到活动入口")

    def _run_activity_stages(self):
        if not self.run_activity_battle(
            stages=self._activity_stages(),
            transition_recovery=self._recover_battle_entry,
        ):
            return False
        self._on_activity_completed()
        return True

    def _handle_stage_failure(self, reason):
        raise ActivityBattleError(reason)

    def _activity_entry_matcher(self):
        """提供活动中心条目的 OCR 匹配词。"""
        raise NotImplementedError

    def _open_stage_selection(self):
        """进入可选关的活动页面。"""
        raise NotImplementedError

    def _activity_stages(self):
        """按处理顺序提供本轮关卡。"""
        raise NotImplementedError

    def _select_stage_for_battle(self, stage):
        """选择关卡和难度，无法选择时抛出异常。"""
        raise NotImplementedError

    def _on_activity_completed(self):
        """所有关卡处理后执行活动专属收尾。"""

    def run_stage_battle(self, stage, transition_recovery=None):
        """从已选关卡确认编队，等待入场、战斗并退出结算。"""
        self._open_team_selection()
        self._confirm_team()
        return self.battle_and_exit(stage, transition_recovery=transition_recovery)

    def _select_activity(self, matcher):
        """在活动中心左侧列表查找可能换位的活动入口。"""
        self.press_key("f7")
        return self.wait_click_ocr(match=matcher, box=self.box.left, time_out=5)

    def _find_battle_dialog_close(self, *, current_frame=False):
        """入场恢复只检查当前帧，正式进入战场时等待关闭图标稳定。"""
        if self.BATTLE_DIALOG_CLOSE_REGION is None:
            return None
        box = self.box_of_screen(*self.BATTLE_DIALOG_CLOSE_REGION)
        if current_frame:
            return self.find_one(fL.close_white, box=box, use_gray_scale=True)
        return self.wait_feature(
            fL.close_white,
            box=box,
            use_gray_scale=True,
            time_out=2,
            settle_time=0.2,
            raise_if_not_found=False,
        )

    def _dismiss_battle_dialog(self, *, current_frame=False):
        close = self._find_battle_dialog_close(current_frame=current_frame)
        if close is not None:
            self.click(close, after_sleep=0.2)
            return True
        return False

    def _open_team_selection(self):
        if not self._click_challenge_button(fL.to_max_produce_num):
            self.log_info("未能找到挑战开始按钮")
            raise ActivityBattleError("未能找到挑战开始按钮")

    def _confirm_team(self):
        if not self._click_challenge_button(fL.give_gift):
            self.log_info("未能进入战斗")
            raise ActivityBattleError("未能进入战斗")

    def _click_challenge_button(self, feature):  # 点击详情或编队页的对应按钮
        return self.wait_click_feature(  # 模板区分白色箭头和黄色对勾
            feature=feature,
            box=self.box_of_screen(*self.CHALLENGE_BUTTON_REGION),
            time_out=10,
            settle_time=0.5,
            raise_if_not_found=False,
        )

    def _recover_battle_entry(self):
        retried = self._retry_entry()
        if self.get_battle_config(KEY_COMBAT_720P, False) is True:
            # wait_space 每次恢复前都会刷新画面，点击编队后不再用旧帧判断弹窗。
            if not retried:
                self._dismiss_battle_dialog(current_frame=True)
            return
        self._dismiss_battle_dialog()

    def _retry_entry(self):  # 加载等待期间只重试仍在画面上的编队按钮
        button = self.find_one(feature=fL.give_gift, box=self.box_of_screen(*self.CHALLENGE_BUTTON_REGION))
        if button:
            self.log_info("挑战入场按钮仍在，重试入场")
            self.click(button, after_sleep=0.5)
            return True
        return False

    def _click_until_transition(self, locate, wait_target, point=None, timeout=15):
        """原按钮仍可见时才重试，成功条件由调用方提供。"""
        for _ in range(3):
            button = locate()
            if not button:
                break
            if point is None:
                self.click_box(button)
            else:
                self.click_relative(*point)
            state = wait_target(min(3, timeout))
            if state:
                return state
        return wait_target(timeout)

    def battle_and_exit(self, stage, transition_recovery=None):
        """等待入场、触碰开战、自动战斗并点击该副本的结算按钮。"""
        if not self.wait_battle_space(transition_recovery=transition_recovery):
            return False
        try:
            self._fight_in_battle_space()
        except ActivityBattleError:
            return False
        return self._handle_stage_result(stage)  # 结算处理器同时负责退出和核对落点

    def _fight_in_battle_space(self):
        # HUD 可能先于说明弹窗出现，短暂等待可选的关闭图标。
        self._dismiss_battle_dialog()
        if not self.start_touch_challenge():
            raise ActivityBattleError("未能找到触碰点或启动挑战")
        if not self.auto_battle():
            raise ActivityBattleError("未确认战斗结算")

    def _handle_stage_result(self, stage):  # 等待首个匹配的结算处理器
        def dispatch():  # 每轮按子类配置的顺序匹配
            for handler in self.stage_result_handlers:  # 同一结算只交给首个匹配者
                result = handler(stage)  # 处理器负责退出并确认对应返回页面
                if result is not None:  # False 也表示已匹配，不能继续尝试其他处理器
                    return (result,)  # 包装失败结果，让等待立即结束
            return None  # 尚无结算条件匹配，刷新画面后继续等待

        result = self.wait_until(dispatch, time_out=10, raise_if_not_found=False)  # 保留原结算等待上限
        return bool(result and result[0])  # 未匹配超时或退出核对失败均停止当前活动

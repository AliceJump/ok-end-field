from src.data.FeatureList import FeatureList as fL  # 复用副本按钮模板
from src.tasks.mixin.battle_mixin import BattleMixin  # 提供入场与自动战斗
from src.tasks.mixin.search_mixin import SearchMixin  # 提供触碰点搜索


class ActivityBattleError(RuntimeError):
    """活动或挑战未达到预期状态。"""


class ActivityBattleTask(SearchMixin, BattleMixin):
    """活动战斗的通用流程。

    完整活动先恢复主界面、选择活动并进场，再逐关完成选关、
    确认编队、等待入场、战斗、退出结算和结果检查。

    子类提供活动入口、关卡选择和结果判定。需要分批挑战的活动
    可以在进场后传入 stages，复用单批关卡循环。影拓用这种方式
    在普通关批次之间安排苦难撤离、领奖和重新进场。
    """

    CHALLENGE_BUTTON_REGION = (0.934, 0.881, 0.977, 0.965)  # 详情和编队页共用的右下角图标区域
    BATTLE_DIALOG_CLOSE_REGION = None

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
            if self._select_activity_for_battle() is False or self._enter_activity() is False:
                return None
            return self._run_activity_stages()
        for stage in stages:
            if not self._select_stage_for_battle(stage):
                continue
            if not self.run_stage_battle(transition_recovery=transition_recovery):
                return self._handle_stage_failure("战斗未正常完成")
            if self._confirm_stage_result(stage) is False:
                return self._handle_stage_failure("未能返回关卡详情页")
        return True

    def _select_activity_for_battle(self):
        if not self._select_activity(self._activity_entry_matcher()):
            raise ActivityBattleError("未找到活动入口")

    def _run_activity_stages(self):
        if not self.run_activity_battle(
            stages=self._activity_stages(), transition_recovery=self._dismiss_battle_dialog,
        ):
            return False
        self._on_activity_completed()
        return True

    def _handle_stage_failure(self, reason):
        raise ActivityBattleError(reason)

    def _activity_entry_matcher(self):
        """提供活动中心条目的 OCR 匹配词。"""
        raise NotImplementedError

    def _enter_activity(self):
        """进入可选关的活动页面。"""
        raise NotImplementedError

    def _activity_stages(self):
        """按处理顺序提供本轮关卡。"""
        raise NotImplementedError

    def _select_stage_for_battle(self, stage):
        """选择关卡和难度。返回 False 跳过已完成的关卡。"""
        raise NotImplementedError

    def _confirm_stage_result(self, stage):
        """退出结算后验证该关的进度。"""
        raise NotImplementedError

    def _on_activity_completed(self):
        """所有关卡处理后执行活动专属收尾。"""

    def run_stage_battle(self, transition_recovery=None):
        """从已选关卡确认编队，等待入场、战斗并退出结算。"""
        self._open_team_selection()
        self._confirm_team()
        return self.battle_and_exit(transition_recovery=transition_recovery)

    def _select_activity(self, matcher):
        """在活动中心左侧列表查找可能换位的活动入口。"""
        self.press_key("f7")
        return self.wait_click_ocr(match=matcher, box=self.box.left, time_out=5)

    def _find_battle_dialog_close(self):
        """在活动指定区域等待反色模板稳定命中。"""
        if self.BATTLE_DIALOG_CLOSE_REGION is None:
            return None
        return self.wait_feature(
            fL.close,
            box=self.box_of_screen(*self.BATTLE_DIALOG_CLOSE_REGION),
            use_gray_scale=True,
            frame_processor=lambda crop: 255 - crop,
            time_out=2,
            settle_time=0.2,
            raise_if_not_found=False,
        )

    def _dismiss_battle_dialog(self):
        close = self._find_battle_dialog_close()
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
            feature=feature, box=self.box_of_screen(*self.CHALLENGE_BUTTON_REGION),
            time_out=10, settle_time=0.5, raise_if_not_found=False,
        )

    def _retry_entry(self):  # 加载等待期间只重试仍在画面上的编队按钮
        button = self.find_one(feature=fL.give_gift, box=self.box_of_screen(*self.CHALLENGE_BUTTON_REGION))
        if button:
            self.log_info("挑战入场按钮仍在，重试入场")
            self.click(button, after_sleep=0.5)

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

    def battle_and_exit(self, transition_recovery=None):
        """等待入场、触碰开战、自动战斗并点击该副本的结算按钮。"""
        if not self.wait_battle_space(transition_recovery=transition_recovery):
            return False
        try:
            self._fight_in_battle_space()
        except ActivityBattleError:
            return False
        if not self._exit_activity_battle():
            self.log_info("未能退出按钮")
            return False
        return True

    def _fight_in_battle_space(self):
        # HUD 可能先于说明弹窗出现，短暂等待可选的关闭图标。
        self._dismiss_battle_dialog()
        if not self.start_touch_challenge():
            raise ActivityBattleError("未能找到触碰点或启动挑战")
        if not self.auto_battle():
            raise ActivityBattleError("未确认战斗结算")

    def _exit_activity_battle(self):
        return self.wait_click_feature(
            feature=fL.left_battle,
            vertical_variance=0.1,
            time_out=10,
            settle_time=0.5,
            raise_if_not_found=False,
        )

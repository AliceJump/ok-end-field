from src.data.FeatureList import FeatureList as fL  # 复用副本按钮模板
from src.tasks.mixin.battle_mixin import BattleMixin  # 提供入场与自动战斗
from src.tasks.mixin.search_mixin import SearchMixin  # 提供触碰点搜索


CHALLENGE_BUTTON_REGION = (0.934, 0.881, 0.977, 0.965)  # 详情和编队页共用的右下角图标区域


class ActivityBattleError(RuntimeError):
    """活动或挑战未达到预期状态。"""


class ActivityBattleTask(SearchMixin, BattleMixin):
    """活动战斗的任务入口、活动中心导航与副本流程。"""

    BATTLE_DIALOG_CLOSE_REGION = None

    def run(self):
        try:
            return self.run_activity_battle()
        except ActivityBattleError as error:
            self.mark_task_failure(str(error))
            return False

    def run_activity_battle(self):
        """由活动任务处理入口后的关卡选择、进度和奖励。"""
        raise NotImplementedError

    def _select_activity(self, matcher):
        """在活动中心左侧列表查找可能换位的活动入口。"""
        self.press_key("f7")
        return self.wait_click_ocr(match=matcher, box=self.box.left, time_out=5)

    def _mechanics_close_button(self):
        """在活动指定区域反色匹配白色关闭叉。"""
        if self.BATTLE_DIALOG_CLOSE_REGION is None:
            return None
        return self.find_one(
            fL.close,
            box=self.box_of_screen(*self.BATTLE_DIALOG_CLOSE_REGION),
            use_gray_scale=True,
            frame_processor=lambda crop: 255 - crop,
        )

    def _dismiss_battle_dialog(self):
        close = self._mechanics_close_button()
        if close:
            self.click(close, after_sleep=0.2)

    def _click_challenge_and_enter(self):
        if not self._click_challenge_button(fL.to_max_produce_num):
            self.log_info("未能找到挑战开始按钮")
            raise ActivityBattleError("未能找到挑战开始按钮")
        if not self._click_challenge_button(fL.give_gift):
            self.log_info("未能进入战斗")
            raise ActivityBattleError("未能进入战斗")

    def _click_challenge_button(self, feature):  # 点击详情或编队页的对应按钮
        return self.wait_click_feature(  # 模板区分白色箭头和黄色对勾
            feature=feature, box=self.box_of_screen(*CHALLENGE_BUTTON_REGION),
            time_out=10, settle_time=0.5, raise_if_not_found=False,
        )

    def _retry_entry(self):  # 加载等待期间只重试仍在画面上的编队按钮
        button = self.find_one(feature=fL.give_gift, box=self.box_of_screen(*CHALLENGE_BUTTON_REGION))
        if button:
            self.log_info("挑战入场按钮仍在，重试入场")
            self.click(button, after_sleep=0.5)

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

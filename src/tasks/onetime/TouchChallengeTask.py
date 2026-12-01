from src.data.FeatureList import FeatureList as fL  # 复用副本按钮模板
from src.tasks.mixin.battle_mixin import BattleMixin  # 提供入场与自动战斗
from src.tasks.mixin.search_mixin import SearchMixin  # 提供触碰点搜索


CHALLENGE_BUTTON_REGION = (0.934, 0.881, 0.977, 0.965)  # 详情和编队页共用的右下角图标区域


class TouchChallengeTask(SearchMixin, BattleMixin):  # 可触碰光点开战的副本基类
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

    def battle_and_exit(
        self, transition_recovery=None, *, entry_timeout=300, on_enter=None,
        exit_feature=fL.left_battle, exit_box=None, exit_timeout=10,
    ):
        """等待入场、触碰开战、自动战斗并点击该副本的结算按钮。"""
        if not self.wait_battle_space(transition_recovery=transition_recovery, time_out=entry_timeout):
            return False
        if on_enter is not None:  # 可清除已进入战场但仍覆盖 HUD 的弹窗
            on_enter()
        if not self.start_touch_challenge() or not self.auto_battle():
            return False
        if not self.wait_click_feature(
            feature=exit_feature,
            box=exit_box,
            vertical_variance=0.1 if exit_box is None else 0,
            time_out=exit_timeout,
            settle_time=0.5,
            raise_if_not_found=False,
        ):
            self.log_info("未能退出按钮")
            return False
        return True

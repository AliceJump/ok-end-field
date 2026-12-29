from qfluentwidgets import FluentIcon

from src.core.BattleConfig import KEY_COMBAT_720P
from src.core.learning.policy import learning_epoch
from src.data.FeatureList import FeatureList as fL
from src.icons import Icons
from src.tasks.mixin.battle_mixin import BattleMixin
from src.tasks.mixin.common import Common
from src.tasks.mixin.demo_level_mixin import DemoLevelMixin
from src.tasks.mixin.navigation_learning import align_initial_target
from src.tasks.mixin.workflow_learning import demo_entry_after_transfer, take_workflow_context
from src.tasks.navigation.mixin.map_mixin import MapMixin
from src.tasks.navigation.mixin.zip_line_mixin import ZipLineMixin


class DemoBattleTask(DemoLevelMixin, Common, MapMixin, ZipLineMixin, BattleMixin):
    """演算任务：执行演武集算，日常任务经 DailyFeature 接入。"""

    combat_720p_pause_exit_node = "TrialOfSwordmancyFightFinish"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "演算"
        self.icon = Icons.SwordChallenge
        self.group_name = "日常任务"
        self.group_icon = FluentIcon.CALENDAR
        self.description = "执行演武集算任务：自动抽取关卡并战斗。"
        self.left_time = True

    def battle_demo(self):
        if not self.go_to_demo_graphic():
            return False
        if not self.left_time:
            self.log_info("没有次数了，结束任务")
            return True
        if not self._demo_click_track_and_transfer():
            return False
        if not self.enter_page():
            return False
        max_time = 3
        once_double_reward = False
        for _ in range(max_time):
            level = self.read_level()
            if level < 0:
                return False
            refresh_times = 0
            this_time_double_reward = False
            while level <= 5:
                refresh_times += 1
                level = self.click_random_and_wait_level_change(level, draw_count=refresh_times)
                if level < 0:
                    return False
                if ((refresh_times == 2 and level >= 8) or once_double_reward) and not this_time_double_reward:
                    self.log_info(f"已刷新 {refresh_times} 次，当前等级 {level}，开启双倍奖励")
                    self.wait_click_feature(feature=fL.demo_double_open, time_out=10, raise_if_not_found=False)
                    this_time_double_reward = True
            if not this_time_double_reward:
                once_double_reward = True
            combat_720p = self.get_battle_config(KEY_COMBAT_720P, False) is True
            if combat_720p:
                from src.combat_720p.combat import prepare_trial, trial_won

                if not prepare_trial(self):
                    self.mark_task_failure("720P 演算编队确认未完成")
                    return False
            else:
                self.wait_click_feature(feature=fL.start_demo, time_out=10, raise_if_not_found=False, click_after_delay=0.5)
                if not self.wait_click_feature(
                    feature=fL.give_gift,
                    time_out=10,
                    raise_if_not_found=False,
                    settle_time=1,
                    box=self.box_of_screen(0.944, 0.900, 0.969, 0.941),
                ):
                    self.mark_task_failure("未找到进入战斗按钮")
                    return False
                self.ensure_main()
            if self.auto_battle() is False and combat_720p:
                self.mark_task_failure("720P 自动战斗未完成")
                return False
            if combat_720p and not trial_won(self):
                self.mark_task_failure("720P 演算未确认胜利，已停止重新挑战")
                return False
            if not self.wait_click_feature(
                feature=fL.restart_battle, vertical_variance=0.1, time_out=5, raise_if_not_found=False
            ) and not self.wait_click_feature(
                feature=fL.restart_battle,
                box=self.box_of_screen(0.550, 0.885, 0.573, 0.950),
                time_out=5,
                raise_if_not_found=False,
            ):
                self.mark_task_failure("未找到『重新挑战』按钮，可能战斗尚未结束")
                return False
        self.click_confirm(time_out=3)
        return True

    def click_random_and_wait_level_change(self, previous_level, draw_count, max_retry=3):
        for retry_index in range(max_retry):
            if not self.wait_click_feature(
                feature=fL.demo_random_button,
                time_out=10,
                raise_if_not_found=False,
                click_after_delay=0.5,
            ):
                self.log_warning("未找到演算随机按钮")
                return -1

            # 第三抽可能弹出奖励翻倍选项的确认框。
            if draw_count == 3:
                # 玩家可能已关闭确认提示；是否抽取成功由后续等级变化判断。
                if self.click_confirm(time_out=1):
                    self.log_info("已点击第三抽确认按钮，等待等级变化")
                else:
                    self.log_info("未找到第三抽确认按钮，继续等待等级变化")

            current_level = self.wait_level_change(previous_level, time_out=4)
            if current_level is not None:
                return current_level

            self.log_warning(f"第 {retry_index + 1} 次点击随机按钮后等级未变化，重试点击")

        self.mark_task_failure("点击随机按钮后等级未变化，可能未点中按钮")
        return -1

    def go_to_demo_graphic(self):
        self.ensure_main()
        self.to_model_area("武陵")
        if not self.wait_click_feature(fL.transaction_overview, time_out=5, raise_if_not_found=False):
            self.mark_task_failure("未能进入总览界面")
            return False
        self.wait_ui_stable(refresh_interval=1)
        demo_enter = None
        for _ in range(4):
            if result := self.wait_feature(
                feature=[fL.daily_demo_enter, fL.demo_left_time],
                box=self.box_of_screen(0.146, 0.094, 0.179, 0.898),
                time_out=2,
                raise_if_not_found=False,
            ):
                demo_enter = result
                break
            else:
                self.log_info("未找到『演算』入口，尝试滑动")
                self.scroll_relative(0.5, 0.5, -2)
        if not demo_enter:
            self.mark_task_failure("未找到『演算』入口，可能界面未加载完全")
            return False
        if demo_enter.name == fL.daily_demo_enter:
            self.left_time = False
            return True
        for _ in range(2):
            if self.wait_click_feature(
                feature=fL.view_location,
                time_out=10,
                raise_if_not_found=False,
                click_after_delay=0.5,
                box=self.box_of_screen(
                    0.5, demo_enter.y / self.height, 1, demo_enter.y / self.height + (0.272 - 0.109)
                ),
            ):
                break
            self.click(demo_enter)
        return True

    def _demo_click_track_and_transfer(self):
        """点击『追踪』按钮，进入地图并传送至最近传送点。"""
        epoch = learning_epoch()
        if not self.to_near_transfer_point(need_track=True, need_reserve_icon_name=fL.clear_page_demo_battle):
            self.mark_task_failure("未能找到传送点，无法继续")
            return False
        self.ensure_main()
        entry = demo_entry_after_transfer(self, epoch=epoch)
        context, confidence = take_workflow_context(self, entry, fL.demographic_follow)
        if not align_initial_target(
            self, context, fL.demographic_follow, confidence=confidence, ocr=False, raise_if_fail=False
        ):
            self.mark_task_failure("未找到『进入演算』目标，可能尚未找到正确路线")
            return False
        if not self.navigate_until_target(
            target=fL.enter_demo, nav=fL.demographic_follow, target_is_ocr=False, target_vertical_variance=0.05
        ):
            self.mark_task_failure("未能进入『进入演算』目标，可能尚未找到正确路线")
            return False
        return True

    def enter_page(self):
        """进入关卡选择界面，等待UI稳定。"""
        if not self.wait_click_feature(
            feature=fL.enter_demo,
            time_out=10,
            raise_if_not_found=False,
            box=self.box_of_screen(0.653, 0.574, 0.679, 0.817),
            settle_time=1,
            alt=True,
        ):
            self.mark_task_failure("未找到『进入演算』按钮，可能还没到关卡入口页")
            return False
        self.wait_ui_stable(refresh_interval=1)
        return True

    def run(self):
        self.ensure_main(time_out=420)
        return self.battle_demo()

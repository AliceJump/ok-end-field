import time

from ok import Logger, TriggerTask

from src.core.BattleConfig import KEY_COMBAT_720P
from src.icons import Icons
from src.image.enemy_health_probe import KEY_SAVE_ENEMY_PRESENCE_FRAMES
from src.tasks.mixin.battle_mixin import BattleMixin
from src.tasks.onetime.AutoCombatLogic import AutoCombatLogic

logger = Logger.get_logger(__name__)


# 自动战斗主逻辑独立类


# 原有任务类调用独立逻辑
class AutoCombatTask(BattleMixin, TriggerTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "自动战斗"
        self.description = "自动检测战斗开始和结束，使用说明参见选项"
        self.icon = Icons.Battle

        self.default_config.update(
            {
                KEY_SAVE_ENEMY_PRESENCE_FRAMES: False,
            }
        )
        self.config_description.update(
            {
                KEY_SAVE_ENEMY_PRESENCE_FRAMES: (
                    "保存每一次敌人存在检测使用的当前帧，并在图片上绘制本次实际扫描区域、"
                    "命中的血条像素框和最终判定状态。每张 PNG 会生成一个完全同 stem 的"
                    " .inform.json，记录每个扫描区域的 hit/miss 和精确像素坐标；"
                    "文件保存在 screenshots/enemy_presence。用于排查误检，开启后会快速产生大量文件。"
                ),
            }
        )

        self._combat_logic = AutoCombatLogic(self)

    _combat_720p_retry_at = 0.0
    _combat_720p_saved_schedule = None

    def should_trigger(self):
        if self._combat_720p_retry_at:
            remaining = self._combat_720p_retry_at - time.monotonic()
            if remaining <= 0:
                self._combat_720p_retry_at = 0.0
            elif self.get_battle_config(KEY_COMBAT_720P, False) is True:
                # next_trigger_delay 用墙钟。只映射剩余时间，失败时最多隔一秒复查模式切换。
                if self._combat_720p_saved_schedule is None:
                    self._combat_720p_saved_schedule = self.trigger_interval, self.last_trigger_time
                self.last_trigger_time = time.time()
                self.trigger_interval = min(remaining, 1.0)
                return False
            if self._combat_720p_saved_schedule is not None:
                self.trigger_interval, self.last_trigger_time = self._combat_720p_saved_schedule
                self._combat_720p_saved_schedule = None
        return super().should_trigger()

    def run(self):
        if self.get_battle_config(KEY_COMBAT_720P, False) is True:
            from src.combat_720p.combat import trigger

            return trigger(self)
        self.check_resolution()
        self._combat_logic.run()

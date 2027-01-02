"""从培养总览查找材料缺口，每场领取后重新读取。"""

from pathlib import Path

from qfluentwidgets import FluentIcon

from src.data.characters_utils import get_localized_name_by_canonical
from src.data.world_map_utils import get_stage_category
from src.image.combo_skill_detector import load_combo_portraits
from src.tasks.mixin.CustomPipelineMixin import CustomPipelineMixin
from src.tasks.onetime.BattleTask import BattleTask

_STAGES = {
    "item_char_break_stage_1_2": ("干员进阶", "低阶"),
    "item_char_break_stage_3_4": ("干员进阶", "高阶"),
    "item_char_skill_level_1_6": ("技能提升", "低阶"),
    "item_char_skill_level_7_12": ("技能提升", "高阶"),
    "item_expcard_stage1_low": ("干员经验", "低阶"),
    "item_expcard_stage2_low": ("干员经验", "高阶"),
    "item_gold": ("钱币收集", None),
    "item_weapon_break_low": ("武器进阶", "低阶"),
    "item_weapon_break_high": ("武器进阶", "高阶"),
    "item_weapon_expcard_low": ("武器经验", None),
    "item_char_skill_specialize_1": ("超距辉映管", None),
    "item_char_skill_specialize_2": ("D96钢", None),
    "item_char_skill_specialize_3": ("快子遴捡晶格", None),
    "item_char_skill_specialize_4": ("象限拟合液", None),
    "item_char_skill_specialize_5": ("三相纳米片", None),
    "item_char_skill_specialize_6": ("跃迁浆体涂片", None),
}


class OperatorGrowthTask(CustomPipelineMixin, BattleTask):
    def _init_battle_config(self):
        self.name = "培养计划"
        self.group_name = "日常任务"
        self.group_icon = FluentIcon.CALENDAR
        self.support_multi_account = True
        self.description = "按游戏内培养总览补刷缺少的材料，每场单倍领取，不使用理智药。"
        self.register_config_groups({"隐藏": [], **self.default_config_group})
        self.avatars = load_combo_portraits().characters
        self.default_config["目标干员"] = "佩丽卡"
        self.config_type["目标干员"] = {"type": "drop_down", "options": sorted(set(self.avatars.values()))}

    def _growth_overrides(self, target):
        name = get_localized_name_by_canonical(self.lang, target) or target
        return {
            "OperatorGrowthTargetName": {"recognition": {"param": {"expected": [name]}}},
            "OperatorGrowthTargetAvatar": {
                "recognition": {
                    "param": {
                        "custom_recognition_param": {
                            "char_ids": [key for key, character in self.avatars.items() if character == target]
                        }
                    }
                }
            },
            "OperatorGrowthClickInsufficientMaterial": {"action": "DoNothing", "next": []},
        }

    def _demand(self, target):
        self.ensure_main()
        result = self.run_task("GrowthOpenMenu", self._growth_overrides(target))
        last = result.nodes[-1]
        if last.name == "OperatorGrowthOverviewUnavailable":
            self.log_info("未找到培养总览入口")
        if last.name != "OperatorGrowthClickInsufficientMaterial":
            return None
        return Path(last.recognition.template).stem

    def get_claim(self):
        # 领取成功后走现有离场分支，禁止直接重开。
        return 0 if super().get_claim() is not None else None

    def run(self):
        target = self.config.get("目标干员") or self.default_config["目标干员"]
        if not self.active_and_send_mouse_delta(0, 0, activate=True, only_activate=True):  # 激活窗口
            self.mark_task_failure("无法激活游戏窗口", self.name)  # 提示激活失败
            return False  # 避免后台操作
        try:  # 确保释放战斗资源
            return self._farm(target)  # 逐场检查
        except TimeoutError as exc:  # 页面识别超时
            self.mark_task_failure(str(exc))  # 保留失败节点
            return False  # 停止刷取
        finally:  # 清理检测器
            self.release_yolo_detector()  # 复用战斗任务清理逻辑

    def _farm(self, target):
        while material := self._demand(target):
            stage, tier = _STAGES[material]
            self._reset_battle_state()
            ctx = self.battle_ctx
            ctx.stage_name = stage
            ctx.category_name = get_stage_category(stage)
            ctx.stage_reward_tier_override = tier
            ctx.today_reward_tier = tier or self.REWARD_TIER_KEEP
            cost = self._battle_stage_cost
            self.log_info(f"{target} 缺少 {material}，目标 {stage}{tier or ''}")
            self._open_index()
            ctx.left_ticket = self.detect_ticket_number()
            if ctx.left_ticket < cost:
                self.log_info("理智不足")
                break
            if not self.to_stage() or not self.battle_space():
                self.mark_task_failure(f"培养计划刷取失败 {stage}")
                return False
        return True

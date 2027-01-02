import math
import re
import traceback
from dataclasses import dataclass
from datetime import datetime
from typing import ClassVar

from ok import TaskDisabledException

from src.cloud.device import browser_selected
from src.core.learning.policy import without_learning
from src.core.sequence_parser import parse_int_sequence, parse_sequence
from src.data.FeatureList import FeatureList as fL
from src.data.world_map import (
    STAGE_CATEGORY_DANGER_REHEARSAL,
    STAGE_CATEGORY_ENERGY_POOLING,
    higher_order_feature_dict,
    stages_cost,
    stages_dict,
    stages_list,
)
from src.data.world_map_utils import get_stage_category, get_world_map_matcher, is_world_map_text
from src.icons import Icons
from src.tasks.mixin.battle_mixin import BattleMixin
from src.tasks.mixin.common import Common
from src.tasks.mixin.gather_learning import (
    gather_entry_after_transfer,
    gather_initial_context,
    gather_retransfer_learning,
    gather_transfer_alignment,
)
from src.tasks.mixin.navigation_detection_scope import NavigationDetectionScope, get_navigation_detection_scope
from src.tasks.mixin.navigation_learning import align_initial_target
from src.tasks.navigation.mixin.map_mixin import MapMixin
from src.tasks.navigation.mixin.zip_line_mixin import ZipLineMixin

MAX_STORAGE_TICKET = 1000
ONE_MEDICINE_RESTORE_ENERGY = 40
# 覆盖淤积点交互菜单的两行完整文字，避免 720p 下截断文字导致 OCR 漏检。
GATHER_INTERACTION_OCR_BOX = (0.679, 0.620, 0.800, 0.769)


@dataclass
class BattleContext:
    """
    战斗上下文类，用于存储和管理战斗相关的状态信息
    """

    stage_name: str = ""  # 关卡名称
    category_name: str = ""  # 战斗类别名称

    left_ticket: int = 0  # 剩余挑战券数量

    extra_run_limit: int = 0  # 额外运行次数限制
    extra_run_count: int = 0  # 已额外运行次数
    is_extra_mode: bool = False  # 是否处于额外模式

    enter_text: str = ""  # 进入文本内容
    no_battle: bool = False  # 是否不进行战斗

    stage_reward_tier_override: str | None = None  # 关卡奖励等级覆盖
    ignore_config_reward_tier: bool = False  # 是否忽略配置的奖励等级
    today_reward_tier: str = ""  # 今日奖励等级


class BattleTask(Common, MapMixin, ZipLineMixin, BattleMixin):
    """刷体力任务：消耗理智刷取培养材料副本，日常任务经 DailyFeature 接入。"""

    # 配置项常量定义
    CFG_STAGE_REWARD_TIER = "体力本奖励档位"
    REWARD_TIER_KEEP = "保持当前"
    REWARD_TIER_LOW = "低阶"
    REWARD_TIER_HIGH = "高阶"
    REWARD_TIER_STAGE_SET: ClassVar[set[str]] = {"干员经验", "干员进阶", "技能提升", "武器进阶"}
    CFG_PRE_ENTER_TEAM_SWITCH = "指定的队伍编号"
    PRE_ENTER_TEAM_SWITCH_NONE = "不换队伍"
    PRE_ENTER_TEAM_SWITCH_TEAM_OPTIONS: ClassVar[list[str]] = ["1", "2", "3", "4", "5"]
    CFG_USE_LIMITED_STAMINA_POTION = "消耗限时体力药"
    CFG_DOUBLE_CLAIM = "优先双倍领取"
    CFG_STAMINA_START_DATE = "刷体力开始日期"
    CFG_STAMINA_CONTINUE_COUNT = "体力刷完后继续刷取次数"

    # 旋转扫不到终点时的脱离遮挡兜底：中键复位 + 按住 D 平移，逐帧检测。
    # 实测 5 轮足够覆盖绝大多数边缘站位；参数不做成配置项——这条路径只在
    # 「旋转已经失败、本来就要判负」时才走，最坏代价只是多花二十秒。
    ESCAPE_ATTEMPTS = 5
    ESCAPE_HOLD_SECONDS = 3.0
    ESCAPE_MOVE_KEY = "d"
    ESCAPE_RESET_DELAY = 0.3  # 中键后等视角回正的时间，再开始平移
    ESCAPE_POLL_INTERVAL = 0.05

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "刷体力"
        self.group_name = "战斗"
        self.group_icon = Icons.Battle
        self.description = "使用说明参见选项，更多用法参见 https://ok-script.com/ok-end-field/docs/体力本/"
        self.icon = Icons.Battle
        self.stages_list = stages_list
        self._reset_battle_state()
        self._init_battle_config()

    def _init_battle_config(self):
        today_str = datetime.now().strftime("%Y-%m-%d")
        self.default_config.update(
            {
                self.CFG_USE_LIMITED_STAMINA_POTION: False,
                "体力本": "干员经验",
                self.CFG_STAGE_REWARD_TIER: self.REWARD_TIER_KEEP,
                self.CFG_STAMINA_START_DATE: today_str,  # 默认当天，可自定义
                "刷本序列": [],  # 为空表示不启用自动轮换
                "仅站桩": False,
                self.CFG_STAMINA_CONTINUE_COUNT: 0,
                self.CFG_DOUBLE_CLAIM: False,
                self.CFG_PRE_ENTER_TEAM_SWITCH: self.PRE_ENTER_TEAM_SWITCH_NONE,
            }
        )
        self.default_config_group.update(
            {
                "体力本配置": [
                    self.CFG_DOUBLE_CLAIM,
                    self.CFG_STAGE_REWARD_TIER,
                    self.CFG_STAMINA_START_DATE,
                    "刷本序列",
                ],
                "淤积点相关选项": ["仅站桩", self.CFG_STAMINA_CONTINUE_COUNT],
                "战斗相关选项": [
                    self.CFG_PRE_ENTER_TEAM_SWITCH,
                ],
            }
        )
        self.config_description.update(
            {
                self.CFG_USE_LIMITED_STAMINA_POTION: (
                    "如果勾选，将优先全部用掉限时为‘小时’的体力药，\n如有‘天’单位的体力药，则按 2*m/n（向上取整）消耗。"
                ),
                "体力本": ("刷取哪个副本。所选副本必须领完所有等级的首通奖励。"),
                self.CFG_STAGE_REWARD_TIER: (
                    "用于『干员经验/干员进阶/技能提升/武器进阶』的奖励档位选择。\n"
                    "保持当前：不切换。\n"
                    "低阶/高阶：点击『前往』后自动打开『切换奖励』并切换。"
                ),
                "仅站桩": (
                    "若启用，则开始挑战后角色原地不动（不输出），\n"
                    "仅对「重度能量淤积点」生效。可以用于建好防御塔情形，避免角色离开副本区域。"
                ),
                self.CFG_STAMINA_START_DATE: (
                    "刷体力自动切换的起始日期，格式如2026-04-05。\n用于计算今天是第几天，配合刷本序列使用。"
                ),
                "刷本序列": ("会根据开始日期自动轮换，留空表示不启用自动轮换。"),
                self.CFG_STAMINA_CONTINUE_COUNT: (
                    "结算时点击「放弃」而非「领取」，不消耗体力。\n只支持能量淤积点。\n0 表示不启用。"
                ),
                self.CFG_PRE_ENTER_TEAM_SWITCH: ("选择要更换的队伍编号。"),
            }
        )
        # 刷本序列选项：包括基础副本名 + 支持档位调整的副本的高阶/低阶版本
        stage_options_with_tiers = []
        for stage in self.stages_list:
            stage_options_with_tiers.append(stage)
            if stage in self.REWARD_TIER_STAGE_SET:
                stage_options_with_tiers.append(f"{stage}{self.REWARD_TIER_LOW}")
                stage_options_with_tiers.append(f"{stage}{self.REWARD_TIER_HIGH}")
        self.config_type["刷本序列"] = {"options_available": stage_options_with_tiers, "allow_duplication": True}
        self.config_type["体力本"] = {
            "type": "cascade_drop_down",
            "options": stages_dict,
        }
        self.config_type[self.CFG_STAGE_REWARD_TIER] = {
            "type": "drop_down",
            "options": [self.REWARD_TIER_KEEP, self.REWARD_TIER_LOW, self.REWARD_TIER_HIGH],
        }
        self.config_type[self.CFG_PRE_ENTER_TEAM_SWITCH] = {
            "type": "drop_down",
            "options": [self.PRE_ENTER_TEAM_SWITCH_NONE, *self.PRE_ENTER_TEAM_SWITCH_TEAM_OPTIONS],
        }
        task_group = {"隐藏": []}
        all_groups = {
            **task_group,
            **self.default_config_group,
            **{"其他配置": ["多账户模式", "发生异常时终止游戏", "仅退出游戏"]},
        }
        self.register_config_groups(all_groups)

    def _switch_team_before_reenter(self):
        mode = str(self.config.get(self.CFG_PRE_ENTER_TEAM_SWITCH, self.PRE_ENTER_TEAM_SWITCH_NONE) or "").strip()
        if mode == self.PRE_ENTER_TEAM_SWITCH_NONE:
            return
        if mode not in self.PRE_ENTER_TEAM_SWITCH_TEAM_OPTIONS:
            self.log_info(f"未知换队模式: {mode}，已跳过")
            return

        selected_team = mode
        expected_text = f"0{selected_team}"
        team_switch_box = self.box_of_screen(0.0, 968 / 1080, 650 / 1920, 1.0, name="team_switch_left_bottom")
        expected_pattern = re.compile(rf"\b{re.escape(expected_text)}\b")

        self.log_info(f"准备换队: 指定目标={expected_text}")
        results = self.wait_ocr(
            match=expected_pattern,
            box=team_switch_box,
            time_out=3,
            raise_if_not_found=False,
        )
        if not results:
            self.log_info(f"未识别到换队伍文本: {expected_text}")
            return

        self.click(results[0])
        self.log_info(f"已识别并点击换队伍文本: {expected_text}")

    def _switch_team_before_activate_for_gather(self):
        mode = str(self.config.get(self.CFG_PRE_ENTER_TEAM_SWITCH, self.PRE_ENTER_TEAM_SWITCH_NONE) or "").strip()
        if mode == self.PRE_ENTER_TEAM_SWITCH_NONE:
            return

        self.ensure_main()
        self.press_key("u")

        # 先换队，再处理出战按钮。
        self._switch_team_before_reenter()

        self.wait_click_feature(
            feature=fL.give_gift,
            box=self.box_of_screen(0.940, 0.891, 0.983, 0.956),
            time_out=3,
            raise_if_not_found=False,
            settle_time=1,
        )

        self.ensure_main()

    def _reset_battle_state(self):
        self.battle_ctx = BattleContext(today_reward_tier=self.REWARD_TIER_KEEP)

    @property
    def _battle_stage_cost(self):
        return stages_cost[self.battle_ctx.category_name]

    def _split_stage_name_and_reward_tier(self, raw_stage_name):
        stage_name = str(raw_stage_name or "").strip()
        if stage_name.endswith(self.REWARD_TIER_LOW):
            return stage_name[: -len(self.REWARD_TIER_LOW)].strip(), self.REWARD_TIER_LOW
        if stage_name.endswith(self.REWARD_TIER_HIGH):
            return stage_name[: -len(self.REWARD_TIER_HIGH)].strip(), self.REWARD_TIER_HIGH
        return stage_name, None

    def _format_stage_with_reward_tier(self, stage_name, reward_tier=None):
        if reward_tier in (self.REWARD_TIER_LOW, self.REWARD_TIER_HIGH):
            return f"{stage_name}{reward_tier}"
        return stage_name

    def _open_index(self):
        """F8 打开索引页面。"""
        self.ensure_main()
        self.press_key("f8")
        self.wait_click_ocr(match=self.lang.daily_battle_mixin.k_79f91106, time_out=7, box=self.box.top, log=True)

    def _transfer_to_gather_stage(self):
        """Perform the same physical transfer for challenge and reward recovery."""
        transferred = self.to_near_transfer_point(need_track=True, need_reserve_icon_name=fL.clear_page_gather)
        self.ensure_main()
        return transferred

    def _click_track_and_transfer(self):
        """点击『追踪』按钮，进入地图并传送至最近传送点。"""
        transferred = self._transfer_to_gather_stage()
        return gather_entry_after_transfer(self, transferred)

    def _navigate_via_zip_line(self, initial_entry=None):
        """若配置了滑索路线，则通过滑索移动至目标。"""
        zip_line_str = self.get_zip_line_config_value(self.battle_ctx.stage_name)
        if zip_line_str:
            self.wait_click_ocr(
                match=self.lang.daily_battle_mixin.k_b0e3a2da,
                time_out=10,
                after_sleep=2,
                recheck_time=1,
                box=self.box.bottom_right,
                log=True,
                alt=True,
            )
            zip_line_list = parse_int_sequence(zip_line_str)
            context = gather_initial_context(self, initial_entry, distances=zip_line_list)
            self.zip_line_list_go(
                zip_line_list,
                need_scroll=self.zip_line_scroll_enabled(),
                target=([fL.gather_icon_out_map, fL.gather_icon_out_map2], "feature"),
                config_key=self.battle_ctx.stage_name,
                **(
                    {"target_learning_context": context, "target_learning_epoch": initial_entry.epoch}
                    if context is not None
                    else {}
                ),
            )
            return True
        return False

    def _resolve_stage_from_sequence(self):
        """
        根据日期和刷本序列自动决定今日副本及奖励档位。
        """
        stage_name = self.config.get("体力本")
        stage_reward_tier_override = None
        ignore_config_reward_tier = False

        seq = self.config.get("刷本序列", [])
        self.log_info(f"检测到刷本序列配置: {seq if seq else '(空)'}")
        start_date = self.config.get(self.CFG_STAMINA_START_DATE, "2026-04-05")
        auto_stage = None
        explain = ""

        try:
            if seq:
                seq_list = parse_sequence(seq)
                self.log_info(f"刷本序列解析结果: {seq_list}")

                seq_with_tier_list = [
                    self._format_stage_with_reward_tier(*self._split_stage_name_and_reward_tier(s)) for s in seq_list
                ]
                self.log_info(f"刷本序列标准化: {seq_with_tier_list}")

                # 如果有任何无效副本名，全部放弃自动轮换
                invalid_stages = []
                for raw_stage in seq_list:
                    parsed_stage_name, parsed_tier = self._split_stage_name_and_reward_tier(raw_stage)
                    if parsed_stage_name not in self.stages_list or (
                        parsed_tier and parsed_stage_name not in self.REWARD_TIER_STAGE_SET
                    ):
                        invalid_stages.append(raw_stage)

                if invalid_stages:
                    explain = f"刷体力自动选择失败：刷本序列包含无效副本名 {invalid_stages}，已使用原配置体力本"
                else:
                    today = datetime.now().date()
                    try:
                        start = datetime.strptime(start_date, "%Y-%m-%d").date()
                    except Exception as e:
                        self.log_info(f"刷体力开始日期解析失败: {e}，已使用默认配置体力本")
                        self.battle_ctx.stage_name = stage_name
                        self.battle_ctx.stage_reward_tier_override = None
                        self.battle_ctx.ignore_config_reward_tier = False
                        return
                    if start_date and today < start:
                        explain = (
                            f"刷体力自动选择失败：开始日期 {start_date} 在未来（今天 {today}），已使用原配置体力本"
                        )
                    elif not seq_list:
                        explain = "刷体力自动选择失败：刷本序列为空，已使用原配置体力本"
                    else:
                        days = (today - start).days
                        idx = days % len(seq_list)
                        raw_auto_stage = seq_list[idx]
                        auto_stage, stage_reward_tier_override = self._split_stage_name_and_reward_tier(raw_auto_stage)
                        ignore_config_reward_tier = True
                        self.log_info(
                            f"今日刷本序列命中: 原始项={raw_auto_stage}, "
                            f"关卡={auto_stage}, 奖励档位={stage_reward_tier_override or self.REWARD_TIER_KEEP}"
                        )
                        tier_hint = f"，奖励档位：{stage_reward_tier_override}" if stage_reward_tier_override else ""
                        explain = (
                            f"刷体力自动选择: 今天是第{days + 1}天，"
                            f"命中序列项：{raw_auto_stage}，"
                            f"今日副本：{auto_stage}{tier_hint}。"
                        )
        except Exception as e:
            if isinstance(e, TaskDisabledException):
                raise
            self.log_info(f"刷体力自动选择异常: {e}\n{traceback.format_exc()}")

        if auto_stage:
            stage_name = auto_stage
            self.log_info(explain)
        elif not seq:
            # 用户未配置刷本序列属正常用法（直接用手动配置的体力本），不要打成"失败"
            self.log_info("未配置刷本序列自动轮换，使用手动配置副本")
        else:
            self.log_info(explain or "刷体力自动选择失败，使用原配置体力本")
            fallback_tier = self.config.get(self.CFG_STAGE_REWARD_TIER, self.REWARD_TIER_KEEP)
            self.log_info(
                f"刷本序列未生效，回退体力本配置: 关卡={stage_name}, "
                f"奖励档位={fallback_tier if stage_name in self.REWARD_TIER_STAGE_SET else self.REWARD_TIER_KEEP}"
            )

        self.battle_ctx.stage_name = stage_name
        self.battle_ctx.stage_reward_tier_override = stage_reward_tier_override
        self.battle_ctx.ignore_config_reward_tier = ignore_config_reward_tier

    def _consume_stamina_potions(self):
        """
        消耗限时体力药。

        返回:
            bool: 成功（或不需要消耗）时返回 True，失败返回 False。
        """
        if not self.config.get(self.CFG_USE_LIMITED_STAMINA_POTION, False):
            return True
        now_ticket = self.detect_ticket_number()
        max_eat = (MAX_STORAGE_TICKET - now_ticket) // ONE_MEDICINE_RESTORE_ENERGY
        self.wait_click_feature(
            feature=fL.stamina_plus_icon,
            vertical_variance=0.01,
            horizontal_variance=0.01,
            time_out=5,
            box=self.box_of_screen((3530 - 40) / 3840, 0, (3600) / 3840, (80 + 40) / 2160),
            raise_if_not_found=False,
            settle_time=1,
        )  # 右上角加号
        self.wait_feature(feature=fL.rationality_supplement_page, time_out=5, raise_if_not_found=False)
        # 支持天和小时单位，按剩余时效升序消耗
        unit_day = self.lang.daily_battle_mixin.k_unit_day
        unit_hour = self.lang.daily_battle_mixin.k_unit_hour
        validity_pattern = re.compile(rf"\d+({re.escape(unit_day)}|{re.escape(unit_hour)})")
        box_list = self.wait_ocr(x=0.20, y=0.45, to_x=0.88, to_y=0.66, match=validity_pattern, log=True)
        if not box_list:
            self.log_warning("未找到应急理智加强剂，剩余时效未识别")
        else:
            # 解析所有药品的时效，排序后依次消耗
            parsed_boxes = []
            for box in box_list:
                if unit_day in box.name:
                    validity_unit = unit_day
                elif unit_hour in box.name:
                    validity_unit = unit_hour
                else:
                    self.log_warning(f"无法识别时效单位: {box.name}")
                    continue

                num_match = re.search(r"\d+", box.name)

                if num_match:
                    validity_num = int(num_match.group())
                else:
                    self.log_info(f"时效数字解析失败，默认按1处理: {box.name}")
                    validity_num = 1
                # 小时优先，小时药排序在前
                sort_key = (0 if validity_unit == unit_hour else 1, validity_num)
                parsed_boxes.append((sort_key, box, validity_num, validity_unit))
            if not parsed_boxes:
                self.log_warning("所有应急理智加强剂时效解析失败，无法消耗")
                self.safe_back(feature=fL.battle_page_icon, time_out=10, once_time_out=2)
                return True
            parsed_boxes.sort(key=lambda x: x[0])
            for _, box, validity_num, validity_unit in parsed_boxes:
                count_box_list = self.ocr(
                    x=box.x / self.width + 0.04,
                    y=box.y / self.height + 0.14,
                    to_x=box.x / self.width + 0.08,
                    to_y=box.y / self.height + 0.18,
                    match=re.compile(r"(\d+)"),
                )
                if not count_box_list:
                    self.log_info("数量未识别，按照1个处理")
                    count = 1
                else:
                    count = int(re.findall(r"(\d+)", count_box_list[0].name)[0])
                if validity_unit == self.lang.daily_battle_mixin.k_unit_hour:
                    consume = count
                    self.log_info(f"找到 {count} 个限时 {validity_num} 小时的 应急理智加强剂，本次全部用掉")
                else:
                    consume = min(min(max(1, math.ceil(2 * count / validity_num)), count), max_eat)
                    self.log_info(f"找到 {count} 个限时 {validity_num} 天的 应急理智加强剂，本次预计使用 {consume} 个")
                for _ in range(consume):
                    self.click(box, after_sleep=0.1)
                if not self.wait_click_ocr(match=self.lang.daily_battle_mixin.k_b56d9ac6, box=self.box.bottom_right):
                    self.log_error("无法使用 应急理智加强剂")
                else:
                    self.log_info(f"已使用 {consume} 个 应急理智加强剂")
                    self.wait_pop_up()
                # 只消耗一种类型后退出（如需全部消耗可去掉break）
                break
        # 统一出口，保证异常时也能返回主界面
        return self.safe_back(feature=fL.battle_page_icon, time_out=10, once_time_out=2)

    def battle(self):
        self._reset_battle_state()
        try:
            # 自动根据日期和刷本序列决定刷哪个本
            self._resolve_stage_from_sequence()

            self.battle_ctx.today_reward_tier = (
                self.battle_ctx.stage_reward_tier_override
                if self.battle_ctx.ignore_config_reward_tier
                else self.config.get(self.CFG_STAGE_REWARD_TIER, self.REWARD_TIER_KEEP)
            )
            if self.battle_ctx.stage_name not in self.REWARD_TIER_STAGE_SET:
                self.battle_ctx.today_reward_tier = self.REWARD_TIER_KEEP
            self.log_info(
                f"今日最终刷本: {self._format_stage_with_reward_tier(self.battle_ctx.stage_name, self.battle_ctx.today_reward_tier)} "
                f"(奖励档位={self.battle_ctx.today_reward_tier})"
            )

            # F8 索引
            self._open_index()

            # 体力相关
            if not self._consume_stamina_potions():
                return False

            self.battle_ctx.left_ticket = self.detect_ticket_number()
            self.log_info(f"当前体力: {self.battle_ctx.left_ticket}")
            self.battle_ctx.category_name = get_stage_category(self.battle_ctx.stage_name)
            # 仅在支持能量淤积（体力池）的副本上生效的“仅站桩”选项
            no_battle_cfg = bool(self.config.get("仅站桩", False))
            if no_battle_cfg:
                # 直接根据 category_name 判断是否为能量淤积点（体力池），无需 i18n 内部判定
                if self.battle_ctx.category_name == STAGE_CATEGORY_ENERGY_POOLING:
                    self.battle_ctx.no_battle = True
                else:
                    self.log_warning(
                        f"仅站桩仅在{STAGE_CATEGORY_ENERGY_POOLING}支持，当前副本为『{self.battle_ctx.category_name}』，已忽略该设置"
                    )
                    self.battle_ctx.no_battle = False
            else:
                self.battle_ctx.no_battle = False

            self.battle_ctx.extra_run_limit = max(0, int(self.config.get(self.CFG_STAMINA_CONTINUE_COUNT, 0) or 0))

            # 检查是否支持体力刷完后继续刷取
            if self.battle_ctx.extra_run_limit > 0:
                if not is_world_map_text(self.lang, self.battle_ctx.category_name, STAGE_CATEGORY_ENERGY_POOLING):
                    self.log_warning(
                        f"体力刷完后继续刷功能仅支持{STAGE_CATEGORY_ENERGY_POOLING}，当前副本为『{self.battle_ctx.category_name}』，已禁用此功能"
                    )
                    self.battle_ctx.extra_run_limit = 0
                else:
                    self.log_info(f"体力刷完后继续刷取次数: {self.battle_ctx.extra_run_limit}")

            if self.battle_ctx.left_ticket < self._battle_stage_cost:
                if self.battle_ctx.extra_run_limit <= 0:
                    self.log_info("体力不足")
                    return True
                else:
                    if not is_world_map_text(self.lang, self.battle_ctx.category_name, STAGE_CATEGORY_ENERGY_POOLING):
                        self.log_info(f"不支持无体力刷取的副本: {self.battle_ctx.category_name}")
                        return True
                    # 体力不足，执行额外刷取
                    self.log_info(f"体力不足，将执行 {self.battle_ctx.extra_run_limit} 次额外刷取（放弃领奖）")
                    if not self.to_stage():
                        return False
                    try:
                        return self.battle_gather()
                    except Exception as e:
                        if isinstance(e, TaskDisabledException):
                            raise
                        self.log_info(f"battle_gather_extra 异常: {e}\n{traceback.format_exc()}")
                        self.screenshot(
                            f"DailyBattleMixin_battleGather_Extra_Exception_{self.battle_ctx.category_name}_{self.battle_ctx.stage_name}"
                        )
                        return False

            # 进入副本详情页
            if not self.to_stage():
                return False

            if is_world_map_text(self.lang, self.battle_ctx.category_name, STAGE_CATEGORY_ENERGY_POOLING):
                try:
                    return self.battle_gather()
                except Exception as e:
                    if isinstance(e, TaskDisabledException):
                        raise
                    self.log_info(f"battle_gather 异常: {e}\n{traceback.format_exc()}")
                    self.screenshot(
                        f"DailyBattleMixin_battleGather_Exception_{self.battle_ctx.category_name}_{self.battle_ctx.stage_name}"
                    )
                    return False
            else:  # 协议空间 or 危境预演
                try:
                    return self.battle_space()
                except Exception as e:
                    if isinstance(e, TaskDisabledException):
                        raise
                    self.log_info(f"battle_space 异常: {e}\n{traceback.format_exc()}")
                    self.screenshot(
                        f"DailyBattleMixin_battleSpace_Exception_{self.battle_ctx.category_name}_{self.battle_ctx.stage_name}"
                    )
                    return False
        finally:
            self.release_yolo_detector()

    def navigate_to_gather(self):
        """Use the production pre-battle navigation without activating the challenge."""
        initial_entry = self._click_track_and_transfer()
        if self._prepare_gather_navigation(initial_entry, arrival_match=self.lang.daily_battle_mixin.k_bfe73e18):
            return bool(
                self.navigate_until_target(
                    target=self.lang.daily_battle_mixin.k_bfe73e18,
                    box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX),
                    nav=[fL.gather_icon_out_map2, fL.gather_icon_out_map],
                    time_out=60,
                    nav_disappears_on_arrival=True,
                    detection_mode="parallel",
                )
            )
        return True

    def _prepare_gather_navigation(self, initial_entry, *, arrival_match):
        """Shared zipline and first HUD alignment; return whether walking is needed."""
        via_zipline = self._navigate_via_zip_line(initial_entry=initial_entry)

        if (not via_zipline) or (
            not self.wait_ocr(
                match=arrival_match,
                box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX),
                time_out=3,
                raise_if_not_found=False,
            )
        ):
            context, confidence = gather_transfer_alignment(self, initial_entry if not via_zipline else None)
            align_initial_target(
                self,
                context,
                [fL.gather_icon_out_map, fL.gather_icon_out_map2],
                confidence=confidence,
                ocr=False,
                only_x=True,
                threshold=0.7,
                tolerance=100,
            )
            return True
        return False

    def battle_gather(self):
        self.battle_ctx.enter_text = "挑战"
        if not self.navigate_to_gather():
            return False
        if self.wait_ocr(
            match=self.lang.daily_battle_mixin.k_b8a81b7a,
            box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX),
            time_out=1,
        ):
            self.log_info("放弃未领取的奖励")
            self.wait_click_ocr(
                match=self.lang.daily_battle_mixin.k_b8a81b7a,
                box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX),
                time_out=5,
                recheck_time=1,
                alt=True,
            )
            self.click_confirm()
        self._switch_team_before_activate_for_gather()
        #
        if not self.wait_click_feature(
            feature=fL.trigger_gather_button,
            vertical_variance=0.2,
            horizontal_variance=0.05,
            time_out=5,
            settle_time=1,
            raise_if_not_found=False,
            alt=True,
        ):
            self.log_info("没有找到『激发』按钮")
            return False
        # 开战
        return self.battle_recycle()

    def battle_space(self):
        self.battle_ctx.enter_text = "进入"
        # 先普通匹配；超时后再尝试一次轮廓（Canny）匹配，对按钮反色/主题变化不敏感
        if not self.wait_click_feature(
            feature=fL.to_max_produce_num,
            box=self.box_of_screen(0.942, 0.896, 0.967, 0.938),
            settle_time=1,
            time_out=5,
            raise_if_not_found=False,
        ):
            self.wait_click_feature(
                feature=fL.to_max_produce_num,
                box=self.box_of_screen(0.942, 0.896, 0.967, 0.938),
                settle_time=1,
                time_out=2,
                canny_lower=50,
                canny_higher=150,
                threshold=0.8,
            )
        # 插入点：在首次『进入』之后、下一次『进入』之前执行换队。
        # 若上面已经点击到『取消』，则直接结束，不会触发该逻辑。
        self._switch_team_before_reenter()
        return self.battle_recycle()

    @without_learning("post_battle_retry")
    def _gather_retry_navigate(self):
        """
        能量淤积点的二次寻路：重新打开索引 → 进入副本详情 → 追踪传送 → 滑索 → 领取奖励。

        返回:
            bool: 普通模式确认奖励页后返回 True；额外模式保留放弃奖励流程。
        """
        self.log_info("当前副本为『能量淤积点』，开始进行二次寻路。")
        # F8 索引
        self._open_index()
        # 进入副本详情页
        if not self.to_stage():
            self.mark_task_failure("二次寻路失败：无法进入『能量淤积点』详情页")
            return False
        click_key = (
            self.lang.daily_battle_mixin.k_b8a81b7a
            if self.battle_ctx.is_extra_mode
            else self.lang.daily_battle_mixin.k_39d12e73_1
        )
        transferred = self._transfer_to_gather_stage()
        with gather_retransfer_learning(self, transferred) as initial_entry:
            need_navigation = self._prepare_gather_navigation(initial_entry, arrival_match=click_key)
        # The reset window covers initialization only. Navigation/reward stay denied.
        if need_navigation and not self.navigate_until_target(
            target=self.lang.daily_battle_mixin.k_39d12e73_1,
            nav=[fL.gather_icon_out_map, fL.gather_icon_out_map2],
            box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX),
            time_out=60,
            nav_disappears_on_arrival=True,
            detection_mode="parallel",
        ):
            return False
        result = self.wait_ocr(
            match=re.compile(click_key), box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX), time_out=5
        )
        if not result:
            self.mark_task_failure(f"二次寻路失败：没有找到『{click_key}』按钮")
            return False
        if not self.wait_click_ocr(
            match=re.compile(click_key),
            box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX),
            time_out=5,
            recheck_time=1,
            alt=True,
        ):
            self.mark_task_failure(f"二次寻路失败：没有找到『{click_key}奖励』按钮")
            return False
        # 如果是放弃领奖，那么还需要点击确认
        if self.battle_ctx.is_extra_mode:
            self.click_confirm()
            self.log_info("已放弃未领取的奖励")
            return True
        return bool(self.wait_feature(feature=fL.get_claim_page, time_out=3, raise_if_not_found=False))

    def to_restart(self):
        """
        开始下一轮刷取
        如果使用体力则点击重新挑战
        否则需要点击 激发 -> 挑战 -> 确认
        """
        if self.battle_ctx.is_extra_mode:
            # 放弃领取奖励后需要重新点击激发按钮
            if not self.wait_click_feature(
                feature=fL.trigger_gather_button,
                vertical_variance=0.2,
                horizontal_variance=0.05,
                time_out=5,
                raise_if_not_found=False,
                settle_time=1,
                alt=True,
            ):
                self.log_info("未找到『激发』按钮，无法继续进行额外刷取")
                return False
            # 先普通匹配；超时后再尝试一次轮廓（Canny）匹配，对按钮反色/主题变化不敏感
            if not self.wait_click_feature(
                feature=fL.to_max_produce_num,
                time_out=10,
                box=self.box_of_screen(0.946, 0.902, 0.966, 0.937),
                settle_time=1,
                raise_if_not_found=False,
            ):
                self.wait_click_feature(
                    feature=fL.to_max_produce_num,
                    time_out=3,
                    box=self.box_of_screen(0.946, 0.902, 0.966, 0.937),
                    settle_time=1,
                    canny_lower=50,
                    canny_higher=150,
                    threshold=0.8,
                )
            self.click_confirm()
        else:
            # 一个循环：先等『重新挑战』按钮出现，出现后点击，再等按钮消失
            restart_deadline = self.active_time() + 15
            found = False  # 是否已检测到『重新挑战』按钮
            while True:
                restart_boxes = self.find_feature(feature=fL.restart_battle, vertical_variance=0.1)
                if restart_boxes:
                    # 按钮出现 → 点击
                    self.click(restart_boxes[0], after_sleep=0.5)
                    found = True
                elif found:
                    # 已点击过且按钮消失 → 完成
                    break
                if self.active_time() > restart_deadline:
                    self.log_info("『重新挑战』按钮处理超时，结束本轮")
                    return False
                self.next_frame()
                self.sleep(0.5)  # 防止空转
        return True

    def battle_recycle(self):
        enter_bool = False
        self.battle_ctx.extra_run_count = 0
        self.battle_ctx.is_extra_mode = False

        while (
            self.battle_ctx.left_ticket >= self._battle_stage_cost
            or self.battle_ctx.extra_run_count < self.battle_ctx.extra_run_limit
        ):
            if enter_bool:
                # 开始下一轮刷取
                if not self.to_restart():
                    return False
                enter_feature = fL.restart_battle
                enter_match = {"vertical_variance": 0.1}
            else:
                enter_feature = (
                    fL.to_max_produce_num
                    if (
                        self.battle_ctx.enter_text == "挑战"
                        and is_world_map_text(self.lang, self.battle_ctx.category_name, STAGE_CATEGORY_ENERGY_POOLING)
                    )
                    else fL.give_gift
                )
                enter_match = {"box": self.box_of_screen(0.946, 0.904, 0.970, 0.943)}
                if enter_feature == fL.give_gift and browser_selected(self.executor):
                    from src.cloud.entry import wait_entry_button

                    button = wait_entry_button(self, enter_feature, enter_match["box"])
                    if button is None:
                        self.log_info("云端编队入场按钮未稳定识别")
                        return False
                    self.click(button)
                else:
                    self.click_feature(
                        feature=enter_feature,
                        time_out=10,
                        boxes=[self.box_of_screen(0.946, 0.904, 0.970, 0.943)],
                        settle_time=1,
                    )
                # 如果无体力，点击放弃领奖后需要点击确认
                if self.battle_ctx.extra_run_limit > 0 and self.battle_ctx.left_ticket < self._battle_stage_cost:
                    self.click_confirm()
                    self.log_info("无体力，开始额外刷取（放弃领奖）")
                    self.battle_ctx.is_extra_mode = True
                enter_bool = True

            cloud_retry = (
                {"next": self.active_time() + 2, "count": 0}
                if enter_feature == fL.give_gift and browser_selected(self.executor)
                else None
            )

            def retry_transition(feature=enter_feature, match=enter_match):
                if cloud_retry is not None:
                    from src.cloud.entry import wait_entry_button

                    now = self.active_time()
                    if cloud_retry["count"] >= 3 or now < cloud_retry["next"]:
                        return
                    cloud_retry["next"] = now + 3
                    button = wait_entry_button(self, feature, match["box"], time_out=3)
                    if button is not None:
                        cloud_retry["count"] += 1
                        self.log_info("云端入场按钮仍在，重试入场")
                        self.click(button, after_sleep=0.5)
                    return
                button = self.find_one(feature=feature, **match)
                if button:
                    self.log_info("入场按钮仍在，重试入场")
                    self.click(button, after_sleep=0.5)

            if not self.to_battle(transition_recovery=retry_transition):
                return False
            # 移至奖励发放点，按下 F
            if not self.to_end():
                self.log_info("未发现奖励领取点")
                return False

            if self.battle_ctx.is_extra_mode:
                # 额外刷取则不领取奖励
                self.battle_ctx.extra_run_count += 1
            else:
                # 在『有可领取的奖励』页面上领取奖励
                remaining = self.get_claim()
                if remaining is None:
                    return False
                self.battle_ctx.left_ticket = remaining
                if remaining <= 0:
                    # 一个循环：先等『离开战斗』按钮出现，出现后点击，再等按钮消失
                    left_battle_deadline = self.active_time() + 15
                    left_found = False  # 是否已检测到『离开战斗』按钮
                    while True:
                        left_battle_boxes = self.find_feature(feature=fL.left_battle, vertical_variance=0.1)
                        if left_battle_boxes:
                            # 按钮出现 → 点击
                            self.click(left_battle_boxes[0], after_sleep=0.5)
                            left_found = True
                        elif left_found:
                            # 已点击过且按钮消失 → 完成
                            break
                        if self.active_time() > left_battle_deadline:
                            self.log_info("『离开战斗』按钮处理超时，结束本轮")
                            return False
                        self.next_frame()
                        self.sleep(0.5)  # 防止空转

                    # 如果体力耗尽但设置了额外刷取次数，则开始额外刷取
                    self.battle_ctx.is_extra_mode = (
                        self.battle_ctx.extra_run_limit > 0
                        and self.battle_ctx.extra_run_count < self.battle_ctx.extra_run_limit
                    )
        return True

    def to_stage(self):
        """
        通用关卡进入方法：
        1. 点击左侧类别。
        2. 定位关卡位置。
        3. 点击对应按钮（“前往”或“查看”）。
        4. 自动支持普通关卡和高阶关卡（危境预演）。
        """
        # 点击左侧关卡类别
        self.wait_click_ocr(
            match=get_world_map_matcher(self.lang, self.battle_ctx.category_name),
            box=self.box.left,
            log=True,
            time_out=6,
        )

        # 默认按钮文本
        to_text = fL.go_space
        if is_world_map_text(self.lang, self.battle_ctx.category_name, STAGE_CATEGORY_ENERGY_POOLING):
            to_text = fL.go_gather_view
        # 判断是否是高阶关卡
        is_higher_order = is_world_map_text(self.lang, self.battle_ctx.category_name, STAGE_CATEGORY_DANGER_REHEARSAL)
        for _ in range(6):
            if is_higher_order:
                # 高阶关卡，使用 feature_dict 查找位置
                location = self.wait_feature(
                    feature=higher_order_feature_dict[self.battle_ctx.stage_name],
                    raise_if_not_found=False,
                    box=self.box_of_screen(0.364, 0.328, 0.431, 0.781),
                    time_out=2,
                )
                if location:
                    location = [location]
            else:
                # 普通关卡
                location = self.wait_ocr(
                    match=re.compile(get_world_map_matcher(self.lang, self.battle_ctx.stage_name)),
                    box=self.box_of_screen(0.331, 0.272, 0.621, 0.844),
                    log=True,
                    time_out=2,
                )

            if location:
                enter_bool = self.wait_click_feature(
                    feature=to_text,
                    box=self.box_of_screen(
                        0.808, location[0].y / self.height, 0.834, location[0].y / self.height + 0.15
                    ),
                    time_out=2,
                    raise_if_not_found=False,
                )
                if enter_bool:
                    return self._switch_stage_reward_tier()
            self.scroll_relative(650 / 1920, 0.5, count=-2)
            self.wait_ui_stable(refresh_interval=0.5)
        return False

    def _get_current_stage_reward_tier(self):
        if self.wait_ocr(match=self.lang.daily_battle_mixin.k_25e74dce, box=self.box.top, time_out=1, log=True):
            return self.REWARD_TIER_HIGH
        if self.wait_ocr(match=self.lang.daily_battle_mixin.k_25e74dce, box=self.box.bottom, time_out=1, log=True):
            return self.REWARD_TIER_LOW
        return None

    def _switch_stage_reward_tier(self):
        if self.battle_ctx.stage_name not in self.REWARD_TIER_STAGE_SET:
            if self.battle_ctx.stage_reward_tier_override:
                self.log_info(f"{self.battle_ctx.stage_name} 不支持奖励档位切换，已忽略序列后缀")
            return True

        if self.battle_ctx.stage_reward_tier_override in (self.REWARD_TIER_LOW, self.REWARD_TIER_HIGH):
            target_tier = self.battle_ctx.stage_reward_tier_override
        elif self.battle_ctx.ignore_config_reward_tier:
            # 启用刷本序列时，未写后缀则保持当前，不读取独立配置项
            return True
        else:
            target_tier = self.config.get(self.CFG_STAGE_REWARD_TIER, self.REWARD_TIER_KEEP)
        if target_tier == self.REWARD_TIER_KEEP:
            return True

        if not self.wait_click_ocr(
            match=self.lang.daily_battle_mixin.k_a6ee3a67, box=self.box.bottom_right, time_out=6
        ):
            self.log_info(f"{self.battle_ctx.stage_name} 未识别到『切换奖励』，跳过奖励档位切换")
            return True
        self.wait_ui_stable(refresh_interval=0.5)
        current_tier = self._get_current_stage_reward_tier()
        if current_tier == target_tier:
            self.log_info(f"{self.battle_ctx.stage_name} 已是{target_tier}奖励")
        else:
            target_box = self.box.top if target_tier == self.REWARD_TIER_HIGH else self.box.bottom
            candidates = (
                self.wait_ocr(
                    match=[self.lang.daily_battle_mixin.k_25e74dce, self.lang.daily_battle_mixin.k_70b20820],
                    box=target_box,
                    time_out=4,
                    log=True,
                )
                or []
            )
            valid_candidates = [c for c in candidates if self.lang.daily_battle_mixin.k_reward_select not in c.name]
            if valid_candidates:
                self.click(valid_candidates[0])
            else:
                self.log_info(f"{self.battle_ctx.stage_name} 未识别到{target_tier}对应按钮，保持当前档位")

        if not self.safe_back(feature=fL.double_ticket, time_out=10, once_time_out=1):
            self.log_info("切换奖励档位后未返回到『进入』界面")
            return False
        return True

    @without_learning("battle")
    def to_battle(self, transition_recovery=None):
        if not is_world_map_text(self.lang, self.battle_ctx.category_name, STAGE_CATEGORY_ENERGY_POOLING):
            self.wait_pop_up(time_out=4)
            if not self.wait_battle_space(transition_recovery=transition_recovery):
                return False
            if not self.start_touch_challenge():
                return False
        else:
            self.wait_pop_up(time_out=4)
        return self.auto_battle(no_battle=self.battle_ctx.no_battle)

    @without_learning("post_battle")
    def to_end(self):
        # 仅在战斗后的终点寻找中启用；return、异常和任务停止都会自动关闭。
        with NavigationDetectionScope(self):
            return self._find_end()

    @without_learning("post_battle")
    def _find_end(self):
        click_key = (
            self.lang.daily_battle_mixin.k_b8a81b7a
            if self.battle_ctx.is_extra_mode
            else self.lang.daily_battle_mixin.k_39d12e73_1
        )

        is_gather = is_world_map_text(
            self.lang,
            self.battle_ctx.category_name,
            STAGE_CATEGORY_ENERGY_POOLING,
        )

        observations = get_navigation_detection_scope(self)
        end_feature_name = [fL.gather_icon_out_map2, fL.gather_icon_out_map] if is_gather else "battle_end"
        use_yolo = not is_gather
        search_box = self.box_of_screen(
            (1920 - 1550) / 1920,
            150 / 1080 if is_gather else 0,
            1550 / 1920,
            (1080 - 150) / 1080,
        )
        marker_kind = "feature" if is_gather else "yolo"
        observations.track(marker_kind, end_feature_name)
        # 淤积点领取与放弃共用交互图标，必须按文字区分。
        target = re.compile(click_key) if is_gather else fL.space_get_claim
        observations.track("ocr" if is_gather else "feature", target)
        if is_gather:
            observations.track("ocr", click_key)

        def detect_marker():
            if use_yolo:
                return self.yolo_detect(name=end_feature_name, box=search_box, conf=0.7)
            for feature in end_feature_name:
                self.sleep(0.05)
                if result := self.find_feature(feature=feature, box=search_box, threshold=0.7):
                    return result
            return None

        def search_marker():
            result = detect_marker()
            if result:
                return result
            # 搜索中短暂漏检时，将近期观测交给后续残影跟踪，停止继续旋转。
            recent = observations.latest(marker_kind, end_feature_name)
            return list(recent.boxes) if recent else None

        def try_click_reward(deep_search=False):
            if not self.battle_ctx.is_extra_mode and self.find_one(feature=fL.get_claim_page):
                return True

            def check(time_out=1, settle_time=-1):
                if not is_gather:
                    return self.wait_feature(
                        feature=target, vertical_variance=0.08, time_out=time_out, settle_time=settle_time
                    )
                hits = self.wait_ocr(
                    match=target,
                    box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX),
                    time_out=time_out,
                    settle_time=settle_time,
                    log=True,
                )
                return hits[0] if hits else None

            result = check()
            if deep_search and (not result):
                result = self.strafe_search(check)

            if result:
                # 战斗结束瞬间界面可能仍在变化，『领取/放弃』按钮可能只是闪现。
                # 只有按钮稳定持续显示才点击，避免点击落空后直接跳过后续寻路逻辑。
                stable = check(time_out=3, settle_time=2)
                if not stable:
                    self.log_info(f"『{click_key}』按钮未稳定显示，跳过直接点击，继续寻路")
                    return False
                if self.battle_ctx.is_extra_mode:
                    self.click_with_alt(stable)
                    self.click_confirm()
                    self.log_info("已放弃未领取的奖励")
                    return True

                def click_claim():
                    prompt = check()
                    if prompt:
                        self.click_with_alt(prompt)
                    else:
                        self.log_info("未识别到领取提示，跳过点击")

                if self.wait_feature(
                    feature=fL.get_claim_page,
                    pre_action=click_claim,
                    time_out=5,
                    raise_if_not_found=False,
                ):
                    self.log_info("已进入奖励页")
                    return True
                self.log_info("等待奖励页超时，继续寻找奖励点")
                return False
            if not observations.has_recent_target():
                detect_marker()
            self.click(key="middle", after_sleep=0.3)
            return False

        def search_reward():
            # 已有有效目标时禁止再转动搜索，避免把刚找到的目标转出视野。
            if observations.latest(marker_kind, end_feature_name):
                return True
            return bool(self.rotate_search(search_marker))

        marker_found = False
        try:
            # 已经到领奖点
            if try_click_reward():
                return True

            if is_gather:
                need_follow = not search_reward()

                # F8 二次追踪
                if need_follow:
                    observations.clear()
                    self._open_index()

                    if not self.to_stage():
                        self.mark_task_failure("二次寻路失败：无法进入『能量淤积点』详情页")
                        return False

                    follow_button = self.wait_feature(
                        feature=fL.start_follow,
                        box=self.box.bottom_right,
                        time_out=5,
                        raise_if_not_found=False,
                    )
                    if follow_button:
                        self.click(follow_button)
                    else:
                        self.log_info("未找到追踪按钮，返回主界面检查已有奖励目标")
                    self.ensure_main()
                    observations.clear()
                    if not follow_button:
                        self.next_frame()
                        if not self.wait_until(detect_marker, time_out=5, raise_if_not_found=False):
                            raise RuntimeError("未找到已追踪的奖励目标")

                self.click(key="middle", after_sleep=0.3)

            else:
                # 协议空间战斗结束后最多等两秒让界面特征刷新，找到或超时后继续
                refresh_start = self.active_time()
                while self.active_time() - refresh_start <= 2:
                    if detect_marker():
                        self.log_info("协议空间战斗结束，界面特征已刷新")
                        break
                    self.sleep(0.1)

                marker_found = search_reward()

            # 搜索过程中可能已经到达
            if try_click_reward():
                return True

            # 旋转没扫到终点：多半是贴墙把相机挤近了，先脱离遮挡再让下面的对中接力。
            # 放在 try_click_reward 之后，避免「其实已经站在点位上、只是图标被挡住」时白走一趟。
            if not is_gather and not marker_found:
                # try_click_reward 的收尾会补一次检测并留下新鲜观测，此时已有终点坐标，
                # 直接交给下面的对中接力；再按键平移反而会把刚看到的目标带出视野。
                marker_found = bool(observations.latest(marker_kind, end_feature_name))
                if not marker_found and self._escape_blocked_view(detect_marker):
                    self.log_info("脱离遮挡后重新看到奖励点")

            # 对准领奖点

            target_aligned = self.align_ocr_or_find_target_to_center(
                end_feature_name,
                ocr=False,
                use_yolo=use_yolo,
                box=search_box,
                only_x=True,
                threshold=0.7,
                tolerance=100,
                raise_if_fail=False,
            )
            if target_aligned and not self.navigate_until_target(
                target=target,
                nav=end_feature_name,
                nav_is_yolo=use_yolo,
                target_is_ocr=is_gather,
                target_vertical_variance=0.08,
                time_out=60,
                box=self.box_of_screen(*GATHER_INTERACTION_OCR_BOX) if is_gather else None,
                max_run_time=1,
            ):
                raise RuntimeError("导航奖励点失败")

            if try_click_reward(deep_search=True):
                return True
            # 秘境类没有二次寻路可退，这里就是本轮的终点。走 mark_task_failure 而非裸
            # return：它自带 fail_{任务名} 截图，与淤积点二次寻路的失败处理保持一致。
            if not is_gather:
                self.mark_task_failure("未找到战斗奖励点")
            return False

        except Exception as e:
            if isinstance(e, TaskDisabledException):
                raise

            if is_gather:
                self.log_info(f"未找到奖励发放点，尝试二次寻路: {e}")

                return bool(self._gather_retry_navigate())

            raise

    def _escape_blocked_view(self, detect_marker):
        """旋转扫不到终点时的兜底：中键复位 + 按住 D 平移。

        战斗结束若恰好贴着场景边缘，第三人称相机被墙体碰撞挤近，视域缩小后终点会
        整段时间落在视野之外；原地旋转再多圈也扫不到，必须先把相机从墙里拉出来。
        中键后停稳再检测，平移期间逐帧检测，松开后再补一帧。
        命中即返回检测框，``ESCAPE_ATTEMPTS`` 轮都落空返回 None。

        Args:
            detect_marker: 无参回调，返回终点检测结果（非空表示命中）。

        Returns:
            命中的检测结果；全部轮次未命中返回 None。
        """
        key_label = self.ESCAPE_MOVE_KEY.upper()
        for attempt in range(1, self.ESCAPE_ATTEMPTS + 1):
            self.log_info(
                f"旋转未找到奖励点，第 {attempt}/{self.ESCAPE_ATTEMPTS} 次中键复位 + "
                f"按住 {key_label} {self.ESCAPE_HOLD_SECONDS:g}s"
            )
            self.click(key="middle", after_sleep=self.ESCAPE_RESET_DELAY)
            if found := detect_marker():
                return found
            if found := self.hold_and_detect(
                self.ESCAPE_MOVE_KEY,
                detect_marker,
                self.ESCAPE_HOLD_SECONDS,
                self.ESCAPE_POLL_INTERVAL,
            ):
                return found
            # 松开瞬间再补一帧：位移刚停、相机还在回位，终点可能只在这一下露头。
            if found := detect_marker():
                return found
        return None

    def _select_claim_multiplier(self):
        option_box = self.box_of_screen(260 / 1280, 190 / 720, 750 / 1280, 550 / 720)

        def ensure_choose(feature, top):
            if not self.wait_click_feature(feature=feature, time_out=2, box=option_box, raise_if_not_found=False):
                return False

            def retry():
                if option := self.find_one(feature, box=option_box):
                    self.click(option, after_sleep=0.2)

            # 两行分别搜索，横向覆盖带刻写券和不带刻写券的布局。
            return self.wait_feature(
                feature=fL.battle_claim_checked,
                box=self.box_of_screen(0.66, top, 0.84, top + 0.10),
                time_out=2,
                settle_time=0.2,
                post_action=retry,
            )

        if not ensure_choose(fL.battle_cost_x1, 0.39):
            self.mark_task_failure("未找到 '获得奖励' 按钮, 任务失败")
            return 0
        if (
            not self.config.get(self.CFG_DOUBLE_CLAIM, False)
            or self.battle_ctx.left_ticket < 2 * self._battle_stage_cost
        ):
            return 1
        if ensure_choose(fL.battle_cost_x2, 0.56):
            return 2
        self.log_info("未确认双倍选中，回退单倍")
        if ensure_choose(fL.battle_cost_x1, 0.39):
            return 1
        self.mark_task_failure("无法确认领取倍率，停止领取")
        return 0

    def get_claim(self) -> int | None:
        """
        执行一次领奖操作，并返回剩余理智。

        逻辑：
        1. 等待界面稳定，并找到“可领取”提示。
        2. 默认单倍领取。优先双倍时按选中状态确认倍率，双倍不可用则回退单倍。
        3. 扣除本轮理智，判断剩余理智是否足够。
        4. 点击“领取”，记录领取状态。

        返回：
            领取失败返回 None；领取成功后，理智不足下一轮返回 0，否则返回剩余理智。
        """
        self.log_info(f"领取奖励,当前理智: {self.battle_ctx.left_ticket}, 单倍消耗理智: {self._battle_stage_cost}")
        self.wait_ui_stable(refresh_interval=1)
        start_time = self.active_time()

        # 等待界面出现“可领取”
        while not self.wait_feature(feature=fL.get_claim_page, time_out=1, raise_if_not_found=False):
            if self.active_time() - start_time > 60:
                self.log_info("等待领取奖励页面超时")
                self.mark_task_failure("领取失败")
                return None
            self.press_key("f", down_time=0.2)
            self.wait_ui_stable(refresh_interval=1)

        multiplier = self._select_claim_multiplier()
        if not multiplier:
            return None
        need_ticket_number = self._battle_stage_cost * multiplier

        # 扣除本轮消耗理智
        sum_ticket_number = self.battle_ctx.left_ticket - need_ticket_number
        self.log_info(f"扣除本轮消耗理智: {need_ticket_number}, 剩余理智: {sum_ticket_number}")
        if sum_ticket_number < 0:
            self.mark_task_failure("领取失败")
            return None

        # 点击“领取”
        self.next_frame()
        if not self.wait_click_feature(
            feature=fL.skip_dialog_confirm,
            box=self.box_of_screen(0.627, 0.802, 0.670, 0.965),
            time_out=2,
            settle_time=1,
            raise_if_not_found=False,
        ):
            self.mark_task_failure("领取失败")
            return None
        # 预测下一轮是否还能继续
        next_sum = sum_ticket_number - self._battle_stage_cost
        self.log_info(f"下一轮最低消耗理智: {self._battle_stage_cost}, 预测下一轮剩余理智: {next_sum}")

        if next_sum < 0:
            self.log_info("下一轮理智不足，无法继续")
            return 0
        else:
            # 返回本轮剩余理智，不返回next_sum，因为减耗只用于判断下一轮可否继续
            return sum_ticket_number

    def run(self):
        self.ensure_main(time_out=420)
        try:
            self.run_battle()
        finally:
            # 显式释放 YOLO/OpenVINO 相关资源，避免长期驻留在进程内存中。
            self.release_yolo_detector()

    def run_battle(self):
        ok = self.battle()
        if ok:
            self.log_info("刷体力结束!", notify=self.get_battle_config("完成通知"))
        else:
            self.log_info("未检测到刷体力正常结束,可能未进入战斗或战斗异常,请检查")
        return ok

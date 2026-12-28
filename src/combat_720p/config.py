"""720P 自动战斗配置。仅依赖标准库，独立进程也可直接读取默认参数。"""

KEY_COMBAT_720P = "自动战斗（720P）"
KEY_ENDAXIS_720P = "720P 启用 Endaxis 排轴"

# v3.7.0 AutoFight.attach 默认值，来源见第三方声明。
DEFAULT_ATTACH = {
    "enable_attack": True,
    "enable_combo": True,
    "enable_dodge": True,
    "enable_dodge_compat": False,
    "enable_break_accumulating_power": True,
    "enable_skill": True,
    "enable_health_dangerous_switch": True,
    "reserve_skill_level": 1,
    "enable_end_skill": True,
    "enable_lock_target": True,
    "end_axis_timeline_code": "",
    "skip_combo_cooldown": False,
    "skill_mode_1": "cycle",
    "skill_mode_2": "cycle",
    "skill_mode_3": "cycle",
    "skill_mode_4": "cycle",
    "start_operator": 0,
}

# 本地存储键同时作为控件标题。顺序按界面分组，避免与任务原有设置同名。
ATTACH_KEYS = {
    "start_operator": "720P 开场干员",
    "enable_attack": "720P 自动普攻",
    "enable_lock_target": "720P 自动锁定目标",
    "enable_health_dangerous_switch": "720P 低血量时切换干员",
    "enable_dodge": "720P 自动闪避",
    "enable_dodge_compat": "720P 闪避兼容模式",
    "enable_combo": "720P 自动释放连携技",
    "enable_end_skill": "720P 自动释放终结技",
    "enable_skill": "720P 自动释放战技",
    "reserve_skill_level": "720P 保留技力格数",
    "enable_break_accumulating_power": "720P 自动打断敌人蓄力",
    "skill_mode_1": "720P 1 号干员战技",
    "skill_mode_2": "720P 2 号干员战技",
    "skill_mode_3": "720P 3 号干员战技",
    "skill_mode_4": "720P 4 号干员战技",
    "end_axis_timeline_code": "720P Endaxis 排轴数据码",
    "skip_combo_cooldown": "720P Endaxis 不等待连携技冷却",
}

# 原版 assets/tasks/RealTimeTask.json 的可选值。中文仅用于本地配置。
_SKILL_MODES = {"循环释放": "cycle", "仅释放一次": "once", "不释放": "never"}
_INT_RANGES = {"reserve_skill_level": (0, 2), "start_operator": (0, 4)}

COMBAT_720P_DEFAULTS = {
    key: "循环释放" if field.startswith("skill_mode_") else DEFAULT_ATTACH[field] for field, key in ATTACH_KEYS.items()
}
# 旧配置有数据码即启用。此开关仅在本地使用，未填写数据码仍走常规策略。
COMBAT_720P_DEFAULTS[KEY_ENDAXIS_720P] = True
COMBAT_720P_CONFIG_TYPE = {
    **{ATTACH_KEYS[field]: {"min": low, "max": high} for field, (low, high) in _INT_RANGES.items()},
    **{
        key: {"type": "drop_down", "options": list(_SKILL_MODES)}
        for field, key in ATTACH_KEYS.items()
        if field.startswith("skill_mode_")
    },
    ATTACH_KEYS["end_axis_timeline_code"]: {"type": "text_edit"},
}


def migrate_720p_keys(values: dict) -> bool:
    """只迁移旧版已有的选项。新键优先，账号未指定的选项继续继承。"""
    from .bundle_info import LEGACY_PREFIX

    if not any(isinstance(key, str) and key.startswith(LEGACY_PREFIX + " ") for key in values):
        return False
    aliases = {f"{LEGACY_PREFIX} 自动战斗（主要支持 720P）": KEY_COMBAT_720P}
    aliases.update({key.replace("720P ", LEGACY_PREFIX + " ", 1): key for key in ATTACH_KEYS.values()})
    changed = False
    for old, new in aliases.items():
        if old in values and new not in values:
            values[new] = values.pop(old)
            changed = True
    return changed


def build_attach(task) -> dict:
    """读取当前任务生效的配置。缺失或无效的项单独回退，任务退出节点由调用方追加。"""
    attach = DEFAULT_ATTACH.copy()
    for field, default in DEFAULT_ATTACH.items():
        key = ATTACH_KEYS[field]
        value = task.get_battle_config(key, COMBAT_720P_DEFAULTS[key])
        # bool 是 int 的子类，不能让 True 被当成 1 号干员或一格技力。
        if type(value) is not type(default):
            continue
        if field in _INT_RANGES:
            low, high = _INT_RANGES[field]
            if not low <= value <= high:
                continue
        elif field.startswith("skill_mode_"):
            value = _SKILL_MODES.get(value, default)
        attach[field] = value
    if task.get_battle_config(KEY_ENDAXIS_720P, COMBAT_720P_DEFAULTS[KEY_ENDAXIS_720P]) is False:
        attach["end_axis_timeline_code"] = ""
    return attach

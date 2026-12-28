import gettext
import unittest
from pathlib import Path
from types import SimpleNamespace

from src.combat_720p.bundle_info import LEGACY_PREFIX
from src.combat_720p.config import ATTACH_KEYS, DEFAULT_ATTACH, build_attach, migrate_720p_keys
from src.core.BattleConfig import (
    BATTLE_CONFIG_DESCRIPTION,
    BATTLE_CONFIG_TYPE,
    BATTLE_ROOT_CONFIGS,
    DEFAULT_BATTLE_CONFIG,
    KEY_COMBAT_720P,
    KEY_COMPLETE_NOTIFY,
    KEY_ENDAXIS_720P,
    KEY_LEGACY_COMBAT_MODE,
    KEY_TIMING_ROTATION,
    KEY_ULT_RELEASE_MODE,
    BattleConfigManager,
)


class TestCombat720pConfig(unittest.TestCase):
    def test_legacy_settings_migrate_once_and_keep_existing_overrides(self):
        toggle = f"{LEGACY_PREFIX} 自动战斗（主要支持 720P）"
        old_key = f"{LEGACY_PREFIX} 自动普攻"
        current = ATTACH_KEYS["enable_attack"]
        values = {toggle: True, old_key: False, "other": 9}
        self.assertTrue(migrate_720p_keys(values))
        self.assertEqual(values, {KEY_COMBAT_720P: True, current: False, "other": 9})
        self.assertFalse(migrate_720p_keys(values))
        values = {old_key: False, current: True}
        self.assertFalse(migrate_720p_keys(values))
        self.assertTrue(values[current])
        self.assertNotIn(KEY_COMBAT_720P, values)

    def test_original_attach_and_old_config(self):
        expected = {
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
        old = {KEY_TIMING_ROTATION: True, KEY_LEGACY_COMBAT_MODE: "普通模式"}
        manager = BattleConfigManager(old.copy())
        self.assertIs(manager.get(KEY_COMBAT_720P), False)
        result = build_attach(SimpleNamespace(get_battle_config=manager.get))
        self.assertEqual(result, expected)
        for field, value in expected.items():
            self.assertIs(type(result[field]), type(value))
        result["pause_exit_nodes"] = ["TaskOnly"]
        self.assertEqual(DEFAULT_ATTACH, expected)
        self.assertEqual(manager.battle_config, old)

    def test_config_tree_has_one_parent_per_field(self):
        self.assertEqual(KEY_COMBAT_720P, "自动战斗（720P）")
        self.assertEqual(BATTLE_ROOT_CONFIGS, [KEY_COMBAT_720P, KEY_COMPLETE_NOTIFY])
        branches = BATTLE_CONFIG_TYPE[KEY_COMBAT_720P]["sub_configs"]
        self.assertEqual(branches[False], [KEY_TIMING_ROTATION, KEY_ULT_RELEASE_MODE])
        self.assertIn(KEY_ENDAXIS_720P, branches[True])
        axis_fields = [ATTACH_KEYS["end_axis_timeline_code"], ATTACH_KEYS["skip_combo_cooldown"]]
        self.assertEqual(BATTLE_CONFIG_TYPE[KEY_ENDAXIS_720P]["sub_configs"], {True: axis_fields})
        self.assertCountEqual([*branches[True], *axis_fields], [*ATTACH_KEYS.values(), KEY_ENDAXIS_720P])
        self.assertEqual(ATTACH_KEYS.keys(), DEFAULT_ATTACH.keys())
        visible_keys = [key for key in DEFAULT_BATTLE_CONFIG if not BATTLE_CONFIG_TYPE.get(key, {}).get("hidden")]
        children = [
            key for meta in BATTLE_CONFIG_TYPE.values() for keys in meta.get("sub_configs", {}).values() for key in keys
        ]
        self.assertCountEqual([*BATTLE_ROOT_CONFIGS, *children], visible_keys)

    def test_all_overrides_use_task_getter_and_keep_timeline_verbatim(self):
        expected = {key: not value for key, value in DEFAULT_ATTACH.items() if isinstance(value, bool)}
        expected.update(reserve_skill_level=0, start_operator=4, end_axis_timeline_code=" A+/=\nB ")
        config = {ATTACH_KEYS[key]: value for key, value in expected.items()}
        for i, mode in enumerate(("once", "never", "cycle", "once"), 1):
            field = f"skill_mode_{i}"
            key = ATTACH_KEYS[field]
            self.assertEqual(BATTLE_CONFIG_TYPE[key]["options"], ["循环释放", "仅释放一次", "不释放"])
            config[key] = {"cycle": "循环释放", "once": "仅释放一次", "never": "不释放"}[mode]
            expected[field] = mode
        config.update({KEY_COMBAT_720P: True, "pause_exit_nodes": ["Extra"]})
        self.assertEqual(build_attach(SimpleNamespace(get_battle_config=config.get)), expected)

    def test_endaxis_toggle_preserves_previous_code_and_wire_format(self):
        code = " A+/=\nB "
        settings = {ATTACH_KEYS["end_axis_timeline_code"]: code, ATTACH_KEYS["skip_combo_cooldown"]: True}
        manager = BattleConfigManager(settings)
        task = SimpleNamespace(get_battle_config=manager.get)
        previous = {**DEFAULT_ATTACH, "end_axis_timeline_code": code, "skip_combo_cooldown": True}
        self.assertEqual(len(previous), 17)
        self.assertIs(manager.get(KEY_ENDAXIS_720P), True)
        self.assertEqual(build_attach(task), previous)
        self.assertNotIn(KEY_ENDAXIS_720P, settings)

        settings[KEY_ENDAXIS_720P] = False
        self.assertEqual(build_attach(task), {**previous, "end_axis_timeline_code": ""})
        self.assertEqual(settings[ATTACH_KEYS["end_axis_timeline_code"]], code)
        settings[KEY_ENDAXIS_720P] = True
        self.assertEqual(build_attach(task), previous)

    def test_endaxis_without_code_uses_regular_strategy(self):
        for enabled in (True, False):
            with self.subTest(enabled=enabled):
                task = SimpleNamespace(get_battle_config={KEY_ENDAXIS_720P: enabled}.get)
                self.assertEqual(build_attach(task), DEFAULT_ATTACH)

    def test_bad_values_fall_back_individually(self):
        for field, invalid in {
            "reserve_skill_level": (-1, 3, True, 2.0, "2"),
            "start_operator": (-1, 5, True, 3.0, "3"),
            "enable_attack": (0, "false", None),
            "enable_dodge_compat": (1, "true", []),
            "skill_mode_4": ("unknown", [], None),
            "end_axis_timeline_code": (False, 5, {}),
        }.items():
            for value in invalid:
                with self.subTest(field=field, value=value):
                    config = {ATTACH_KEYS[field]: value, ATTACH_KEYS["enable_combo"]: False}
                    result = build_attach(SimpleNamespace(get_battle_config=config.get))
                    self.assertEqual(result, {**DEFAULT_ATTACH, "enable_combo": False})
                    self.assertIs(type(result[field]), type(DEFAULT_ATTACH[field]))

    def test_all_supported_integer_choices(self):
        for field, maximum in (("reserve_skill_level", 2), ("start_operator", 4)):
            key = ATTACH_KEYS[field]
            self.assertEqual(BATTLE_CONFIG_TYPE[key], {"min": 0, "max": maximum})
            for value in range(maximum + 1):
                self.assertEqual(build_attach(SimpleNamespace(get_battle_config={key: value}.get))[field], value)

    def test_endaxis_toggle_and_help_have_traditional_chinese_sources(self):
        po = Path(__file__).resolve().parents[1] / "i18n/zh_TW/LC_MESSAGES/ok.po"
        entries = po.read_text(encoding="utf-8")
        for key, translation in (
            (KEY_ENDAXIS_720P, "720P 啟用 Endaxis 排軸"),
            (BATTLE_CONFIG_DESCRIPTION[KEY_ENDAXIS_720P], "關閉後保留資料碼，使用一般戰鬥策略。重新開啟且有資料碼時恢復排軸。"),
        ):
            self.assertIn(f'msgid "{key}"\nmsgstr "{translation}"', entries)

    def test_traditional_chinese_covers_all_fields_and_options(self):
        locale_dir = Path(__file__).resolve().parents[1] / "i18n"
        translate = gettext.translation("ok", localedir=locale_dir, languages=["zh_TW"]).gettext
        self.assertEqual(translate(KEY_COMBAT_720P), "自動戰鬥（720P）")
        for key in [KEY_COMBAT_720P, *ATTACH_KEYS.values()]:
            for text in [key, BATTLE_CONFIG_DESCRIPTION.get(key), *BATTLE_CONFIG_TYPE.get(key, {}).get("options", [])]:
                if text:
                    self.assertNotEqual(translate(text), text)

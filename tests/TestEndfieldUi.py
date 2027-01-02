"""Endfield layout regressions; run with the bundled Python and Qt offscreen."""

import os
import unittest
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from ok import og
from PySide6.QtCore import QAbstractAnimation, QEvent, QPoint, QRect, Qt  # type: ignore
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontInfo, QFontMetrics, QPalette  # type: ignore
from PySide6.QtWidgets import (  # type: ignore
    QApplication,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QToolTip,
    QWidget,
)
from qfluentwidgets import SwitchButton, Theme, qconfig  # type: ignore

from src.core.BattleConfig import (
    BATTLE_CONFIG_MODE_KEY,
    BATTLE_CONFIG_TYPE,
    DEFAULT_BATTLE_CONFIG,
    KEY_COMPLETE_NOTIFY,
    KEY_COND_SEQUENCE,
    KEY_LEGACY_COMBAT_MODE,
    KEY_TIMING_DECISION_WINDOW,
    KEY_TIMING_ROTATION,
)
from src.gui.components.EndfieldCheckpointCard import extract_strategy_tags
from src.gui.components.EndfieldSectionMatrix import EndfieldSectionMatrix
from src.gui.components.EndfieldTacticalDrawer import (
    DrawerConfigForm,
    EndfieldTacticalDrawer,
    sync_bus,
)
from src.gui.EndfieldCombatTab import (
    CombatEditBuffer,
    CombatTarget,
    EndfieldCombatTab,
    resolve_battle_values,
)
from src.gui.EndfieldRunDock import EndfieldRunDock
from src.gui.EndfieldWorkspaceTab import RUN_STATES, EndfieldWorkspaceTab
from src.image.enemy_health_probe import KEY_SAVE_ENEMY_PRESENCE_FRAMES
from src.patches.endfield_theme_patch import (
    patch_about_content_layout,
    patch_combat_config_forms,
    patch_config_row_background,
    patch_widget_paint_bridge,
)
from src.tasks.mixin.battle_mixin import BattleMixin


def test_application():
    app = QApplication.instance() or QApplication([])
    # Windows offscreen has no platform font database; use the same faces as the real UI.
    if not QFontDatabase.families():
        for filename in ("segoeui.ttf", "msyh.ttc", "msyhbd.ttc"):
            path = Path("C:/Windows/Fonts") / filename
            if path.is_file():
                QFontDatabase.addApplicationFont(str(path))
        app.setFont(QFont("Segoe UI", 9))
    return app


class SectionMatrixLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def setUp(self):
        self.executor_patch = patch.object(og, "executor", SimpleNamespace(onetime_tasks=[]))
        self.executor_patch.start()
        self.previous_theme = qconfig.theme
        tasks = [SimpleNamespace(name=name, config={}) for name in ("送礼", "帝江号整理", "帝江号收菜")]
        self.matrix = EndfieldSectionMatrix("帝江号", tasks)
        self.matrix.resize(1000, self.matrix.height())
        self.matrix.show()
        self.flush_events()

    def tearDown(self):
        self.matrix.close()
        self.matrix.deleteLater()
        qconfig.set(qconfig.themeMode, self.previous_theme, save=False)
        self.flush_events()
        self.executor_patch.stop()

    def flush_events(self):
        for _ in range(8):
            self.app.processEvents()

    def test_daily_config_change_rereads_the_check_rows(self):
        class DailyTask(SimpleNamespace):
            CFG_BOAT_TASKS = "帝江号任务"
            BOAT_TASKS = ("送礼", "帝江号整理", "帝江号收菜")

        daily = DailyTask(name="日常任务", config={"帝江号任务": ["送礼"]})
        og.executor.onetime_tasks = [daily, *self.matrix.tasks]
        checks = [card.checkbox for card in self.matrix.checkpoint_cards]
        self.assertEqual([box.isChecked() for box in checks], [False, False, False])
        sync_bus.config_changed.emit("送礼")
        self.assertEqual([box.isChecked() for box in checks], [False, False, False])
        sync_bus.config_changed.emit("日常任务")
        self.assertEqual([box.isChecked() for box in checks], [True, False, False])
        # 回显不能反过来改写配置
        self.assertEqual(daily.config, {"帝江号任务": ["送礼"]})
        self.assertTrue(self.matrix.count_tag.text().endswith("1 / 3"))

    def test_section_banners_keep_native_and_wrapped_page_routes(self):
        from PySide6.QtWidgets import QVBoxLayout

        from src.gui.EndfieldEntryCards import EndfieldSectionBanner

        native: Any = QWidget()
        native.vBoxLayout = QVBoxLayout(native)
        plain = QWidget()
        workspace = EndfieldWorkspaceTab(
            "COMBAT",
            "业务与战斗",
            [
                ("大世界", None, native),
                ("自动战斗", None, plain),
            ],
        )
        self.assertIs(workspace.stack.widget(0), native)
        self.assertIsInstance(native.vBoxLayout.itemAt(0).widget(), EndfieldSectionBanner)
        self.assertEqual(native.findChild(QLabel, "bannerCode").text(), "// SECTION 01 // OPEN WORLD")
        self.assertEqual(workspace.eyebrow_label.text(), "// OPERATIONS & COMBAT")
        self.assertTrue(workspace.has_child(plain))
        workspace.switch_to_child(plain)
        self.assertEqual(workspace.stack.currentIndex(), 1)
        self.assertIsNot(workspace.stack.currentWidget(), plain)
        self.assertIs(plain.parentWidget(), workspace.stack.currentWidget())
        self.assertEqual(
            workspace.stack.currentWidget().findChild(QLabel, "bannerCode").text(), "// SECTION 02 // AUTO COMBAT"
        )
        daily: Any = QWidget()
        daily.vBoxLayout = QVBoxLayout(daily)
        daily.taskCardLayout = QVBoxLayout()
        daily.vBoxLayout.addLayout(daily.taskCardLayout)
        daily.vBoxLayout.setSpacing(6)
        daily.taskCardLayout.setSpacing(6)
        daily_workspace = EndfieldWorkspaceTab("DAILY", "日常一条龙", [("帝江号", None, daily)])
        self.assertEqual(daily.vBoxLayout.spacing(), 12)
        self.assertEqual(daily.taskCardLayout.spacing(), 12)
        self.assertFalse(hasattr(daily, "_endfield_numbering"))
        daily_workspace.deleteLater()
        workspace.deleteLater()

    def test_entry_numbers_follow_visible_layout_and_dynamic_cards(self):
        from ok.ui.qt.widget.Card import Card
        from PySide6.QtWidgets import QVBoxLayout
        from qfluentwidgets import (
            ExpandSettingCard,
            FluentIcon,
            SettingCard,
            SettingCardGroup,
        )

        from src.gui.EndfieldTheme import palette

        patch_widget_paint_bridge()
        page: Any = QWidget()
        page.setObjectName("numbered-page")
        page.vBoxLayout = QVBoxLayout(page)
        group = SettingCardGroup("设置", page)
        first: Any = SettingCard(FluentIcon.SETTING, "第一项", parent=group)
        second: Any = ExpandSettingCard(FluentIcon.SETTING, "第二项", parent=group)
        group.addSettingCard(first)
        group.addSettingCard(second)
        panel: Any = Card("面板", QWidget(), parent=page)
        page.vBoxLayout.addWidget(group)
        page.vBoxLayout.addWidget(panel)
        workspace = EndfieldWorkspaceTab("ENVIRONMENT", "系统与环境", [("设置", None, page)])
        workspace.resize(800, 600)
        workspace.show()
        self.flush_events()
        self.assertEqual(page.findChild(QLabel, "bannerCode").text(), "// SECTION 01 // SETTINGS")
        self.assertEqual([card._endfield_entry_index.text() for card in (first, second, panel)], ["01", "02", "03"])
        self.assertIs(second._endfield_entry_index, second.card._endfield_entry_index)
        self.assertEqual(group.cardLayout.spacing(), 0)
        self.assertEqual(page.vBoxLayout.spacing(), 12)
        self.assertEqual(second.y() - first.y() - first.height(), 0)
        # 同组第二行起不画顶线，上一行的底线就是分隔线
        self.assertFalse(getattr(first, "_endfield_join_top", False))
        self.assertTrue(second._endfield_join_top and second.card._endfield_join_top)
        self.assertFalse(getattr(panel, "_endfield_join_top", False))
        colors = palette(qconfig.theme == Theme.DARK)
        self.assertEqual(first.grab().toImage().pixelColor(40, 0), QColor(colors["border"]))
        image = second.card.grab().toImage()
        width, height = image.width(), image.height()
        self.assertEqual(image.pixelColor(40, 0), QColor(colors["panel"]))
        # 左、右、下三条边与独立面板的外框落在同一像素上
        for edge, inner in (
            ((width - 1, height // 2), (width - 2, height // 2)),
            ((40, height - 1), (40, height - 2)),
            ((0, height // 2), (1, height // 2)),
        ):
            self.assertEqual(image.pixelColor(*edge), QColor(colors["border"]))
            self.assertEqual(image.pixelColor(*inner), QColor(colors["panel"]))
        first.hide()
        self.flush_events()
        self.assertEqual([card._endfield_entry_index.text() for card in (second, panel)], ["01", "02"])
        self.assertFalse(second._endfield_join_top)
        third: Any = SettingCard(FluentIcon.SETTING, "新增项", parent=group)
        group.addSettingCard(third)
        third.show()
        self.flush_events()
        self.assertEqual([card._endfield_entry_index.text() for card in (second, third, panel)], ["01", "02", "03"])
        first.show()
        self.flush_events()
        self.assertEqual(
            [card._endfield_entry_index.text() for card in (first, second, third, panel)], ["01", "02", "03", "04"]
        )
        workspace.close()
        workspace.deleteLater()
        self.flush_events()

    def test_entry_numbers_support_native_widgets_with_layout_attributes(self):
        from PySide6.QtWidgets import QVBoxLayout
        from qfluentwidgets import FluentIcon, SettingCard

        patch_widget_paint_bridge()
        page: Any = QWidget()
        page.setObjectName("layout-attribute-page")
        page.layout = QVBoxLayout(page)
        nested: Any = QWidget(page)
        nested.layout = QHBoxLayout(nested)
        entry: Any = SettingCard(FluentIcon.SETTING, "入口", parent=nested)
        nested.layout.addWidget(entry)
        page.layout.addWidget(nested)
        workspace = EndfieldWorkspaceTab("DEVELOPER", "开发者工具", [("工具", None, page)])
        workspace.show()
        self.flush_events()
        self.assertEqual(entry._endfield_entry_index.text(), "01")
        self.assertFalse(entry._endfield_entry_index.isHidden())
        workspace.close()
        workspace.deleteLater()
        self.flush_events()

    def test_task_status_uses_real_state_with_text_and_semantic_color(self):
        from PySide6.QtWidgets import QFrame

        from src.gui.EndfieldEntryCards import update_task_status
        from src.gui.EndfieldTheme import palette

        header: Any = QFrame()
        row = QHBoxLayout(header)
        header.addWidget = row.addWidget
        task = SimpleNamespace(running=False, paused=False, enabled=False)
        card = SimpleNamespace(card=header, task=task, onetime=True)
        for theme in (Theme.LIGHT, Theme.DARK):
            qconfig.set(qconfig.themeMode, theme, save=False)
            for attr, text, role, edge in (
                ("enabled", "等待执行", "muted", "dashed"),
                ("running", "运行中", "text", "solid"),
                ("paused", "已暂停", "signal", "solid"),
            ):
                task.running = task.paused = task.enabled = False
                setattr(task, attr, True)
                update_task_status(card)
                self.assertEqual(card._endfield_status.text(), text)
                self.assertIn(f"1px {edge} {palette(theme == Theme.DARK)[role]}", card._endfield_status.styleSheet())
                other = Theme.DARK if theme == Theme.LIGHT else Theme.LIGHT
                qconfig.set(qconfig.themeMode, other, save=False)
                self.assertIn(f"1px {edge} {palette(other == Theme.DARK)[role]}", card._endfield_status.styleSheet())
                self.assertEqual(card._endfield_status.text(), text)
                qconfig.set(qconfig.themeMode, theme, save=False)
            task.running = task.paused = task.enabled = False
            update_task_status(card)
            self.assertTrue(card._endfield_status.isHidden())
        header.deleteLater()


class CombatSettingsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()
        patch_combat_config_forms()
        patch_config_row_background()
        patch_widget_paint_bridge()

    def setUp(self):
        self.common = CombatEditBuffer(deepcopy(DEFAULT_BATTLE_CONFIG))
        self.task: Any = SimpleNamespace(
            name="日常刷体力",
            running=False,
            config=CombatEditBuffer({BATTLE_CONFIG_MODE_KEY: False, **deepcopy(DEFAULT_BATTLE_CONFIG)}),
            default_config={},
            config_type={},
            config_description={},
            log_debug=lambda *_: None,
            show_create_shortcut=False,
        )
        self.task._parse_use_independent = lambda value: BattleMixin._parse_use_independent(self.task, value)
        BattleMixin._register_battle_config(self.task)
        self.patches = [
            patch.object(og, "app", SimpleNamespace(tr=lambda value: value)),
            patch.object(
                og,
                "executor",
                SimpleNamespace(
                    onetime_tasks=[self.task],
                    trigger_tasks=[],
                    current_task=None,
                ),
            ),
            patch("src.gui.EndfieldCombatTab.get_global_config", return_value=self.common),
            patch("src.gui.EndfieldCombatTab.load_overrides", return_value={"accounts": {}}),
        ]
        for mock_patch in self.patches:
            mock_patch.start()
        self.page = EndfieldCombatTab()
        # The normal startup patches install the project-specific sequence editor.
        # These tests exercise the native hierarchy without opening that editor.
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page._load_targets()

    def tearDown(self):
        from ok.ui.qt.Communicate import communicate

        communicate.task.disconnect(self.page._on_task_state_changed)  # type: ignore[attr-defined]
        self.page.close()
        self.page.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        for mock_patch in reversed(self.patches):
            mock_patch.stop()

    def test_sources_match_runtime_and_keep_saved_values(self):
        key = KEY_COMPLETE_NOTIFY
        self.common[key] = False
        self.task.config[key] = True
        for task_mode, account, expected in (
            (False, {}, False),
            (True, {}, True),
            ("使用独立配置", {}, True),
            (True, {key: "false"}, False),
            (True, {BATTLE_CONFIG_MODE_KEY: False, key: True}, False),
            (False, {BATTLE_CONFIG_MODE_KEY: True, key: "true"}, True),
        ):
            with self.subTest(mode=task_mode, account=account):
                self.task.config[BATTLE_CONFIG_MODE_KEY] = task_mode
                before = deepcopy(dict(self.task.config))
                _, values = resolve_battle_values(self.task, account, self.common)
                self.assertEqual(values[key], expected)
                self.assertEqual(self.task.config, before)

    def test_shared_edits_write_to_the_runtime_store(self):
        assert self.page._editor is not None
        self.page._editor.config[KEY_COMPLETE_NOTIFY] = False
        self.assertFalse(self.common[KEY_COMPLETE_NOTIFY])
        self.assertFalse(resolve_battle_values(self.task, {}, self.common)[1][KEY_COMPLETE_NOTIFY])
        self.assertEqual(extract_strategy_tags(self.task.name, self.task), ["默认参数"])
        self.task.config["体力本"] = "干员经验"
        self.assertEqual(extract_strategy_tags(self.task.name, self.task), ["副本: 干员经验"])

    def test_account_saves_merge_only_changed_battle_keys(self):
        self.task.config[BATTLE_CONFIG_MODE_KEY] = True
        data = {"accounts": {"test-account": {"SimpleNamespace": {"关卡": "stage-a", "_enabled": True}}}}
        self.page._targets.append(CombatTarget("测试范围", self.task, "test-account"))
        with (
            patch("src.gui.EndfieldCombatTab.load_overrides", return_value=data),
            patch("src.gui.EndfieldCombatTab.update_overrides", side_effect=lambda merge: merge(data)),
        ):
            with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
                self.page._select_target(len(self.page._targets) - 1)
            assert self.page._buffer is not None
            self.page._buffer[KEY_COMPLETE_NOTIFY] = False
            self.page._save_settings()
        self.assertEqual(
            data["accounts"]["test-account"]["SimpleNamespace"],
            {
                "关卡": "stage-a",
                "_enabled": True,
                KEY_COMPLETE_NOTIFY: False,
            },
        )
        self.assertTrue(self.task.config[KEY_COMPLETE_NOTIFY])

    def test_reentry_refreshes_account_scopes_and_keeps_the_selection(self):
        data: dict[str, Any] = {"accounts": {}, "account_registry": {"acc-1": {"username": "测试账号"}}}
        account_label = "测试账号 / 日常刷体力"

        def labels():
            return [self.page.target_combo.itemText(i) for i in range(self.page.target_combo.count())]

        with (
            patch("src.gui.EndfieldCombatTab.load_overrides", side_effect=lambda *_args, **_kwargs: data),
            patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}),
        ):
            self.page.show()
            self.page.target_combo.setCurrentIndex(1)
            self.page.hide()
            # 账号页新增覆盖后重新进入：出现账号范围，当前选中的任务范围不变
            data["accounts"]["acc-1"] = {"SimpleNamespace": {BATTLE_CONFIG_MODE_KEY: True}}
            self.page.show()
            self.assertIn(account_label, labels())
            self.assertEqual((self.page._target.task, self.page._target.account_key), (self.task, ""))
            self.page.target_combo.setCurrentIndex(labels().index(account_label))
            self.page.hide()
            # 清空覆盖后重新进入：旧范围移除，选择回到通用设置
            data["accounts"].clear()
            self.page.show()
            self.assertNotIn(account_label, labels())
            self.assertEqual(self.page.target_combo.currentIndex(), 0)
            self.assertIsNone(self.page._target.task)

    def test_runtime_lock_prevents_source_changes(self):
        self.task.config[BATTLE_CONFIG_MODE_KEY] = True
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page._select_target(1)
        self.task.running = True
        self.page._on_task_state_changed()
        assert self.page._editor is not None
        self.assertFalse(self.page._editor.isEnabled())
        self.page._use_shared()
        self.assertTrue(self.task.config[BATTLE_CONFIG_MODE_KEY])

    def test_drawer_operation_buttons_use_the_bundled_translation(self):
        from importlib import import_module

        from PySide6.QtCore import QTranslator

        import_module("ok.ui.qt.resources")  # 注册内置译文 :/i18n
        translator = QTranslator()
        self.assertTrue(translator.load("zh_CN", ":/i18n"))
        self.app.installTranslator(translator)
        self.addCleanup(self.app.removeTranslator, translator)
        self.task.default_config = {"一次送礼个数": 2}
        self.task.show_create_shortcut = True
        self.task.create_shortcut = lambda: None
        form = DrawerConfigForm(self.task)
        self.assertEqual(form.reset_config.text(), "重置配置")
        self.assertIn("添加开始菜单快捷方式", [button.text() for button in form.findChildren(QPushButton)])
        form.deleteLater()

    def test_drawer_hides_shared_fields_and_keeps_task_dependencies(self):
        self.task.config["使用药品"] = False
        self.task.config["药品上限"] = 1
        self.task.config.get_default = self.task.config.get
        self.task.config_type["使用药品"] = {"sub_configs": {True: ["药品上限"]}}
        form = DrawerConfigForm(self.task)
        self.assertNotIn(BATTLE_CONFIG_MODE_KEY, form.config_widget_by_key)
        self.assertFalse(set(DEFAULT_BATTLE_CONFIG) & form.config_widget_by_key.keys())
        child = form.config_widget_by_key["药品上限"]
        self.assertTrue(child.isHidden())
        form.config_widget_by_key["使用药品"].switch_button.setChecked(True)
        self.assertTrue(child.property("subConfig"))
        self.assertTrue(form.config_widget_by_key["使用药品"].property("configFirst"))
        self.assertFalse(child.property("configFirst"))
        self.assertEqual(child.layout.contentsMargins().left(), 38)
        self.assertEqual(form.config_widget_by_key["使用药品"].layout.contentsMargins().left(), 14)
        self.assertFalse(child.isHidden())
        form.deleteLater()

    def test_starred_field_labels_preserve_keys_values_and_dependencies(self):
        from ok.ui.qt.tasks.ConfigCard import ConfigCard

        for drawer in (False, True):
            with self.subTest(drawer=drawer):
                config = CombatEditBuffer({"⭐使用药品": False, "🌟药品上限": 1})
                types = {"⭐使用药品": {"sub_configs": {True: ["🌟药品上限"]}}}
                task = SimpleNamespace(
                    config=config, config_description={}, config_type=types, show_create_shortcut=False
                )
                with patch.object(config, "get_default", side_effect=config.get):
                    form = (
                        DrawerConfigForm(task)
                        if drawer
                        else ConfigCard(None, "★药品设置", config, "", {}, {}, types, None)
                    )
                fields = form.config_widget_by_key
                self.assertEqual(fields["⭐使用药品"].title.text(), "使用药品")
                self.assertEqual(fields["🌟药品上限"].title.text(), "药品上限")
                self.assertTrue(fields["🌟药品上限"].isHidden())
                fields["⭐使用药品"].switch_button.setChecked(True)
                self.assertTrue(config["⭐使用药品"])
                self.assertNotIn("使用药品", config)
                self.assertFalse(fields["🌟药品上限"].isHidden())
                self.assertEqual(set(config), {"⭐使用药品", "🌟药品上限"})
                if not drawer:
                    self.assertEqual(form.card.titleLabel.text(), "药品设置")
                form.deleteLater()

    def test_reenabling_specialized_settings_preserves_saved_task_values(self):
        self.common[KEY_COMPLETE_NOTIFY] = False
        self.task.config[BATTLE_CONFIG_MODE_KEY] = True
        self.task.config[KEY_COMPLETE_NOTIFY] = True
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page.target_combo.setCurrentIndex(1)
            self.page._use_shared()
            self.page._use_task_settings()
        self.assertTrue(self.task.config[BATTLE_CONFIG_MODE_KEY])
        self.assertTrue(self.task.config[KEY_COMPLETE_NOTIFY])

    def test_shared_writes_are_blocked_when_a_run_starts_without_a_signal(self):
        assert self.page._editor is not None
        executor: Any = og.executor
        executor.current_task = SimpleNamespace(running=True)
        self.page._editor.config[KEY_COMPLETE_NOTIFY] = False
        self.assertTrue(self.common[KEY_COMPLETE_NOTIFY])
        self.page._on_task_state_changed()
        self.assertFalse(self.page._editor.isEnabled())
        self.assertFalse(self.page.target_combo.isEnabled())

    def test_running_scope_switch_keeps_the_pending_edit_buffer(self):
        self.task.config[BATTLE_CONFIG_MODE_KEY] = True
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page.target_combo.setCurrentIndex(1)
        assert self.page._buffer is not None
        self.page._buffer[KEY_COMPLETE_NOTIFY] = False
        self.task.running = True
        self.page.target_combo.setCurrentIndex(0)
        self.assertEqual(self.page.target_combo.currentIndex(), 1)
        self.assertFalse(self.page._buffer[KEY_COMPLETE_NOTIFY])
        self.task.running = False
        self.page._save_settings()
        self.assertFalse(self.task.config[KEY_COMPLETE_NOTIFY])

    def test_side_panel_close_saves_task_buffer_and_preserves_run_guard(self):
        from src.gui.components.EndfieldTacticalDrawer import drawer_for

        self.task.config[BATTLE_CONFIG_MODE_KEY] = True
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page.show()
            self.app.processEvents()
            self.page.target_combo.setCurrentIndex(1)
            self.app.processEvents()
            assert self.page._editor is not None
            card = self.page._editor
            card.card.expandButton.click()
            drawer, _ = drawer_for(card)
            self.assertIs(drawer._source_card, card)
            card.config_widget_by_key[KEY_COMPLETE_NOTIFY].switch_button.setChecked(False)
            drawer.save_btn.click()
            self.assertFalse(self.task.config[KEY_COMPLETE_NOTIFY])
            self.assertIs(card.view.parentWidget(), card.scrollWidget)
            card.card.expandButton.click()
            card.config_widget_by_key[KEY_COMPLETE_NOTIFY].switch_button.setChecked(True)
            self.task.running = True
            drawer.close_drawer()
            self.assertFalse(self.task.config[KEY_COMPLETE_NOTIFY])
            assert self.page._buffer is not None
            self.assertTrue(self.page._buffer[KEY_COMPLETE_NOTIFY])
            self.task.running = False
            self.page._save_settings()
            self.assertTrue(self.task.config[KEY_COMPLETE_NOTIFY])

    def test_combat_panel_closes_on_reentry_and_scope_changes(self):
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page.show()
            self.app.processEvents()
            assert self.page._editor is not None
            self.assertFalse(self.page._editor.isExpand)
            button = self.page._editor.card.expandButton
            self.assertEqual(button.text(), "配置")
            button.click()
            self.page._editor.expandAni.setCurrentTime(180)
            self.assertTrue(self.page._editor.isExpand)
            self.assertEqual(button.text(), "配置")
            self.page.hide()
            self.page.show()
            self.app.processEvents()
            assert self.page._editor is not None
            self.assertFalse(self.page._editor.isExpand)
            self.page._editor.card.expandButton.click()
            self.page._editor.expandAni.setCurrentTime(180)
            self.page.hide()
            self.page.show()
            self.app.processEvents()
            assert self.page._editor is not None
            self.assertFalse(self.page._editor.isExpand)
            self.page.target_combo.setCurrentIndex(1)
            assert self.page._editor is not None
            self.assertFalse(self.page._editor.isExpand)

    def test_combat_page_has_no_empty_task_area_before_its_editor(self):
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page.resize(1200, 800)
            self.page.show()
            for _ in range(8):
                self.app.processEvents()
            self.assertFalse(hasattr(self.page, "task_cards_view"))
            assert self.page._editor is not None
            editor = self.page._editor
            self.assertFalse(editor.isExpand)
            editor.setExpand(True)
            editor.expandAni.setCurrentTime(200)
            self.app.processEvents()
            self.assertEqual(editor.height(), editor.card.height())
            self.assertIsNot(editor.view.parentWidget(), editor.scrollWidget)
            editor.setExpand(False)
            self.page._editor.expandAni.setCurrentTime(200)
            self.app.processEvents()
            header = self.page.findChild(QWidget, "combatSettingsHeader")
            assert header is not None
            self.assertLess(self.page._editor.y() - header.geometry().bottom(), 30)
            self.assertEqual(self.page._editor.height(), self.page._editor.card.height())

    def test_expand_reversal_settles_and_clears_hidden_content(self):
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            self.page.resize(1000, 700)
            self.page.show()
            self.app.processEvents()
            card = self.page._editor
            assert card is not None
            for expanded, time_ms in ((False, 40), (True, 60), (False, 20), (True, 90), (False, 180)):
                card.setExpand(expanded)
                card.expandAni.setCurrentTime(time_ms)
                self.app.processEvents()
            self.assertEqual(card.height(), card.card.height())
            self.assertTrue(card.view.isHidden())
            self.assertEqual(card.verticalScrollBar().value(), 0)
            card.setExpand(True)
            card.expandAni.setCurrentTime(60)
            card.hide()
            self.assertEqual(card.expandAni.state(), QAbstractAnimation.Stopped)
            self.assertEqual(card.height(), card.card.height())
            self.assertIs(card.view.parentWidget(), card.scrollWidget)
            card.show()
            card.setExpand(False)
            card.expandAni.setCurrentTime(180)
            self.app.processEvents()
            self.assertEqual(card.height(), card.card.height())
            self.assertTrue(card.view.isHidden())

    def test_drawer_replaces_old_form_and_tracks_host_resize(self):
        host = QWidget()
        host.resize(1200, 700)
        host.show()
        self.task.config["关卡"] = "测试关卡"
        self.task.config.get_default = self.task.config.get
        drawer = EndfieldTacticalDrawer(host)
        drawer.open_subtask(self.task.name, self.task)
        self.assertFalse(drawer.run_once_btn.isHidden())
        old_form = drawer.form_layout.itemAt(0).widget()
        drawer.open_subtask(self.task.name, self.task)
        self.assertTrue(old_form.isHidden())
        self.assertIsNone(old_form.parent())
        host.resize(1000, 650)
        self.app.processEvents()
        self.assertEqual(drawer.geometry().right(), host.width() - 1)
        self.assertEqual(drawer.height(), host.height())
        drawer.close_drawer()
        self.assertTrue(drawer.isHidden())
        host.close()
        host.deleteLater()

    def test_daily_settings_drawer_edits_master_fields_without_the_roster(self):
        from src.gui.components.EndfieldSectionMatrix import open_daily_settings_drawer

        class DailyTask(SimpleNamespace):
            CFG_BOAT_TASKS = "帝江号任务"
            CFG_TAIL_TASKS = "收尾任务"

        config = CombatEditBuffer(
            {"帝江号任务": ["送礼"], "收尾任务": [], "多账户模式": False, "账号列表": "", "仅退出游戏": False}
        )
        roster_type = {"type": "multi_selection", "options": ["送礼"]}
        daily = DailyTask(
            name="日常任务",
            config=config,
            default_config=dict(config),
            config_description={},
            config_type={
                "帝江号任务": roster_type,
                "收尾任务": {"type": "multi_selection", "options": []},
                "多账户模式": {"sub_configs": {True: ["账号列表"]}},
            },
            show_create_shortcut=False,
        )
        host = QWidget()
        host.resize(1200, 700)
        host.show()
        with (
            patch.object(og.executor, "onetime_tasks", [daily]),
            patch.object(config, "get_default", side_effect=config.get),
        ):
            drawer = open_daily_settings_drawer(host)
        assert drawer is not None
        self.assertIs(drawer.current_task, daily)
        # 启动走页眉的“开始一条龙”，总控面板不放单独运行
        self.assertTrue(drawer.run_once_btn.isHidden())
        form = drawer.form_layout.itemAt(0).widget()
        self.assertEqual(set(form.config_widget_by_key), {"多账户模式", "账号列表", "仅退出游戏"})
        self.assertEqual(daily.config_type["帝江号任务"], {"type": "multi_selection", "options": ["送礼"]})

        # 重置会改到隐藏的子任务清单，表单要通知勾选行重读
        emitted = []

        def record(name):
            emitted.append(name)

        config["帝江号任务"] = []
        sync_bus.config_changed.connect(record)
        with (
            patch.object(
                config, "reset_to_default", create=True, side_effect=lambda: config.update(daily.default_config)
            ),
            patch.object(config, "get_default", side_effect=config.get),
        ):
            form.reset_config.click()
        sync_bus.config_changed.disconnect(record)
        self.assertEqual(config["帝江号任务"], ["送礼"])
        self.assertEqual(emitted, ["日常任务"])
        drawer.close_drawer()
        host.close()
        host.deleteLater()

    def test_run_once_starts_the_task_through_the_start_controller(self):
        started = []
        drawer = EndfieldTacticalDrawer()
        drawer.current_task = self.task
        start_controller = SimpleNamespace(start=started.append)
        with patch.object(og, "app", SimpleNamespace(tr=lambda value: value, start_controller=start_controller)):
            drawer.run_subtask_now()
        self.assertEqual(started, [self.task])
        drawer.deleteLater()

    def test_multi_selection_wraps_in_one_column_and_keeps_value_binding(self):
        from ok.ui.qt.tasks.LabelAndMultiSelection import LabelAndMultiSelection

        options = ["据点兑换", "买物资", "买卖货和较长的说明文本" * 6]
        config = CombatEditBuffer({"选项": options[:1]})
        row = LabelAndMultiSelection({}, options, config, "选项")
        row.resize(520, 260)
        row.show()
        self.app.processEvents()
        boxes = row.check_boxes
        self.assertEqual(len({box.x() for box in boxes}), 1)
        self.assertEqual(len({box.checkbox.x() for box in boxes}), 1)
        self.assertEqual(len({box.label.x() for box in boxes}), 1)
        self.assertLess(boxes[0].geometry().bottom(), boxes[1].y())
        self.assertTrue(boxes[2].label.wordWrap())
        self.assertGreater(boxes[2].label.height(), boxes[0].label.height())
        boxes[1].checkbox.click()
        self.assertEqual(config["选项"], options[:2])
        row.close()
        row.deleteLater()

    def test_list_row_stays_inside_drawer_at_the_native_one_line_limit(self):
        # 总字数 30 是原生实现连成一行的上限，此时单行文字最宽
        items = ["低容武陵电池", "中容武陵电池", "赤铜零件", "优质芽针针剂", "高容谷地电池", "息壤"]
        self.assertEqual(sum(map(len, items)), 30)
        config = CombatEditBuffer({"优先序列": items})
        config.get_default = config.get
        task: Any = SimpleNamespace(
            name="地区建设",
            config=config,
            default_config={},
            config_description={},
            config_type={"优先序列": {"options_available": items, "allow_duplication": False}},
            show_create_shortcut=False,
        )
        host = QWidget()
        host.resize(1200, 700)
        host.show()
        drawer = EndfieldTacticalDrawer(host)
        self.assertTrue(drawer.open_subtask(task.name, task))
        self.app.processEvents()
        row = drawer.form_layout.itemAt(0).widget().config_widget_by_key["优先序列"]
        self.assertLessEqual(drawer.form_container.width(), drawer.scroll_area.viewport().width())
        self.assertLessEqual(row.switch_button.mapTo(drawer, row.switch_button.rect().topRight()).x(), drawer.width())
        self.assertEqual(row.list_text.text(), "\n".join(items))
        drawer.close_drawer()
        host.close()
        host.deleteLater()

    def test_list_row_splits_a_long_single_item_by_comma_inside_drawer(self):
        """整串白名单按逗号分行，且不撑宽抽屉。"""
        # 白名单整串粘贴成一个列表项；文档约定逗号分隔规则，显示时一项一行
        items = ["冲浪大赛门票,耶尔什微风,浪潮海石,塞梦珂披巾,《前沿瞭望》,低容武陵电池,高容谷地电池"]
        config = CombatEditBuffer({"购物白名单": items})
        config.get_default = config.get
        task: Any = SimpleNamespace(
            name="地区建设",
            config=config,
            default_config={},
            config_description={},
            config_type={},
            show_create_shortcut=False,
        )
        host = QWidget()
        host.resize(1200, 700)
        host.show()
        drawer = EndfieldTacticalDrawer(host)
        self.assertTrue(drawer.open_subtask(task.name, task))
        self.app.processEvents()
        row = drawer.form_layout.itemAt(0).widget().config_widget_by_key["购物白名单"]
        self.assertLessEqual(drawer.form_container.width(), drawer.scroll_area.viewport().width())
        self.assertLessEqual(row.switch_button.mapTo(drawer, row.switch_button.rect().topRight()).x(), drawer.width())
        self.assertEqual(
            row.list_text.text(),
            "\n".join(
                ["冲浪大赛门票", "耶尔什微风", "浪潮海石", "塞梦珂披巾", "《前沿瞭望》", "低容武陵电池", "高容谷地电池"]
            ),
        )
        self.assertTrue(row.list_text.wordWrap())
        drawer.close_drawer()
        host.close()
        host.deleteLater()

    def test_list_row_translates_only_values_from_available_options(self):
        from ok.ui.qt.tasks.ModifyListItem import ModifyListItem

        items = ["息壤", "赤铜零件"]
        config = CombatEditBuffer({"序列": items})
        with patch.object(og, "app", SimpleNamespace(tr=lambda value: f"译{value}")):
            with_options = ModifyListItem({}, config, "序列", options_available=items)
            free_text = ModifyListItem({}, config, "序列")
        self.assertEqual(with_options.list_text.text(), "译息壤\n译赤铜零件")
        self.assertEqual(free_text.list_text.text(), "息壤\n赤铜零件")
        with_options.deleteLater()
        free_text.deleteLater()

    def test_list_row_keeps_original_items_when_editing_is_cancelled(self):
        """取消编辑不拆分列表项，也不改写配置。"""
        from ok.ui.qt.tasks.ModifyListItem import ModifyListItem

        # 取消时原生对话框会把原列表发回 list_modified；此时不得拆分或写回
        config = CombatEditBuffer({"序列": ["刻写,助剂"]})
        row = ModifyListItem({}, config, "序列")
        row.list_modified(["刻写,助剂"])
        self.assertEqual(config["序列"], ["刻写,助剂"])
        row.deleteLater()

    def test_list_dialog_splits_comma_items_only_on_confirm(self):
        """只在确认时拆分逗号串，候选项列表不受影响。"""
        from ok.ui.qt.tasks.ModifyListDialog import ModifyListDialog

        host = QWidget()
        host.show()
        dialog = ModifyListDialog(["刻写,助剂", "理智"], host)
        emitted = []
        dialog.list_modified.connect(emitted.append)
        dialog.confirm()
        self.assertEqual(emitted, [["刻写", "助剂", "理智"]])
        dialog.deleteLater()

        options = ["息壤", "赤铜零件"]
        with patch.object(og, "app", SimpleNamespace(tr=lambda value: value)):
            dialog = ModifyListDialog(options, host, options_available=options)
            emitted = []
            dialog.list_modified.connect(emitted.append)
            dialog.confirm()
        self.assertEqual(emitted, [options])
        dialog.deleteLater()
        host.close()
        host.deleteLater()

    def test_list_row_wraps_long_unbroken_text_at_character_boundaries(self):
        """超过控件宽度的连续文本按字符边界换行。"""
        from ok.ui.qt.common.design_system import DesignToken
        from ok.ui.qt.tasks.ModifyListItem import ModifyListItem

        long_item = "货品" + "A" * 160
        config = CombatEditBuffer({"序列": [long_item]})
        row = ModifyListItem({}, config, "序列")
        row.resize(520, 200)
        row.show()
        self.app.processEvents()
        zero_width = chr(0x200B)
        text = row.list_text.text()
        self.assertEqual(text.replace(zero_width, ""), long_item)
        self.assertIn(zero_width, text)
        self.assertGreater(
            row.list_text.heightForWidth(DesignToken.CONTROL_MAX_WIDTH),
            row.list_text.fontMetrics().height(),
        )
        row.close()
        row.deleteLater()

    def test_native_task_header_elides_without_losing_full_text(self):
        from ok.ui.qt.tasks.TaskCard import TaskCard

        from src.gui.EndfieldPrimitives import EndfieldElidedLabel

        task: Any = SimpleNamespace(
            name="物品导航",
            description="监听本地 WebSocket 位置数据，指向已选物品的最近点并支持按键标记" * 3,
            config=CombatEditBuffer({}),
            default_config={},
            config_description={},
            config_type={},
            icon=None,
            show_create_shortcut=False,
        )
        with patch.object(TaskCard, "update_buttons"):
            card = TaskCard(task, onetime=False)
        self.assertEqual(card.card.height(), 56)
        self.assertEqual(card.card.expandButton.text(), "配置")
        card.resize(480, card.height())
        card.show()
        self.app.processEvents()
        label = card.card.contentLabel
        self.assertIsInstance(label, EndfieldElidedLabel)
        self.assertEqual(label.text(), task.description)
        self.assertEqual(label.toolTip(), task.description)
        self.assertLess(label.width(), label.fontMetrics().horizontalAdvance(label.text()))
        self.assertEqual(label.minimumSizeHint().width(), 0)
        card.close()
        card.deleteLater()

    def test_world_task_hides_only_the_moved_debug_field(self):
        from ok.ui.qt.tasks.ConfigCard import ConfigCard

        task: Any = type("AutoCombatTask", (), {})()
        task.show_create_shortcut = False
        task.config = CombatEditBuffer(
            {
                **deepcopy(DEFAULT_BATTLE_CONFIG),
                BATTLE_CONFIG_MODE_KEY: False,
                KEY_SAVE_ENEMY_PRESENCE_FRAMES: False,
            }
        )
        card = ConfigCard(task, "自动战斗", task.config, "说明", {}, {}, {}, None)
        self.assertNotIn(KEY_SAVE_ENEMY_PRESENCE_FRAMES, card.config_widget_by_key)
        self.assertNotIn(BATTLE_CONFIG_MODE_KEY, card.config_widget_by_key)
        self.assertIn(KEY_SAVE_ENEMY_PRESENCE_FRAMES, task.config)
        card.deleteLater()

    def test_debug_edits_write_back_and_lock_when_a_run_starts(self):
        auto_task: Any = type("AutoCombatTask", (), {})()
        auto_task.config = CombatEditBuffer({KEY_SAVE_ENEMY_PRESENCE_FRAMES: False})
        auto_task.config_description = {}
        executor: Any = og.executor
        executor.trigger_tasks = [auto_task]
        with patch.object(auto_task.config, "get_default", side_effect=auto_task.config.get):
            page = EndfieldCombatTab()
        assert page._debug_editor is not None
        self.assertTrue(page._debug_editor.card.iconLabel.isHidden())
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", {}):
            page._load_targets()
        assert page._editor is not None
        self.assertTrue(page._editor.card.iconLabel.isHidden())
        self.assertFalse(page._debug_editor.isExpand)
        page._debug_editor.config[KEY_SAVE_ENEMY_PRESENCE_FRAMES] = True
        self.assertTrue(auto_task.config[KEY_SAVE_ENEMY_PRESENCE_FRAMES])
        executor.current_task = SimpleNamespace(running=True)
        page._debug_editor.config[KEY_SAVE_ENEMY_PRESENCE_FRAMES] = False
        self.assertTrue(auto_task.config[KEY_SAVE_ENEMY_PRESENCE_FRAMES])
        from ok.ui.qt.Communicate import communicate

        communicate.task.disconnect(page._on_task_state_changed)  # type: ignore[attr-defined]
        page.deleteLater()

    def test_group_styling_accepts_the_real_conditional_editor(self):
        from src.gui.ConditionalRotationPanel import ConditionalRotationPanel
        from src.patches.conditional_rotation_patch import (
            install_conditional_rotation_patch,
        )

        install_conditional_rotation_patch()
        from ok.ui.qt.tasks.ConfigItemFactory import config_widget

        with patch("ok.ui.qt.tasks.ConfigCard.config_widget", config_widget):
            self.page._select_target(0)
        assert self.page._editor is not None
        panel = self.page._editor.config_widget_by_key[KEY_COND_SEQUENCE]
        self.assertIsInstance(panel, ConditionalRotationPanel)
        self.assertEqual(panel._row.layout.contentsMargins().left(), 38)
        self.assertEqual(panel._row.title_layout.spacing(), 6)
        self.assertIs(panel.config, self.page._editor.config)

    def test_combat_page_preserves_the_native_strategy_dependencies(self):
        types = deepcopy(BATTLE_CONFIG_TYPE)
        # Replace only the project editor; keep the real native dependency tree.
        types[KEY_COND_SEQUENCE] = {}
        with patch("src.gui.EndfieldCombatTab.BATTLE_CONFIG_TYPE", types):
            self.page._select_target(0)
        assert self.page._editor is not None
        fields = self.page._editor.config_widget_by_key
        self.assertNotIn(BATTLE_CONFIG_MODE_KEY, fields)
        self.assertTrue(fields[KEY_TIMING_DECISION_WINDOW].isHidden())
        self.assertFalse(fields[KEY_LEGACY_COMBAT_MODE].isHidden())
        fields[KEY_TIMING_ROTATION].switch_button.setChecked(True)
        self.assertFalse(fields[KEY_TIMING_DECISION_WINDOW].isHidden())
        self.assertTrue(fields[KEY_LEGACY_COMBAT_MODE].isHidden())


class PendingLaunchControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def setUp(self):
        from unittest.mock import MagicMock

        from ok import BaseTask
        from ok.core import start_controller

        from src.patches import capture_backend_autostart_patch
        from src.patches.pending_start_patch import install_pending_start_patch

        class Controller(start_controller.StartController):
            pass

        class DailyTask(BaseTask):
            pass

        self.enterContext(patch.object(start_controller, "StartController", Controller))
        self.enterContext(
            patch.object(capture_backend_autostart_patch, "ensure_capture_backend_before_game", return_value=False)
        )
        install_pending_start_patch()
        with patch.object(start_controller, "Handler"):
            self.ctrl = Controller({"start_timeout": 120}, MagicMock())
        self.ctrl.exit_event.is_set.return_value = False
        self.queued = []
        self.ctrl.handler = SimpleNamespace(post=self.queued.append, task_queue=self.queued)
        self.ctrl.check_device_error = lambda: None
        self.ctrl.resize_to_requested_size = MagicMock()
        self.ctrl.check_gpu_driver_post_processing = MagicMock()
        self.ctrl._start_gpu_driver_post_processing_check = MagicMock()
        self.device = MagicMock()
        self.device.get_preferred_device.return_value = {"connected": True, "device": "windows"}
        self.device.uses_child_session.return_value = False
        self.executor = MagicMock(paused=True, current_task=None, exclusive_owner=None)
        self.executor.waiting_for_task.return_value = None
        self.executor.start.side_effect = lambda: setattr(self.executor, "paused", False)
        app = SimpleNamespace(tr=lambda text: text, start_controller=self.ctrl)
        self.daily = DailyTask(self.executor, app)
        self.other = BaseTask(self.executor, app)
        self.other.config = {}
        self.executor.onetime_tasks = [self.daily, self.other]
        self.executor.get_all_tasks.return_value = self.executor.onetime_tasks
        self.enterContext(patch.object(og, "executor", self.executor))
        self.enterContext(patch.object(og, "device_manager", self.device))
        self.enterContext(patch.object(og, "app", app))
        self.addCleanup(QApplication.sendPostedEvents, None, QEvent.DeferredDelete)

    def show(self, widget):
        self.addCleanup(widget.deleteLater)
        widget.show()
        self.app.processEvents()
        return widget

    def workspace(self):
        from src.patches.endfield_theme_patch import find_daily_composite_task, start_daily_dispatch

        workspace = EndfieldWorkspaceTab(
            "DAILY",
            "日常一条龙",
            [("帝江号", None, QWidget())],
            primary_action=("开始一条龙", start_daily_dispatch),
            run_task=find_daily_composite_task,
        )
        workspace.resize(1300, 700)
        self.notices = []
        workspace.show_notification = lambda message, **kwargs: self.notices.append(message)
        return self.show(workspace)

    def test_task_card_stop_during_refresh_does_not_resume_executor(self):
        from ok.ui.qt.tasks.TaskCard import TaskCard

        card = self.show(TaskCard(self.other, True))
        card.start_button.click()
        self.app.processEvents()
        self.assertTrue(card.stop_button.isVisible())
        self.device.do_refresh.side_effect = lambda *_: card.stop_button.click()
        self.assertFalse(self.queued.pop(0)())
        self.assertTrue(self.device.do_refresh.called)
        self.app.processEvents()
        self.assertFalse(self.ctrl.starting)
        self.assertFalse(self.ctrl.is_task_pending(self.other))
        self.assertTrue(card.start_button.isVisible())
        self.assertTrue(self.executor.paused)
        self.executor.start.assert_not_called()
        self.executor.enqueue_onetime_task.assert_not_called()

    def test_daily_header_and_dock_cancel_before_launch_and_retry(self):
        from ok.ui.qt.Communicate import communicate

        workspace = self.workspace()
        self.executor.paused = False
        workspace.primary_action_button.click()
        dock = self.show(EndfieldRunDock(workspace, kit_sidebar=True))
        self.assertTrue(workspace.stop_action_button.isVisible())
        self.assertTrue(dock.stop_button.isVisible())
        self.assertFalse(workspace.primary_action_button.isVisible())
        self.assertFalse(dock.start_button.isVisible())
        self.assertEqual(workspace.run_status.state, "waiting")
        self.assertEqual(self.notices, [])
        # 模拟重绘前已排入事件队列的第二次点击。
        workspace.primary_action_button.click()
        self.assertEqual(len(self.queued), 1)
        workspace.stop_action_button.click()
        self.assertFalse(self.queued.pop(0)())
        self.assertFalse(self.ctrl.starting)
        self.assertTrue(workspace.primary_action_button.isVisible())
        self.assertTrue(dock.start_button.isVisible())
        self.assertTrue(dock.start_button.isEnabled())
        self.executor.start.assert_not_called()
        self.assertEqual(self.notices, [])

        dock.start_button.click()
        self.assertTrue(self.queued.pop(0)())
        self.executor.enqueue_onetime_task.assert_called_once_with(self.daily)
        self.assertEqual(len(self.notices), 1)
        self.daily.running = True
        communicate.task.emit(self.daily)
        self.assertTrue(workspace.pause_action_button.isVisible())
        self.assertTrue(dock.pause_button.isVisible())
        workspace.stop_action_button.click()
        self.assertFalse(self.daily.enabled)
        self.executor.remove_onetime_task.assert_called_once_with(self.daily)

    def test_stop_daily_during_launch_and_cancel_from_global_control(self):
        from ok.ui.qt.Communicate import communicate

        workspace = self.workspace()
        dock = self.show(EndfieldRunDock(workspace, kit_sidebar=True))

        states = []

        def wait_then_cancel(cancel):
            communicate.starting_emulator.emit(False, None, 119)
            states.append(
                (workspace.stop_action_button.isVisible(), dock.stop_button.isVisible(), dock.launch_button.isEnabled())
            )
            cancel()

        for cancel in (dock.stop_button.click, self.ctrl.cancel_start):
            self.device.do_refresh.side_effect = lambda _force, action=cancel: wait_then_cancel(action)
            workspace.primary_action_button.click()
            self.assertFalse(self.queued.pop(0)())
            self.assertEqual(states.pop(), (True, True, False))
            self.assertEqual(self.notices, [])
            self.assertTrue(workspace.primary_action_button.isVisible())
            self.assertTrue(dock.start_button.isEnabled())
            self.assertTrue(dock.start_button.isVisible())
            self.assertFalse(workspace.stop_action_button.isVisible())
            self.assertFalse(self.ctrl.starting)
            self.assertTrue(self.executor.paused)
            self.executor.start.assert_not_called()
            self.executor.enqueue_onetime_task.assert_not_called()

    def test_cancelling_daily_preserves_a_queued_game_only_start(self):
        workspace = self.workspace()
        workspace.primary_action_button.click()
        self.ctrl.start()
        workspace.stop_action_button.click()
        self.assertFalse(self.queued.pop(0)())
        self.assertTrue(self.ctrl.starting)
        self.executor.start.assert_not_called()
        self.assertTrue(self.queued.pop(0)())
        self.executor.start.assert_called_once_with()
        self.executor.enqueue_onetime_task.assert_not_called()
        self.assertFalse(self.ctrl.starting)

    def test_cancelling_one_task_keeps_other_start_pending(self):
        from ok.ui.qt.tasks.TaskCard import TaskCard

        card = self.show(TaskCard(self.other, True))
        card.start_button.click()
        self.app.processEvents()
        workspace = self.workspace()
        workspace.primary_action_button.click()
        card.stop_button.click()
        self.assertFalse(self.queued.pop(0)())
        self.assertTrue(self.ctrl.starting)
        self.assertTrue(self.ctrl.is_task_pending(self.daily))
        self.executor.start.assert_not_called()
        self.assertTrue(self.queued.pop(0)())
        self.executor.enqueue_onetime_task.assert_called_once_with(self.daily)
        self.assertFalse(self.ctrl.starting)

    def test_stop_during_pending_to_enabled_handoff_prevents_enabling_and_allows_retry(self):
        workspace = self.workspace()
        dock = self.show(EndfieldRunDock(workspace, kit_sidebar=True))
        workspace.primary_action_button.click()

        real_mark = self.ctrl._mark_task_enabled
        handoff_checks = []

        def intercept_handoff(target):
            handoff_checks.append(
                (
                    target in self.ctrl._pending[1],
                    target.enabled,
                    self.ctrl.is_task_pending(target),
                )
            )
            workspace.stop_action_button.click()
            return real_mark(target)

        with (
            patch.object(self.ctrl, "_mark_task_enabled", side_effect=intercept_handoff),
            patch.object(self.daily, "unpause", wraps=self.daily.unpause) as unpause,
        ):
            self.assertFalse(self.queued.pop(0)())
            unpause.assert_not_called()

        self.assertEqual(handoff_checks, [(False, False, True)])
        self.assertFalse(self.daily.enabled)
        self.assertFalse(self.ctrl.is_task_pending(self.daily))
        self.assertTrue(self.executor.paused)
        self.executor.start.assert_not_called()
        self.executor.enqueue_onetime_task.assert_not_called()
        self.assertEqual(self.notices, [])
        self.assertTrue(workspace.primary_action_button.isVisible())
        self.assertFalse(workspace.stop_action_button.isVisible())
        self.assertTrue(dock.start_button.isVisible())

        # Retrying after handoff cancellation clears the cancel mark and enables cleanly.
        dock.start_button.click()
        self.assertTrue(self.queued.pop(0)())
        self.assertTrue(self.daily.enabled)
        self.executor.enqueue_onetime_task.assert_called_once_with(self.daily)
        self.executor.start.assert_called_once_with()

    def _assert_threaded_handoff_cancel_blocks_enabling(self, cancel_action):
        import threading

        self.executor.enqueue_onetime_task.reset_mock()
        self.executor.start.reset_mock()
        self.executor.paused = True
        self.other._enabled = False
        entered_handoff = threading.Event()
        allow_commit = threading.Event()
        real_mark = self.ctrl._mark_task_enabled

        def pause_before_enable(target):
            entered_handoff.set()
            self.assertTrue(allow_commit.wait(timeout=5))
            return real_mark(target)

        self.ctrl.start(self.other)
        callback = self.queued.pop(0)
        worker_errors = []
        worker_results = []

        def run_worker():
            try:
                worker_results.append(callback())
            except BaseException as exc:  # pragma: no cover - surfaced by assertion below
                worker_errors.append(exc)

        with (
            patch.object(self.ctrl, "_mark_task_enabled", side_effect=pause_before_enable),
            patch.object(self.other, "unpause", wraps=self.other.unpause) as unpause,
        ):
            worker = threading.Thread(target=run_worker, daemon=True)
            worker.start()
            self.assertTrue(entered_handoff.wait(timeout=5))
            self.assertFalse(self.other in self.ctrl._pending[1])
            self.assertTrue(self.ctrl.is_task_pending(self.other))
            cancel_action()
            self.assertFalse(self.ctrl.is_task_pending(self.other))
            allow_commit.set()
            worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            unpause.assert_not_called()

        self.assertEqual(worker_errors, [])
        self.assertEqual(worker_results, [False])
        self.assertFalse(self.other.enabled)
        self.assertTrue(self.executor.paused)
        self.executor.start.assert_not_called()
        self.executor.enqueue_onetime_task.assert_not_called()

    def test_threaded_handoff_stop_and_cancel_start_block_enabling(self):
        from src.gui.EndfieldTaskControl import stop_task

        for cancel_action in (lambda: stop_task(self.other), self.ctrl.cancel_start):
            with self.subTest(action=cancel_action):
                self._assert_threaded_handoff_cancel_blocks_enabling(cancel_action)

    def test_cancel_during_check_device_error_does_not_start_executor(self):
        from src.gui.EndfieldTaskControl import stop_task

        # Task-initiated launch cancelled after _cancelled() check inside check_device_error().
        def cancel_task_in_check():
            stop_task(self.other)
            return None

        self.ctrl.check_device_error = cancel_task_in_check
        self.ctrl.start(self.other)
        self.assertFalse(self.queued.pop(0)())
        self.assertFalse(self.other.enabled)
        self.assertTrue(self.executor.paused)
        self.executor.start.assert_not_called()
        self.executor.enqueue_onetime_task.assert_not_called()

        # Explicit game-only launch cancelled globally inside check_device_error().
        def cancel_game_in_check():
            self.ctrl.cancel_start()
            return None

        self.ctrl.check_device_error = cancel_game_in_check
        self.ctrl.start()
        self.assertFalse(self.queued.pop(0)())
        self.assertTrue(self.executor.paused)
        self.executor.start.assert_not_called()

    def test_retry_before_cancelled_launch_exits_preserves_new_request_and_enqueues_once(self):
        from ok.ui.qt.tasks.TaskCard import TaskCard

        card = self.show(TaskCard(self.other, True))
        card.start_button.click()
        self.app.processEvents()
        self.assertEqual(len(self.queued), 1)

        def stop_then_retry_before_exit(*_args):
            card.stop_button.click()
            self.app.processEvents()
            card.start_button.click()
            self.app.processEvents()

        self.device.do_refresh.side_effect = stop_then_retry_before_exit
        self.assertFalse(self.queued.pop(0)())
        # Old launch cleanup must NOT remove the newer retry registration.
        self.assertEqual(len(self.queued), 1)
        self.assertTrue(self.ctrl.is_task_pending(self.other))
        self.assertTrue(self.ctrl.starting)
        self.assertTrue(self.executor.paused)
        self.executor.start.assert_not_called()
        self.executor.enqueue_onetime_task.assert_not_called()

        self.device.do_refresh.side_effect = None
        self.assertTrue(self.queued.pop(0)())
        self.assertTrue(self.other.enabled)
        self.assertFalse(self.ctrl.starting)
        self.executor.enqueue_onetime_task.assert_called_once_with(self.other)
        self.executor.start.assert_called_once_with()

    def test_handoff_cancel_of_one_task_still_enables_other_valid_waiting_task(self):
        from src.gui.EndfieldTaskControl import stop_task

        self.ctrl.start(self.other)
        self.ctrl.start(self.daily)
        real_mark = self.ctrl._mark_task_enabled

        def cancel_only_other(target):
            if target is self.other:
                stop_task(self.other)
            return real_mark(target)

        with patch.object(self.ctrl, "_mark_task_enabled", side_effect=cancel_only_other):
            self.assertTrue(self.queued.pop(0)())

        self.assertFalse(self.other.enabled)
        self.assertTrue(self.daily.enabled)
        self.executor.enqueue_onetime_task.assert_called_once_with(self.daily)
        self.executor.start.assert_called_once_with()
        # Second queued callback for daily sees daily already handled and skips cleanly.
        self.assertFalse(self.queued.pop(0)())
        self.executor.enqueue_onetime_task.assert_called_once_with(self.daily)

    def test_stop_after_commit_disables_newly_enabled_task(self):
        from src.gui.EndfieldTaskControl import stop_task

        self.ctrl.start(self.other)
        self.assertTrue(self.queued.pop(0)())
        self.assertTrue(self.other.enabled)
        self.assertFalse(self.ctrl.is_task_pending(self.other))
        stop_task(self.other)
        self.assertFalse(self.other.enabled)
        self.executor.remove_onetime_task.assert_called_once_with(self.other)

    def test_start_post_failure_clears_pending_state(self):
        self.ctrl.handler = SimpleNamespace(post=lambda _fn: (_ for _ in ()).throw(RuntimeError("post failed")))
        with self.assertRaisesRegex(RuntimeError, "post failed"):
            self.ctrl.start(self.other)
        self.assertFalse(self.ctrl.is_task_pending(self.other))


class NativeTextLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()
        patch_widget_paint_bridge()
        patch_config_row_background()
        patch_about_content_layout()

    def test_bundled_field_font_renders_without_system_installation(self):
        from src.gui.EndfieldTypography import field_font

        font = field_font(13, label=True)
        self.assertEqual(QFontInfo(font).family(), "Saira")
        self.assertEqual(font.variableAxisValue(QFont.Tag("wdth")), 125.0)
        widths = {QFontMetrics(font).horizontalAdvance(str(digit)) for digit in range(10)}
        self.assertEqual(len(widths), 1)

    def test_project_url_has_the_full_text_and_available_width(self):
        from ok.ui.qt.about.ProjectCard import ProjectCard

        url = "https://github.com/example-name/a-long-project-name"
        card = ProjectCard("项目", url)
        card.resize(1100, 72)
        card.show()
        self.app.processEvents()
        self.assertEqual(card.contentLabel.text(), url)
        self.assertGreater(card.contentLabel.width(), 400)
        card.resize(420, 72)
        self.app.processEvents()
        self.assertNotEqual(card.contentLabel.text(), url)
        self.assertTrue(card.contentLabel.text().endswith("…"))
        self.assertEqual(card.contentLabel.toolTip(), url)
        self.assertLessEqual(
            card.contentLabel.fontMetrics().horizontalAdvance(card.contentLabel.text()), card.contentLabel.width()
        )
        card.resize(1100, 72)
        self.app.processEvents()
        self.assertEqual(card.contentLabel.text(), url)
        card.close()
        card.deleteLater()

    def test_narrow_workspace_keeps_tabs_and_action_inside_the_header(self):
        opened = []
        workspace = EndfieldWorkspaceTab(
            "DAILY",
            "日常一条龙",
            [(name, None, QWidget()) for name in ("帝江号", "其他", "战斗", "奖励")],
            primary_action=("开始一条龙", lambda: None),
            secondary_action=("一条龙设置", lambda: opened.append(True)),
        )
        workspace.show()
        for width in (1300, 450, 650, 1300):
            workspace.resize(width, 750)
            for _ in range(10):
                self.app.processEvents()
            header = workspace.header_bar
            action = workspace.primary_action_button
            setting = workspace.secondary_action_button
            assert action is not None and setting is not None
            for widget in (*workspace.tab_bar.buttons, setting, action):
                origin = widget.mapTo(header, QPoint(0, 0))
                self.assertTrue(header.rect().contains(QRect(origin, widget.size())))
            # 两个动作同排，设置在开始左侧
            self.assertEqual(setting.y(), action.y())
            self.assertLess(setting.geometry().right(), action.x())
        setting.click()
        self.assertEqual(opened, [True])
        workspace.close()
        workspace.deleteLater()

    def test_developer_tab_name_stays_complete_at_narrow_widths(self):
        workspace = EndfieldWorkspaceTab(
            "DEVELOPER",
            "开发者工具",
            [("工具与调试", None, QWidget())],
        )
        workspace.show()
        button = workspace.tab_bar.buttons[0]
        for width in (1300, 600, 450):
            workspace.resize(width, 700)
            for _ in range(6):
                self.app.processEvents()
            self.assertEqual(
                button.fontMetrics().elidedText(button.text(), Qt.ElideRight, button.width() - 20), button.text()
            )
            origin = button.mapTo(workspace.header_bar, QPoint())
            self.assertTrue(workspace.header_bar.rect().contains(QRect(origin, button.size())))
        workspace.close()
        workspace.deleteLater()

    def test_workspace_tabs_match_the_developer_tab_size_and_wrap_whole_buttons(self):
        workspace = EndfieldWorkspaceTab(
            "ENVIRONMENT",
            "系统与环境",
            [(name, None, QWidget()) for name in ("截图方式", "全局配置", "账号配置", "通知", "设置", "关于")],
        )
        reference = EndfieldWorkspaceTab("DEVELOPER", "开发者工具", [("工具与调试", None, QWidget())])
        reference_size = reference.tab_bar.buttons[0].size()
        workspace.show()
        for width in (1300, 600, 450, 1300):
            workspace.resize(width, 750)
            for _ in range(10):
                self.app.processEvents()
            for button in workspace.tab_bar.buttons:
                self.assertEqual(button.size(), reference_size)
                origin = button.mapTo(workspace.header_bar, QPoint())
                self.assertTrue(workspace.header_bar.rect().contains(QRect(origin, button.size())))
                self.assertTrue(workspace.tab_bar.rect().contains(button.geometry()))
                self.assertEqual(
                    button.fontMetrics().elidedText(button.text(), Qt.ElideRight, button.width() - 20), button.text()
                )
            if width == 450:
                self.assertGreater(len({button.y() for button in workspace.tab_bar.buttons}), 1)
            elif width == 1300:
                self.assertEqual(len({button.y() for button in workspace.tab_bar.buttons}), 1)
        workspace.close()
        workspace.deleteLater()
        reference.deleteLater()

    def test_workspace_routes_original_page_after_removing_middle_tab(self):
        a, b, c = QWidget(), QWidget(), QWidget()
        workspace = EndfieldWorkspaceTab("ENVIRONMENT", "系统与环境", [("A", None, a), ("B", None, b)])
        workspace.add_page(c, "C")
        workspace.tab_bar.buttons[2].click()
        workspace.remove_page(b)
        self.assertFalse(workspace.has_child(b))
        self.assertEqual([item.text() for item in workspace.tab_bar.buttons], ["A", "C"])
        self.assertIs(workspace.stack.currentWidget(), c)
        self.assertEqual(workspace.tab_bar.current_index, 1)
        workspace.switch_to_child(a)
        self.assertTrue(workspace.stack.currentWidget().isAncestorOf(a))
        workspace.tab_bar.buttons[1].click()
        self.assertIs(workspace.stack.currentWidget(), c)
        workspace.remove_page(c)
        workspace.remove_page(a)
        self.assertEqual(workspace.tab_bar.current_index, -1)
        workspace.add_page(c, "C")
        self.assertIs(workspace.stack.currentWidget(), c)
        self.assertEqual(workspace.tab_bar.current_index, 0)
        workspace.deleteLater()

    def test_destroying_wrapped_page_removes_its_tab(self):
        page, other = QWidget(), QWidget()
        workspace = EndfieldWorkspaceTab("ENVIRONMENT", "系统与环境", [("A", None, page), ("B", None, other)])
        container = workspace.stack.currentWidget()
        self.assertTrue(container.isAncestorOf(page))
        page.deleteLater()
        QApplication.sendPostedEvents(page, QEvent.Type.DeferredDelete)
        QApplication.sendPostedEvents(container, QEvent.Type.DeferredDelete)
        self.assertFalse(workspace.has_child(page))
        self.assertEqual([button.text() for button in workspace.tab_bar.buttons], ["B"])
        self.assertEqual(workspace.stack.count(), 1)
        self.assertTrue(workspace.stack.currentWidget().isAncestorOf(other))
        workspace.deleteLater()

    def test_plugin_workspace_keeps_overview_and_remaining_plugin_after_unload(self):
        from ok.ui.qt.plugins import imported_tabs

        from src.gui.EndfieldPluginWorkspaceTab import EndfieldPluginWorkspaceTab

        workspace = EndfieldPluginWorkspaceTab("PLUGINS", "插件", [("插件", None, QWidget())])
        window = SimpleNamespace(
            app=SimpleNamespace(tr=str), executor=None, imported_tabs={}, update_navigation_width=lambda: None
        )
        workspace.bind_plugins(window)
        controller = window._imported_tab_controller

        def entry(name):
            return {"script_name": name, "folder": ".", "custom_tabs": [("plugin", name)]}

        entries = {"first": entry("first")}

        def load_page(folder, spec):
            def create():
                page = QWidget()
                page.setObjectName(workspace.objectName())
                if spec[1] == "first":
                    entries["second"] = entry("second")
                    controller.refresh()  # 页面工厂触发的刷新会被框架延迟到下一个事件循环。
                return page

            return create

        with (
            patch.object(imported_tabs, "og", SimpleNamespace(task_manager=SimpleNamespace(imported_scripts=entries))),
            patch.object(imported_tabs, "import_plugin_class", load_page),
            patch("ok.core.plugin_staging.finish_plugin_update"),
        ):
            controller.refresh()
            QApplication.processEvents()
            self.assertEqual([b.text() for b in workspace.tab_bar.buttons], ["插件", "first", "second"])
            self.assertEqual(workspace.stack.currentIndex(), 0)
            workspace.tab_bar.buttons[1].click()
            self.assertIs(workspace.stack.currentWidget(), controller.custom_tabs["first"][0])
            del entries["first"]
            controller.refresh()
            self.assertEqual([b.text() for b in workspace.tab_bar.buttons], ["插件", "second"])
            workspace.tab_bar.buttons[1].click()
            self.assertIs(workspace.stack.currentWidget(), controller.custom_tabs["second"][0])
            controller.dispose()
        workspace.deleteLater()

    def test_tabs_route_by_page_identity_when_titles_are_translated(self):
        from ok.ui.qt.widget.CustomTab import CustomTab

        from src.gui.EndfieldEntryCards import EndfieldSectionBanner
        from src.patches.endfield_theme_patch import route_endfield_tabs

        class GlobalSettingsPage(CustomTab):
            name = "全局配置"

        def page(class_name, group_name=None):
            widget = type(class_name, (QWidget,), {})()
            widget.group_name = group_name
            return widget

        # 日文界面的原生页签文字；只有组名和页面类别不随语言变化
        pending = [
            {"widget": widget, "icon": None, "text": text}
            for text, widget in (
                ("キャプチャ", page("StartTab")),
                ("グローバル設定", GlobalSettingsPage()),
                ("收尾", page("OneTimeTaskTab", "收尾")),
                ("トリガー", page("TriggerTaskTab")),
                ("戦闘", page("OneTimeTaskTab", "战斗")),
                ("帝江号", page("OneTimeTaskTab", "帝江号")),
                ("副本", page("OneTimeTaskTab", "副本")),
                ("ツールとデバッグ", page("OneTimeTaskTab", "工具与调试")),
                ("スケジュール", page("ScheduleTaskTab")),
                ("通知", page("GlobalConfigTab")),
                ("設定", page("SettingTab")),
                ("概要", page("AboutTab")),
                ("プラグイン", page("PluginTab")),
            )
        ]
        routed = route_endfield_tabs(pending, lambda text: f"<{text}>")
        self.assertEqual(
            {code: [label for label, _, _ in tabs] for code, tabs in routed.items()},
            {
                "ENVIRONMENT": ["キャプチャ", "グローバル設定", "通知", "設定", "概要"],
                "DAILY": ["帝江号", "戦闘"],
                "COMBAT": ["<大世界>", "副本", "<其他>"],
                "AUTOMATION": ["スケジュール"],
                "PLUGINS": ["<插件>"],
                "DEVELOPER": ["ツールとデバッグ"],
            },
        )

        workspace = EndfieldWorkspaceTab("ENVIRONMENT", "系统与环境", routed["ENVIRONMENT"])
        self.assertEqual(
            [button.code for button in workspace.tab_bar.buttons], ["CAPTURE", "GLOBAL", "NOTICE", "SETTINGS", "ABOUT"]
        )
        eyebrows = sorted(
            label.text()
            for banner in workspace.findChildren(EndfieldSectionBanner)
            for label in banner.findChildren(QLabel)
            if label.text().startswith("// SECTION")
        )
        self.assertEqual(
            eyebrows,
            ["// SECTION 02 // GLOBAL CONFIGURATION", "// SECTION 03 // NOTIFICATIONS", "// SECTION 04 // SETTINGS"],
        )
        combat = EndfieldWorkspaceTab("COMBAT", "业务与战斗", routed["COMBAT"])
        self.assertEqual([button.code for button in combat.tab_bar.buttons], ["WORLD", "DUNGEON", "OTHERS"])
        workspace.deleteLater()
        combat.deleteLater()

    def test_every_endfield_ui_text_has_an_entry_in_each_locale(self):
        import ast
        import gettext

        root = Path(__file__).resolve().parents[1]
        texts = {
            "系统与环境",
            "日常一条龙",
            "业务与战斗",
            "自动化调度",
            "开发者工具",
            "帝江号",
            "战斗",
            "奖励",
            "其他",
            "大世界",
            "副本",
            "自动战斗",
            "开始一条龙",
            "一条龙设置",
            "暂停",
            "停止",
        }
        # 运行状态文字经变量传给 ui_tr，下面的源码扫描看不到
        texts.update(label for _code, label in RUN_STATES.values())
        for path in [*root.glob("src/gui/**/*.py"), root / "src/patches/endfield_theme_patch.py"]:
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Call) and getattr(node.func, "id", None) == "ui_tr":
                    arg = node.args[0]
                    choices = (arg.body, arg.orelse) if isinstance(arg, ast.IfExp) else (arg,)
                    texts.update(c.value for c in choices if isinstance(c, ast.Constant))
        self.assertIn("恢复默认大小", texts)
        for locale in ("zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR", "es_ES"):
            catalog = gettext.translation("ok", str(root / "i18n"), languages=[locale])
            with self.subTest(locale=locale):
                self.assertEqual(sorted(texts - catalog._catalog.keys()), [])

    def test_workspace_and_drawer_text_follow_the_ui_language(self):
        import gettext

        root = Path(__file__).resolve().parents[1]
        catalog = gettext.translation("ok", str(root / "i18n"), languages=["ja_JP"])
        with patch.object(og, "app", SimpleNamespace(tr=catalog.gettext)), patch.object(og, "device_manager", None):
            workspace = EndfieldWorkspaceTab(
                "DAILY",
                "日常一条龙",
                [("帝江号", None, QWidget())],
                primary_action=("开始一条龙", lambda: None),
                secondary_action=("一条龙设置", lambda: None),
            )
            drawer = EndfieldTacticalDrawer()
            dock = EndfieldRunDock(workspace)
        self.assertEqual(dock.launch_button.accessibleName(), "ゲーム起動")
        self.assertEqual(workspace.title_label.text(), "デイリールーチン")
        self.assertEqual(workspace.eyebrow_label.text(), "// DAILY ROUTINE")
        assert workspace.primary_action_button is not None and workspace.secondary_action_button is not None
        self.assertEqual(workspace.primary_action_button.text(), "ルーチン開始")
        self.assertEqual(workspace.secondary_action_button.text(), "ルーチン設定")
        self.assertEqual((drawer.save_btn.text(), drawer.run_once_btn.text()), ("保存して同期", "今すぐ単体実行"))
        workspace.deleteLater()
        drawer.deleteLater()
        dock.deleteLater()

    def test_long_translated_tab_names_widen_the_tab_instead_of_eliding(self):
        workspace = EndfieldWorkspaceTab(
            "ENVIRONMENT", "System", [(name, None, QWidget()) for name in ("Account Config", "グローバル設定", "设置")]
        )
        widths = [button.width() for button in workspace.tab_bar.buttons]
        reference = EndfieldWorkspaceTab("DEVELOPER", "开发者工具", [("工具与调试", None, QWidget())])
        self.assertEqual(widths[2], reference.tab_bar.buttons[0].width())
        for button in workspace.tab_bar.buttons:
            self.assertEqual(
                button.fontMetrics().elidedText(button.text(), Qt.ElideRight, button.width() - 20), button.text()
            )
        workspace.deleteLater()
        reference.deleteLater()

    def test_daily_header_actions_follow_the_task_run_state(self):
        from ok.ui.qt.Communicate import communicate
        from PySide6.QtCore import QCoreApplication, QEvent, QVariantAnimation

        calls = []
        task = SimpleNamespace(
            enabled=False,
            paused=False,
            running=False,
            pause=lambda: calls.append("pause"),
            disable=lambda: calls.append("disable"),
            unpause=lambda: calls.append("unpause"),
        )
        workspace = EndfieldWorkspaceTab(
            "DAILY",
            "日常一条龙",
            [("帝江号", None, QWidget())],
            primary_action=("开始一条龙", lambda: calls.append("start")),
            secondary_action=("一条龙设置", lambda: None),
            run_task=lambda: task,
        )
        notices = []
        workspace.show_notification = lambda message, **_kwargs: notices.append(message)
        workspace.resize(1300, 700)
        workspace.show()
        start, pause, stop, status = (
            workspace.primary_action_button,
            workspace.pause_action_button,
            workspace.stop_action_button,
            workspace.run_status,
        )
        assert start is not None and pause is not None and stop is not None and status is not None

        def publish(**state):
            for key, value in state.items():
                setattr(task, key, value)
            communicate.task.emit(task)
            for _ in range(4):
                self.app.processEvents()
            return [widget.isVisible() for widget in (status, pause, stop, start)]

        self.assertEqual(publish(), [False, False, False, True])
        # 执行器已在运行：ok 不会弹“启动成功”，由页眉在任务启用后补上
        with patch.object(og, "executor", SimpleNamespace(paused=False)):
            start.click()
        self.assertEqual(publish(enabled=True), [True, False, True, False])
        self.assertEqual(status.text(), "等待执行")
        self.assertEqual(notices, [QCoreApplication.translate("MainWindow", "Start Success.")])
        self.assertEqual(publish(running=True), [True, True, True, False])
        self.assertEqual(status.text(), "运行中")
        self.assertEqual(status._pulse_ani.state(), QVariantAnimation.Running)
        self.assertEqual(workspace.width() - stop.mapTo(workspace, QPoint(stop.width(), 0)).x(), 36)
        pause.click()
        self.assertEqual(publish(paused=True), [True, False, True, True])
        self.assertEqual((start.text(), status.text()), ("继续", "已暂停"))
        self.assertEqual(status._pulse_ani.state(), QVariantAnimation.Stopped)
        stop.click()
        self.assertEqual(publish(enabled=False, paused=False, running=False), [False, False, False, True])
        self.assertEqual(start.text(), "开始一条龙")
        self.assertEqual(calls, ["start", "pause", "disable", "unpause"])
        # 执行器暂停时由 ok 自己提示，页眉不重复
        with patch.object(og, "executor", SimpleNamespace(paused=True)):
            start.click()
        publish(enabled=True)
        self.assertEqual(notices, [QCoreApplication.translate("MainWindow", "Start Success.")])
        workspace.close()
        workspace.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        self.assertNotIn(workspace._sync_run_state, communicate.task._subscribers)

    def test_run_dock_launches_the_game_and_mirrors_the_daily_header(self):
        from ok.ui.qt.Communicate import communicate
        from PySide6.QtCore import QCoreApplication, QEvent, QSize

        calls = []
        task = SimpleNamespace(
            enabled=False,
            paused=False,
            running=False,
            pause=lambda: calls.append("pause"),
            disable=lambda: calls.append("disable"),
            unpause=lambda: calls.append("unpause"),
        )
        device = {"connected": False}
        controller = SimpleNamespace(starting=False, start=lambda: calls.append("launch"))
        with (
            patch.object(og, "app", SimpleNamespace(tr=lambda text: text, start_controller=controller)),
            patch.object(og, "device_manager", SimpleNamespace(get_preferred_device=lambda: device)),
            patch.object(og, "executor", SimpleNamespace(paused=False)),
        ):
            workspace = EndfieldWorkspaceTab(
                "DAILY",
                "日常一条龙",
                [("帝江号", None, QWidget())],
                primary_action=("开始一条龙", lambda: calls.append("start")),
                run_task=lambda: task,
            )
            workspace.show_notification = lambda message, **_kwargs: None
            dock = EndfieldRunDock(workspace)
            dock.setCompacted(False)
            launch, online, status = dock.launch_button, dock.game_status, dock.run_status
            start, pause, stop = dock.start_button, dock.pause_button, dock.stop_button

            def publish(event, *args, **state):
                for key, value in state.items():
                    setattr(task, key, value)
                event.emit(*args)
                for _ in range(4):
                    self.app.processEvents()
                return [w for w in (launch, online, status, start, pause, stop) if not w.isHidden()]

            self.assertEqual(publish(communicate.task, task), [launch, start])
            self.assertEqual((launch.text(), start.text(), start.signal), ("启动游戏", "开始一条龙", True))
            self.assertEqual((start.x(), start.width(), start.height()), (0, dock.width(), 36))
            launch.click()
            # 游戏启动期间两行都不能点，避免一边拉起游戏一边排一条龙
            publish(communicate.starting_emulator, False, None, 30)
            self.assertEqual((launch.isEnabled(), start.isEnabled(), launch.text()), (False, False, "启动中…"))
            device["connected"] = True
            publish(communicate.starting_emulator, True, None, 0)
            self.assertEqual(publish(communicate.adb_devices, True), [online, start])
            self.assertEqual((online.text(), start.isEnabled()), ("游戏已连接", True))
            start.click()
            self.assertEqual(publish(communicate.task, task, enabled=True), [online, status, stop])
            self.assertEqual((status.text(), stop.width()), ("等待执行", dock.width()))
            self.assertEqual(publish(communicate.task, task, running=True), [online, status, pause, stop])
            self.assertEqual(status.text(), "运行中")
            trigger = SimpleNamespace(enabled=True, running=False, paused=False)
            with patch.object(dock, "_relayout", wraps=dock._relayout) as relayout:
                for running in (True, False, True, False):
                    trigger.running = running
                    self.assertEqual(publish(communicate.task, trigger), [online, status, pause, stop])
                relayout.assert_not_called()
            self.assertEqual(
                (pause.x(), pause.y(), stop.x() - pause.width(), stop.geometry().right()),
                (0, stop.y(), 6, dock.width() - 1),
            )
            pause.click()
            self.assertEqual(publish(communicate.task, task, paused=True), [online, status, start, stop])
            self.assertEqual((start.text(), status.text()), ("继续", "已暂停"))
            self.assertFalse(workspace.primary_action_button.isHidden())
            # 导航收起时只留图标，文字移到提示里，成对的按钮改成上下排
            dock.setCompacted(True)
            self.assertEqual((dock.width(), start.size(), status.size()), (40, QSize(40, 36), QSize(40, 24)))
            self.assertEqual((start.text(), start.toolTip(), status.toolTip()), ("", "继续", "已暂停"))
            self.assertEqual(stop.y(), start.y() + 36 + 6)
            stop.click()
        self.assertEqual(calls, ["launch", "start", "pause", "disable", "unpause"])
        dock.deleteLater()
        workspace.deleteLater()
        QCoreApplication.sendPostedEvents(None, QEvent.DeferredDelete)
        for event, slot in (
            (communicate.task, dock.sync),
            (communicate.adb_devices, dock.sync),
            (communicate.starting_emulator, dock._launch_changed),
        ):
            self.assertNotIn(slot, event._subscribers)

    def test_tooltips_in_workspace_and_drawer_keep_the_native_background(self):
        def tip_background(widget):
            QToolTip.showText(widget.mapToGlobal(QPoint(2, 2)), "一键存放: ON", widget)
            self.app.processEvents()
            tip = next(w for w in QApplication.topLevelWidgets() if w.inherits("QTipLabel") and w.isVisible())
            color = tip.palette().color(QPalette.Window).name(QColor.HexArgb)
            QToolTip.hideText()
            self.app.processEvents()
            return color

        page = QWidget()
        row = QLabel("帝江号整理", page)
        workspace = EndfieldWorkspaceTab("DAILY", "日常一条龙", [("帝江号", None, page)])
        host = QWidget()
        drawer = EndfieldTacticalDrawer(host)
        workspace.show()
        host.show()
        drawer.show()
        bare = QLabel("参照")
        bare.show()
        self.app.processEvents()
        native = tip_background(bare)
        # 容器样式表裸写会级联进提示框：透明底在屏幕上是黑块，深色底配黑字也看不清
        for widget in (row, drawer.title_label, drawer.save_btn):
            self.assertEqual(tip_background(widget), native, widget)
        for widget in (bare, workspace, host):
            widget.close()
            widget.deleteLater()


class NativeControlsTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()
        from src.gui.EndfieldControls import install_control_paint

        install_control_paint()
        patch_widget_paint_bridge()

    def test_square_switch_preserves_mouse_keyboard_disabled_and_animation(self):
        from PySide6.QtTest import QSignalSpy, QTest

        from src.gui.EndfieldTheme import DARK, LIGHT

        saved = qconfig.theme
        try:
            qconfig.set(qconfig.themeMode, Theme.DARK, save=False)
            switch = SwitchButton()
            switch.show()
            self.app.processEvents()
            spy = QSignalSpy(switch.checkedChanged)
            QTest.mouseClick(switch.indicator, Qt.LeftButton)
            self.assertEqual(switch.indicator.slideAni.endValue(), 25)
            switch.indicator.slideAni.setCurrentTime(switch.indicator.slideAni.duration())
            self.assertTrue(switch.isChecked())
            self.assertEqual(spy.count(), 1)
            self.assertEqual(switch.indicator.sliderX, 25)
            image = switch.indicator.grab().toImage()
            self.assertEqual(image.pixelColor(31, 11), QColor(DARK["on_signal"]))
            self.assertEqual(image.pixelColor(1, 1), QColor(DARK["signal"]))
            self.assertEqual(image.pixelColor(1, 1), image.pixelColor(2, 1))
            switch.setDisabled(True)
            QTest.mouseClick(switch.indicator, Qt.LeftButton)
            self.assertEqual(spy.count(), 1)
            switch.setEnabled(True)
            switch.indicator.setFocus(Qt.TabFocusReason)
            QTest.keyClick(switch.indicator, Qt.Key_Space)
            self.assertEqual(switch.indicator.slideAni.endValue(), 5)
            switch.indicator.slideAni.setCurrentTime(switch.indicator.slideAni.duration())
            self.assertFalse(switch.isChecked())
            self.assertEqual(spy.count(), 2)
            self.assertEqual(switch.indicator.sliderX, 5)
            qconfig.set(qconfig.themeMode, Theme.LIGHT, save=False)
            image = switch.indicator.grab().toImage()
            self.assertEqual(image.pixelColor(8, 11), QColor(LIGHT["muted"]))
            switch.close()
        finally:
            qconfig.set(qconfig.themeMode, saved, save=False)

    def test_square_checkbox_preserves_partial_state_and_disabled_input(self):
        from PySide6.QtTest import QSignalSpy, QTest
        from PySide6.QtWidgets import QStyle, QStyleOptionButton
        from qfluentwidgets import CheckBox

        box = CheckBox("选择任务")
        box.setTristate(True)
        box.show()
        self.app.processEvents()
        spy = QSignalSpy(box.checkStateChanged)
        QTest.keyClick(box, Qt.Key_Space)
        self.assertEqual(box.checkState(), Qt.PartiallyChecked)
        self.assertEqual(spy.count(), 1)
        box.setDisabled(True)
        QTest.keyClick(box, Qt.Key_Space)
        self.assertEqual(spy.count(), 1)
        box.setEnabled(True)
        box.setCheckState(Qt.Checked)
        option = QStyleOptionButton()
        option.initFrom(box)
        rect = box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box)
        image = box.grab().toImage()
        self.assertEqual(image.pixelColor(rect.topLeft()).rgba(), box._borderColor().rgba())
        box.close()

    def test_primary_button_has_distinct_pressed_and_disabled_states(self):
        from src.gui.EndfieldPrimitives import EndfieldActionButton
        from src.gui.EndfieldTheme import palette

        saved = qconfig.theme
        try:
            for theme in (Theme.LIGHT, Theme.DARK):
                qconfig.set(qconfig.themeMode, theme, save=False)
                colors = palette(theme == Theme.DARK)
                button = EndfieldActionButton(None, "保存", primary=True)
                button.resize(132, 36)
                button.show()
                self.app.processEvents()
                button.clearFocus()
                button.setAttribute(Qt.WA_UnderMouse, False)
                normal = button.grab().toImage().pixelColor(10, 10)
                self.assertEqual(normal, QColor(colors["go"]))
                button.setDown(True)
                pressed = button.grab().toImage().pixelColor(10, 10)
                self.assertEqual(pressed, QColor(colors["primary_pressed"]))
                self.assertNotEqual(pressed, normal)
                button.setDown(False)
                button.setEnabled(False)
                disabled = button.grab().toImage().pixelColor(10, 10)
                self.assertNotEqual(disabled, normal)
                self.assertNotEqual(disabled, pressed)
                button.close()
                button.deleteLater()
        finally:
            qconfig.set(qconfig.themeMode, saved, save=False)

    def test_checkpoint_disabled_selection_remains_visible_without_accent_fill(self):
        from PySide6.QtWidgets import QCheckBox, QFrame, QStyle, QStyleOptionButton

        from src.gui.EndfieldTheme import palette
        from src.patches.endfield_theme_patch import generate_endfield_qss

        saved = qconfig.theme
        try:
            for dark in (False, True):
                qconfig.set(qconfig.themeMode, Theme.DARK if dark else Theme.LIGHT, save=False)
                colors = palette(dark)
                host = QFrame()
                host.setObjectName("EndfieldCheckpointCard")
                host.setStyleSheet(generate_endfield_qss(dark))
                box = QCheckBox(host)
                QHBoxLayout(host).addWidget(box)
                host.show()
                self.app.processEvents()
                for checked, role in ((False, "disabled_bg"), (True, "disabled_text")):
                    box.setChecked(checked)
                    box.setDisabled(True)
                    option = QStyleOptionButton()
                    option.initFrom(box)
                    indicator = box.style().subElementRect(QStyle.SE_CheckBoxIndicator, option, box)
                    point = indicator.topLeft() + QPoint(3, 3)
                    self.assertEqual(box.grab().toImage().pixelColor(point), QColor(colors[role]))
                    self.assertEqual(box.isChecked(), checked)
                    box.setEnabled(True)
                host.close()
                host.deleteLater()
        finally:
            qconfig.set(qconfig.themeMode, saved, save=False)

    def test_tabs_show_keyboard_focus_in_both_themes(self):
        from PySide6.QtTest import QTest

        from src.gui.EndfieldWorkspaceTab import EndfieldTabButton

        saved = qconfig.theme
        try:
            for theme in (Theme.LIGHT, Theme.DARK):
                qconfig.set(qconfig.themeMode, theme, save=False)
                host = QWidget()
                layout = QHBoxLayout(host)
                button = EndfieldTabButton("自动战斗")
                other = QPushButton("另一个控件")
                layout.addWidget(button)
                layout.addWidget(other)
                host.show()
                host.activateWindow()
                other.setFocus(Qt.TabFocusReason)
                QTest.qWait(1)
                self.assertFalse(button.hasFocus())
                unfocused = button.grab().toImage()
                QTest.keyClick(other, Qt.Key_Tab)
                self.assertTrue(button.hasFocus())
                self.assertNotEqual(unfocused, button.grab().toImage())
                host.close()
                host.deleteLater()
        finally:
            qconfig.set(qconfig.themeMode, saved, save=False)

    def test_navigation_marks_the_current_item_and_brand_shows_the_window_icon(self):
        from PySide6.QtGui import QIcon, QPixmap
        from PySide6.QtWidgets import QVBoxLayout
        from qfluentwidgets import FluentIcon
        from qfluentwidgets.components.navigation.navigation_widget import NavigationTreeWidget

        from src.gui.EndfieldNavigation import EndfieldNavBrand, install_navigation_paint, style_navigation_item
        from src.gui.EndfieldTheme import palette

        install_navigation_paint()
        saved = qconfig.theme
        try:
            for theme in (Theme.LIGHT, Theme.DARK):
                qconfig.set(qconfig.themeMode, theme, save=False)
                colors = palette(theme == Theme.DARK)
                host = QWidget()
                QVBoxLayout(host)
                item = NavigationTreeWidget(FluentIcon.SETTING, "系统与环境", True, host)
                style_navigation_item(item, "01 · SYSTEM")
                item.setCompacted(False)
                self.assertEqual((item.height(), item.itemWidget.height()), (46, 46))
                self.assertGreater(item.suitableWidth(), 44)
                item.setSelected(True)
                image = item.itemWidget.grab().toImage()
                self.assertEqual(image.pixelColor(2, 2), QColor(colors["signal"]))
                self.assertNotEqual(image.pixelColor(item.width() - 1, item.height() - 1), QColor(colors["signal"]))
                item.setSelected(False)
                self.assertNotEqual(item.itemWidget.grab().toImage().pixelColor(2, 2), QColor(colors["signal"]))
                pixmap = QPixmap(64, 64)
                pixmap.fill(QColor("#FF0000"))
                brand = EndfieldNavBrand(QIcon(pixmap), "v1.1.25", host)
                brand.setCompacted(False)
                image = brand.grab().toImage()
                self.assertEqual(image.pixelColor(6 + 17, 32), QColor("#FF0000"))
                self.assertNotEqual(image.pixelColor(6 + 33, 15 + 33), QColor("#FF0000"))
                brand.setCompacted(True)
                self.assertEqual(brand.width(), 40)
                self.assertEqual(brand.grab().toImage().pixelColor(20, 32), QColor("#FF0000"))
                host.deleteLater()
        finally:
            qconfig.set(qconfig.themeMode, saved, save=False)

    def test_tags_split_key_value_and_buttons_wipe_signal_on_hover(self):
        from PySide6.QtCore import QPointF
        from PySide6.QtGui import QEnterEvent

        from src.gui.EndfieldPrimitives import WIPE_MS, EndfieldActionButton, EndfieldTag
        from src.gui.EndfieldTheme import palette

        saved = qconfig.theme
        try:
            for theme in (Theme.LIGHT, Theme.DARK):
                qconfig.set(qconfig.themeMode, theme, save=False)
                colors = palette(theme == Theme.DARK)
                self.assertEqual(EndfieldTag("一键存放: ON")._parts, ("一键存放", "ON"))
                plate = EndfieldTag("01", ink=True)
                image = plate.grab().toImage()
                self.assertEqual(image.pixelColor(1, 1), QColor(colors["tag_bg"]))
                self.assertNotEqual(image.pixelColor(plate.width() - 1, plate.height() - 1), QColor(colors["tag_bg"]))
                button = EndfieldActionButton(None, "配置")
                button.resize(80, 28)
                button.show()
                self.assertEqual(button.focusPolicy(), Qt.TabFocus)
                self.assertEqual(button.grab().toImage().pixelColor(10, 10), QColor(colors["chip"]))
                button.enterEvent(QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
                button._wipe_ani.setCurrentTime(WIPE_MS)
                self.assertEqual(button.grab().toImage().pixelColor(10, 10), QColor(colors["signal"]))
                button.leaveEvent(QEvent(QEvent.Leave))
                button._wipe_ani.setCurrentTime(WIPE_MS)
                self.assertEqual(button.grab().toImage().pixelColor(10, 10), QColor(colors["chip"]))
                button.close()
                button.deleteLater()
                # 信号按钮反过来：平时黄底，悬停时墨色划入
                signal = EndfieldActionButton(None, "开始一条龙", signal=True)
                signal.resize(132, 36)
                signal.show()
                self.assertEqual(signal.grab().toImage().pixelColor(10, 10), QColor(colors["signal"]))
                signal.enterEvent(QEnterEvent(QPointF(5, 5), QPointF(5, 5), QPointF(5, 5)))
                signal._wipe_ani.setCurrentTime(WIPE_MS)
                self.assertEqual(signal.grab().toImage().pixelColor(10, 10), QColor(colors["on_signal"]))
                signal.close()
                signal.deleteLater()
        finally:
            qconfig.set(qconfig.themeMode, saved, save=False)

    def test_selector_lists_fit_their_rows_up_to_six(self):
        from qfluentwidgets import ListWidget

        from src.gui.EndfieldWindowLayout import fit_list_rows

        view = ListWidget()
        view.addItem("PC 版 · Endfield.exe")
        fit_list_rows(view)
        row = view.sizeHintForRow(0)
        self.assertGreaterEqual(row, 40)
        two_rows = view.height()
        self.assertGreaterEqual(two_rows, 2 * row)
        view.addItems(["WGC", "BitBlt_RenderFull"])
        self.assertEqual(view.height(), two_rows + row)
        view.addItems([str(index) for index in range(10)])
        self.assertEqual(view.height(), two_rows + 4 * row)
        view.deleteLater()

    def test_line_edit_retains_error_color_over_normal_focus_color(self):
        from qfluentwidgets import LineEdit
        from qfluentwidgets.common.color import FluentSystemColor

        from src.gui.EndfieldTheme import LIGHT

        saved = qconfig.theme
        try:
            qconfig.set(qconfig.themeMode, Theme.LIGHT, save=False)
            edit = LineEdit()
            self.assertEqual(edit.focusedBorderColor(), QColor(LIGHT["accent"]))
            edit.setError(True)
            self.assertEqual(edit.focusedBorderColor(), FluentSystemColor.CRITICAL_FOREGROUND.color())
        finally:
            qconfig.set(qconfig.themeMode, saved, save=False)


class PaletteContrastTest(unittest.TestCase):
    def test_text_action_edges_and_statuses_keep_readable_contrast(self):
        from src.gui.EndfieldTheme import palette

        def contrast(first, second):
            def luminance(value):
                rgb = (int(value[i : i + 2], 16) / 255 for i in (1, 3, 5))
                channels = [v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4 for v in rgb]
                return sum(v * w for v, w in zip(channels, (0.2126, 0.7152, 0.0722), strict=True))

            values = sorted((luminance(first), luminance(second)))
            return (values[1] + 0.05) / (values[0] + 0.05)

        for dark in (False, True):
            c = palette(dark)
            for foreground in ("text", "muted"):
                for background in ("canvas", "panel", "input", "hover", "chip", "row_hover", "navigation"):
                    with self.subTest(dark=dark, fg=foreground, bg=background):
                        self.assertGreaterEqual(contrast(c[foreground], c[background]), 4.5)
            for foreground, background in (
                ("on_accent", "accent"),
                ("on_go", "go"),
                ("tag_fg", "tag_bg"),
                ("on_signal", "signal"),
                ("on_signal", "primary_hover"),
                ("on_signal", "primary_pressed"),
            ):
                with self.subTest(dark=dark, fg=foreground, bg=background):
                    self.assertGreaterEqual(contrast(c[foreground], c[background]), 4.5)
            for background in ("panel", "input"):
                self.assertGreaterEqual(contrast(c["border_hover"], c[background]), 3)


class WindowRecoveryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = test_application()

    def test_reset_fits_and_centers_on_the_current_screen(self):
        from src.gui.EndfieldWindowLayout import default_window_rect, reset_window_size

        for screen in (QRect(1920, 40, 2560, 1400), QRect(-1280, 0, 1280, 720)):
            target = default_window_rect({}, screen)
            self.assertTrue(screen.contains(target))
            self.assertLessEqual((target.center() - screen.center()).manhattanLength(), 1)
        window = QWidget()
        window.resize(1700, 950)
        window.showMaximized()
        self.app.processEvents()
        reset_window_size(window, {})
        self.app.processEvents()
        self.assertFalse(window.isMaximized())
        expected = default_window_rect({}, window.screen().availableGeometry())
        self.assertEqual(window.geometry(), expected)
        window.close()
        window.deleteLater()

    def test_title_bar_button_restores_the_default_size(self):
        from qfluentwidgets import FluentWindow

        from src.gui.EndfieldWindowLayout import default_window_rect, install_window_size_button

        window = FluentWindow()
        install_window_size_button(window)
        bar = window.titleBar
        button = window._endfield_size_button
        self.assertEqual(bar.buttonLayout.indexOf(button) + 1, bar.buttonLayout.indexOf(bar.minBtn))
        self.assertEqual(button.toolTip(), "恢复默认大小")
        self.assertEqual(button.size(), bar.minBtn.size())
        window.resize(700, 500)
        window.show()
        self.app.processEvents()
        # 按钮在标题栏右侧，左侧仍可拖动窗口
        self.assertGreater(button.mapTo(bar, QPoint()).x(), bar.width() // 2)
        self.assertFalse(bar._isDragRegion(button.mapTo(bar, QPoint(4, 4))))
        with patch.object(og, "config", {}):
            button.click()
        self.app.processEvents()
        self.assertEqual(window.geometry(), default_window_rect({}, window.screen().availableGeometry()))
        window.close()
        window.deleteLater()

    def test_capture_page_reflows_without_hiding_the_right_edge(self):
        from ok.ui.qt.widget.Card import Card
        from ok.ui.qt.widget.Tab import Tab
        from qfluentwidgets import PushButton

        from src.gui.EndfieldWindowLayout import wrap_capture_controls
        from src.patches.endfield_theme_patch import generate_endfield_qss

        page = Tab()
        page.selector_widget = QWidget()
        selectors = QHBoxLayout(page.selector_widget)
        for text in ("选择窗口", "截图方式", "选择交互方式"):
            selectors.addWidget(Card(text, QWidget(), stretch=1))
        page.add_widget(page.selector_widget, 1)
        page.debug_widget = QWidget()
        page.debug_layout = QHBoxLayout(page.debug_widget)
        buttons = [
            PushButton(text)
            for text in (
                "导出日志",
                "上传日志",
                "安装目录",
                "截图目录",
                "日志目录",
                "查看日志",
                "OCR",
                "导出配置",
                "导入配置",
            )
        ]
        page.overlay_switch = SwitchButton()
        page.overlay_switch.setOffText("禁用标记框")
        page.overlay_switch.setOnText("启用标记框")
        for button in buttons[:7]:
            button.setMinimumWidth(110)
            page.debug_layout.addWidget(button)
        page.debug_layout.addWidget(page.overlay_switch)
        for button in buttons[7:]:
            button.setMinimumWidth(110)
            page.debug_layout.addWidget(button)
        panel = page.add_card("开发工具", page.debug_widget)
        wrap_capture_controls(page)
        controls = [page.debug_layout.itemAt(index).widget() for index in range(page.debug_layout.count())]
        self.assertEqual(controls, buttons)
        # 开关离开按钮流，排在标题之后、靠右
        self.assertGreater(
            panel.title_layout.indexOf(page.overlay_switch), panel.title_layout.indexOf(panel.titleLabel)
        )
        # 首次显示前先定宽，否则 offscreen 平台会把第一次 resize 退回到 sizeHint
        page.resize(1000, 850)
        page.show()
        for dark in (False, True):
            page.setStyleSheet(generate_endfield_qss(dark))
            for width in (1000, 1500, 1000, 950):
                page.hide()
                page.resize(width, 850)
                self.app.processEvents()
                page.show()
                for _ in range(12):
                    self.app.processEvents()
                self.assertEqual(page.width(), width)
                self.assertLessEqual(page.view.width(), page.viewport().width())
                row_count = len({button.y() for button in buttons})
                self.assertGreater(row_count, 1 if width == 1000 else 0)
                for button in buttons:
                    self.assertEqual(button.height(), 28)
                    self.assertLessEqual(button.geometry().right(), button.parentWidget().width())
                    self.assertLessEqual(button.geometry().bottom(), button.parentWidget().height())
                switch = page.overlay_switch
                switch_box = QRect(switch.mapTo(panel, QPoint()), switch.size())
                self.assertTrue(panel.rect().contains(switch_box))
                self.assertLess(switch_box.bottom(), panel.card.y())
                self.assertGreater(switch_box.left(), panel.width() // 2)
        page.close()
        page.deleteLater()


if __name__ == "__main__":
    unittest.main()

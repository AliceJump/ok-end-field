import os
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ok import BaseTask, TriggerTask, og
from ok.gui.Communicate import communicate as gui_communicate
from ok.gui.settings.SettingTab import SettingTab
from ok.ui.qt.common.config import cfg
from ok.ui.qt.Communicate import communicate as qt_communicate
from ok.ui.qt.kit import KitWindow, NumberBox
from ok.ui.qt.kit import qss as kit_qss
from ok.ui.qt.kit.theme import Backdrop
from ok.ui.qt.kit.theme import theme as kit_theme
from ok.ui.qt.MainWindow import MainWindow
from ok.ui.qt.shell import diagnostics
from ok.ui.qt.shell.connection import ConnectionPopover
from ok.ui.qt.shell.log_page import LogPage
from ok.ui.qt.tasks import config_editors
from ok.ui.qt.tasks.tasks_page import TaskDetail
from ok.util.handler import ExitEvent
from PySide6.QtCore import QEvent, QPointF
from PySide6.QtGui import QEnterEvent, QIcon
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import Theme, qconfig

import src.patches.startup_patches as startup_patches
from src.core.dynamic_config_keys import DYNAMIC_DROPDOWN_KEYS
from src.gui.ConditionalRotationPanel import ConditionalRotationPanel
from src.gui.EndfieldNavigation import EndfieldNavBrand
from src.gui.EndfieldPluginWorkspaceTab import EndfieldPluginWorkspaceTab
from src.gui.EndfieldRunDock import EndfieldRunDock
from src.gui.EndfieldWindowLayout import install_window_size_button
from src.gui.EndfieldWorkspaceTab import EndfieldWorkspaceTab
from src.patches import log_upload_patch

_DYN_KEY = sorted(DYNAMIC_DROPDOWN_KEYS)[0]


def setUpModule():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    startup_patches.install_startup_patches()


class _SampleDailyTask(BaseTask):
    def __init__(self, executor=None, app=None):
        super().__init__(executor or MagicMock(), app or MagicMock())
        self.name = "每日收菜测试"
        self.description = "测试日常矩阵与抽屉绑定"
        self.group_name = "日常"
        self.default_config.update(
            {
                "启用收菜": True,
                "目标精度": 0.8888,
                "级联路线": "枢纽区/首墩",
                "危险清理": False,
                "条件排轴": [],
                _DYN_KEY: "acc_alpha",
            }
        )
        self.config_type.update(
            {
                "级联路线": {
                    "type": "cascade_drop_down",
                    "options": {"枢纽区": ["首墩", "矿脉源区"], "武陵": ["武陵城"]},
                },
                "危险清理": {"type": "danger_switch"},
                "条件排轴": {"type": "cond_sequence_editor"},
                _DYN_KEY: {"type": "drop_down", "options": ["acc_alpha", "acc_beta"]},
            }
        )
        self.after_init()


class _SampleCombatTask(BaseTask):
    def __init__(self, executor=None, app=None):
        super().__init__(executor or MagicMock(), app or MagicMock())
        self.name = "自动战斗测试"
        self.description = "测试战斗工作区"
        self.group_name = "战斗"
        self.default_config.update({"自动释放": True})
        self.after_init()


class _SampleTriggerTask(TriggerTask):
    def __init__(self, executor=None, app=None):
        super().__init__(executor or MagicMock(), app or MagicMock())
        self.name = "自动对话触发"
        self.description = "测试自动化触发页"
        self.default_config.update({"间隔秒数": 1.25})
        self.after_init()


class TestOkScript3SkinAdaptation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        cls.app = QApplication.instance() or QApplication([])
        startup_patches.install_startup_patches()

    def setUp(self):
        self._saved_theme = cfg.get(cfg.themeMode)
        self._saved_lang = cfg.get(cfg.language)
        self._saved_og = {
            k: getattr(og, k, None)
            for k in ("config", "executor", "device_manager", "handler", "app", "my_app", "ok", "task_manager")
        }

    def tearDown(self):
        for k, v in self._saved_og.items():
            setattr(og, k, v)
        qconfig.set(cfg.themeMode, self._saved_theme)
        qconfig.set(cfg.language, self._saved_lang)
        self.app.processEvents()

    def test_compat_bridge_and_kit_sharp_theme_sync(self):
        self.assertIs(gui_communicate, qt_communicate)
        self.assertIs(diagnostics.export_logs, log_upload_patch._export_logs)

        setting_tab = SettingTab()
        self.addCleanup(setting_tab.deleteLater)
        self.assertIs(setting_tab.page(), setting_tab)
        self.assertIs(setting_tab.languageCard.configItem, cfg.language)

        for target_theme in (Theme.DARK, Theme.LIGHT):
            qconfig.set(cfg.themeMode, target_theme)
            self.app.processEvents()
            self.assertEqual(kit_theme.backdrop(), Backdrop.NONE)
            self.assertEqual(kit_theme.is_dark(), target_theme == Theme.DARK)
            built_qss = kit_qss.build_stylesheet(kit_theme)
            self.assertIn("border-radius: 0px", built_qss)
            if target_theme == Theme.DARK:
                self.assertIn("#FFFA00", built_qss.upper())

    def test_kit_window_titlebar_reset_and_custom_editors_on_3x(self):
        win = KitWindow()
        self.addCleanup(win.deleteLater)
        win.resize(1280, 800)
        install_window_size_button(win)
        win.show()
        self.app.processEvents()
        reset_btn = win.title_bar.findChild(QWidget, "windowSizeResetButton")
        self.assertIsNotNone(reset_btn)
        self.assertTrue(reset_btn.isVisible())

        from ok.ui.qt.tasks.LabelAndTextEdit import LabelAndTextEdit
        from ok.util.config import Config

        tmp_cfg_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_cfg_dir.cleanup)
        txt_cfg = Config("test_plain_text_edit", {"markup": "<b>raw</b>\nline2"}, folder=tmp_cfg_dir.name)
        txt_ed = LabelAndTextEdit({}, txt_cfg, "markup")
        self.addCleanup(txt_ed.deleteLater)
        self.assertEqual(txt_ed.text_edit.toPlainText(), "<b>raw</b>\nline2")

        task = _SampleDailyTask()
        tr_spy = MagicMock(side_effect=lambda text: f"TR:{text}")
        from ok.core.start_controller import StartController

        sc = object.__new__(StartController)
        sc._add_pending(task)
        self.assertTrue(sc.is_task_pending(task))
        mock_app = SimpleNamespace(tr=tr_spy, start_controller=sc)
        og.app = mock_app
        og.my_app = mock_app
        ws_stop = EndfieldWorkspaceTab(
            "DAILY",
            "日常一条龙",
            [("测试", None, QWidget())],
            primary_action=("开始一条龙", lambda: None),
            run_task=lambda: task,
        )
        self.addCleanup(ws_stop.deleteLater)
        ws_stop.stop_run()
        self.assertFalse(sc.is_task_pending(task))

        cascade_ed = config_editors.config_editor(
            task.config_type, task.config_description, task.config, "级联路线", task.config["级联路线"], task
        )
        self.addCleanup(cascade_ed.deleteLater)
        self.assertEqual(type(cascade_ed).__name__, "_CascadeEditor")

        cond_ed = config_editors.config_editor(
            task.config_type, task.config_description, task.config, "条件排轴", task.config["条件排轴"], task
        )
        self.addCleanup(cond_ed.deleteLater)
        self.assertIsNotNone(cond_ed.findChild(ConditionalRotationPanel))

        danger_ed = config_editors.config_editor(
            task.config_type, task.config_description, task.config, "危险清理", task.config["危险清理"], task
        )
        self.addCleanup(danger_ed.deleteLater)
        self.assertIsNotNone(danger_ed)

        float_ed = config_editors.config_editor(
            task.config_type, task.config_description, task.config, "目标精度", task.config["目标精度"], task
        )
        self.addCleanup(float_ed.deleteLater)
        self.assertAlmostEqual(float(float_ed.findChild(NumberBox).value()), 0.8888, places=4)

        tr_spy.reset_mock()
        dyn_ed = config_editors.config_editor(
            task.config_type, task.config_description, task.config, _DYN_KEY, task.config[_DYN_KEY], task
        )
        self.addCleanup(dyn_ed.deleteLater)
        translated_args = [call.args[0] for call in tr_spy.call_args_list if call.args]
        self.assertNotIn("acc_alpha", translated_args)
        self.assertNotIn("acc_beta", translated_args)

        detail = TaskDetail()
        self.addCleanup(detail.deleteLater)
        detail.show_task(task, False)
        self.app.processEvents()
        self.assertIsNotNone(detail.form)
        self.assertTrue(all(w.isEnabled() for w in detail.form.config_widgets))

        task.running = True
        task.enable()
        detail.refresh()
        self.app.processEvents()
        self.assertTrue(all(not w.isEnabled() for w in detail.form.config_widgets))
        self.assertFalse(detail.reset_button.isEnabled())

        task.running = False
        task.disable()
        detail.refresh()
        self.app.processEvents()
        self.assertTrue(all(w.isEnabled() for w in detail.form.config_widgets))
        self.assertTrue(detail.reset_button.isEnabled())

    def test_connection_popover_and_log_page_expose_endfield_tools(self):
        log_page = LogPage()
        self.addCleanup(log_page.deleteLater)
        self.assertTrue(hasattr(log_page, "upload_log_button"))
        self.assertIsNotNone(log_page.upload_log_button)

        host = QWidget()
        self.addCleanup(host.deleteLater)
        popover = ConnectionPopover(host)
        self.addCleanup(popover.deleteLater)
        for attr in ("upload_log_button", "export_config_button", "import_config_button"):
            self.assertTrue(hasattr(popover, attr), f"ConnectionPopover missing {attr}")
            self.assertIsNotNone(getattr(popover, attr))

    def test_kit_buttons_switches_and_notification_page_follow_endfield_skin(self):
        from ok.ui.qt.kit.buttons import Button
        from ok.ui.qt.kit.switch import Switch
        from ok.ui.qt.settings.GlobalConfigTab import GlobalConfigTab as EndfieldNotificationTab
        from ok.ui.qt.widget.Tab import Tab
        from ok.util.GlobalConfig import GlobalConfig, notification_options
        from PySide6.QtCore import QSignalBlocker
        from qfluentwidgets import SwitchButton

        from src.gui.EndfieldEntryCards import EndfieldEntryNumbering

        # 1. kit.Button: 45-degree bottom-right cut corner, readable contrast & yellow wipe
        primary_btn = Button("启动游戏", "power", "primary", hint="F9")
        shot_btn = Button("截图", "camera", "secondary", "small")
        num_box = NumberBox(5, 0, 10)
        for widget in (primary_btn, shot_btn, num_box):
            self.addCleanup(widget.deleteLater)
            widget.resize(widget.sizeHint())
            widget.show()

        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QImage

        def render_transparent(w: QWidget) -> QImage:
            img = QImage(w.size(), QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            w.render(img, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
            return img

        for target_theme in (Theme.LIGHT, Theme.DARK):
            qconfig.set(cfg.themeMode, target_theme)
            self.app.processEvents()
            img_primary = render_transparent(primary_btn)
            # Cut corner leaves bottom-right pixel transparent while body is opaque
            self.assertEqual(img_primary.pixelColor(primary_btn.width() - 1, primary_btn.height() - 1).alpha(), 0)
            expected_base = "#ECECEB" if target_theme == Theme.DARK else "#161616"
            self.assertEqual(img_primary.pixelColor(4, 4).name().upper(), expected_base)

            img_shot = render_transparent(shot_btn)
            self.assertEqual(img_shot.pixelColor(shot_btn.width() - 1, shot_btn.height() - 1).alpha(), 0)

            # Hover wipe fills button with #FFFA00 signal yellow
            primary_btn._ef_wipe = 1.0
            primary_btn.update()
            self.app.processEvents()
            hover_img = render_transparent(primary_btn)
            self.assertEqual(hover_img.pixelColor(4, 4).name().upper(), "#FFFA00")
            self.assertEqual(hover_img.pixelColor(primary_btn.width() - 1, primary_btn.height() - 1).alpha(), 0)
            primary_btn._ef_wipe = 0.0
            primary_btn.update()

            # NumberBox steppers stay rectangular (opaque bottom-right pixel on hover)
            minus_btn = num_box.minus_button
            self.assertGreaterEqual(minus_btn.width(), 30)

        # 2. kit.Switch & qfluent SwitchButton: sharp 0px Endfield signal-yellow track + #161616 square knob
        sw = Switch(checked=True)
        self.addCleanup(sw.deleteLater)
        sw.resize(sw.sizeHint())
        sw.show()
        self.app.processEvents()
        sw_img = sw.grab().toImage()
        # Sharp top-left corner (0, 0) is painted opaque #FFFA00 (not rounded transparent)
        self.assertEqual(sw_img.pixelColor(0, 0).alpha(), 255)
        self.assertEqual(sw_img.pixelColor(6, sw.height() // 2).name().upper(), "#FFFA00")
        self.assertEqual(sw_img.pixelColor(sw.width() - 8, sw.height() // 2).name().upper(), "#161616")

        fluent_sw = SwitchButton()
        self.addCleanup(fluent_sw.deleteLater)
        with QSignalBlocker(fluent_sw):
            fluent_sw.setChecked(True)
        fluent_sw.show()
        self.app.processEvents()
        f_img = fluent_sw.indicator.grab().toImage()
        self.assertEqual(f_img.pixelColor(4, fluent_sw.indicator.height() // 2).name().upper(), "#FFFA00")
        self.assertEqual(
            f_img.pixelColor(fluent_sw.indicator.width() - 8, fluent_sw.indicator.height() // 2).name().upper(),
            "#161616",
        )

        # 3. 01 · SYSTEM -> 通知 (EndfieldNotificationTab): Tab layout + 01..10 numbered cards + two-way switch sync
        gcfg = GlobalConfig([notification_options])
        notif_cfg = gcfg.get_config(notification_options)
        notif_tab = EndfieldNotificationTab(notif_cfg, notification_options)
        ws = EndfieldWorkspaceTab("ENVIRONMENT", "系统与环境", [("通知", None, notif_tab)])
        self.addCleanup(ws.deleteLater)
        ws.resize(1280, 820)
        ws.show()
        numbering = getattr(notif_tab, "_endfield_numbering", None)
        self.assertIsInstance(numbering, EndfieldEntryNumbering)
        numbering.refresh()
        self.app.processEvents()

        self.assertIsInstance(notif_tab, Tab)
        margins = notif_tab.vBoxLayout.contentsMargins()
        self.assertEqual((margins.left(), margins.top(), margins.right(), margins.bottom()), (16, 16, 16, 16))
        self.assertEqual(len(notif_tab.config_groups), 10)
        indices = [card._endfield_entry_index.text() for card in notif_tab.config_groups]
        self.assertEqual(indices, [f"{i:02d}" for i in range(1, 11)])

        bark_card = next(c for c in notif_tab.config_groups if getattr(c, "_toggle_key", None) == "Bark Notification")
        self.assertFalse(bool(notif_cfg["Bark Notification"]))
        bark_card.enable_switch.setChecked(True)
        self.app.processEvents()
        self.assertTrue(bool(notif_cfg["Bark Notification"]))
        self.assertTrue(bark_card.config_widget_by_key["Bark Notification"].switch_button.isChecked())
        notif_tab.reset_clicked()
        self.app.processEvents()
        self.assertFalse(bark_card.enable_switch.isChecked())

    def test_plugin_workspace_imported_tabs_lifecycle(self):
        from ok.ui.qt.plugins.imported_tabs import Icon

        overview = QWidget()
        overview.setObjectName("pluginOverviewTab")
        ws = EndfieldPluginWorkspaceTab("PLUGINS", "插件", [("插件总览", None, overview)])
        self.addCleanup(ws.deleteLater)
        ws.resize(1080, 720)
        ws.show()
        self.app.processEvents()

        plugin_a = QWidget()
        plugin_a.setObjectName("imported_plugin_alpha")
        plugin_b = QWidget()
        plugin_b.setObjectName("imported_plugin_beta")

        ws.add_page(plugin_a, Icon.APPLICATION, "插件 Alpha", "run")
        ws.add_page(plugin_b, title="插件 Beta", icon="grid")
        self.app.processEvents()
        self.assertEqual(len(ws.child_tabs), 3)
        self.assertEqual([b.text() for b in ws.tab_bar.buttons], ["插件总览", "插件 Alpha", "插件 Beta"])

        ws.switch_to_child(plugin_a)
        self.app.processEvents()
        self.assertTrue(ws.has_child(plugin_a))

        ws.remove_page(plugin_a)
        self.app.processEvents()
        self.assertEqual(len(ws.child_tabs), 2)
        self.assertFalse(ws.has_child(plugin_a))
        self.assertTrue(ws.has_child(plugin_b))

    def test_real_main_window_endfield_skin_and_offscreen_render(self):
        exit_event = ExitEvent()
        self.addCleanup(exit_event.set)
        daily = _SampleDailyTask()
        combat = _SampleCombatTask()
        trig = _SampleTriggerTask()

        basic_cfg = {
            "Start/Stop": "F9",
            "Auto Start Game When App Starts": False,
            "Kill Launcher After Start": False,
            "Minimize Window to System Tray when Closing": False,
        }
        global_cfg = MagicMock()
        global_cfg.get_config.return_value = basic_cfg
        global_cfg.get_all_visible_configs.return_value = []

        device_mgr = MagicMock()
        device_mgr.config = {"capture": "windows", "selected_hwnd": 0}
        device_mgr.windows_capture_config = {"capture_method": []}
        device_mgr.get_preferred_device.return_value = None
        device_mgr.devices = []
        device_mgr.child_session_config = None

        executor = MagicMock()
        executor.onetime_tasks = [daily, combat]
        executor.trigger_tasks = [trig]
        executor.global_config = global_cfg
        executor.basic_options = basic_cfg
        executor.paused = True
        executor.connected = MagicMock(return_value=False)
        executor.current_task = None
        executor.active_trigger_task_count.return_value = 0

        app_cfg = {
            "gui_title": "ok-ef",
            "version": "v3.0.18-test",
            "debug": True,
            "plugin": False,
            "locale": "zh_CN",
            "links": {"default": {"github": "https://github.com/AliceJump/ok-end-field"}},
            "about": "Endfield Tactical UI",
            "global_configs": [],
        }
        ok_cfg = {
            "window_width": 0,
            "window_height": 0,
            "window_x": 0,
            "window_y": 0,
            "window_maximized": False,
            "navigation_expanded": True,
        }
        app_stub = SimpleNamespace(
            app=self.app,
            tr=lambda s: s,
            about="Endfield Tactical UI",
            updater=None,
            start_controller=MagicMock(starting=False),
            exit_event=exit_event,
            quit=MagicMock(),
        )
        og.config = app_cfg
        og.executor = executor
        og.device_manager = device_mgr
        og.handler = MagicMock()
        og.app = app_stub
        og.my_app = app_stub
        og.task_manager = SimpleNamespace(has_custom=False, imported_scripts={}, task_errors={})
        og.ok = SimpleNamespace(
            args={},
            start_runtime=MagicMock(),
            take_deferred_mcp_start=MagicMock(return_value=False),
            quit=MagicMock(),
        )

        shortcut_patcher = patch("ok.ui.qt.MainWindow.create_app_shortcut")
        update_patcher = patch.object(MainWindow, "_startup_update_check")
        shortcut_patcher.start()
        update_patcher.start()
        self.addCleanup(shortcut_patcher.stop)
        self.addCleanup(update_patcher.stop)

        win = MainWindow(
            app_stub,
            app_cfg,
            ok_cfg,
            QIcon(),
            "ok-ef",
            "v3.0.18-test",
            debug=True,
            about="Endfield Tactical UI",
            exit_event=exit_event,
            global_config=global_cfg,
            executor=executor,
            handler=og.handler,
        )
        win.resize(1360, 860)
        win.show()
        self.app.processEvents()

        self.assertTrue(win.acceptDrops())
        reset_btn = win.title_bar.findChild(QWidget, "windowSizeResetButton")
        self.assertIsNotNone(reset_btn)
        self.assertTrue(reset_btn.isVisible())
        workspaces = win.findChildren(EndfieldWorkspaceTab)
        self.assertGreaterEqual(len(workspaces), 4)
        brand = win.navigation.findChild(EndfieldNavBrand)
        self.assertIsNotNone(brand)
        self.assertIsNotNone(win.navigation.findChild(EndfieldRunDock))

        # Event-bus navigation & sidebar update badge
        qt_communicate.tab.emit("trigger")
        self.app.processEvents()
        self.assertEqual(win.current_page().category_code, "COMBAT")
        qt_communicate.tab.emit("onetime")
        self.app.processEvents()
        self.assertEqual(win.current_page().category_code, "DAILY")
        qt_communicate.tab.emit("diagnosis")
        self.app.processEvents()
        self.assertEqual(win.current_page().category_code, "DEVELOPER")

        env_ws = next(ws for ws in workspaces if ws.category_code == "ENVIRONMENT")
        win._set_about_update_available(True)
        self.assertTrue(win.navigation.item(env_ws.objectName())._endfield_badge)
        win._set_about_update_available(False)
        self.assertFalse(win.navigation.item(env_ws.objectName())._endfield_badge)

        # Narrow 600x723 auto-collapses sidebar to 48px without clobbering saved preference;
        # widening to 1440x900 auto-restores expanded sidebar & reflows AboutTab to 2 columns.
        win.resize(600, 723)
        self.app.processEvents()
        self.assertTrue(win.navigation.is_compact())
        self.assertEqual(win.navigation.width(), 48)
        self.assertTrue(win.ok_config["navigation_expanded"])

        win.navigate_tab("about")
        self.app.processEvents()
        self.assertEqual(getattr(win.about_tab, "_endfield_project_columns", None), 1)

        win.resize(1440, 900)
        self.app.processEvents()
        self.assertFalse(win.navigation.is_compact())
        self.assertEqual(brand.width(), 196)
        self.assertEqual(getattr(win.about_tab, "_endfield_project_columns", None), 2)

        win.navigation.set_compact(True, animate=False)
        self.app.processEvents()
        self.assertEqual(brand.width(), 40)
        win.navigation.set_compact(False, animate=False)
        self.app.processEvents()
        self.assertEqual(brand.width(), 196)

        # AUTO theme mode on dark OS -> light OS
        from ok.ui.qt.kit.theme import Theme as KitTheme

        qconfig.set(cfg.themeMode, Theme.LIGHT, save=False)
        self.app.processEvents()
        with patch("qfluentwidgets.common.config.darkdetect.theme", return_value="Dark"):
            cfg.set_theme_mode("auto")
            self.app.processEvents()
            self.assertEqual(kit_theme.mode, KitTheme.AUTO)
            self.assertTrue(kit_theme.is_dark())
            self.assertIn("DARK", win.styleSheet()[:200])
        with patch("qfluentwidgets.common.config.darkdetect.theme", return_value="Light"):
            win._sync_kit_theme()
            self.app.processEvents()
            self.assertEqual(kit_theme.mode, KitTheme.AUTO)
            self.assertFalse(kit_theme.is_dark())
            self.assertIn("LIGHT", win.styleSheet()[:200])

        self.assertTrue(win.show_task(daily))
        win.navigate_tab("log")
        win.navigate_tab("about")
        self.app.processEvents()

        for theme_mode in (Theme.LIGHT, Theme.DARK):
            qconfig.set(cfg.themeMode, theme_mode)
            self.app.processEvents()
            pix = win.grab()
            self.assertFalse(pix.isNull())
            self.assertGreater(pix.width(), 1000)
            self.assertGreater(pix.height(), 600)

        nav_items = [w for w in win.navigation.findChildren(QWidget) if w.height() >= 40]
        if nav_items:
            ev = QEnterEvent(QPointF(8, 8), QPointF(8, 8), QPointF(8, 8))
            QApplication.sendEvent(nav_items[0], ev)
            QApplication.sendEvent(nav_items[0], QEvent(QEvent.Type.Leave))
            self.app.processEvents()

        exit_event.set()
        win.dispose()
        win.hide()
        win.deleteLater()
        self.app.processEvents()

    def test_pre_config_patch_precedes_numpy_import(self):
        import subprocess
        import sys

        code = (
            "import os, sys; "
            "os.environ.pop('OPENBLAS_NUM_THREADS', None); "
            "from src.patches.pre_config_patch import install_pre_config_patch; "
            "assert 'numpy' not in sys.modules, 'numpy imported prematurely'; "
            "install_pre_config_patch(); "
            "assert os.environ.get('OPENBLAS_NUM_THREADS') == '1'"
        )
        subprocess.check_call([sys.executable, "-c", code])


if __name__ == "__main__":
    unittest.main()

import os
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from ok import BaseTask, ConfigOption, TriggerTask, og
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
from ok.util.config import Config
from ok.util.handler import ExitEvent
from PySide6.QtCore import QAbstractAnimation, QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QEnterEvent, QFocusEvent, QIcon, QImage
from PySide6.QtWidgets import QApplication, QWidget
from qfluentwidgets import Theme, qconfig, setTheme
from shiboken6 import isValid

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
        self._tmp_cfg_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp_cfg_dir.cleanup)
        self._cfg_folder_patch = patch.object(Config, "config_folder", self._tmp_cfg_dir.name)
        self._cfg_folder_patch.start()
        self.addCleanup(self._cfg_folder_patch.stop)
        self._orig_ui_cfg_path = cfg.path
        cfg.path = os.path.join(self._tmp_cfg_dir.name, "ui_config.json")
        self.addCleanup(lambda: setattr(cfg, "path", self._orig_ui_cfg_path))
        self._orig_qconfig_file = qconfig.file
        qconfig.file = Path(self._tmp_cfg_dir.name) / "qfluent_config.json"
        self.addCleanup(lambda: setattr(qconfig, "file", self._orig_qconfig_file))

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
            self.assertIn("QWidget#scrollContents", built_qss)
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

        from ok.ui.qt.tasks.LabelAndMultiSelection import LabelAndMultiSelection
        from ok.ui.qt.tasks.LabelAndTextEdit import LabelAndTextEdit

        txt_cfg = Config("test_plain_text_edit", {"markup": "<b>raw</b>\nline2"}, folder=self._tmp_cfg_dir.name)
        txt_ed = LabelAndTextEdit({}, txt_cfg, "markup")
        self.addCleanup(txt_ed.deleteLater)
        self.assertEqual(txt_ed.text_edit.toPlainText(), "<b>raw</b>\nline2")

        multi_cfg = Config("test_two_opt_multi", {"choices": ["A"]}, folder=self._tmp_cfg_dir.name)
        multi_ed = LabelAndMultiSelection({}, ["A", "B"], multi_cfg, "choices")
        self.addCleanup(multi_ed.deleteLater)
        self.assertEqual(len(multi_ed.check_boxes), 2)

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

    def test_float_editors_only_write_on_user_changes(self):
        from ok.ui.qt.tasks.LabelAndDoubleSpinBox import LabelAndDoubleSpinBox

        for legacy in (True, False):
            with self.subTest(legacy=legacy):
                config = MagicMock()
                config.get_default.return_value = 0.0
                config.get.return_value = 123456789.25
                editor = (
                    LabelAndDoubleSpinBox({}, config, "x")
                    if legacy
                    else config_editors.config_editor({}, {}, config, "x", config.get("x"), None)
                )
                self.addCleanup(editor.deleteLater)
                spin = editor.spin_box if legacy else editor.spin_box.spin_box
                self.assertEqual(spin.value(), 123456789.25)
                config.get.return_value = -1.123456789
                editor.update_value()
                self.assertEqual(spin.value(), -1.123457)
                config.__setitem__.assert_not_called()
                spin.stepUp()
                config.__setitem__.assert_called_once_with("x", spin.value())

    def test_kit_float_bounds_and_buttons_follow_refresh(self):
        config = MagicMock()
        config.get_default.return_value = 0.0
        config.get.return_value = 9.0
        bounds = {"min": -1.0, "max": 1.0, "step": 0.25, "decimals": 3}
        editor = config_editors.config_editor({"x": bounds}, {}, config, "x", config.get("x"), None)
        self.addCleanup(editor.deleteLater)
        box = editor.spin_box
        self.assertEqual(box.value(), 1.0)
        self.assertEqual(box.spin_box.decimals(), 3)
        self.assertFalse(box.plus_button.isEnabled())
        config.get.return_value = -9.0
        editor.update_value()
        self.assertEqual(box.value(), -1.0)
        self.assertFalse(box.minus_button.isEnabled())
        config.__setitem__.assert_not_called()
        box.plus_button.click()
        config.__setitem__.assert_called_once_with("x", -0.75)

    def test_cloud_resize_validates_page_and_size_before_saving(self):
        from src.cloud.resolution import RESOLUTIONS

        for scenario in ("normal", "replaced", "wrong_size", "closed"):
            with self.subTest(scenario=scenario):
                host = QWidget()
                self.addCleanup(host.deleteLater)
                popover = ConnectionPopover(host)
                combo = popover._cloud_resize_notifier.combo
                original = combo.currentIndex()
                target = (original + 1) % len(RESOLUTIONS)
                manager = MagicMock()
                manager.get_preferred_device.return_value = {"device": "browser"}
                page = SimpleNamespace(closed=False)
                page.is_closed = lambda: page.closed
                manager.capture_method = SimpleNamespace(page=page, _size=RESOLUTIONS[original])
                og.device_manager = manager
                with (
                    patch.object(popover, "_refresh_device_state"),
                    patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True),
                    patch("src.patches.cloud_resolution_patch.resize_cloud_browser", return_value=True),
                    patch("PySide6.QtWidgets.QMessageBox.warning") as warning,
                    patch("src.patches.cloud_resolution_patch.apply_cloud_resolution", return_value=None) as save,
                ):
                    combo.setCurrentIndex(target)
                    combo.activated.emit(target)
                    worker = threading.Thread(target=manager.handler.post.call_args.args[0])
                    worker.start()
                    worker.join()
                    manager.capture_method = SimpleNamespace(
                        page=SimpleNamespace(is_closed=lambda: False) if scenario == "replaced" else page,
                        _size=RESOLUTIONS[original] if scenario == "wrong_size" else RESOLUTIONS[target],
                    )
                    page.closed = scenario == "closed"
                    self.app.processEvents()
                    if scenario == "normal":
                        self.assertEqual(combo.currentIndex(), target)
                        save.assert_called_once()
                        warning.assert_not_called()
                    else:
                        self.assertEqual(combo.currentIndex(), original)
                        save.assert_not_called()
                        warning.assert_called_once()

    def test_cloud_resize_retries_current_size_when_viewport_unknown(self):
        from src.cloud.resolution import RESOLUTIONS

        host = QWidget()
        self.addCleanup(host.deleteLater)
        manager = MagicMock()
        manager.get_preferred_device.return_value = {"device": "browser"}
        page = SimpleNamespace(is_closed=lambda: False)
        og.device_manager = manager
        with (
            patch.object(ConnectionPopover, "_refresh_device_state"),
            patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True),
            patch("src.patches.cloud_resolution_patch.resize_cloud_browser", return_value=True) as resize,
            patch("src.patches.cloud_resolution_patch.apply_cloud_resolution", return_value=None),
        ):
            popover = ConnectionPopover(host)
            combo = popover._cloud_resize_notifier.combo
            size = RESOLUTIONS[combo.currentIndex()]
            manager.capture_method = SimpleNamespace(page=page, _size=size, _ef_viewport_unknown_page=page)
            combo.activated.emit(combo.currentIndex())
            manager.handler.post.assert_called_once()
            manager.handler.post.call_args.args[0]()
            self.app.processEvents()
            resize.assert_called_once_with(manager, size, expected_page=page)

    def test_cloud_resize_failure_restores_applied_size_after_save_failure(self):
        from src.cloud.resolution import RESOLUTIONS
        from src.config import config

        host = QWidget()
        self.addCleanup(host.deleteLater)
        manager = MagicMock()
        manager.get_preferred_device.return_value = {"device": "browser"}
        page = SimpleNamespace(is_closed=lambda: False)
        manager.capture_method = SimpleNamespace(page=page, _size=RESOLUTIONS[0])
        og.device_manager = manager

        def apply(saved, size, browser_config, device_manager):
            browser_config["resolution"] = size
            return OSError("disk full")

        with (
            patch.dict(config["browser"], resolution=RESOLUTIONS[0]),
            patch.object(ConnectionPopover, "_refresh_device_state"),
            patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True),
            patch(
                "src.patches.cloud_resolution_patch.resize_cloud_browser", side_effect=[True, RuntimeError("resize")]
            ),
            patch("src.patches.cloud_resolution_patch.apply_cloud_resolution", side_effect=apply),
            patch("PySide6.QtWidgets.QMessageBox.warning"),
        ):
            popover = ConnectionPopover(host)
            combo = popover._cloud_resize_notifier.combo
            combo.setCurrentIndex(1)
            combo.activated.emit(1)
            manager.capture_method._size = RESOLUTIONS[1]
            manager.handler.post.call_args.args[0]()
            self.app.processEvents()
            self.assertEqual(combo.currentIndex(), 1)

            combo.setCurrentIndex(2)
            combo.activated.emit(2)
            manager.handler.post.call_args.args[0]()
            self.app.processEvents()
            self.assertEqual(combo.currentIndex(), 1)
            recreated = ConnectionPopover(host)
            self.assertEqual(recreated._cloud_resize_notifier.combo.currentIndex(), 1)

    def test_cloud_resolution_save_failure_keeps_size_and_retries_without_resize(self):
        from src.cloud.resolution import RESOLUTIONS

        host = QWidget()
        self.addCleanup(host.deleteLater)
        popover = ConnectionPopover(host)
        combo = popover._cloud_resize_notifier.combo
        target = (combo.currentIndex() + 1) % len(RESOLUTIONS)
        manager = MagicMock()
        manager.get_preferred_device.return_value = {"device": "browser"}
        page = SimpleNamespace(is_closed=lambda: False)
        manager.capture_method = SimpleNamespace(page=page, _size=RESOLUTIONS[combo.currentIndex()])
        og.device_manager = manager
        save_results = iter((OSError("disk"), None))
        with (
            patch.object(popover, "_refresh_device_state"),
            patch("src.patches.cloud_resolution_patch.cloud_browser_open", return_value=True),
            patch("src.patches.cloud_resolution_patch.resize_cloud_browser", return_value=True) as resize,
            patch(
                "src.patches.cloud_resolution_patch.apply_cloud_resolution",
                side_effect=lambda *args: next(save_results),
            ) as save,
            patch("PySide6.QtWidgets.QMessageBox.warning") as warning,
        ):
            combo.setCurrentIndex(target)
            combo.activated.emit(target)
            worker = threading.Thread(target=manager.handler.post.call_args.args[0])
            worker.start()
            worker.join()
            manager.capture_method._size = RESOLUTIONS[target]
            self.app.processEvents()
            self.assertEqual(combo.currentIndex(), target)
            warning.assert_called_once()
            combo.activated.emit(target)
            self.assertEqual(save.call_count, 2)
            resize.assert_called_once()
            warning.assert_called_once()

    def test_log_export_keeps_gui_responsive_and_rejects_overlapping_jobs(self):
        from ok.ui.qt.kit.buttons import Button

        page = LogPage()
        self.addCleanup(page.deleteLater)
        host = QWidget()
        self.addCleanup(host.deleteLater)
        popover = ConnectionPopover(host)
        self.addCleanup(popover.deleteLater)
        second = next(b for b in popover.findChildren(Button) if b.text() == page.export_button.text())
        started = threading.Event()
        tick = threading.Event()
        archive = Path(self._tmp_cfg_dir.name) / "test-log.zip"

        def build():
            started.set()
            if not tick.wait(3):
                raise TimeoutError("GUI timer blocked during log export")
            return archive

        with (
            patch.object(log_upload_patch, "_build_logs_zip", side_effect=build) as pack,
            patch.object(log_upload_patch, "_prompt_upload_note", return_value="") as prompt,
            patch.object(log_upload_patch.subprocess, "run") as reveal,
            patch("ok.gui.util.Alert.alert_info"),
        ):
            page.export_button.click()
            self.assertTrue(started.wait(3))
            second.click()
            page.upload_log_button.click()
            QTimer.singleShot(0, tick.set)
            self.app.processEvents()
            log_upload_patch._log_worker.join(3)
            self.assertFalse(log_upload_patch._log_worker.is_alive())
            pack.assert_called_once_with()
            prompt.assert_not_called()
            reveal.assert_called_once_with(["explorer", f"/select,{archive}"])
            second.click()
            log_upload_patch._log_worker.join(3)
            self.assertEqual(pack.call_count, 2)

    def test_log_export_failure_is_reported_on_gui_thread(self):
        og.app = SimpleNamespace(tr=lambda text: text)
        errors = []
        with (
            patch.object(log_upload_patch, "_build_logs_zip", side_effect=OSError("disk full")),
            patch.object(log_upload_patch.subprocess, "run") as reveal,
            patch("ok.gui.util.Alert.alert_info"),
            patch(
                "ok.gui.util.Alert.alert_error",
                side_effect=lambda *a, **kw: errors.append((threading.get_ident(), a[0])),
            ),
        ):
            diagnostics.export_logs()
            log_upload_patch._log_worker.join(3)
            self.app.processEvents()
            self.assertEqual(errors, [(threading.get_ident(), "Export failed: disk full")])
            reveal.assert_not_called()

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
        from ok.util.GlobalConfig import (
            NTFY_NOTIFICATION_ENABLED,
            NTFY_TOKEN,
            NTFY_TOPIC_URL,
            GlobalConfig,
            notification_options,
        )
        from PySide6.QtCore import QSignalBlocker
        from qfluentwidgets import SwitchButton

        from src.gui import EndfieldControls
        from src.gui.EndfieldEntryCards import EndfieldEntryNumbering

        # 1. kit.Button: 45-degree bottom-right cut corner, split-clip wipe contrast, hint width & focus chamfer
        primary_btn = Button("■■■■■■■■■■", "power", "primary", hint="F9")
        shot_btn = Button("截图", "camera", "secondary", "small")
        hint_only_btn = Button("", "power", "primary", hint="F9")
        num_box = NumberBox(5, 0, 10)
        for widget in (primary_btn, shot_btn, hint_only_btn, num_box):
            self.addCleanup(widget.deleteLater)
            widget.resize(widget.sizeHint())
            widget.show()

        self.assertGreater(hint_only_btn.sizeHint().width(), 60)
        self.assertGreater(hint_only_btn.maximumWidth(), 60)
        hint_only_btn.set_hint("")
        self.assertEqual(hint_only_btn.width(), hint_only_btn.height())
        hint_only_btn.set_hint("F9")
        self.assertGreater(hint_only_btn.maximumWidth(), 60)

        # Updating text/hint/icon on a normal button preserves caller-assigned fixed width constraints
        fixed_btn = Button("初始标签", "power", "secondary")
        self.addCleanup(fixed_btn.deleteLater)
        fixed_btn.setFixedWidth(160)
        fixed_btn.setText("更新后的标签")
        fixed_btn.set_hint("F8")
        fixed_btn.set_icon("gear")
        self.assertEqual(fixed_btn.minimumWidth(), 160)
        self.assertEqual(fixed_btn.maximumWidth(), 160)

        def render_transparent(w: QWidget) -> QImage:
            img = QImage(w.size(), QImage.Format.Format_ARGB32_Premultiplied)
            img.fill(Qt.GlobalColor.transparent)
            w.render(img, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
            return img

        for target_theme in (Theme.LIGHT, Theme.DARK):
            primary_btn._ef_wipe_ani.stop()
            primary_btn._ef_wipe = 0.0
            primary_btn.update()
            qconfig.set(cfg.themeMode, target_theme)
            self.app.processEvents()
            primary_btn._ef_wipe_ani.stop()
            primary_btn._ef_wipe = 0.0
            img_primary = render_transparent(primary_btn)
            self.assertEqual(img_primary.pixelColor(primary_btn.width() - 1, primary_btn.height() - 1).alpha(), 0)
            expected_base = "#ECECEB" if target_theme == Theme.DARK else "#161616"
            self.assertEqual(img_primary.pixelColor(4, 4).name().upper(), expected_base)

            img_shot = render_transparent(shot_btn)
            self.assertEqual(img_shot.pixelColor(shot_btn.width() - 1, shot_btn.height() - 1).alpha(), 0)

            if target_theme == Theme.LIGHT:
                # Partial wipe (36%) keeps white foreground on unwiped black right half while left half is yellow
                primary_btn._ef_wipe = 0.36
                primary_btn.update()
                self.app.processEvents()
                mid_img = render_transparent(primary_btn)
                self.assertEqual(mid_img.pixelColor(4, 4).name().upper(), "#FFFA00")
                right_start = int(primary_btn.width() * 0.45)
                has_white_glyph = any(
                    mid_img.pixelColor(px, py).lightness() > 200
                    for px in range(right_start, primary_btn.width() - 12)
                    for py in range(6, primary_btn.height() - 6)
                )
                self.assertTrue(has_white_glyph, "Unwiped right side lost white text/badge contrast at 36% wipe")

            # Hover wipe fills button with #FFFA00 signal yellow
            primary_btn._ef_wipe = 1.0
            primary_btn.update()
            self.app.processEvents()
            hover_img = render_transparent(primary_btn)
            self.assertEqual(hover_img.pixelColor(4, 4).name().upper(), "#FFFA00")
            self.assertEqual(hover_img.pixelColor(primary_btn.width() - 1, primary_btn.height() - 1).alpha(), 0)
            primary_btn._ef_wipe = 0.0
            primary_btn.update()

            minus_btn = num_box.minus_button
            self.assertGreaterEqual(minus_btn.width(), 30)

        # Chamfered keyboard focus ring respects cut corner (does not draw across bottom-right chamfer)
        qconfig.set(cfg.themeMode, Theme.DARK)
        QApplication.sendEvent(primary_btn, QFocusEvent(QEvent.Type.FocusIn, Qt.FocusReason.TabFocusReason))
        with patch.object(primary_btn, "hasFocus", return_value=True):
            focus_img = render_transparent(primary_btn)
        # Top-left ring pixel (4, 4) is drawn in on_go (#161616), while bottom-right (w - 4, h - 4) outside the
        # 8px 45-degree chamfer remains transparent (alpha == 0) instead of being crossed by a 90-degree corner.
        self.assertLess(focus_img.pixelColor(4, 4).lightness(), 80)
        self.assertEqual(focus_img.pixelColor(primary_btn.width() - 4, primary_btn.height() - 4).alpha(), 0)

        # 150% fractional DPI (DPR=1.5): wipe split snaps to exact physical pixel column with zero AA seam
        qconfig.set(cfg.themeMode, Theme.LIGHT)
        self.app.processEvents()
        QApplication.sendEvent(primary_btn, QFocusEvent(QEvent.Type.FocusOut, Qt.FocusReason.OtherFocusReason))
        seam_btn = Button("执行任务", "play", "primary")
        self.addCleanup(seam_btn.deleteLater)
        seam_btn.resize(160, 38)
        seam_btn.show()
        seam_btn._ef_wipe = 0.365  # 160 * 1.5 * 0.365 = 87.6 -> snaps to physical column 88
        with patch.object(seam_btn, "devicePixelRatioF", return_value=1.5):
            hi_img = QImage(240, 57, QImage.Format.Format_ARGB32_Premultiplied)
            hi_img.setDevicePixelRatio(1.5)
            hi_img.fill(Qt.GlobalColor.transparent)
            seam_btn.render(hi_img, QPoint(), renderFlags=QWidget.RenderFlag.DrawChildren)
        self.assertEqual(hi_img.pixelColor(87, 3).name().upper(), "#FFFA00")
        self.assertEqual(hi_img.pixelColor(88, 3).name().upper(), "#161616")

        # Icon-only button preserves caller-set fixed width across set_icon() and subsequent setText()
        icon_btn = Button("", icon="play")
        self.addCleanup(icon_btn.deleteLater)
        icon_btn.setFixedWidth(80)
        icon_btn.set_icon("gear")
        self.assertEqual(icon_btn.minimumWidth(), 80)
        self.assertEqual(icon_btn.maximumWidth(), 80)
        icon_btn.setText("Run")
        self.assertEqual(icon_btn.minimumWidth(), 80)
        self.assertEqual(icon_btn.maximumWidth(), 80)

        # Caller-set fixed width equal to icon-only height is also preserved after setText()
        same_w_btn = Button("", icon="play")
        self.addCleanup(same_w_btn.deleteLater)
        same_h = same_w_btn.height()
        same_w_btn.setFixedWidth(same_h)
        same_w_btn.setText("Run")
        self.assertEqual(same_w_btn.minimumWidth(), same_h)
        self.assertEqual(same_w_btn.maximumWidth(), same_h)

        # Independent min/max width ownership: setting only minWidth preserves minWidth and restores maxWidth on setText
        min_only_btn = Button("", icon="play")
        self.addCleanup(min_only_btn.deleteLater)
        min_h = min_only_btn.height()
        min_only_btn.setMinimumWidth(min_h)
        min_only_btn.setText("Run")
        self.assertEqual(min_only_btn.minimumWidth(), min_h)
        self.assertGreater(min_only_btn.maximumWidth(), min_h)

        # Symmetric: setting only maxWidth preserves maxWidth and restores minWidth on setText
        max_only_btn = Button("", icon="play")
        self.addCleanup(max_only_btn.deleteLater)
        max_only_btn.setMaximumWidth(88)
        max_only_btn.setText("Run")
        self.assertEqual(max_only_btn.minimumWidth(), 0)
        self.assertEqual(max_only_btn.maximumWidth(), 88)

        # Disabled -> re-enabled while hovered starts wipe animation automatically
        qconfig.set(cfg.themeMode, Theme.DARK)
        self.app.processEvents()
        with patch.object(primary_btn, "underMouse", return_value=True):
            primary_btn.setEnabled(False)
            self.assertEqual(primary_btn._ef_wipe, 0.0)
            primary_btn.setEnabled(True)
            self.assertEqual(primary_btn._ef_wipe_ani.state(), QAbstractAnimation.State.Running)
            primary_btn._ef_wipe_ani.stop()
            primary_btn._ef_wipe = 0.0

        # Bounded _MONO_ICON_CACHE eviction
        EndfieldControls._MONO_ICON_CACHE.clear()
        for fake_key in range(EndfieldControls._MONO_ICON_CACHE_MAX + 20):
            fake_icon = MagicMock(spec=QIcon)
            fake_icon.cacheKey.return_value = fake_key
            EndfieldControls._is_mono_qicon(fake_icon, lambda _ic: True)
        self.assertLessEqual(len(EndfieldControls._MONO_ICON_CACHE), EndfieldControls._MONO_ICON_CACHE_MAX)

        # 2. kit.Switch & qfluent SwitchButton: sharp 0px Endfield signal-yellow track + #161616 square knob
        sw = Switch(checked=True)
        self.addCleanup(sw.deleteLater)
        sw.resize(sw.sizeHint())
        sw.show()
        self.app.processEvents()
        sw_img = sw.grab().toImage()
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

        # 3. 01 · SYSTEM -> 通知 (EndfieldNotificationTab): isolated Config, sub_configs visibility, nested & shared
        gcfg = GlobalConfig([notification_options])
        notif_cfg = gcfg.get_config(notification_options)
        notif_cfg["Discord Webhook"] = "https://discord.example/webhook"
        notif_cfg["Discord Notification"] = False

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
        children = {
            child
            for meta in notification_options.config_type.values()
            for values in (meta.get("sub_configs", {}).values() if isinstance(meta, dict) else ())
            for child in values
        }
        expected_keys = [key for key in notification_options.default_config if key not in children]
        self.assertEqual(
            [getattr(card, "_toggle_key", None) or getattr(card, "key", None) for card in notif_tab.config_groups],
            expected_keys,
        )
        self.assertIn(NTFY_NOTIFICATION_ENABLED, expected_keys)
        self.assertEqual(len(notif_tab.config_groups), 11)
        indices = [card._endfield_entry_index.text() for card in notif_tab.config_groups]
        self.assertEqual(indices, [f"{i:02d}" for i in range(1, len(expected_keys) + 1)])
        ntfy_card = notif_tab.config_groups[expected_keys.index(NTFY_NOTIFICATION_ENABLED)]
        for key in (NTFY_TOPIC_URL, NTFY_TOKEN):
            self.assertTrue(ntfy_card.config_widget_by_key[key].isHidden())
        ntfy_card.enable_switch.setChecked(True)
        self.app.processEvents()
        for key in (NTFY_TOPIC_URL, NTFY_TOKEN):
            self.assertFalse(ntfy_card.config_widget_by_key[key].isHidden())
        ntfy_card.enable_switch.setChecked(False)

        # Discord sub_configs visibility across initial OFF -> ON -> OFF while preserving saved webhook
        discord_card = next(
            c for c in notif_tab.config_groups if getattr(c, "_toggle_key", None) == "Discord Notification"
        )
        webhook_row = discord_card.config_widget_by_key["Discord Webhook"]
        self.assertTrue(webhook_row.isHidden())
        self.assertEqual(notif_cfg["Discord Webhook"], "https://discord.example/webhook")

        discord_card.enable_switch.setChecked(True)
        self.app.processEvents()
        self.assertFalse(webhook_row.isHidden())
        self.assertEqual(webhook_row.line_edit.text(), "https://discord.example/webhook")

        discord_card.enable_switch.setChecked(False)
        self.app.processEvents()
        self.assertTrue(webhook_row.isHidden())
        self.assertEqual(notif_cfg["Discord Webhook"], "https://discord.example/webhook")

        notif_tab.reset_clicked()
        self.app.processEvents()
        self.assertFalse(discord_card.enable_switch.isChecked())

        # Nested sub_configs (A -> B -> C) stay reachable in root card
        nested_opt = ConfigOption(
            "NestedTest",
            {"Root": False, "Mid": False, "Leaf": "val"},
            config_type={
                "Root": {"sub_configs": {True: ["Mid"]}},
                "Mid": {"sub_configs": {True: ["Leaf"]}},
            },
        )
        nested_cfg = Config("nested_test_cfg", nested_opt.default_config, folder=self._tmp_cfg_dir.name)
        nested_tab = EndfieldNotificationTab(nested_cfg, nested_opt)
        self.addCleanup(nested_tab.deleteLater)
        self.assertEqual(len(nested_tab.config_groups), 1)
        root_card = nested_tab.config_groups[0]
        self.assertIn("Leaf", root_card.config_widget_by_key)
        self.assertTrue(root_card.config_widget_by_key["Leaf"].isHidden())
        root_card.enable_switch.setChecked(True)
        self.app.processEvents()
        self.assertFalse(root_card.config_widget_by_key["Mid"].isHidden())
        self.assertTrue(root_card.config_widget_by_key["Leaf"].isHidden())
        root_card.config_widget_by_key["Mid"].switch_button.setChecked(True)
        self.app.processEvents()
        self.assertFalse(root_card.config_widget_by_key["Leaf"].isHidden())

        # Shared sub_configs child (P1 -> Shared, P2 -> Shared) creates only one editor
        shared_opt = ConfigOption(
            "SharedTest",
            {"P1": True, "P2": True, "Shared": "abc"},
            config_type={
                "P1": {"sub_configs": {True: ["Shared"]}},
                "P2": {"sub_configs": {True: ["Shared"]}},
            },
        )
        shared_cfg = Config("shared_test_cfg", shared_opt.default_config, folder=self._tmp_cfg_dir.name)
        shared_tab = EndfieldNotificationTab(shared_cfg, shared_opt)
        self.addCleanup(shared_tab.deleteLater)
        total_shared_editors = sum(
            1 for card in shared_tab.config_groups if "Shared" in getattr(card, "config_widget_by_key", {})
        )
        self.assertEqual(total_shared_editors, 1)

    def test_plugin_workspace_imported_tabs_and_wrapped_page_removal(self):
        from ok.ui.qt.plugins.imported_tabs import Icon
        from PySide6.QtCore import QCoreApplication

        overview = QWidget()
        overview.setObjectName("pluginOverviewTab")
        ws = EndfieldPluginWorkspaceTab("PLUGINS", "插件", [("插件总览", None, overview)])
        self.addCleanup(ws.deleteLater)
        window_stub = SimpleNamespace(
            app=SimpleNamespace(tr=str),
            executor=None,
            imported_tabs={},
            update_navigation_width=lambda: None,
        )
        ws.bind_plugins(window_stub)
        ws.resize(1080, 720)
        ws.show()
        self.app.processEvents()

        # Overview was wrapped in a banner container; dispatch DeferredDelete explicitly to verify wrapper freed
        wrapper = ws._page_containers[overview]
        self.assertIsNot(wrapper, overview)
        ws.remove_page(overview)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertFalse(isValid(wrapper))
        self.assertTrue(isValid(overview))
        self.assertFalse(ws.has_child(overview))
        ws.add_page(overview, "插件总览")
        self.addCleanup(overview.deleteLater)
        self.assertTrue(ws.has_child(overview))

        # Synchronous re-add inside stack.widgetRemoved keeps re-mounted page parented and visible
        readd_page = QWidget()
        readd_page.setObjectName("syncReaddPage")
        self.addCleanup(readd_page.deleteLater)
        readd_wrapper = QWidget(ws.stack)
        ws.add_page(readd_page, "初始插件页", container=readd_wrapper)
        ws.switch_to_child(readd_page)
        self.app.processEvents()

        reentered = [False]

        def _on_removed(_idx: int) -> None:
            if not reentered[0]:
                reentered[0] = True
                ws.add_page(readd_page, "重挂插件页")
                ws.switch_to_child(readd_page)

        ws.stack.widgetRemoved.connect(_on_removed)
        try:
            ws.remove_page(readd_page)
        finally:
            ws.stack.widgetRemoved.disconnect(_on_removed)
        QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        self.app.processEvents()
        self.assertTrue(reentered[0])
        self.assertFalse(isValid(readd_wrapper))
        self.assertTrue(ws.has_child(readd_page))
        self.assertIsNotNone(readd_page.parentWidget())
        self.assertFalse(readd_page.isHidden())
        self.assertTrue(readd_page.isVisible())
        ws.remove_page(readd_page)

        # Synchronous re-add of an unwrapped direct page restores visibility ONLY when selected as current
        direct_page = QWidget()
        direct_page.setObjectName("syncDirectReaddPage")
        self.addCleanup(direct_page.deleteLater)
        ws.add_page(direct_page, "直挂页")
        ws.switch_to_child(direct_page)
        self.app.processEvents()
        direct_reentered = [False]

        def _on_direct_removed(_idx: int) -> None:
            if not direct_reentered[0]:
                direct_reentered[0] = True
                ws.add_page(direct_page, "重挂直挂页")
                ws.switch_to_child(direct_page)

        ws.stack.widgetRemoved.connect(_on_direct_removed)
        try:
            ws.remove_page(direct_page)
        finally:
            ws.stack.widgetRemoved.disconnect(_on_direct_removed)
        self.app.processEvents()
        self.assertTrue(direct_reentered[0])
        self.assertTrue(ws.has_child(direct_page))
        self.assertIs(ws.stack.currentWidget(), direct_page)
        self.assertFalse(direct_page.isHidden())
        self.assertTrue(direct_page.isVisible())

        # Unwrapped direct page re-added as NON-current must remain hidden
        direct_bg_reentered = [False]

        def _on_direct_bg_removed(_idx: int) -> None:
            if not direct_bg_reentered[0]:
                direct_bg_reentered[0] = True
                ws.add_page(direct_page, "后台重挂直挂页")
                ws.switch_to_child(overview)

        ws.stack.widgetRemoved.connect(_on_direct_bg_removed)
        try:
            ws.remove_page(direct_page)
        finally:
            ws.stack.widgetRemoved.disconnect(_on_direct_bg_removed)
        self.app.processEvents()
        self.assertTrue(direct_bg_reentered[0])
        self.assertIs(ws.stack.currentWidget(), overview)
        self.assertFalse(direct_page.isVisible())
        ws.remove_page(direct_page)

        # Unwrapped direct page re-added inside a NEW wrapper container in widgetRemoved and selected must be visible
        wrapped_readd_done = [False]
        new_wrapper = QWidget()
        self.addCleanup(new_wrapper.deleteLater)
        from PySide6.QtWidgets import QVBoxLayout

        new_wrapper_layout = QVBoxLayout(new_wrapper)
        ws.add_page(direct_page, "直挂页待包装")
        ws.switch_to_child(direct_page)
        self.app.processEvents()

        def _on_direct_to_wrapped_removed(_idx: int) -> None:
            if not wrapped_readd_done[0]:
                wrapped_readd_done[0] = True
                new_wrapper_layout.addWidget(direct_page)
                ws.add_page(direct_page, "重挂包装页", container=new_wrapper)
                ws.switch_to_child(direct_page)

        ws.stack.widgetRemoved.connect(_on_direct_to_wrapped_removed)
        try:
            ws.remove_page(direct_page)
        finally:
            ws.stack.widgetRemoved.disconnect(_on_direct_to_wrapped_removed)
        self.app.processEvents()
        self.assertTrue(wrapped_readd_done[0])
        self.assertIs(ws.stack.currentWidget(), new_wrapper)
        self.assertFalse(direct_page.isHidden())
        self.assertTrue(direct_page.isVisible())
        ws.remove_page(direct_page)

        plugin_a = QWidget()
        plugin_a.setObjectName("imported_plugin_alpha")
        plugin_b = QWidget()
        plugin_b.setObjectName("imported_plugin_beta")
        plugin_c = QWidget()
        plugin_c.setObjectName("imported_plugin_gamma")
        plugin_d = QWidget()
        plugin_d.setObjectName("imported_plugin_delta")
        for p in (plugin_a, plugin_b, plugin_c, plugin_d):
            self.addCleanup(p.deleteLater)

        # Explicit Kit host boundary resolves ("grid", "play") and ("grid", "grid") unambiguously as (icon, text),
        # while 2-string workspace add_page(widget, "grid", "") preserves parent (title, icon) order.
        ws.add_page(plugin_a, Icon.APPLICATION, "插件 Alpha", "run")
        ws.add_page(plugin_b, title="插件 Beta", icon="grid")
        ret_c = ws.kit_host.add_page(plugin_c, "grid", "play")
        ret_d = ws.add_page(plugin_d, "grid", "")
        self.app.processEvents()
        self.assertEqual(ret_c, "imported_plugin_gamma")
        self.assertIsNone(ret_d)
        self.assertEqual(len(ws.child_tabs), 5)
        self.assertEqual(
            [b.text() for b in ws.tab_bar.buttons],
            ["插件总览", "插件 Alpha", "插件 Beta", "play", "grid"],
        )

        ws.switch_to_child(plugin_a)
        self.app.processEvents()
        self.assertTrue(ws.has_child(plugin_a))

        ws.remove_page(plugin_a)
        self.app.processEvents()
        self.assertEqual(len(ws.child_tabs), 4)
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

        setTheme(Theme.LIGHT)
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
        from contextlib import suppress

        from PySide6.QtCore import QCoreApplication
        from shiboken6 import isValid

        win_disposed = False
        win_deleted = False

        def _cleanup_win() -> None:
            nonlocal win_disposed, win_deleted
            exit_event.set()
            try:
                if not win_disposed and isValid(win):
                    win_disposed = True
                    win.dispose()
            finally:
                if not win_deleted:
                    win_deleted = True
                    if isValid(win):
                        with suppress(Exception):
                            win.hide()
                        with suppress(Exception):
                            win.deleteLater()
                    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
                    self.app.processEvents()

        self.addCleanup(_cleanup_win)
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

        # Event-bus navigation & sidebar update badge via UpdateCard signal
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
        self.assertIsNotNone(win.about_tab.update_card)
        win.about_tab.update_card.update_available_changed.emit(True)
        self.assertTrue(win.navigation.item(env_ws.objectName())._endfield_badge)
        win.about_tab.update_card.update_available_changed.emit(False)
        self.assertFalse(win.navigation.item(env_ws.objectName())._endfield_badge)

        # Narrow 600x723 (including maximized narrow screen) auto-collapses sidebar to 48px
        win.resize(600, 723)
        self.app.processEvents()
        self.assertTrue(win.navigation.is_compact())
        self.assertEqual(win.navigation.width(), 48)
        self.assertTrue(win.ok_config["navigation_expanded"])

        win.resize(1440, 900)
        self.app.processEvents()
        self.assertFalse(win.navigation.is_compact())
        with patch.object(win, "isMaximized", return_value=True):
            win.resize(960, 600)
            self.app.processEvents()
            self.assertTrue(win.navigation.is_compact())
        win.resize(600, 723)
        self.app.processEvents()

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

        # Single window QSS apply & single kit_theme.changed per theme switch + Dark #scrollContents transparency
        qss_calls = []
        orig_win_set_qss = win.setStyleSheet

        def _spy_set_qss(s: str) -> None:
            qss_calls.append(len(s))
            orig_win_set_qss(s)

        kit_changed_count = [0]

        def _on_kit_changed() -> None:
            kit_changed_count[0] += 1

        kit_theme.changed.connect(_on_kit_changed)
        self.addCleanup(lambda: kit_theme.changed.disconnect(_on_kit_changed))
        win.setStyleSheet = _spy_set_qss
        try:
            # Switch LIGHT -> DARK while on DAILY tab (SettingTab and AboutTab are hidden!)
            win.navigate_tab("onetime")
            self.app.processEvents()
            qss_calls.clear()
            kit_changed_count[0] = 0
            setTheme(Theme.DARK)
            self.app.processEvents()
            self.assertEqual(len(qss_calls), 1)
            self.assertEqual(kit_changed_count[0], 1)

            # Settle AnimatedStackedWidget fade-in BEFORE sampling so incoming page is at 1.0 opacity
            win.switch_to(win.setting_tab)
            win.stack._settle()
            self.app.processEvents()
            self.assertFalse(win.stack.is_animating())
            self.assertFalse(win.setting_tab.autoFillBackground())
            self.assertFalse(win.setting_tab.viewport().autoFillBackground())
            self.assertFalse(win.setting_tab.view.autoFillBackground())
            self.assertNotIn("background-color: #FFFFFF !important;", win.setting_tab.styleSheet())
            dark_setting_img = win.grab().toImage()
            self.assertLess(dark_setting_img.pixelColor(800, 800).lightness(), 60)
            self.assertLess(win.setting_tab.viewport().grab().toImage().pixelColor(500, 500).lightness(), 60)

            # Prove settled grab detects an injected #F3F3F3 scroll background regression
            try:
                win.setting_tab.view.setStyleSheet("background-color: #F3F3F3;")
                self.app.processEvents()
                injected_white_img = win.grab().toImage()
                self.assertGreater(injected_white_img.pixelColor(800, 800).lightness(), 200)
            finally:
                win.setting_tab.view.setStyleSheet("")
                self.app.processEvents()

            win.navigate_tab("about")
            win.stack._settle()
            self.app.processEvents()
            self.assertFalse(win.stack.is_animating())
            from PySide6.QtWidgets import QScrollArea

            about_scroll = win.about_tab.findChild(QScrollArea)
            self.assertIsNotNone(about_scroll)
            self.assertFalse(about_scroll.viewport().autoFillBackground())
            self.assertFalse(about_scroll.widget().autoFillBackground())
            dark_about_img = win.grab().toImage()
            self.assertLess(dark_about_img.pixelColor(800, 820).lightness(), 60)

            # Switch DARK -> LIGHT also applies QSS once and emits kit_theme.changed once
            qss_calls.clear()
            kit_changed_count[0] = 0
            setTheme(Theme.LIGHT)
            self.app.processEvents()
            self.assertEqual(len(qss_calls), 1)
            self.assertEqual(kit_changed_count[0], 1)
        finally:
            win.setStyleSheet = orig_win_set_qss

        # AUTO theme mode: single qconfig.themeChanged on LIGHT -> AUTO, no flip on duplicate Qt.ColorScheme.Dark
        from ok.ui.qt.kit.theme import Theme as KitTheme

        import src.patches.endfield_theme_patch as ef_theme_patch

        qtheme_emits = []
        qconfig.themeChanged.connect(qtheme_emits.append)
        self.addCleanup(lambda: qconfig.themeChanged.disconnect(qtheme_emits.append))

        setTheme(Theme.LIGHT)
        self.app.processEvents()
        qtheme_emits.clear()
        kit_changed_count[0] = 0
        with patch("qfluentwidgets.common.config.darkdetect.theme", return_value="Dark"):
            setTheme(Theme.AUTO)
            self.app.processEvents()
            self.assertEqual(qtheme_emits, [Theme.AUTO])
            self.assertEqual(kit_changed_count[0], 1)
            self.assertEqual(kit_theme.mode, KitTheme.AUTO)
            self.assertTrue(kit_theme.is_dark())
            self.assertIn("DARK", win.styleSheet()[:200])

        with patch("qfluentwidgets.common.config.darkdetect.theme", return_value="Light"):
            kit_changed_count[0] = 0
            qtheme_emits.clear()
            kit_theme._on_system_scheme_changed(Qt.ColorScheme.Light)
            self.app.processEvents()
            self.assertEqual(kit_changed_count[0], 1)
            self.assertEqual(qtheme_emits, [Theme.AUTO])
            self.assertEqual(kit_theme.mode, KitTheme.AUTO)
            self.assertFalse(kit_theme.is_dark())
            self.assertIn("LIGHT", win.styleSheet()[:200])

            # Lagging darkdetect ("Light") + two consecutive Qt.ColorScheme.Dark events must stay DARK without flipping
            qtheme_emits.clear()
            kit_theme._on_system_scheme_changed(Qt.ColorScheme.Dark)
            self.app.processEvents()
            self.assertTrue(kit_theme.is_dark())
            self.assertEqual(qconfig.theme, Theme.DARK)
            self.assertEqual(qtheme_emits, [Theme.AUTO])

            qtheme_emits.clear()
            kit_changed_count[0] = 0
            kit_theme._on_system_scheme_changed(Qt.ColorScheme.Dark)
            self.app.processEvents()
            self.assertTrue(kit_theme.is_dark())
            self.assertEqual(qconfig.theme, Theme.DARK)
            self.assertEqual(qtheme_emits, [])
            self.assertEqual(kit_changed_count[0], 0)
            self.assertIn("DARK", win.styleSheet()[:200])

            # If _sync_kit_theme_state raises on Dark event, retry of same Dark event must still emit themeChanged
            kit_theme._on_system_scheme_changed(Qt.ColorScheme.Light)
            self.app.processEvents()
            qtheme_emits.clear()
            with (
                patch.object(ef_theme_patch, "_sync_kit_theme_state", side_effect=RuntimeError("auto_refresh_boom")),
                self.assertRaisesRegex(RuntimeError, "auto_refresh_boom"),
            ):
                kit_theme._on_system_scheme_changed(Qt.ColorScheme.Dark)
            self.assertEqual(qtheme_emits, [])
            kit_theme._on_system_scheme_changed(Qt.ColorScheme.Dark)
            self.app.processEvents()
            self.assertEqual(qtheme_emits, [Theme.AUTO])
            qtheme_emits.clear()
            kit_theme._on_system_scheme_changed(Qt.ColorScheme.Dark)
            self.app.processEvents()
            self.assertEqual(qtheme_emits, [])

        # Failed kit_theme._refresh rolls back _endfield_sync_state so immediate retry succeeds
        setTheme(Theme.LIGHT)
        self.app.processEvents()
        with (
            patch.object(kit_theme, "_refresh", side_effect=RuntimeError("refresh_boom")),
            self.assertRaisesRegex(RuntimeError, "refresh_boom"),
        ):
            ef_theme_patch._sync_kit_theme_state(kit_theme, KitTheme.DARK, True, Backdrop.NONE)
        self.assertIsNone(getattr(kit_theme, "_endfield_sync_state", None))
        kit_changed_count[0] = 0
        ef_theme_patch._sync_kit_theme_state(kit_theme, KitTheme.DARK, True, Backdrop.NONE)
        self.assertEqual(kit_changed_count[0], 1)

        self.assertTrue(win.show_task(daily))
        win.navigate_tab("log")
        win.navigate_tab("about")
        self.app.processEvents()

        for theme_mode in (Theme.LIGHT, Theme.DARK):
            setTheme(theme_mode)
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

        # Verify MainWindow init failure disposes upstream resources across route_endfield_tabs, orig_init, and update_imported_tabs
        from ok.ui.qt.plugins.imported_tabs import ImportedTabs

        base_win_count = len(ef_theme_patch._prune_endfield_windows())
        with (
            patch(
                "src.patches.endfield_theme_patch.route_endfield_tabs",
                side_effect=RuntimeError("boom"),
            ),
            patch.object(MainWindow, "dispose", wraps=MainWindow.dispose) as spy_dispose,
            patch.object(ImportedTabs, "refresh") as spy_plugin_refresh,
        ):
            with self.assertRaisesRegex(RuntimeError, "boom"):
                MainWindow(
                    app_stub,
                    app_cfg,
                    dict(ok_cfg),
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
            self.app.processEvents()
            self.assertEqual(spy_dispose.call_count, 1)
            spy_plugin_refresh.assert_not_called()
            self.assertEqual(len(ef_theme_patch._prune_endfield_windows()), base_win_count)

        # orig_init mid-flight failure (e.g. during AboutTab setup) triggers cleanup, disposes TasksPage & unsubscribes task_list_updated
        from ok.core.events import communicate as core_comm
        from ok.ui.qt.tasks.tasks_page import TasksPage

        base_task_list_subs = len(core_comm.task_list_updated._subscribers)
        with (
            patch("ok.ui.qt.about.AboutTab.AboutTab.__init__", side_effect=RuntimeError("orig_init_boom")),
            patch.object(MainWindow, "dispose", wraps=MainWindow.dispose) as spy_orig_dispose,
            patch.object(TasksPage, "dispose", autospec=True, side_effect=TasksPage.dispose) as spy_tasks_page_dispose,
        ):
            with self.assertRaisesRegex(RuntimeError, "orig_init_boom"):
                MainWindow(
                    app_stub,
                    app_cfg,
                    dict(ok_cfg),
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
            self.app.processEvents()
            self.assertEqual(spy_orig_dispose.call_count, 1)
            self.assertEqual(spy_tasks_page_dispose.call_count, 1)
            self.assertEqual(len(core_comm.task_list_updated._subscribers), base_task_list_subs)
            self.assertEqual(len(ef_theme_patch._prune_endfield_windows()), base_win_count)

        # update_imported_tabs failure after window registration cleans _ENDFIELD_WINDOWS, unsubscribes task_list_updated, and does not double-dispose TasksPage
        with (
            patch.object(ImportedTabs, "refresh", side_effect=RuntimeError("imported_tabs_boom")),
            patch.object(MainWindow, "dispose", wraps=MainWindow.dispose) as spy_import_dispose,
            patch.object(TasksPage, "dispose", autospec=True, side_effect=TasksPage.dispose) as spy_tasks_page_dispose2,
        ):
            with self.assertRaisesRegex(RuntimeError, "imported_tabs_boom"):
                MainWindow(
                    app_stub,
                    app_cfg,
                    dict(ok_cfg),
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
            self.app.processEvents()
            self.assertEqual(spy_import_dispose.call_count, 1)
            self.assertEqual(spy_tasks_page_dispose2.call_count, 1)
            self.assertEqual(len(core_comm.task_list_updated._subscribers), base_task_list_subs)
            self.assertEqual(len(ef_theme_patch._prune_endfield_windows()), base_win_count)

        # Mid-synthesis OneTimeTaskTab failure rolls back previously created task tabs and their subscriptions
        from ok.ui.qt.tasks.OneTimeTaskTab import OneTimeTaskTab

        orig_onetimetab_init = OneTimeTaskTab.__init__
        init_calls = [0]

        def _fail_second_task_tab(tab_self, *a, **kw):
            init_calls[0] += 1
            if init_calls[0] >= 2:
                raise RuntimeError("second_task_tab_boom")
            return orig_onetimetab_init(tab_self, *a, **kw)

        with patch.object(OneTimeTaskTab, "__init__", _fail_second_task_tab):
            with self.assertRaisesRegex(RuntimeError, "second_task_tab_boom"):
                MainWindow(
                    app_stub,
                    app_cfg,
                    dict(ok_cfg),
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
            self.app.processEvents()
            self.assertGreaterEqual(init_calls[0], 2)
            self.assertEqual(len(core_comm.task_list_updated._subscribers), base_task_list_subs)
            self.assertEqual(len(ef_theme_patch._prune_endfield_windows()), base_win_count)

        # OneTimeTaskTab & TriggerTaskTab refresh_ui failure during __init__ leaves zero leaked task_list_updated subscriptions
        from ok.ui.qt.tasks.TriggerTaskTab import TriggerTaskTab

        with patch.object(OneTimeTaskTab, "refresh_ui", side_effect=RuntimeError("refresh_ui_boom")):
            with self.assertRaisesRegex(RuntimeError, "refresh_ui_boom"):
                OneTimeTaskTab(is_standalone=False, group_name="日常")
            self.assertEqual(len(core_comm.task_list_updated._subscribers), base_task_list_subs)

        with patch.object(TriggerTaskTab, "refresh_ui", side_effect=RuntimeError("trigger_refresh_boom")):
            with self.assertRaisesRegex(RuntimeError, "trigger_refresh_boom"):
                TriggerTaskTab()
            self.assertEqual(len(core_comm.task_list_updated._subscribers), base_task_list_subs)

        _cleanup_win()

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

        util_order_code = (
            "import src; "
            "import ok.ui.qt.util.app as u; "
            "assert u.install_translator.__name__ == 'compat_install_translator', u.install_translator; "
            "assert u.get_localized_app_config({'default': {'k': 'v'}}, 'k') == 'v'"
        )
        subprocess.check_call([sys.executable, "-c", util_order_code])

    def test_workspace_remove_page_wrapped_readd_and_button_size_ownership(self):
        from ok.ui.qt.kit import Button
        from PySide6.QtCore import QSize
        from PySide6.QtWidgets import QLabel, QVBoxLayout

        ws = EndfieldWorkspaceTab("TEST", "测试工作区", [])
        self.addCleanup(ws.deleteLater)
        self.assertTrue(bool(ws.property("skip_transition")))
        self.assertEqual(ws.minimumSize(), QSize(0, 0))
        self.assertEqual(ws.stack.minimumSize(), QSize(0, 0))
        ws.resize(800, 500)
        ws.show()

        pa = QLabel("Page A")
        pb = QLabel("Page B")
        pc = QLabel("Page C")
        ws.add_page(pa, "A")
        ws.add_page(pb, "B")
        ws.add_page(pc, "C")
        ws.switch_to_child(pa)
        self.app.processEvents()

        # Re-add pb inside a wrapper container synchronously during widgetRemoved while pa remains active
        readded_b = [False]
        wrap = QWidget()

        def _readd_wrapped(_idx: int) -> None:
            if not readded_b[0] and not ws.has_child(pb):
                readded_b[0] = True
                lay = QVBoxLayout(wrap)
                lay.addWidget(pb)
                ws.add_page(pb, "B Wrapped", container=wrap)

        ws.stack.widgetRemoved.connect(_readd_wrapped)
        try:
            ws.remove_page(pb)
            self.app.processEvents()
        finally:
            ws.stack.widgetRemoved.disconnect(_readd_wrapped)

        self.assertFalse(pb.isVisible())
        self.assertFalse(pb.isHidden())
        ws.switch_to_child(pb)
        self.app.processEvents()
        self.assertTrue(pb.isVisible())

        # Re-add pc directly (no wrapper) synchronously during widgetRemoved while pb remains active
        readded_c = [False]

        def _readd_direct(_idx: int) -> None:
            if not readded_c[0] and not ws.has_child(pc):
                readded_c[0] = True
                ws.add_page(pc, "C Direct")

        ws.stack.widgetRemoved.connect(_readd_direct)
        try:
            ws.remove_page(pc)
            self.app.processEvents()
        finally:
            ws.stack.widgetRemoved.disconnect(_readd_direct)

        self.assertFalse(pc.isVisible())
        ws.switch_to_child(pc)
        self.app.processEvents()
        self.assertTrue(pc.isVisible())
        ws.hide()

        # Icon-only Button setMinimumSize / setMaximumSize releases icon-only width ownership
        b_min = Button("", icon="play")
        self.addCleanup(b_min.deleteLater)
        h = b_min.height()
        b_min.setMinimumSize(h, h)
        b_min.setText("Run")
        self.assertEqual(b_min.minimumWidth(), h)

        b_max = Button("", icon="play")
        self.addCleanup(b_max.deleteLater)
        b_max.setMaximumSize(QSize(h, h))
        b_max.setText("Run")
        self.assertEqual(b_max.maximumWidth(), h)

    def test_trigger_run_locks_only_its_editor_without_global_task_events(self):
        from ok.ui.qt.tasks.TaskCard import TaskCard

        entered, release = threading.Event(), threading.Event()

        def run(_task):
            entered.set()
            release.wait(5)

        with patch.object(_SampleTriggerTask, "run", run):
            task = _SampleTriggerTask()
        card = TaskCard(task, False)
        self.addCleanup(card.deleteLater)
        card._ensure_config_content_built()
        field = card.config_widgets[0]
        self.assertTrue(field.isEnabled())
        task._executor.current_task = task
        task.running = True
        with patch.object(qt_communicate.task, "emit") as emit:
            worker = threading.Thread(target=task.run)
            worker.start()
            try:
                self.assertTrue(entered.wait(2))
                self.app.processEvents()
                self.assertFalse(field.isEnabled())
                self.assertFalse(card.reset_config.isEnabled())
            finally:
                release.set()
                worker.join(2)
            self.app.processEvents()
            self.assertTrue(field.isEnabled())
            self.assertTrue(card.reset_config.isEnabled())
            emit.assert_not_called()

    def test_task_card_recovers_after_pending_is_silently_cleared(self):
        from ok.ui.qt.tasks.TaskCard import TaskCard

        controller = MagicMock()
        with patch.object(og, "app", SimpleNamespace(start_controller=controller, tr=str)):
            controller.is_task_pending.return_value = True
            card = TaskCard(_SampleCombatTask(), True)
            self.addCleanup(card.deleteLater)
            self.assertTrue(card.start_button.isHidden())
            self.assertFalse(card.stop_button.isHidden())

            controller.is_task_pending.return_value = False
            card._on_task_changed(_SampleTriggerTask())
            self.assertFalse(card.start_button.isHidden())
            self.assertTrue(card.stop_button.isHidden())

    def test_task_card_refreshes_only_affected_controls(self):
        from ok.ui.qt.tasks.TaskCard import TaskCard

        task = _SampleCombatTask()
        other = _SampleTriggerTask()
        card = TaskCard(task, True)
        self.addCleanup(card.deleteLater)
        with patch.object(card, "update_buttons", wraps=card.update_buttons) as refresh:
            card._on_task_changed(other)
            refresh.assert_not_called()
            task._enabled = True
            with patch.object(card, "update_content") as update:
                card._on_task_changed(other)
                update.assert_called_once()
            refresh.assert_not_called()
            task.running = True
            card._on_task_changed(task)
            self.assertTrue(card.start_button.isHidden())
            self.assertFalse(card.pause_button.isHidden())
            self.assertEqual(card.button_layout.count(), len(card.all_buttons))

    def test_deferred_config_card_touch_scroll_filter_and_window_min_bounds(self):
        import ok.ui.qt.tasks.ConfigItemFactory as item_factory
        from ok.ui.qt.tasks.ConfigCard import ConfigCard
        from ok.ui.qt.tasks.TaskCard import TaskCard
        from ok.ui.qt.util import touch_scroll
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QMouseEvent

        from src.gui.components.EndfieldTacticalDrawer import card_has_configuration, open_card_drawer

        # 1. Deferred TaskCard & ConfigCard lazy construction, lock sync, and exception rollback
        task = _SampleCombatTask()
        with patch.object(item_factory, "config_widget", wraps=item_factory.config_widget) as spy_factory:
            card = TaskCard(task, True)
            self.addCleanup(card.deleteLater)
            self.assertEqual(spy_factory.call_count, 0)
            self.assertIs(card._config_content_built, False)
            self.assertTrue(card_has_configuration(card))

            # Background update_config & update_buttons while collapsed must not allocate widgets
            card.update_config()
            card.update_buttons(task)
            self.assertIs(card._config_content_built, False)
            self.assertEqual(spy_factory.call_count, 0)

        # Mid-build exception rolls back _config_content_built and preserves _deferred_config_args
        with (
            patch.object(item_factory, "config_widget", side_effect=RuntimeError("lazy_build_boom")),
            self.assertRaisesRegex(RuntimeError, "lazy_build_boom"),
        ):
            card._ensure_config_content_built()
        self.assertIs(card._config_content_built, False)
        self.assertIsNotNone(card._deferred_config_args)

        # Partial mid-build failure (1st row succeeds, 2nd row raises) removes leaked widgets & allows clean retry
        partial_default = {"first_flag": True, "second_flag": False}
        partial_cfg = Config("partial_lazy_cfg", dict(partial_default), folder=self._tmp_cfg_dir.name)
        partial_card = ConfigCard(
            None,
            "部分构建回滚",
            partial_cfg,
            "desc",
            partial_default,
            {},
            {},
            QIcon(),
            defer_content=True,
        )
        self.addCleanup(partial_card.deleteLater)
        real_config_widget = item_factory.config_widget
        created_before_boom: list[QWidget] = []

        def _fail_on_second_row(*args, **kwargs):
            if len(created_before_boom) == 1:
                raise RuntimeError("second_row_boom")
            widget = real_config_widget(*args, **kwargs)
            created_before_boom.append(widget)
            return widget

        with (
            patch.object(item_factory, "config_widget", side_effect=_fail_on_second_row),
            self.assertRaisesRegex(RuntimeError, "second_row_boom"),
        ):
            partial_card._ensure_config_content_built()
        self.assertIs(partial_card._config_content_built, False)
        self.assertIsNotNone(partial_card._deferred_config_args)
        self.assertEqual(partial_card.viewLayout.count(), 0)
        self.assertEqual(partial_card.__dict__.get("_config_widgets"), [])
        self.assertEqual(partial_card.__dict__.get("_config_widget_by_key"), {})
        self.assertEqual(len(created_before_boom), 1)
        self.assertIsNone(created_before_boom[0].parent())

        # Retry succeeds with exact 2 config rows + 1 operation row, and subsequent call reuses them
        partial_card._ensure_config_content_built()
        self.assertIs(partial_card._config_content_built, True)
        self.assertEqual(len(partial_card.config_widgets), 2)
        self.assertEqual(partial_card.viewLayout.count(), 3)
        reused_widgets = list(partial_card.config_widgets)
        partial_card._ensure_config_content_built()
        self.assertEqual(partial_card.config_widgets, reused_widgets)
        self.assertEqual(partial_card.viewLayout.count(), 3)

        # Running task locks newly built config widgets immediately upon lazy materialization
        task.running = True
        try:
            host = QWidget()
            self.addCleanup(host.deleteLater)
            from PySide6.QtWidgets import QVBoxLayout

            lay = QVBoxLayout(host)
            lay.addWidget(card)
            host.resize(900, 600)
            host.show()
            self.app.processEvents()
            drawer = open_card_drawer(card)
            self.assertIsNotNone(drawer)
            self.assertIs(card._config_content_built, True)
            self.assertEqual(len(card.config_widgets), 1)
            self.assertFalse(card.config_widgets[0].isEnabled())
            drawer.close_drawer()
            host.hide()
        finally:
            task.running = False
        card.dispose()

        # Empty deferred ConfigCard hides expandButton without building row widgets
        empty_cfg = Config("empty_lazy_cfg", {}, folder=self._tmp_cfg_dir.name)
        empty_card = ConfigCard(None, "空配置", empty_cfg, "desc", {}, {}, {}, QIcon(), defer_content=True)
        self.addCleanup(empty_card.deleteLater)
        self.assertIs(empty_card._config_content_built, False)
        self.assertFalse(card_has_configuration(empty_card))
        self.assertTrue(empty_card.card.expandButton.isHidden())

        # 2. touch_scroll._TouchScrollClickGuard short-circuits non-mouse events
        from PySide6.QtWidgets import QScrollArea

        scroll_area = QScrollArea()
        scroll_content = QWidget()
        scroll_area.setWidget(scroll_content)
        self.addCleanup(scroll_area.deleteLater)
        touch_scroll.enable_touch_scrolling(scroll_area)
        guard = scroll_area._touch_scroll_click_guard
        self.addCleanup(lambda: self.app.removeEventFilter(guard))
        with patch.object(guard, "_is_content_widget", wraps=guard._is_content_widget) as spy_is_content:
            self.assertFalse(guard.eventFilter(scroll_content, QEvent(QEvent.Type.StyleChange)))
            self.assertFalse(guard.eventFilter(scroll_content, QEvent(QEvent.Type.Polish)))
            self.assertEqual(spy_is_content.call_count, 0)
            press_ev = QMouseEvent(
                QEvent.Type.MouseButtonPress,
                QPointF(4, 4),
                QPointF(4, 4),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            guard.eventFilter(scroll_content, press_ev)
            self.assertGreaterEqual(spy_is_content.call_count, 1)

        # 3. MainWindow honors 600x450 minimum window size & skips workspace opacity transition
        exit_event = ExitEvent()
        self.addCleanup(exit_event.set)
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
        device_mgr.windows_capture_config = {"capture_method": ["WGC"]}
        device_mgr.get_preferred_device.return_value = None
        device_mgr.devices = []
        device_mgr.child_session_config = None
        executor = MagicMock()
        executor.global_config = global_cfg
        executor.basic_options = basic_cfg
        executor.paused = True
        executor.debug = False
        executor.connected = MagicMock(return_value=False)
        executor.current_task = None
        executor.active_trigger_task_count.return_value = 0
        executor.onetime_tasks = [_SampleDailyTask(executor), _SampleCombatTask(executor)]
        executor.trigger_tasks = []
        app_stub = SimpleNamespace(
            app=self.app,
            tr=lambda s: s,
            about="Endfield Tactical UI",
            updater=None,
            start_controller=MagicMock(starting=False),
            exit_event=exit_event,
            quit=MagicMock(),
        )
        app_cfg = {
            "config_folder": self._tmp_cfg_dir.name,
            "window_size": {"width": 1440, "height": 900, "min_width": 600, "min_height": 450},
        }
        og.config = app_cfg
        og.executor = executor
        og.device_manager = device_mgr
        og.handler = MagicMock()
        og.app = app_stub
        og.my_app = app_stub
        og.task_manager = SimpleNamespace(
            has_custom=False, task_folder=self._tmp_cfg_dir.name, imported_scripts={}, task_errors={}
        )
        og.ok = SimpleNamespace(
            args={},
            start_runtime=MagicMock(),
            take_deferred_mcp_start=MagicMock(return_value=False),
            quit=MagicMock(),
        )
        with patch("ok.ui.qt.MainWindow.create_app_shortcut"), patch.object(MainWindow, "_startup_update_check"):
            win = MainWindow(
                app_stub,
                app_cfg,
                {
                    "window_width": 1440,
                    "window_height": 900,
                    "window_x": 40,
                    "window_y": 40,
                    "window_maximized": False,
                    "navigation_expanded": True,
                },
                QIcon(),
                "ok-ef",
                "v3.0.18-minsize",
                debug=False,
                about="Endfield Tactical UI",
                exit_event=exit_event,
                global_config=global_cfg,
                executor=executor,
                handler=og.handler,
            )
            try:
                self.assertEqual(win.minimumSize(), QSize(600, 450))
                win.show()
                self.app.processEvents()
                env_ws = win._endfield_workspaces[0]
                win.switch_to(env_ws)
                self.assertIsNone(env_ws.graphicsEffect())
                self.assertFalse(win.stack.is_animating())
                win.resize(600, 450)
                self.app.processEvents()
                self.assertEqual((win.width(), win.height()), (600, 450))
            finally:
                win.dispose()
                win.hide()
                win.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()

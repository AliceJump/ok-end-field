"""Compatibility bridge for ok-script 3.x Qt modules and Endfield 2.x skin widgets.

Upstream ok-script 3.0.18 removed the legacy ``ok.gui`` package alias and the
2.x QFluentWidgets-based task/config/settings/start/about classes in favor of
``ok.ui.qt.kit``. Endfield's tactical skin, drawer forms, and regression suite
build upon those structured row/card primitives while hosting inside 3.x's
``KitWindow`` shell.

``register_ok_qt_compat_finder()`` uses only the Python standard library so it
can run safely before ``PATH`` setup or headless tests without importing
``PySide6`` or ``qfluentwidgets``. Removed ``ok.ui.qt.*`` modules, ``ok.gui.*``
aliases, and the ``UiConfig`` <-> ``qfluentwidgets`` bridge are materialized on
first import or when ``install_ok_qt_compat()`` is called explicitly.
"""

from __future__ import annotations

import contextlib
import importlib
import importlib.abc
import importlib.machinery
import os
import re
import sys
import threading
import time
from enum import Enum
from types import ModuleType
from typing import Any

_FINDER_REGISTERED = False
_COMPAT_INSTALLED = False
_CONFIG_BRIDGED = False
_UTIL_APP_PATCHED = False
_BUILDING_COMPAT = False
_LOADING_CONFIG = False
_LOADING_UTIL_APP = False
_EXECUTING_UTIL_APP = False

_COMPAT_MODULE_NAMES = frozenset(
    {
        "ok.ui.qt.common.OKIcon",
        "ok.ui.qt.common.design_system",
        "ok.ui.qt.common.icons",
        "ok.ui.qt.common.style_sheet",
        "ok.ui.qt.widget.ExpandCardLayout",
        "ok.ui.qt.tasks.LabelAndWidget",
        "ok.ui.qt.tasks.ConfigLabelAndWidget",
        "ok.ui.qt.tasks.LabelAndDropDown",
        "ok.ui.qt.tasks.LabelAndSwitchButton",
        "ok.ui.qt.tasks.LabelAndSpinBox",
        "ok.ui.qt.tasks.LabelAndDoubleSpinBox",
        "ok.ui.qt.tasks.LabelAndLineEdit",
        "ok.ui.qt.tasks.LabelAndTextEdit",
        "ok.ui.qt.tasks.LabelAndMultiSelection",
        "ok.ui.qt.tasks.LabelAndGlobal",
        "ok.ui.qt.tasks.LabelAndButtons",
        "ok.ui.qt.tasks.LabelAndFileSelector",
        "ok.ui.qt.tasks.LabelAndMcpServer",
        "ok.ui.qt.tasks.ModifyListItem",
        "ok.ui.qt.tasks.ConfigItemFactory",
        "ok.ui.qt.tasks.ConfigCard",
        "ok.ui.qt.tasks.TaskCard",
        "ok.ui.qt.tasks.TooltipTableWidget",
        "ok.ui.qt.tasks.TaskTab",
        "ok.ui.qt.tasks.OneTimeTaskTab",
        "ok.ui.qt.tasks.TriggerTaskTab",
        "ok.ui.qt.settings.GlobalConfigCard",
        "ok.ui.qt.settings.GlobalConfigTab",
        "ok.ui.qt.settings.SettingTab",
        "ok.ui.qt.start.StartCard",
        "ok.ui.qt.start.StartTab",
        "ok.ui.qt.about.LinksBar",
        "ok.ui.qt.about.ProjectCard",
    }
)


class _OkGuiAliasLoader(importlib.abc.Loader):
    def __init__(self, fullname: str, target_name: str) -> None:
        self.fullname = fullname
        self.target_name = target_name

    def create_module(self, spec):
        target_mod = importlib.import_module(self.target_name)
        if self.fullname == "ok.gui":
            ok_pkg = importlib.import_module("ok")
            ok_pkg.gui = target_mod
        return target_mod

    def exec_module(self, module) -> None:
        return


class _CompatModuleLoader(importlib.abc.Loader):
    def __init__(self, fullname: str) -> None:
        self.fullname = fullname

    def create_module(self, spec):
        install_ok_qt_compat()
        return sys.modules[self.fullname]

    def exec_module(self, module) -> None:
        return


class _ConfigPostImportLoader(importlib.abc.Loader):
    def __init__(self, inner_loader: Any) -> None:
        self.inner_loader = inner_loader

    def create_module(self, spec):
        if hasattr(self.inner_loader, "create_module"):
            return self.inner_loader.create_module(spec)
        return None

    def exec_module(self, module) -> None:
        self.inner_loader.exec_module(module)
        _install_config_compat()


class _UtilAppPostImportLoader(importlib.abc.Loader):
    def __init__(self, inner_loader: Any) -> None:
        self.inner_loader = inner_loader

    def create_module(self, spec):
        if hasattr(self.inner_loader, "create_module"):
            return self.inner_loader.create_module(spec)
        return None

    def exec_module(self, module) -> None:
        global _EXECUTING_UTIL_APP
        prev = _EXECUTING_UTIL_APP
        _EXECUTING_UTIL_APP = True
        try:
            self.inner_loader.exec_module(module)
        finally:
            _EXECUTING_UTIL_APP = prev
        _install_config_compat()
        _patch_util_app_module(module)


class _OkQtCompatFinder(importlib.abc.MetaPathFinder):
    """Redirect ``ok.gui.*`` and lazily materialize removed ``ok.ui.qt.*`` shims."""

    PREFIX = "ok.gui"
    TARGET = "ok.ui.qt"

    def find_spec(self, fullname: str, path=None, target=None):
        global _LOADING_CONFIG, _LOADING_UTIL_APP
        if fullname == self.PREFIX or fullname.startswith(self.PREFIX + "."):
            mapped = self.TARGET + fullname[len(self.PREFIX) :]
            try:
                target_mod = importlib.import_module(mapped)
            except Exception:
                return None
            is_pkg = hasattr(target_mod, "__path__")
            spec = importlib.machinery.ModuleSpec(fullname, _OkGuiAliasLoader(fullname, mapped), is_package=is_pkg)
            if is_pkg:
                spec.submodule_search_locations = list(getattr(target_mod, "__path__", []))
            return spec

        if fullname in _COMPAT_MODULE_NAMES and not _BUILDING_COMPAT:
            if fullname in sys.modules:
                return None
            return importlib.machinery.ModuleSpec(fullname, _CompatModuleLoader(fullname), is_package=False)

        if fullname == "ok.ui.qt.common.config" and not _LOADING_CONFIG and not _CONFIG_BRIDGED:
            _LOADING_CONFIG = True
            try:
                for finder in sys.meta_path:
                    if finder is self:
                        continue
                    spec = finder.find_spec(fullname, path, target)
                    if spec is not None and spec.loader is not None:
                        spec.loader = _ConfigPostImportLoader(spec.loader)
                        return spec
            finally:
                _LOADING_CONFIG = False

        if fullname == "ok.ui.qt.util.app" and not _LOADING_UTIL_APP and not _UTIL_APP_PATCHED:
            _LOADING_UTIL_APP = True
            try:
                for finder in sys.meta_path:
                    if finder is self:
                        continue
                    spec = finder.find_spec(fullname, path, target)
                    if spec is not None and spec.loader is not None:
                        spec.loader = _UtilAppPostImportLoader(spec.loader)
                        return spec
            finally:
                _LOADING_UTIL_APP = False
        return None


def _mute_qfluent_promo() -> None:
    if "qfluentwidgets" in sys.modules:
        return
    os.environ.setdefault("PATH", os.defpath)
    try:
        from src.patches.qfluent_mute_promo_patch import install_mute_promo_patch

        install_mute_promo_patch()
    except Exception:
        pass


def _register_module(fullname: str, attrs: dict[str, Any]) -> ModuleType:
    mod = sys.modules.get(fullname)
    if mod is None:
        mod = ModuleType(fullname)
        mod.__package__ = fullname.rpartition(".")[0]
        sys.modules[fullname] = mod
    for key, value in attrs.items():
        setattr(mod, key, value)
    parent_name, _, child_name = fullname.rpartition(".")
    if parent_name:
        parent = importlib.import_module(parent_name)
        setattr(parent, child_name, mod)
    alias_name = "ok.gui" + fullname[len("ok.ui.qt") :]
    if alias_name != fullname and "ok.gui" in sys.modules:
        sys.modules[alias_name] = mod
    return mod


def _unwrap_language(value: Any) -> Any:
    from qfluentwidgets import ConfigItem

    if isinstance(value, ConfigItem):
        return value.value
    return value


def _patch_util_app_module(util_app: Any) -> None:
    global _UTIL_APP_PATCHED
    if getattr(util_app, "_ok_qt_compat_patched", False):
        _UTIL_APP_PATCHED = True
        return

    import ok.ui.qt.common.config as cfg_mod

    cfg = cfg_mod.cfg

    def compat_install_translator(app: Any):
        from PySide6.QtCore import QCoreApplication, QTranslator

        if util_app._translator is not None:
            app.removeTranslator(util_app._translator)
            util_app._translator.deleteLater()
            util_app._translator = None
        lang = _unwrap_language(cfg.language)
        locale = lang.value
        translator = QTranslator(app)
        if translator.load(locale.name(), ":/i18n"):
            app.installTranslator(translator)
            util_app._translator = translator
            util_app.logger.info(
                f"translator install success {locale}, {QCoreApplication.translate('MainWindow', 'Debug')}"
            )
        else:
            translator.deleteLater()
            util_app.logger.info(f"No translation available for {locale}, falling back to English/default.")
        return locale

    def compat_get_localized_app_config(config: dict, key: str):
        lang = _unwrap_language(cfg.language)
        locale = lang.value.name()
        config_dict = config.get(locale) or config.get("default")
        if config_dict:
            return config_dict.get(key)
        return None

    util_app.install_translator = compat_install_translator
    util_app.get_localized_app_config = compat_get_localized_app_config
    util_app._ok_qt_compat_patched = True
    _UTIL_APP_PATCHED = True


def _install_config_compat() -> None:
    global _CONFIG_BRIDGED
    if _CONFIG_BRIDGED:
        return

    _mute_qfluent_promo()
    import ok.ui.qt.common.config as cfg_mod
    from PySide6.QtCore import QLocale
    from qfluentwidgets import ConfigItem, ConfigSerializer, OptionsConfigItem, OptionsValidator, Theme, qconfig

    Language = cfg_mod.Language
    cfg = cfg_mod.cfg
    if isinstance(getattr(cfg, "language", None), ConfigItem):
        _CONFIG_BRIDGED = True
        return

    class LanguageSerializer(ConfigSerializer):
        def serialize(self, language: Any) -> str:
            lang = _unwrap_language(language)
            return lang.value.name() if lang != Language.AUTO else "Auto"

        def deserialize(self, value: str) -> Any:
            return cfg_mod.deserialize_language(value)

    raw_language = cfg.language if isinstance(cfg.language, Language) else Language.AUTO
    language_item = OptionsConfigItem(
        "MainWindow",
        "Language",
        raw_language,
        OptionsValidator(Language),
        LanguageSerializer(),
        restart=True,
    )

    theme_map = {"light": Theme.LIGHT, "dark": Theme.DARK, "auto": Theme.AUTO}
    sync_guard = {"lang": False, "theme": False}
    desired_startup_theme = theme_map.get(str(cfg.theme_mode).lower(), Theme.AUTO)
    sync_guard["theme"] = True
    try:
        qconfig.set(qconfig.themeMode, desired_startup_theme, save=False)
    finally:
        sync_guard["theme"] = False

    cfg.language = language_item
    cfg.themeMode = qconfig.themeMode
    cfg.appRestartSig = qconfig.appRestartSig
    cfg.get = qconfig.get
    cfg_mod.LanguageSerializer = LanguageSerializer

    orig_serialize_language = cfg_mod.serialize_language

    def compat_serialize_language(language: Any) -> str:
        return orig_serialize_language(_unwrap_language(language))

    cfg_mod.serialize_language = compat_serialize_language

    def compat_save(self: Any) -> None:
        import json

        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with open(self.path, "w", encoding="utf-8") as file:
                json.dump(
                    {
                        "language": compat_serialize_language(self.language),
                        "theme": self.theme_mode,
                        "backdrop": self.backdrop,
                    },
                    file,
                    indent=4,
                )
        except OSError as error:
            cfg_mod.logger.error(f"Failed to save {self.path}", error)

    def compat_set_language(self: Any, language: Any) -> None:
        target = _unwrap_language(language)
        if not isinstance(target, Language):
            try:
                target = Language(QLocale(str(target)))
            except Exception:
                target = Language.AUTO
        current = _unwrap_language(self.language)
        if target == current and not sync_guard["lang"]:
            return
        if isinstance(self.language, ConfigItem) and not sync_guard["lang"]:
            sync_guard["lang"] = True
            try:
                qconfig.set(self.language, target, save=False)
            finally:
                sync_guard["lang"] = False
        elif not isinstance(self.language, ConfigItem):
            self.language = target
        self.save()
        self.language_changed.emit()

    orig_set_theme_mode = cfg_mod.UiConfig.set_theme_mode

    def compat_set_theme_mode(self: Any, mode: Any) -> None:
        mode_str = str(getattr(mode, "value", mode)).lower()
        if mode_str not in ("light", "dark", "auto"):
            mode_str = "auto"
        if not sync_guard["theme"]:
            sync_guard["theme"] = True
            try:
                qconfig.set(qconfig.themeMode, theme_map[mode_str], save=False)
            finally:
                sync_guard["theme"] = False
        orig_set_theme_mode(self, mode_str)

    cfg_mod.UiConfig.save = compat_save
    cfg_mod.UiConfig.set_language = compat_set_language
    cfg_mod.UiConfig.set_theme_mode = compat_set_theme_mode

    def _on_language_item_changed(_new_lang: Any) -> None:
        if sync_guard["lang"]:
            return
        sync_guard["lang"] = True
        try:
            cfg.save()
            cfg.language_changed.emit()
        finally:
            sync_guard["lang"] = False

    def _on_theme_item_changed(new_theme: Any) -> None:
        if sync_guard["theme"]:
            return
        mode_str = str(getattr(new_theme, "value", new_theme)).lower()
        if mode_str in ("light", "dark", "auto") and cfg.theme_mode != mode_str:
            cfg.theme_mode = mode_str
            cfg.save()
            cfg.theme_changed.emit()

    qcfg_cls = qconfig.__class__
    if not getattr(qcfg_cls.set, "_ok_qt_compat_patched", False):
        orig_qcfg_set = qcfg_cls.set

        def _compat_qcfg_set(self_qcfg: Any, item: Any, value: Any, save: bool = True, copy: bool = True) -> None:
            is_theme_change = item is self_qcfg._cfg.themeMode and item.value != value
            if not is_theme_change:
                orig_qcfg_set(self_qcfg, item, value, save=save, copy=copy)
                return
            prev_pending = getattr(self_qcfg._cfg, "_compat_theme_emit_pending", False)
            self_qcfg._cfg._compat_theme_emit_pending = True
            try:
                orig_qcfg_set(self_qcfg, item, value, save=save, copy=copy)
            finally:
                self_qcfg._cfg._compat_theme_emit_pending = prev_pending

        _compat_qcfg_set._ok_qt_compat_patched = True  # type: ignore[attr-defined]
        qcfg_cls.set = _compat_qcfg_set

    language_item.valueChanged.connect(_on_language_item_changed)
    qconfig.themeMode.valueChanged.connect(_on_theme_item_changed)
    cfg._compat_lang_slot = _on_language_item_changed
    cfg._compat_theme_slot = _on_theme_item_changed

    if not _EXECUTING_UTIL_APP:
        import ok.ui.qt.util.app as util_app

        _patch_util_app_module(util_app)

    import ok.ui.qt.about.UpdateCard as update_card_mod

    def compat_ui_locale():
        try:
            return _unwrap_language(cfg.language).value.name()
        except Exception as error:
            update_card_mod.logger.warning(f"could not read the UI language for update notes: {error}")
            return None

    update_card_mod._ui_locale = compat_ui_locale
    _CONFIG_BRIDGED = True


def _install_common_and_widget_modules() -> None:
    from ok.core.icons import Icon
    from ok.ui.qt.kit.icons import icon_file
    from PySide6.QtWidgets import QLayout, QWidget, QWidgetItem
    from qfluentwidgets import ExpandLayout, FluentIcon, FluentIconBase, StyleSheetBase, Theme, qconfig

    _KIT_ICON_MAP = {"stop": "stop", "discord": "chat", "heart": "heart"}

    class OKIcon(FluentIconBase, Enum):
        STOP = "stop"
        DISCORD = "discord"
        HEART = "heart"

        def path(self, theme=Theme.DARK) -> str:
            resolved = qconfig.theme if theme == Theme.AUTO else theme
            color = "#FFFFFF" if resolved == Theme.DARK else "#18181B"
            return icon_file(_KIT_ICON_MAP[self.value], color)

    _register_module("ok.ui.qt.common.OKIcon", {"OKIcon": OKIcon})

    class DesignToken:
        PAGE_MARGIN = 16
        PAGE_SPACING = 12
        SECTION_SPACING = 12
        CARD_PADDING = 16
        ROW_HORIZONTAL_PADDING = 14
        ROW_VERTICAL_PADDING = 10
        ROW_SPACING = 16
        ROW_MIN_HEIGHT = 56
        SUBCONFIG_INDENT = 24
        SUBCONFIG_TOP_PADDING = 2
        SUBCONFIG_MIN_HEIGHT = 48
        CONTROL_WIDTH = 180
        CONTROL_MIN_WIDTH = 160
        CONTROL_MAX_WIDTH = 320

    def configure_page_layout(layout: QLayout) -> None:
        margin = DesignToken.PAGE_MARGIN
        layout.setContentsMargins(margin, margin, margin, margin)
        layout.setSpacing(DesignToken.PAGE_SPACING)

    def configure_card_layout(layout: QLayout) -> None:
        padding = DesignToken.CARD_PADDING
        layout.setContentsMargins(padding, padding, padding, padding)
        layout.setSpacing(DesignToken.SECTION_SPACING)

    def configure_row(widget: QWidget, layout: QLayout) -> None:
        widget.setObjectName("configRow")
        widget.setMinimumHeight(DesignToken.ROW_MIN_HEIGHT)
        layout.setContentsMargins(
            DesignToken.ROW_HORIZONTAL_PADDING,
            DesignToken.ROW_VERTICAL_PADDING,
            DesignToken.ROW_HORIZONTAL_PADDING,
            DesignToken.ROW_VERTICAL_PADDING,
        )
        layout.setSpacing(DesignToken.ROW_SPACING)

    def control_width(content_width: int = 0) -> int:
        return max(
            DesignToken.CONTROL_MIN_WIDTH,
            min(DesignToken.CONTROL_MAX_WIDTH, max(DesignToken.CONTROL_WIDTH, content_width)),
        )

    _register_module(
        "ok.ui.qt.common.design_system",
        {
            "DesignToken": DesignToken,
            "configure_page_layout": configure_page_layout,
            "configure_card_layout": configure_card_layout,
            "configure_row": configure_row,
            "control_width": control_width,
        },
    )

    _ICON_MAP = {
        Icon.APPLICATION: FluentIcon.APPLICATION,
        Icon.GAME: FluentIcon.GAME,
        Icon.PEOPLE: FluentIcon.PEOPLE,
        Icon.RINGER: FluentIcon.RINGER,
        Icon.SYNC: FluentIcon.SYNC,
        Icon.UPDATE: FluentIcon.UPDATE,
    }
    _STR_ICON_MAP = {
        "bell": FluentIcon.RINGER,
        "gear": FluentIcon.SETTING,
        "info": FluentIcon.INFO,
        "play": FluentIcon.PLAY,
        "pause": FluentIcon.PAUSE,
        "calendar": FluentIcon.CALENDAR,
        "folder": FluentIcon.FOLDER,
        "pen": FluentIcon.EDIT,
        "grid": FluentIcon.APPLICATION,
        "refresh": FluentIcon.SYNC,
        "download": FluentIcon.DOWNLOAD,
        "link": FluentIcon.LINK,
        "github": FluentIcon.GITHUB,
        "chat": FluentIcon.CHAT,
    }

    def resolve_icon(icon_val: Any, fallback: Any = FluentIcon.INFO) -> Any:
        if isinstance(icon_val, str) and icon_val in _STR_ICON_MAP:
            return _STR_ICON_MAP[icon_val]
        try:
            return _ICON_MAP.get(Icon(icon_val), icon_val)
        except (TypeError, ValueError):
            if isinstance(icon_val, str) and not os.path.exists(icon_val):
                return fallback
            return icon_val if icon_val is not None else fallback

    _register_module("ok.ui.qt.common.icons", {"resolve_icon": resolve_icon})

    class StyleSheet(StyleSheetBase, Enum):
        LINK_CARD = "link_card"
        CARD = "card"
        STATUS_BAR = "status_bar"
        TAB = "tab"
        MESSAGE_WINDOW = "message_window"
        SETTING_INTERFACE = "setting_interface"

        def path(self, theme=Theme.DARK) -> str:
            resolved = qconfig.theme if theme == Theme.AUTO else theme
            return f":/qss/{resolved.value.lower()}/{self.value}.qss"

        def content(self, theme=Theme.AUTO) -> str:
            return ""

    _register_module("ok.ui.qt.common.style_sheet", {"StyleSheet": StyleSheet})

    class ExpandCardLayout(ExpandLayout):
        def __init__(self, parent=None) -> None:
            super().__init__(parent)
            self.setContentsMargins(0, 0, 0, 0)

        def addWidget(self, widget, stretch=0, alignment=None) -> None:
            if self.indexOf(widget) >= 0:
                return
            parent = self.parentWidget()
            if parent is not None and widget.parentWidget() is not parent:
                widget.setParent(parent)
            super().addWidget(widget)
            self.addItem(QWidgetItem(widget))

    _register_module("ok.ui.qt.widget.ExpandCardLayout", {"ExpandCardLayout": ExpandCardLayout})


def _install_task_modules() -> None:
    from ok import BaseTask, Logger, og
    from ok.core.config_schema import resolve_config_type
    from ok.ui.qt.common.design_system import DesignToken, configure_row, control_width
    from ok.ui.qt.common.icons import resolve_icon
    from ok.ui.qt.common.OKIcon import OKIcon
    from ok.ui.qt.Communicate import communicate
    from ok.ui.qt.tasks.ModifyListDialog import ModifyListDialog
    from ok.ui.qt.tasks.mouse_buttons import GlobalMouseButtonFilter, ensure_global_filter
    from ok.ui.qt.widget.ExpandCardLayout import ExpandCardLayout
    from ok.ui.qt.widget.FlowLayout import FlowLayout
    from ok.ui.qt.widget.Tab import Tab
    from ok.ui.qt.widget.UpdateConfigWidgetItem import value_to_string
    from ok.util.collection import find_index_in_list
    from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, QTimer, Signal
    from PySide6.QtGui import QColor, QFontMetrics, QMouseEvent, QPalette
    from PySide6.QtWidgets import (
        QFileDialog,
        QHBoxLayout,
        QLabel,
        QLayout,
        QSizePolicy,
        QSpacerItem,
        QTableWidgetItem,
        QVBoxLayout,
        QWidget,
    )
    from qfluentwidgets import (
        BodyLabel,
        CheckBox,
        ComboBox,
        Dialog,
        DoubleSpinBox,
        ExpandSettingCard,
        FluentIcon,
        IndicatorPosition,
        LineEdit,
        MessageBox,
        PrimaryPushButton,
        PushButton,
        SpinBox,
        SwitchButton,
        TableWidget,
        TextEdit,
        Theme,
        ToolButton,
        qconfig,
    )
    from qfluentwidgets.common.style_sheet import setCustomStyleSheet

    def _tr_app(text: Any) -> str:
        if not text:
            return "" if text is None else str(text)
        s = str(text)
        app = getattr(og, "app", None)
        if app is not None and callable(getattr(app, "tr", None)):
            res = app.tr(s)
            if res != s:
                return res
        qm = QCoreApplication.translate("app", s)
        return qm if qm != s else (app.tr(s) if app is not None else s)

    class LabelAndWidget(QWidget):
        def __init__(self, title: str, content=None) -> None:
            super().__init__()
            self.layout = QHBoxLayout(self)
            configure_row(self, self.layout)
            self.title_layout = QVBoxLayout()
            self.title_layout.setContentsMargins(0, 0, 0, 0)
            self.title_layout.setSpacing(2)
            self.layout.addLayout(self.title_layout)
            self.layout.addStretch(1)
            translated_title = _tr_app(title)
            if "{app_name}" in translated_title:
                translated_title = translated_title.format(app_name=(og.config or {}).get("gui_title", ""))
            self.title = QLabel(translated_title)
            self.title.setSizePolicy(QSizePolicy.Minimum, QSizePolicy.Minimum)
            self.title_layout.addWidget(self.title)
            self.title.setObjectName("titleLabel")
            if content:
                self.contentLabel = QLabel(_tr_app(content))
                self.contentLabel.setObjectName("contentLabel")
                self.contentLabel.setMinimumWidth(220)
                self.contentLabel.setWordWrap(True)
                self.title_layout.addWidget(self.contentLabel)
            self.title_layout.setAlignment(Qt.AlignVCenter)

        def add_widget(self, widget: QWidget, stretch: int = 1) -> None:
            self.layout.addWidget(widget, stretch=stretch)

        def add_layout(self, layout: QLayout, stretch: int = 1) -> None:
            self.layout.addLayout(layout, stretch=stretch)

    _register_module("ok.ui.qt.tasks.LabelAndWidget", {"LabelAndWidget": LabelAndWidget})

    class ConfigLabelAndWidget(LabelAndWidget):
        def __init__(self, config_desc, config, key: str) -> None:
            self.key = key
            self.config = config
            desc = config_desc.get(key) if config_desc is not None else None
            super().__init__(key, desc)

        def update_config(self, value: Any) -> None:
            self.config[self.key] = value

    _register_module("ok.ui.qt.tasks.ConfigLabelAndWidget", {"ConfigLabelAndWidget": ConfigLabelAndWidget})

    class LabelAndDropDown(ConfigLabelAndWidget):
        def __init__(self, config_desc, options, config, key: str) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.tr_dict = {}
            self.tr_options = []
            for option in options:
                tr = _tr_app(option)
                self.tr_options.append(tr)
                self.tr_dict[tr] = option
            self.combo_box = ComboBox()
            self.combo_box.addItems(self.tr_options)
            self.combo_box.setCurrentIndex(find_index_in_list(options, self.config.get(self.key), -1))
            fm = QFontMetrics(self.combo_box.font())
            max_width = max((fm.horizontalAdvance(opt) for opt in self.tr_options), default=0)
            self.combo_box.setFixedWidth(control_width(max_width + 50))
            self.combo_box.currentTextChanged.connect(self.text_changed)
            self.add_widget(self.combo_box, stretch=0)

        def text_changed(self, text: str) -> None:
            self.update_config(self.tr_dict.get(text))

        def update_value(self) -> None:
            tr = _tr_app(self.config.get(self.key))
            self.combo_box.setText(tr)
            self.combo_box.setCurrentIndex(find_index_in_list(self.tr_options, tr, -1))

    _register_module("ok.ui.qt.tasks.LabelAndDropDown", {"LabelAndDropDown": LabelAndDropDown})

    class LabelAndSwitchButton(ConfigLabelAndWidget):
        def __init__(self, config_desc, config, key: str) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.switch_button = SwitchButton(indicatorPos=IndicatorPosition.RIGHT)
            self.switch_button.setOnText(self.tr("Yes"))
            self.switch_button.setOffText(self.tr("No"))
            self.update_value()
            self.switch_button.checkedChanged.connect(self.check_changed)
            self.add_widget(self.switch_button)

        def update_value(self) -> None:
            value = bool(self.config.get(self.key))
            if self.switch_button.isChecked() != value:
                self.switch_button.setChecked(value)

        def check_changed(self, checked: bool) -> None:
            self.update_config(checked)

    _register_module("ok.ui.qt.tasks.LabelAndSwitchButton", {"LabelAndSwitchButton": LabelAndSwitchButton})

    class LabelAndSpinBox(ConfigLabelAndWidget):
        def __init__(self, config_desc, config, key: str, config_type=None) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.spin_box = SpinBox()
            default_value = config.get_default(key)
            if isinstance(config_type, dict) and "min" in config_type:
                range_min = config_type["min"]
            elif not default_value:
                range_min = 0
            elif default_value < 0:
                range_min = -999999
            else:
                range_min = 1
            range_max = config_type.get("max", 99999999) if isinstance(config_type, dict) else 99999999
            self.spin_box.setRange(range_min, range_max)
            self.spin_box.setFixedWidth(DesignToken.CONTROL_WIDTH)
            self.update_value()
            self.spin_box.valueChanged.connect(self.value_changed)
            self.add_widget(self.spin_box)

        def update_value(self) -> None:
            self.spin_box.setValue(self.config.get(self.key))

        def value_changed(self, value: int) -> None:
            self.update_config(value)

    _register_module("ok.ui.qt.tasks.LabelAndSpinBox", {"LabelAndSpinBox": LabelAndSpinBox})

    class LabelAndDoubleSpinBox(ConfigLabelAndWidget):
        def __init__(self, config_desc, config, key: str) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.spin_box = DoubleSpinBox()
            self.update_value()
            self.spin_box.valueChanged.connect(self.value_changed)
            self.spin_box.setFixedWidth(DesignToken.CONTROL_WIDTH)
            self.add_widget(self.spin_box)

        def update_value(self) -> None:
            with QSignalBlocker(self.spin_box):
                self.spin_box.setValue(self.config.get(self.key))

        def value_changed(self, value: float) -> None:
            self.update_config(value)

    _register_module("ok.ui.qt.tasks.LabelAndDoubleSpinBox", {"LabelAndDoubleSpinBox": LabelAndDoubleSpinBox})

    class LabelAndLineEdit(ConfigLabelAndWidget):
        MIN_INPUT_WIDTH = DesignToken.CONTROL_WIDTH
        HORIZONTAL_PADDING = 32

        def __init__(self, config_desc, config, key: str, options=None) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            options = options or {}
            self.minimum_input_width = options.get("minimum_width", self.MIN_INPUT_WIDTH)
            self.maximum_input_width = options.get("maximum_width")
            self.line_edit = LineEdit()
            self.line_edit.setMinimumWidth(self.minimum_input_width)
            self.line_edit._is_hotkey_input = True
            ensure_global_filter()
            self.update_value()
            self.line_edit.textChanged.connect(self.value_changed)
            self.add_widget(self.line_edit, stretch=0)

        def update_value(self) -> None:
            value = self.config.get(self.key) or ""
            self.line_edit.setText(str(value))
            self._update_width(str(value))

        def value_changed(self, value: str) -> None:
            self.update_config(value)
            self._update_width(value)

        def _update_width(self, value: str) -> None:
            font_metrics = QFontMetrics(self.line_edit.font())
            content_width = font_metrics.horizontalAdvance(value or "") + self.HORIZONTAL_PADDING
            width = max(self.minimum_input_width, control_width(content_width))
            if self.maximum_input_width is not None:
                width = min(width, self.maximum_input_width)
            self.line_edit.setFixedWidth(width)

    _register_module(
        "ok.ui.qt.tasks.LabelAndLineEdit",
        {
            "GlobalMouseButtonFilter": GlobalMouseButtonFilter,
            "ensure_global_filter": ensure_global_filter,
            "LabelAndLineEdit": LabelAndLineEdit,
        },
    )

    class LabelAndTextEdit(ConfigLabelAndWidget):
        MIN_INPUT_WIDTH = 280
        HORIZONTAL_PADDING = 32

        def __init__(self, config_desc, config, key: str) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.text_edit = TextEdit()
            self.text_edit.setMinimumWidth(self.MIN_INPUT_WIDTH)
            row_height = QFontMetrics(self.text_edit.font()).lineSpacing()
            self.text_edit.setFixedHeight(row_height * 6)
            self.update_value()
            self.text_edit.textChanged.connect(self.value_changed)
            self.add_widget(self.text_edit, stretch=0)
            self.setMinimumHeight(self.sizeHint().height())

        def update_value(self) -> None:
            value = str(self.config.get(self.key) or "")
            self.text_edit.setPlainText(value)
            self._update_width(value)

        def value_changed(self) -> None:
            value = self.text_edit.toPlainText()
            self.update_config(value)
            self._update_width(value)

        def _update_width(self, value: str) -> None:
            font_metrics = QFontMetrics(self.text_edit.font())
            lines = (value or "").splitlines() or [""]
            content_width = max(font_metrics.horizontalAdvance(line) for line in lines)
            self.text_edit.setFixedWidth(
                max(self.MIN_INPUT_WIDTH, control_width(content_width + self.HORIZONTAL_PADDING))
            )

    _register_module("ok.ui.qt.tasks.LabelAndTextEdit", {"LabelAndTextEdit": LabelAndTextEdit})

    CHECKBOX_STYLE = (
        "QCheckBox { background: transparent; spacing: 0px; }"
        "QCheckBox::indicator { width: 18px; height: 18px; background: transparent; border-radius: 0px; }"
        "QCheckBox::indicator:unchecked { background: transparent; border-radius: 0px; }"
    )

    class TransparentUncheckedCheckBox(CheckBox):
        def _backgroundColor(self):
            if not self.isChecked():
                return QColor(0, 0, 0, 0)
            return super()._backgroundColor()

    class WrappedCheckBox(QWidget):
        checkStateChanged = Signal(object)

        def __init__(self, text: str) -> None:
            super().__init__()
            self.checkbox = TransparentUncheckedCheckBox()
            self.checkbox.setFixedSize(24, 20)
            self._apply_checkbox_style()
            self.label = QLabel(text)
            self.label.setWordWrap(False)
            self.label.setAttribute(Qt.WA_TransparentForMouseEvents)
            self.label.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
            self._update_label_color()
            qconfig.themeChangedFinished.connect(self._update_label_color)
            self.checkbox.checkStateChanged.connect(self._on_state_changed)
            layout = QHBoxLayout(self)
            layout.setContentsMargins(1, 0, 0, 0)
            layout.setSpacing(0)
            layout.addWidget(self.checkbox, 0, Qt.AlignTop)
            layout.addWidget(self.label, 1, Qt.AlignVCenter)

        def _update_label_color(self, *_args) -> None:
            self._apply_checkbox_style()
            pal = self.label.palette()
            pal.setColor(
                QPalette.WindowText,
                QColor(0, 0, 0) if qconfig.theme == Theme.LIGHT else QColor(255, 255, 255),
            )
            self.label.setPalette(pal)

        def _apply_checkbox_style(self) -> None:
            setCustomStyleSheet(self.checkbox, CHECKBOX_STYLE, CHECKBOX_STYLE)

        def _on_state_changed(self, state: Any) -> None:
            self.checkStateChanged.emit(state)

        def mousePressEvent(self, event: QMouseEvent) -> None:
            if event.button() == Qt.LeftButton:
                self.checkbox.click()
            super().mousePressEvent(event)

        def text(self) -> str:
            return self.label.text()

        def isChecked(self) -> bool:
            return self.checkbox.isChecked()

        def setChecked(self, checked: bool) -> None:
            self.checkbox.setChecked(checked)

    class LabelAndMultiSelection(ConfigLabelAndWidget):
        def __init__(self, config_desc, options, config, key: str) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.tr_dict = {}
            self.tr_options = []
            self.user_action = True
            for option in options:
                tr = _tr_app(option)
                self.tr_options.append(tr)
                self.tr_dict[tr] = option
            # ok.ui.qt.widget.FlowLayout is a QWidget container, not a QLayout.
            self.content_layout = FlowLayout(alignment=Qt.AlignRight, max_columns=2)
            self.add_widget(self.content_layout, stretch=1)
            self.layout.setStretch(1, 0)
            self.layout.setStretch(2, 1)
            self.check_boxes = []
            for option in self.tr_options:
                checkbox = WrappedCheckBox(option)
                checkbox.checkStateChanged.connect(self.check_changed)
                self.check_boxes.append(checkbox)
                self.content_layout.add_widget(checkbox)
            self.update_value()

        def check_changed(self, _checked: Any) -> None:
            options = [self.tr_dict.get(cb.text()) for cb in self.check_boxes if cb.isChecked()]
            if self.user_action:
                self.update_config(options)

        def update_value(self) -> None:
            self.user_action = False
            selected = self.config.get(self.key) or []
            for checkbox in self.check_boxes:
                checkbox.setChecked(self.tr_dict[checkbox.text()] in selected)
            self.user_action = True

    _register_module(
        "ok.ui.qt.tasks.LabelAndMultiSelection",
        {
            "TransparentUncheckedCheckBox": TransparentUncheckedCheckBox,
            "WrappedCheckBox": WrappedCheckBox,
            "LabelAndMultiSelection": LabelAndMultiSelection,
        },
    )

    class LabelAndGlobal(ConfigLabelAndWidget):
        def __init__(self, config_desc, config, key: str) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.config = config
            self.config_button = PushButton(self.tr("Go to Config"))
            self.config_button.clicked.connect(self.value_changed)
            self.add_widget(self.config_button, stretch=0)

        def value_changed(self) -> None:
            communicate.global_config.emit(self.key)

        def update_value(self) -> None:
            pass

    _register_module("ok.ui.qt.tasks.LabelAndGlobal", {"LabelAndGlobal": LabelAndGlobal})

    class LabelAndButtons(LabelAndWidget):
        def __init__(self, config_desc, key: str, buttons_config) -> None:
            desc = config_desc.get(key) if config_desc is not None else None
            super().__init__(key, desc)
            button_layout = QHBoxLayout()
            if isinstance(buttons_config, dict):
                buttons_config = [buttons_config]
            for btn_info in buttons_config:
                text = btn_info.get("text", key)
                icon = resolve_icon(btn_info.get("icon"), fallback=None)
                callback = btn_info.get("callback")
                translated_text = _tr_app(text)
                btn = PushButton(icon, translated_text) if icon else PushButton(translated_text)
                if callback:
                    btn.clicked.connect(callback)
                button_layout.addWidget(btn)
            self.add_layout(button_layout, stretch=0)

        def update_value(self) -> None:
            pass

    _register_module("ok.ui.qt.tasks.LabelAndButtons", {"LabelAndButtons": LabelAndButtons})

    class LabelAndFileSelector(ConfigLabelAndWidget):
        MIN_VALUE_WIDTH = 280

        def __init__(self, config_desc, config, key: str, config_type=None) -> None:
            super().__init__(config_desc, config, key)
            self.key = key
            self.config_type = config_type if isinstance(config_type, dict) else {}
            self.selector_type = self.config_type.get("selector_type", "file")
            if self.selector_type not in ("file", "folder"):
                raise ValueError("file_selector selector_type must be 'file' or 'folder'")
            self.value_label = self._create_value_label()
            self.browse_button = PushButton(FluentIcon.FOLDER, self.tr("Browse"))
            self.browse_button.clicked.connect(self.open_selector)
            layout = QHBoxLayout()
            layout.addWidget(self.value_label)
            layout.addWidget(self.browse_button)
            self.add_layout(layout, stretch=0)
            self.update_value()

        def update_value(self) -> None:
            self.value_label.setText(str(self.config.get(self.key) or ""))

        def open_selector(self) -> None:
            if self.selector_type == "folder":
                self.open_folder_selector()
            else:
                self.open_file_selector()

        def open_file_selector(self) -> None:
            current_value = self.config.get(self.key) or ""
            file_path, _ = QFileDialog.getOpenFileName(
                self,
                self._dialog_title(),
                self._initial_directory(current_value),
                self.config_type.get("filter", self.tr("All Files (*)")),
            )
            if file_path:
                self.update_config(file_path)
                self.update_value()

        def open_folder_selector(self) -> None:
            current_value = self.config.get(self.key) or ""
            folder_path = QFileDialog.getExistingDirectory(
                self,
                self._dialog_title(),
                self._initial_directory(current_value),
            )
            if folder_path:
                self.update_config(folder_path)
                self.update_value()

        def _dialog_title(self) -> str:
            default_title = "Select Folder" if self.selector_type == "folder" else "Select File"
            return self.tr(self.config_type.get("dialog_title", default_title))

        def _create_value_label(self) -> QLabel:
            label = QLabel()
            label.setMinimumWidth(self.MIN_VALUE_WIDTH)
            label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            font = label.font()
            if font.pointSize() > 0:
                font.setPointSize(font.pointSize() + 1)
                label.setFont(font)
            return label

        def _initial_directory(self, current_value: str) -> str:
            if current_value:
                if os.path.isdir(current_value):
                    return current_value
                directory = os.path.dirname(current_value)
                if directory and os.path.isdir(directory):
                    return directory
            return os.getcwd()

    _register_module("ok.ui.qt.tasks.LabelAndFileSelector", {"LabelAndFileSelector": LabelAndFileSelector})

    class LabelAndMcpServer(LabelAndSwitchButton):
        def __init__(self, config_desc, config, key: str) -> None:
            super().__init__(config_desc, config, key)
            if og.ok is not None:
                with QSignalBlocker(self.switch_button):
                    self.switch_button.setChecked(getattr(og.ok, "_mcp_server", None) is not None)

        def check_changed(self, checked: bool) -> None:
            if checked:
                dialog = MessageBox(
                    self.tr("Enable MCP Server?"),
                    self.tr(
                        "MCP lets local coding agents control this app and execute Python code "
                        "with your account permissions, including reading and changing files. "
                        "Only connect trusted agents and keep the connection token private. "
                        "Enable the server now?"
                    ),
                    self.window(),
                )
                if not dialog.exec():
                    self._restore_switch(False)
                    return
            try:
                og.ok.set_mcp_enabled(checked)
            except Exception as error:
                self._restore_switch(not checked)
                dialog = MessageBox(self.tr("MCP server error"), str(error), self.window())
                dialog.cancelButton.hide()
                dialog.exec()

        def _restore_switch(self, checked: bool) -> None:
            with QSignalBlocker(self.switch_button):
                self.switch_button.setChecked(checked)

    _register_module("ok.ui.qt.tasks.LabelAndMcpServer", {"LabelAndMcpServer": LabelAndMcpServer})

    class ModifyListItem(ConfigLabelAndWidget):
        def __init__(self, config_desc, config, key: str, options_available=None, allow_duplication=False) -> None:
            super().__init__(config_desc, config, key)
            self.options_available = options_available
            self.allow_duplication = allow_duplication
            if self.options_available is not None:
                self._restrict_to_available_options()
            self.switch_button = PushButton(self.tr("Modify"))
            self.switch_button.clicked.connect(self.clicked)
            self.list_text = BodyLabel("")
            self.update_value()
            self.add_widget(self.list_text, stretch=0)
            self.add_widget(self.switch_button, stretch=0)

        def update_value(self) -> None:
            items = self.config.get(self.key) or []
            if self.options_available is not None:
                items = [_tr_app(item) for item in items]
            total_length = sum(len(str(item)) for item in items)
            display_text = "\n".join(str(i) for i in items) if total_length > 30 else value_to_string(items)
            self.list_text.setText(display_text)

        def clicked(self) -> None:
            dialog = ModifyListDialog(
                self.config.get(self.key),
                self.window(),
                options_available=self.options_available,
                allow_duplication=self.allow_duplication,
            )
            dialog.list_modified.connect(self.list_modified)
            dialog.exec()

        def list_modified(self, the_list: list) -> None:
            if self.options_available is not None:
                the_list = [item for item in the_list if item in self.options_available]
            self.update_config(the_list)
            self.update_value()

        def _restrict_to_available_options(self) -> None:
            items = self.config.get(self.key) or []
            valid_items = [item for item in items if item in self.options_available]
            if valid_items != items:
                self.update_config(valid_items)

    _register_module("ok.ui.qt.tasks.ModifyListItem", {"ModifyListItem": ModifyListItem})

    def config_widget(config_type, config_desc, config, key, value, task):
        the_type = config_type.get(key) if config_type is not None else None
        default_val = config.get_default(key)
        resolved_type = resolve_config_type(the_type, default_val)
        if resolved_type:
            if resolved_type == "drop_down":
                if isinstance(default_val, list) and "options_available" in the_type:
                    return ModifyListItem(
                        config_desc,
                        config,
                        key,
                        options_available=the_type["options_available"],
                        allow_duplication=the_type.get("allow_duplication", False),
                    )
                return LabelAndDropDown(config_desc, the_type["options"], config, key)
            if resolved_type == "multi_selection":
                return LabelAndMultiSelection(config_desc, the_type["options"], config, key)
            if resolved_type == "global":
                return LabelAndGlobal(task.get_global_config_desc(key), task.get_global_config(key), key)
            if resolved_type == "text_edit":
                return LabelAndTextEdit(config_desc, config, key)
            if resolved_type == "line_edit":
                return LabelAndLineEdit(config_desc, config, key, the_type)
            if resolved_type == "file_selector":
                if not isinstance(default_val, str):
                    raise ValueError("file_selector config type requires a string default value")
                return LabelAndFileSelector(config_desc, config, key, the_type)
            if resolved_type == "button":
                buttons = the_type.get("buttons") or [the_type]
                return LabelAndButtons(config_desc, key, buttons)
            if resolved_type == "mcp_server":
                return LabelAndMcpServer(config_desc, config, key)
            raise ValueError(f"Unknown config type: {resolved_type!r}")
        if isinstance(default_val, bool):
            return LabelAndSwitchButton(config_desc, config, key)
        if isinstance(default_val, list):
            options_available = the_type.get("options_available") if isinstance(the_type, dict) else None
            allow_duplication = the_type.get("allow_duplication", False) if isinstance(the_type, dict) else False
            return ModifyListItem(
                config_desc,
                config,
                key,
                options_available=options_available,
                allow_duplication=allow_duplication,
            )
        if isinstance(default_val, int):
            return LabelAndSpinBox(config_desc, config, key, the_type)
        if isinstance(default_val, float):
            return LabelAndDoubleSpinBox(config_desc, config, key)
        if isinstance(default_val, str):
            if (default_val and len(default_val) > 16) or "\n" in default_val:
                return LabelAndTextEdit(config_desc, config, key)
            return LabelAndLineEdit(config_desc, config, key)
        raise ValueError(f"invalid type {type(default_val)}, value {default_val}")

    factory_mod = _register_module("ok.ui.qt.tasks.ConfigItemFactory", {"config_widget": config_widget})

    class _LazyConfigAttr:
        def __init__(self, storage_name: str, default_factory):
            self.storage_name = storage_name
            self.default_factory = default_factory

        def __get__(self, obj, objtype=None):
            if obj is None:
                return self
            if getattr(obj, "_config_content_built", True) is False:
                obj._ensure_config_content_built()
            if self.storage_name not in obj.__dict__:
                obj.__dict__[self.storage_name] = self.default_factory()
            return obj.__dict__[self.storage_name]

        def __set__(self, obj, value) -> None:
            obj.__dict__[self.storage_name] = value

    class ConfigContentMixin:
        config_widgets = _LazyConfigAttr("_config_widgets", list)
        config_widget_by_key = _LazyConfigAttr("_config_widget_by_key", dict)
        config_keys = _LazyConfigAttr("_config_keys", list)
        sub_configs_rules = _LazyConfigAttr("_sub_configs_rules", dict)
        sub_configs_controlled_keys = _LazyConfigAttr("_sub_configs_controlled_keys", dict)
        reset_config = _LazyConfigAttr("_reset_config", lambda: None)

        def _rollback_failed_config_build(self, existing_widgets: list[Any]) -> None:
            existing_ids = {id(widget) for widget in existing_widgets}
            built_widgets = list(self.__dict__.get("_config_widgets", ()))
            for signal, slot in list(self.__dict__.get("_content_signal_connections", ())):
                with contextlib.suppress(RuntimeError, TypeError):
                    signal.disconnect(slot)
            self._content_signal_connections = []

            cleaned_ids: set[int] = set()
            view_layout = getattr(self, "viewLayout", None)
            if view_layout is not None:
                for index in range(view_layout.count() - 1, -1, -1):
                    item = view_layout.itemAt(index)
                    widget = item.widget() if item is not None else None
                    if widget is None or id(widget) in existing_ids:
                        continue
                    view_layout.takeAt(index)
                    widget.hide()
                    widget.setParent(None)
                    widget.deleteLater()
                    cleaned_ids.add(id(widget))
            for widget in built_widgets:
                if widget is None or id(widget) in existing_ids or id(widget) in cleaned_ids:
                    continue
                if view_layout is not None:
                    view_layout.removeWidget(widget)
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

            self.config_widgets = []
            self.config_widget_by_key = {}
            self.config_keys = []
            self.sub_configs_rules = {}
            self.sub_configs_controlled_keys = {}
            self.reset_config = None

        def _ensure_config_content_built(self) -> None:
            if getattr(self, "_config_content_built", True) is not False:
                return
            args = getattr(self, "_deferred_config_args", None)
            view_layout = getattr(self, "viewLayout", None)
            existing_widgets = (
                [
                    item.widget()
                    for index in range(view_layout.count())
                    if (item := view_layout.itemAt(index)) is not None and item.widget() is not None
                ]
                if view_layout is not None
                else []
            )
            self._config_content_built = True
            self._deferred_config_args = None
            if args is not None:
                try:
                    self._init_config_content(*args)
                except Exception:
                    self._rollback_failed_config_build(existing_widgets)
                    self._config_content_built = False
                    self._deferred_config_args = args
                    raise

        def _init_config_content(self, task, config, default_config, config_description, config_type) -> None:
            self._config_content_built = True
            self._deferred_config_args = None
            self._content_signal_connections = []
            self.config = config
            self.config_widgets = []
            self.config_widget_by_key = {}
            self.config_keys = []
            self.default_config = default_config
            self.config_description = config_description
            self.config_type = config_type
            self.sub_configs_rules = {}
            self.sub_configs_controlled_keys = {}
            self.task = task
            self.reset_config = None
            self.__initWidget()

        def reset_clicked(self) -> None:
            self.config.reset_to_default()
            if getattr(self, "_config_content_built", True) is not False:
                self.update_config()

        def add_buttons(self) -> None:
            if self.default_config or (self.task and getattr(self.task, "show_create_shortcut", False)):
                layout = LabelAndWidget("Operation")
                buttons_layout = QHBoxLayout()
                buttons_layout.addStretch(1)
                layout.add_layout(buttons_layout)
                self.viewLayout.addWidget(layout)
                if self.default_config:
                    reset_text = QCoreApplication.translate("ConfigCard", "Reset Config")
                    self.reset_config = PushButton(FluentIcon.CANCEL, reset_text)
                    buttons_layout.addWidget(self.reset_config)
                    self.reset_config.clicked.connect(self.reset_clicked)
                    self._content_signal_connections.append((self.reset_config.clicked, self.reset_clicked))
                if self.task and getattr(self.task, "show_create_shortcut", False):
                    shortcut_text = QCoreApplication.translate("ConfigCard", "Add Start Menu Shortcut")
                    create_shortcut = PushButton(FluentIcon.LINK, shortcut_text)
                    buttons_layout.addWidget(create_shortcut)
                    create_shortcut.clicked.connect(self.task.create_shortcut)
                    self._content_signal_connections.append((create_shortcut.clicked, self.task.create_shortcut))

        def __initWidget(self) -> None:
            self.viewLayout.setSpacing(0)
            self.viewLayout.setAlignment(Qt.AlignTop)
            self.viewLayout.setContentsMargins(6, 4, 6, 8)
            self.sub_configs_rules = self.__collect_sub_configs_rules()
            self.sub_configs_controlled_keys = self.__collect_sub_configs_controlled_keys()
            if not self.config or not (self.config.has_user_config() or self.default_config or self.config_type):
                self._on_empty_config_content()
            else:
                added_keys = set()
                for key, value in self.config.items():
                    if (
                        not key.startswith("_")
                        and not self.__is_hidden_config(key)
                        and not self.__is_sub_config_key(key)
                    ):
                        self.__addConfigWithSubConfigs(key, value, added_keys, set())
                if self.config_type:
                    for key, the_type in self.config_type.items():
                        if (
                            key not in added_keys
                            and not key.startswith("_")
                            and not self.__is_hidden_config(key)
                            and self.__is_button_config(the_type)
                            and not self.__is_sub_config_key(key)
                        ):
                            self.__addConfigWithSubConfigs(key, None, added_keys, set())
            self.__setup_sub_configs()
            self.add_buttons()
            self._adjust_config_content_size()

        def _on_empty_config_content(self) -> None:
            pass

        def _adjust_config_content_size(self) -> None:
            if hasattr(self, "_adjustViewSize"):
                self._adjustViewSize()

        def __addConfigWithSubConfigs(self, key: str, value, added_keys: set, adding_keys: set) -> None:
            if key in added_keys or key in adding_keys:
                return
            adding_keys.add(key)
            self.__addConfig(key, value)
            added_keys.add(key)
            for sub_config_key in self.__get_sub_config_keys(key):
                if sub_config_key.startswith("_"):
                    continue
                sub_config_value = self.__get_config_value(sub_config_key)
                if not self.__can_render_config(sub_config_key, sub_config_value):
                    continue
                self.__addConfigWithSubConfigs(sub_config_key, sub_config_value, added_keys, adding_keys)
            adding_keys.remove(key)

        def __addConfig(self, key: str, value) -> None:
            widget = factory_mod.config_widget(
                self.config_type, self.config_description, self.config, key, value, self.task
            )
            self.config_widgets.append(widget)
            self.config_widget_by_key[key] = widget
            self.config_keys.append(key)
            if self.__is_sub_config_key(key):
                row_layout = getattr(widget, "layout", None)
                if isinstance(row_layout, QLayout):
                    margins = row_layout.contentsMargins()
                    row_layout.setContentsMargins(
                        margins.left() + DesignToken.SUBCONFIG_INDENT,
                        DesignToken.SUBCONFIG_TOP_PADDING,
                        margins.right(),
                        margins.bottom(),
                    )
                widget.setMinimumHeight(DesignToken.SUBCONFIG_MIN_HEIGHT)
                widget.setProperty("subConfig", True)
            self.viewLayout.addWidget(widget)

        @staticmethod
        def __is_button_config(the_type: Any) -> bool:
            return isinstance(the_type, dict) and (
                the_type.get("type") == "button"
                or ("type" not in the_type and ("buttons" in the_type or "callback" in the_type))
            )

        def __setup_sub_configs(self) -> None:
            if not self.sub_configs_rules:
                return
            for key in self.sub_configs_rules:
                widget = self.config_widget_by_key.get(key)
                combo_box = getattr(widget, "combo_box", None)
                if combo_box is not None:
                    combo_box.currentTextChanged.connect(self.__apply_sub_config_visibility)
                    self._content_signal_connections.append(
                        (combo_box.currentTextChanged, self.__apply_sub_config_visibility)
                    )
                switch_button = getattr(widget, "switch_button", None)
                if switch_button is not None and hasattr(switch_button, "checkedChanged"):
                    switch_button.checkedChanged.connect(self.__apply_sub_config_visibility)
                    self._content_signal_connections.append(
                        (switch_button.checkedChanged, self.__apply_sub_config_visibility)
                    )
                for check_box in getattr(widget, "check_boxes", []):
                    check_box.checkStateChanged.connect(self.__apply_sub_config_visibility)
                    self._content_signal_connections.append(
                        (check_box.checkStateChanged, self.__apply_sub_config_visibility)
                    )
            self.__apply_sub_config_visibility()

        def __collect_sub_configs_rules(self) -> dict:
            rules = {}
            if not self.config_type:
                return rules
            for key, the_type in self.config_type.items():
                if not isinstance(the_type, dict):
                    continue
                sub_configs = the_type.get("sub_configs")
                if not isinstance(sub_configs, dict):
                    continue
                rules[key] = {
                    choice: self.__normalize_sub_config_keys(config_keys) for choice, config_keys in sub_configs.items()
                }
            return rules

        def __collect_sub_configs_controlled_keys(self) -> dict:
            return {key: set().union(*rule.values()) if rule else set() for key, rule in self.sub_configs_rules.items()}

        @staticmethod
        def __normalize_sub_config_keys(config_keys: Any) -> list:
            if config_keys is None:
                return []
            if isinstance(config_keys, str):
                return [config_keys]
            return list(config_keys)

        def __is_sub_config_key(self, key: str) -> bool:
            return any(key in keys for keys in self.sub_configs_controlled_keys.values())

        def __get_config_type(self, key: str) -> Any:
            return self.config_type.get(key) if self.config_type is not None else None

        def __is_hidden_config(self, key: str) -> bool:
            the_type = self.__get_config_type(key)
            return isinstance(the_type, dict) and the_type.get("hidden", False)

        def __get_config_value(self, key: str) -> Any:
            if self.config is not None and key in self.config:
                return self.config.get(key)
            return None

        def __can_render_config(self, key: str, value: Any) -> bool:
            return value is not None or self.__is_button_config(self.__get_config_type(key))

        def __get_sub_config_keys(self, key: str) -> list:
            keys = []
            for config_keys in self.sub_configs_rules.get(key, {}).values():
                for config_key in config_keys:
                    if config_key not in keys:
                        keys.append(config_key)
            return keys

        def __get_active_sub_config_keys(self, key: str) -> list:
            config_keys = self.__resolve_sub_config_keys(self.sub_configs_rules.get(key, {}), self.config.get(key))
            return [config_key for config_key in config_keys if config_key in self.config_widget_by_key]

        @staticmethod
        def __resolve_sub_config_keys(rule: dict, value: Any) -> list:
            if not isinstance(value, list):
                try:
                    return rule.get(value, [])
                except TypeError:
                    return []
            config_keys = []
            for selected_value in value:
                try:
                    selected_config_keys = rule.get(selected_value, [])
                except TypeError:
                    continue
                for config_key in selected_config_keys:
                    if config_key not in config_keys:
                        config_keys.append(config_key)
            return config_keys

        def __apply_sub_config_visibility(self, *_args) -> None:
            self.__sync_sub_config_order()
            for key, widget in self.config_widget_by_key.items():
                widget.setVisible(self.__is_config_visible(key, set()))
            self._adjust_config_content_size()

        def __sync_sub_config_order(self) -> None:
            for widget in self.config_widget_by_key.values():
                self.viewLayout.removeWidget(widget)
            insert_index = 0
            for key in self.config_keys:
                if self.__is_sub_config_key(key):
                    continue
                insert_index = self.__insert_config_group(key, insert_index, set())

        def __insert_config_group(self, key: str, insert_index: int, inserting_keys: set) -> int:
            if key in inserting_keys or key not in self.config_widget_by_key:
                return insert_index
            inserting_keys.add(key)
            active_sub_config_keys = self.__get_active_sub_config_keys(key)
            self.viewLayout.insertWidget(insert_index, self.config_widget_by_key[key])
            insert_index += 1
            for sub_config_key in active_sub_config_keys:
                insert_index = self.__insert_config_group(sub_config_key, insert_index, inserting_keys)
            inserting_keys.remove(key)
            return insert_index

        def __is_config_visible(self, key: str, checking: set) -> bool:
            if key in checking:
                return False
            checking = checking | {key}
            for parent_key, rule in self.sub_configs_rules.items():
                if key not in self.sub_configs_controlled_keys.get(parent_key, set()):
                    continue
                if not self.__is_config_visible(parent_key, checking):
                    return False
                visible_config_keys = self.__resolve_sub_config_keys(rule, self.config.get(parent_key))
                if key not in visible_config_keys:
                    return False
            return True

        def update_config(self) -> None:
            if getattr(self, "_config_content_built", True) is False:
                return
            for widget in self.config_widgets:
                widget.update_value()
            self.__apply_sub_config_visibility()

    class ConfigCard(ConfigContentMixin, ExpandSettingCard):
        def __init__(
            self,
            task,
            name,
            config,
            description,
            default_config,
            config_description,
            config_type,
            config_icon,
            *,
            defer_content: bool = False,
        ) -> None:
            self._expand_enabled = True
            self.task = task
            self.config = config
            self.default_config = default_config
            self.config_description = config_description
            self.config_type = config_type
            if defer_content:
                self._config_content_built = False
                self._deferred_config_args = (task, config, default_config, config_description, config_type)
                super().__init__(resolve_icon(config_icon), _tr_app(name), _tr_app(description))
                from src.gui.EndfieldConfigContent import has_config_items

                if not has_config_items(task, config, default_config, config_type):
                    self._on_empty_config_content()
                self._adjust_config_content_size()
            else:
                self._config_content_built = True
                self._deferred_config_args = None
                super().__init__(resolve_icon(config_icon), _tr_app(name), _tr_app(description))
                self._init_config_content(task, config, default_config, config_description, config_type)

        def setExpand(self, isExpand: bool) -> None:
            if isExpand:
                if not self._expand_enabled:
                    return
                self._ensure_config_content_built()
            super().setExpand(isExpand)

        def _on_empty_config_content(self) -> None:
            self._expand_enabled = False
            self.card.expandButton.hide()

    _register_module(
        "ok.ui.qt.tasks.ConfigCard",
        {
            "ConfigContentMixin": ConfigContentMixin,
            "ConfigCard": ConfigCard,
            "config_widget": config_widget,
            "og": og,
        },
    )

    task_card_logger = Logger.get_logger("ok.ui.qt.tasks.TaskCard")

    def _is_task_pending(task: Any) -> bool:
        controller = getattr(getattr(og, "app", None), "start_controller", None)
        checker = getattr(controller, "is_task_pending", None)
        return bool(callable(checker) and checker(task) is True)

    class TaskCard(ConfigCard):
        def __init__(self, task: BaseTask, onetime: bool) -> None:
            super().__init__(
                task,
                task.name,
                task.config,
                task.description,
                task.default_config,
                task.config_description,
                task.config_type,
                config_icon=task.icon or FluentIcon.INFO,
                defer_content=True,
            )
            self.task = task
            self.onetime = onetime
            self._compact_header()

            self.button_container = QWidget()
            self.button_layout = QHBoxLayout(self.button_container)
            self.button_layout.setContentsMargins(0, 0, 0, 0)
            self.button_layout.setSpacing(8)
            self.button_container.setSizePolicy(QSizePolicy.Fixed, QSizePolicy.Fixed)
            self.addWidget(self.button_container)

            self.waiting_label = QLabel(self)
            self.waiting_label.setSizePolicy(QSizePolicy.Maximum, QSizePolicy.Fixed)
            self.waiting_label.setMaximumWidth(360)
            self.waiting_label.hide()

            self.instructions_button = PushButton(FluentIcon.INFO, self.tr("Instructions"), self)
            self.instructions_button.clicked.connect(self.show_instructions)

            if getattr(self.task, "is_custom", False):
                self.edit_button = PushButton(FluentIcon.EDIT, self.tr("Edit"), self)
                self.edit_button.clicked.connect(self.edit_clicked)
            else:
                self.edit_button = None

            if onetime:
                self.pause_button = PushButton(FluentIcon.PAUSE, self.tr("Pause"), self)
                self.pause_button.clicked.connect(self.pause_clicked)
                self.stop_button = PrimaryPushButton(OKIcon.STOP, self.tr("Stop"), self)
                self.stop_button.clicked.connect(self.stop_clicked)
                self.start_button = PrimaryPushButton(FluentIcon.PLAY, self.tr("Start"), self)
                self.start_button.clicked.connect(self.start_clicked)
                self.enable_button = None
            else:
                self.pause_button = None
                self.stop_button = None
                self.start_button = None
                self.enable_button = SwitchButton(parent=self)
                self.enable_button.setOnText(self.tr("Enabled"))
                self.enable_button.setOffText(self.tr("Disabled"))
                self.enable_button.checkedChanged.connect(self.check_changed)

            self.all_buttons = [
                b
                for b in (
                    self.waiting_label,
                    self.instructions_button,
                    self.edit_button,
                    self.pause_button,
                    self.stop_button,
                    self.start_button,
                    self.enable_button,
                )
                if b is not None
            ]

            for button in self.all_buttons:
                self.button_layout.addWidget(button)
            self.update_buttons(self.task)
            task_callback = self._on_task_changed
            communicate.task.connect(task_callback)
            self.destroyed.connect(lambda *_args: communicate.task.disconnect(task_callback))

        def dispose(self) -> None:
            communicate.task.disconnect(self._on_task_changed)

        def _on_task_changed(self, task=None) -> None:
            if task is None or task is self.task:
                self.update_buttons(task)
            elif self.onetime and self._was_pending and not self.task.enabled and not _is_task_pending(self.task):
                # 启动失败可能静默清空等待队列，恢复开始按钮。
                self.update_buttons(self.task)
            elif self.onetime and self.task.enabled and not self.task.running:
                # 排队中的任务可能正在等待其他任务结束。
                self.update_content()

        def _ensure_config_content_built(self) -> None:
            was_unbuilt = getattr(self, "_config_content_built", True) is False
            super()._ensure_config_content_built()
            if was_unbuilt and hasattr(self, "all_buttons"):
                self.update_buttons(self.task)

        def _compact_header(self) -> None:
            self.card.iconLabel.hide()
            icon_spacing = self.card.hBoxLayout.itemAt(1)
            if icon_spacing is not None and icon_spacing.spacerItem() is not None:
                self.card.hBoxLayout.takeAt(1)
            self.card.vBoxLayout.removeWidget(self.card.titleLabel)
            self.card.vBoxLayout.removeWidget(self.card.contentLabel)
            self.header_text_layout = QHBoxLayout()
            self.header_text_layout.setContentsMargins(0, 0, 0, 0)
            self.header_text_layout.setSpacing(8)
            self.header_text_layout.addWidget(self.card.titleLabel, 0, Qt.AlignVCenter)
            self.header_text_layout.addWidget(self.card.contentLabel, 1, Qt.AlignVCenter)
            self.card.vBoxLayout.addLayout(self.header_text_layout)
            compact_height = 50
            self.card.setFixedHeight(compact_height)
            self.setViewportMargins(0, compact_height, 0, 0)
            self.setFixedHeight(compact_height)

        def update_content(self) -> None:
            content = ""
            executor = getattr(og, "executor", None)
            if self.onetime and executor is not None:
                waiting_for = executor.waiting_for_task(self.task)
                if waiting_for:
                    content = self.tr("Waiting for {task_name} task to be completed").format(
                        task_name=_tr_app(waiting_for.name)
                    )
            self.waiting_label.setText(content)
            self.waiting_label.setToolTip(content)
            self.waiting_label.setVisible(bool(content))

        def start_clicked(self) -> None:
            self.setExpand(False)
            if self.task.enabled and self.task.paused:
                task_card_logger.info(f"resume paused task {self.task}")
                self.task.unpause()
                return
            if self.task.first_run_alert and not self.task.config.get("_first_run_alert"):
                w = Dialog(_tr_app("Alert"), _tr_app(self.task.first_run_alert), self.window())
                w.yesButton.setText(_tr_app("Confirm"))
                w.cancelButton.setText(_tr_app("Cancel"))
                w.setContentCopyable(True)
                if w.exec():
                    self.task.config["_first_run_alert"] = self.task.first_run_alert
                else:
                    return
            og.app.start_controller.start(self.task)

        def stop_clicked(self) -> None:
            controller = getattr(getattr(og, "app", None), "start_controller", None)
            if _is_task_pending(self.task) and callable(getattr(controller, "cancel_task", None)):
                controller.cancel_task(self.task)
            self.task.disable()
            self.task.unpause()

        def pause_clicked(self) -> None:
            self.task.pause()

        def edit_clicked(self) -> None:
            og.main_window.edit_task_tab.load_task(self.task)
            switch = getattr(og.main_window, "switchTo", None) or getattr(og.main_window, "switch_to", None)
            if callable(switch):
                switch(og.main_window.edit_task_tab)

        def show_instructions(self) -> None:
            if instructions := getattr(self.task, "instructions", None):
                parts = re.split(r"(<a\s[^>]*>.*?</a>)", instructions, flags=re.DOTALL)
                for i, part in enumerate(parts):
                    if not part.startswith("<a "):
                        parts[i] = re.sub(r'(https?://[^\s<>"]+)', r'<a href="\1">\1</a>', part)
                html = "".join(parts).replace("\n", "<br>")
                w = Dialog(self.task.name, "", self.window())
                w.setContentCopyable(True)
                w.cancelButton.hide()
                w.contentLabel.setTextFormat(Qt.RichText)
                w.contentLabel.setOpenExternalLinks(True)
                w.contentLabel.setTextInteractionFlags(Qt.TextBrowserInteraction)
                w.contentLabel.setText(html)
                w.exec()

        def delete_task(self) -> None:
            w = MessageBox(
                self.tr("Delete Task"),
                self.tr("Are you sure you want to delete {}").format(self.task.name),
                self.window(),
            )
            if w.exec():
                og.task_manager.delete_task(self.task)

        def update_buttons(self, task=None) -> None:
            if task is None or task == self.task or self.onetime:
                has_instructions = bool(getattr(self.task, "instructions", None))
                self.instructions_button.setVisible(has_instructions)
                self.update_content()
                if self.onetime:
                    self._was_pending = _is_task_pending(self.task)
                    if self.task.enabled or self._was_pending:
                        if self.task.enabled and self.task.paused:
                            self.start_button.setText(self.tr("Resume"))
                            self.start_button.setVisible(True)
                            self.pause_button.setVisible(False)
                            self.stop_button.setVisible(True)
                        elif self.task.enabled and self.task.running:
                            self.start_button.setVisible(False)
                            self.stop_button.setVisible(True)
                            self.pause_button.setVisible(True)
                        else:
                            self.start_button.setVisible(False)
                            self.stop_button.setVisible(True)
                            self.pause_button.setVisible(False)
                    else:
                        self.start_button.setText(self.tr("Start"))
                        self.start_button.setVisible(True)
                        self.pause_button.setVisible(False)
                        self.stop_button.setVisible(False)
                elif self.enable_button:
                    self.enable_button.setChecked(bool(self.task.enabled))

        def check_changed(self, checked: bool) -> None:
            if checked:
                threading.Thread(target=self.task.enable, name="TaskEnable", daemon=True).start()
            else:
                self.task.disable()

    _register_module("ok.ui.qt.tasks.TaskCard", {"TaskCard": TaskCard})

    class TooltipTableWidget(TableWidget):
        def __init__(self, width_percentages=None) -> None:
            super().__init__()
            self.verticalHeader().setVisible(False)
            self.width_percentages = width_percentages
            self.horizontalHeader().setStretchLastSection(True)
            self.setWordWrap(True)

        def resizeEvent(self, event) -> None:
            super().resizeEvent(event)
            if self.width_percentages is not None:
                width = self.width()
                for i, percentage in enumerate(self.width_percentages):
                    self.setColumnWidth(i, int(width * percentage))

    _register_module("ok.ui.qt.tasks.TooltipTableWidget", {"TooltipTableWidget": TooltipTableWidget})

    class TaskTab(Tab):
        def __init__(self) -> None:
            super().__init__()
            self.keep_info_when_done = False
            self.current_task_name = ""
            self.last_task = None
            self.current_info_run = None
            self.dismissed_info_run = None
            self.task_info_table = TooltipTableWidget(width_percentages=[0.3, 0.7])
            self.task_info_table.setFixedHeight(300)
            self.task_info_container = self.add_card(self.tr("Choose Window"), self.task_info_table)
            self.close_info_button = ToolButton(FluentIcon.CLOSE, self.task_info_container)
            self.close_info_button.setFixedSize(28, 28)
            self.close_info_button.setToolTip(self.tr("Close"))
            self.close_info_button.clicked.connect(self.close_task_info)
            self.task_info_container.add_top_widget(self.close_info_button)

            self.task_cards_view = QWidget(self.view)
            self.taskCardLayout = ExpandCardLayout(self.task_cards_view)
            self.vBoxLayout.addWidget(self.task_cards_view)

            self.task_info_labels = [self.tr("Info"), self.tr("Value")]
            self.task_info_table.setColumnCount(len(self.task_info_labels))
            self.task_info_table.setHorizontalHeaderLabels(self.task_info_labels)
            self.update_info_table()

            self.timer = QTimer(self)
            self.task_info_container.hide()
            self.timer.timeout.connect(self.update_info_table)
            self.timer.start(1000)

        def create_task(self) -> None:
            pass

        def in_current_list(self, task) -> bool:
            return True

        def add_task_card(self, card: QWidget) -> None:
            self.taskCardLayout.addWidget(card)

        def remove_task_card(self, card: QWidget) -> None:
            self.taskCardLayout.removeWidget(card)

        @staticmethod
        def time_elapsed(start_time: float) -> str:
            if start_time > 0:
                elapsed_time = time.time() - start_time
                hours, remainder = divmod(elapsed_time, 3600)
                minutes, seconds = divmod(remainder, 60)
                return f"{int(hours)}h {int(minutes)}m {int(seconds)}s"
            return ""

        def update_info_table(self) -> None:
            executor = getattr(og, "executor", None)
            current_task = getattr(executor, "current_task", None) if executor is not None else None
            if current_task is not None and self.in_current_list(current_task):
                current_info_run = (id(current_task), getattr(current_task, "start_time", None))
                if current_info_run != self.current_info_run:
                    self.dismissed_info_run = None
                self.current_info_run = current_info_run
                self.last_task = current_task
            if self.current_info_run == self.dismissed_info_run and self.last_task is not None:
                self.task_info_container.hide()
                return
            if current_task is None and not self.keep_info_when_done:
                self.task_info_container.hide()
            else:
                self.update_task_info(self.last_task)

        def close_task_info(self) -> None:
            self.dismissed_info_run = self.current_info_run
            self.task_info_container.hide()

        def update_task_info(self, task: Any) -> None:
            status = self.tr("Running") if (task is not None and task.enabled) else self.tr("Completed")
            self.task_info_container.titleLabel.setText(status + self.current_task_name)
            if task is None or time.time() - getattr(task, "start_time", 0) < 2:
                return
            if not self.task_info_table.isVisible():
                self.task_info_container.show()
            info = task.info
            if task.enabled:
                self.current_task_name = (
                    f": {_tr_app(task.name)} {self.tr('Time Elapsed')}: {self.time_elapsed(task.start_time)}"
                )
            self.task_info_table.setRowCount(len(info))
            for row, (key, value) in enumerate(info.items()):
                if not self.task_info_table.item(row, 0):
                    self.task_info_table.setItem(row, 0, self.uneditable_item())
                self.task_info_table.item(row, 0).setText(_tr_app(key))
                if not self.task_info_table.item(row, 1):
                    self.task_info_table.setItem(row, 1, self.uneditable_item())
                self.task_info_table.item(row, 1).setText(_tr_app(value_to_string(value)))

        @staticmethod
        def uneditable_item() -> QTableWidgetItem:
            item = QTableWidgetItem()
            item.setFlags(item.flags() & ~Qt.ItemIsEditable)
            return item

    _register_module("ok.ui.qt.tasks.TaskTab", {"TaskTab": TaskTab})

    class OneTimeTaskTab(TaskTab):
        def __init__(self, is_standalone: bool = True, group_name: str | None = None) -> None:
            super().__init__()
            self.timer.setParent(self)
            self.is_standalone = is_standalone
            self.group_name = group_name
            self.card_widgets = []
            self.keep_info_when_done = True

            self.imported_file_name = None
            task_manager = getattr(og, "task_manager", None)
            imported_scripts = getattr(task_manager, "imported_scripts", {}) if task_manager is not None else {}
            for fn, imp in imported_scripts.items():
                if imp.get("script_name") == self.group_name:
                    self.imported_file_name = fn
                    break

            if self.imported_file_name:
                self.button_container = QWidget()
                self.btn_layout = QHBoxLayout(self.button_container)
                self.btn_layout.setContentsMargins(0, 10, 0, 0)
                self.btn_layout.addItem(QSpacerItem(40, 20, QSizePolicy.Expanding, QSizePolicy.Minimum))
                self.delete_btn = PushButton(self.tr("Delete Script"), self, FluentIcon.DELETE)
                self.delete_btn.clicked.connect(self.delete_script)
                self.btn_layout.addWidget(self.delete_btn)
                self.vBoxLayout.addWidget(self.button_container)

            self.refresh_ui()
            communicate.task_list_updated.connect(self.refresh_ui)
            callback = self.refresh_ui
            self.destroyed.connect(lambda *_: communicate.task_list_updated.disconnect(callback))

        def dispose(self) -> None:
            communicate.task_list_updated.disconnect(self.refresh_ui)
            for card in self.card_widgets:
                if hasattr(card, "dispose"):
                    card.dispose()

        def delete_script(self) -> None:
            w = MessageBox(
                self.tr("Confirm Delete"),
                self.tr('Are you sure you want to delete the script "{}"?').format(self.group_name),
                self.window(),
            )
            if w.exec():
                from ok.ui.qt.util.Alert import alert_error
                from ok.ui.qt.util.app import show_info_bar

                try:
                    og.task_manager.delete_imported_script(self.imported_file_name)
                    show_info_bar(
                        self.window(),
                        QCoreApplication.translate("PluginTab", "Restart the application to apply plugin changes."),
                    )
                except Exception as error:
                    alert_error(str(error))

        def refresh_ui(self) -> None:
            for w in self.card_widgets:
                self.remove_task_card(w)
                if hasattr(w, "dispose"):
                    w.dispose()
                w.deleteLater()
            self.card_widgets.clear()

            self.tasks = []
            executor = getattr(og, "executor", None)
            for task in getattr(executor, "onetime_tasks", None) or []:
                if not getattr(task, "visible", True):
                    continue
                task_group = getattr(task, "group_name", None)
                if (self.is_standalone and not task_group) or (self.group_name and task_group == self.group_name):
                    self.tasks.append(task)

            for task in self.tasks:
                task_card = TaskCard(task, True)
                self.card_widgets.append(task_card)
                self.add_task_card(task_card)

        def in_current_list(self, task: Any) -> bool:
            return bool(getattr(self, "tasks", None) and task in self.tasks)

    _register_module("ok.ui.qt.tasks.OneTimeTaskTab", {"OneTimeTaskTab": OneTimeTaskTab})

    class TriggerTaskTab(TaskTab):
        def __init__(self) -> None:
            super().__init__()
            self.card_widgets = []
            self.refresh_ui()
            communicate.task_list_updated.connect(self.refresh_ui)
            callback = self.refresh_ui
            self.destroyed.connect(lambda *_: communicate.task_list_updated.disconnect(callback))

        def dispose(self) -> None:
            communicate.task_list_updated.disconnect(self.refresh_ui)
            for card in self.card_widgets:
                if hasattr(card, "dispose"):
                    card.dispose()

        def refresh_ui(self) -> None:
            for w in self.card_widgets:
                self.remove_task_card(w)
                if hasattr(w, "dispose"):
                    w.dispose()
                w.deleteLater()
            self.card_widgets.clear()

            executor = getattr(og, "executor", None)
            for task in getattr(executor, "trigger_tasks", None) or []:
                if not getattr(task, "visible", True):
                    continue
                task_card = TaskCard(task, False)
                self.card_widgets.append(task_card)
                self.add_task_card(task_card)

        def in_current_list(self, task: Any) -> bool:
            executor = getattr(og, "executor", None)
            return bool(
                executor is not None
                and task in getattr(executor, "trigger_tasks", ())
                and getattr(task, "visible", True)
            )

    _register_module("ok.ui.qt.tasks.TriggerTaskTab", {"TriggerTaskTab": TriggerTaskTab})


def _install_settings_start_about_modules() -> None:
    import qfluentwidgets
    from ok import Config, ConfigOption, og
    from ok.ui.qt.common.config import cfg
    from ok.ui.qt.common.icons import resolve_icon
    from ok.ui.qt.common.OKIcon import OKIcon
    from ok.ui.qt.tasks.ConfigCard import ConfigCard
    from ok.ui.qt.util.Alert import alert_info
    from ok.ui.qt.widget.Tab import Tab
    from ok.util.GlobalConfig import APP_LAUNCHER_OPTION_NAME
    from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, QUrl
    from PySide6.QtGui import QDesktopServices, QFontMetrics
    from PySide6.QtWidgets import (
        QApplication,
        QHBoxLayout,
        QListWidget,
        QSizePolicy,
        QSpacerItem,
        QVBoxLayout,
        QWidget,
    )
    from qfluentwidgets import (
        BodyLabel,
        ComboBoxSettingCard,
        FluentIcon,
        IndicatorPosition,
        InfoBar,
        OptionsSettingCard,
        PrimaryPushButton,
        PushButton,
        SettingCard,
        SettingCardGroup,
        SwitchButton,
    )

    class GlobalConfigCard(ConfigCard):
        def __init__(self, config: Config, option: ConfigOption) -> None:
            super().__init__(
                None,
                option.name,
                config,
                option.description,
                option.default_config,
                option.config_description,
                option.config_type,
                resolve_icon(option.icon),
            )

        def reset_clicked(self) -> None:
            self.config.reset_to_default()
            self.update_config()

        def has_key(self, key: str) -> bool:
            return key in self.config

    _register_module("ok.ui.qt.settings.GlobalConfigCard", {"GlobalConfigCard": GlobalConfigCard})

    def _tr_setting_text(text: Any) -> str:
        if not text:
            return "" if text is None else str(text)
        s = str(text)
        app = getattr(og, "app", None)
        if app is not None and callable(getattr(app, "tr", None)):
            res = app.tr(s)
            if res != s:
                return res
        qm = QCoreApplication.translate("app", s)
        return qm if qm != s else s

    class _BoolSettingCard(SettingCard):
        def __init__(self, config: Config, key: str, description: str, icon_val: Any) -> None:
            super().__init__(resolve_icon(icon_val), _tr_setting_text(key), _tr_setting_text(description))
            self.config = config
            self.key = key
            self.switch_button = SwitchButton(parent=self, indicatorPos=IndicatorPosition.RIGHT)
            self.switch_button.setOnText(QCoreApplication.translate("LabelAndSwitchButton", "Yes"))
            self.switch_button.setOffText(QCoreApplication.translate("LabelAndSwitchButton", "No"))
            with QSignalBlocker(self.switch_button):
                self.switch_button.setChecked(bool(config.get(key)))
            self.switch_button.checkedChanged.connect(self._on_changed)
            self.hBoxLayout.addWidget(self.switch_button, 0, Qt.AlignRight | Qt.AlignVCenter)
            self.hBoxLayout.addSpacing(4)

        def _on_changed(self, checked: bool) -> None:
            self.config[self.key] = bool(checked)

        def update_value(self) -> None:
            val = bool(self.config.get(self.key))
            if self.switch_button.isChecked() != val:
                with QSignalBlocker(self.switch_button):
                    self.switch_button.setChecked(val)

        def update_config(self) -> None:
            self.update_value()

        def has_key(self, key: str) -> bool:
            return key == self.key

    class _ScopedGlobalConfigCard(ConfigCard):
        def __init__(
            self,
            config: Config,
            option: ConfigOption,
            title_key: str,
            description: str,
            group_keys: list[str],
            toggle_key: str | None = None,
        ) -> None:
            self._group_keys = list(group_keys)
            self._toggle_key = toggle_key
            raw_type = option.config_type or {}
            all_keys = [
                k
                for k in dict.fromkeys([*list(config), *list(option.default_config or {}), *list(raw_type)])
                if not str(k).startswith("_")
            ]
            group_set = set(self._group_keys)
            scoped_type: dict[str, Any] = {}
            for k in all_keys:
                if k not in group_set:
                    scoped_type[k] = {"hidden": True}
                elif k in raw_type and isinstance(raw_type[k], dict):
                    cleaned = dict(raw_type[k])
                    raw_sub = cleaned.get("sub_configs")
                    if isinstance(raw_sub, dict):
                        scoped_sub: dict[Any, list[str]] = {}
                        for choice, child_vals in raw_sub.items():
                            seq = [child_vals] if isinstance(child_vals, str) else list(child_vals or [])
                            kept = [c for c in seq if c in group_set]
                            if kept:
                                scoped_sub[choice] = kept
                        if scoped_sub:
                            cleaned["sub_configs"] = scoped_sub
                        else:
                            cleaned.pop("sub_configs", None)
                    if cleaned:
                        scoped_type[k] = cleaned
            defaults = option.default_config or {}
            scoped_defaults = {k: defaults[k] for k in self._group_keys if k in defaults}
            super().__init__(
                None,
                title_key,
                config,
                description,
                scoped_defaults,
                option.config_description,
                scoped_type,
                resolve_icon(option.icon),
            )
            self.enable_switch = None
            if toggle_key is not None and isinstance(config.get_default(toggle_key), bool):
                self.enable_switch = SwitchButton(parent=self.card)
                self.enable_switch.setOnText(QCoreApplication.translate("TaskCard", "Enabled"))
                self.enable_switch.setOffText(QCoreApplication.translate("TaskCard", "Disabled"))
                with QSignalBlocker(self.enable_switch):
                    self.enable_switch.setChecked(bool(config.get(toggle_key)))
                self.enable_switch.checkedChanged.connect(self._on_header_switch_changed)
                expand_idx = self.card.hBoxLayout.indexOf(self.card.expandButton)
                if expand_idx >= 0:
                    self.card.hBoxLayout.insertWidget(expand_idx, self.enable_switch, 0, Qt.AlignVCenter)
                else:
                    self.card.addWidget(self.enable_switch)
                inner_row = self.config_widget_by_key.get(toggle_key)
                inner_sw = getattr(inner_row, "switch_button", None)
                if inner_sw is not None and hasattr(inner_sw, "checkedChanged"):
                    inner_sw.checkedChanged.connect(self._sync_header_switch)

        def _sync_header_switch(self, *_args: Any) -> None:
            if self.enable_switch is not None and self._toggle_key is not None:
                val = bool(self.config.get(self._toggle_key))
                if self.enable_switch.isChecked() != val:
                    with QSignalBlocker(self.enable_switch):
                        self.enable_switch.setChecked(val)

        def _on_header_switch_changed(self, checked: bool) -> None:
            if self._toggle_key is None:
                return
            self.config[self._toggle_key] = bool(checked)
            inner_row = self.config_widget_by_key.get(self._toggle_key)
            if inner_row is not None and hasattr(inner_row, "update_value"):
                inner_row.update_value()
            self._ConfigContentMixin__apply_sub_config_visibility()

        def reset_clicked(self) -> None:
            for key in self._group_keys:
                if not str(key).startswith("_"):
                    self.config[key] = self.config.get_default(key)
            self.update_config()
            self._sync_header_switch()

        def has_key(self, key: str) -> bool:
            return key in self._group_keys

    class GlobalConfigTab(Tab):
        """Endfield numbered entry page for global config tabs (such as Notification)."""

        def __init__(self, config: Config, option: ConfigOption, parent=None) -> None:
            super().__init__()
            if parent is not None:
                self.setParent(parent)
            self.config = config
            self.option = option
            self.config_groups: list[Any] = []
            self._standalone_widgets: dict[str, Any] = {}
            self.task_cards_view = QWidget(self.view)
            self.taskCardLayout = QVBoxLayout(self.task_cards_view)
            self.taskCardLayout.setContentsMargins(0, 0, 0, 0)
            self.taskCardLayout.setSpacing(0)
            self.vBoxLayout.addWidget(self.task_cards_view)
            self._build_cards()

        def page(self):
            return self

        def _build_cards(self) -> None:
            raw_type = self.option.config_type or {}
            desc_map = self.option.config_description or {}
            all_keys = [
                k
                for k in dict.fromkeys([*list(self.config), *list(self.option.default_config or {}), *list(raw_type)])
                if not str(k).startswith("_")
                and not (isinstance(raw_type.get(k), dict) and raw_type[k].get("hidden", False))
            ]
            direct_sub_map: dict[str, list[str]] = {}
            controlled: set[str] = set()
            for k in all_keys:
                meta = raw_type.get(k)
                sub_cfgs = meta.get("sub_configs") if isinstance(meta, dict) else None
                if isinstance(sub_cfgs, dict):
                    children: list[str] = []
                    for vals in sub_cfgs.values():
                        seq = [vals] if isinstance(vals, str) else list(vals or [])
                        for child in seq:
                            if child in all_keys and child not in children:
                                children.append(child)
                                controlled.add(child)
                    if children:
                        direct_sub_map[k] = children

            if not direct_sub_map:
                card = GlobalConfigCard(self.config, self.option)
                self.taskCardLayout.addWidget(card)
                self.config_groups.append(card)
                return

            roots = [k for k in all_keys if k in direct_sub_map and k not in controlled]

            def _collect_descendants(start: str) -> list[str]:
                result: list[str] = []
                seen: set[str] = {start}
                queue = list(direct_sub_map.get(start, ()))
                while queue:
                    cur = queue.pop(0)
                    if cur in seen:
                        continue
                    seen.add(cur)
                    result.append(cur)
                    for nxt in direct_sub_map.get(cur, ()):
                        if nxt not in seen:
                            queue.append(nxt)
                return result

            sub_map: dict[str, list[str]] = {}
            claimed: set[str] = set()
            has_shared_child = False
            for r in roots:
                desc = _collect_descendants(r)
                group_keys = {r, *desc}
                if claimed & group_keys:
                    has_shared_child = True
                    break
                claimed |= group_keys
                sub_map[r] = desc

            if not roots or has_shared_child or (controlled - claimed):
                card = GlobalConfigCard(self.config, self.option)
                self.taskCardLayout.addWidget(card)
                self.config_groups.append(card)
                return

            ungrouped_non_bool: list[str] = []
            first_bool_used_option_desc = False
            for k in all_keys:
                if k in controlled:
                    continue
                if k in sub_map:
                    sub_keys = sub_map[k]
                    desc = desc_map.get(k) or ""
                    card = _ScopedGlobalConfigCard(
                        self.config,
                        self.option,
                        k,
                        desc,
                        [k, *sub_keys],
                        toggle_key=k,
                    )
                    self.taskCardLayout.addWidget(card)
                    self.config_groups.append(card)
                elif isinstance(self.config.get_default(k), bool):
                    desc = desc_map.get(k) or (self.option.description if not first_bool_used_option_desc else "")
                    first_bool_used_option_desc = True
                    bool_card = _BoolSettingCard(self.config, k, desc or "", self.option.icon)
                    self.taskCardLayout.addWidget(bool_card)
                    self.config_groups.append(bool_card)
                    self._standalone_widgets[k] = bool_card
                else:
                    ungrouped_non_bool.append(k)

            if ungrouped_non_bool:
                misc_card = _ScopedGlobalConfigCard(
                    self.config,
                    self.option,
                    self.option.name,
                    self.option.description or "",
                    ungrouped_non_bool,
                )
                self.taskCardLayout.addWidget(misc_card)
                self.config_groups.append(misc_card)

        @property
        def config_widget_by_key(self) -> dict[str, Any]:
            merged = dict(self._standalone_widgets)
            for card in self.config_groups:
                by_key = getattr(card, "config_widget_by_key", None)
                if isinstance(by_key, dict):
                    merged.update(by_key)
            return merged

        def has_key(self, key: str) -> bool:
            return key in self.config

        def goto_config(self, key: str) -> None:
            for card in self.config_groups:
                if hasattr(card, "setExpand") and hasattr(card, "has_key") and card.has_key(key):
                    card.setExpand(True)
                    return

        def reset_clicked(self) -> None:
            self.config.reset_to_default()
            for card in self.config_groups:
                if hasattr(card, "update_config"):
                    card.update_config()
                if hasattr(card, "_sync_header_switch"):
                    card._sync_header_switch()

    _register_module("ok.ui.qt.settings.GlobalConfigTab", {"GlobalConfigTab": GlobalConfigTab})

    class SettingTab(Tab):
        def __init__(self) -> None:
            super().__init__()
            self.basic_group = SettingCardGroup(self.tr("App Config"))
            self.vBoxLayout.addWidget(self.basic_group)

            self.languageCard = ComboBoxSettingCard(
                cfg.language,
                FluentIcon.LANGUAGE,
                self.tr("Language"),
                self.tr("Set your preferred language"),
                texts=[
                    "简体中文",
                    "繁體中文",
                    "English",
                    "Español",
                    "日本語",
                    "한국어",
                    self.tr("Use system setting"),
                ],
                parent=self.basic_group,
            )
            self.themeCard = OptionsSettingCard(
                cfg.themeMode,
                FluentIcon.BRUSH,
                self.tr("Application Theme"),
                self.tr("Change the appearance of the application"),
                texts=[
                    self.tr("Light"),
                    self.tr("Dark"),
                    self.tr("Use system setting"),
                ],
                parent=self.basic_group,
            )
            self.config_groups = []
            self.__initWidget()

        def page(self):
            return self

        def __initWidget(self) -> None:
            self.basic_group.addSettingCard(self.themeCard)
            self.basic_group.addSettingCard(self.languageCard)
            self.add_global_config()
            cfg.appRestartSig.connect(self.__showRestartTooltip)
            self.themeCard.optionChanged.connect(self.__on_theme_option_changed)

        def __on_theme_option_changed(self, ci: Any) -> None:
            selected = cfg.get(ci)
            setting_mod.setTheme(selected)
            cfg.set_theme_mode(getattr(selected, "value", selected))
            cfg.save()

        def goto_config(self, key: str) -> None:
            for card in self.config_groups:
                card.setExpand(card.has_key(key))

        def add_global_config(self) -> None:
            executor = getattr(og, "executor", None)
            global_cfg = getattr(executor, "global_config", None) if executor is not None else None
            global_configs = list(global_cfg.get_all_visible_configs()) if global_cfg is not None else []
            if global_configs:
                global_configs.sort(key=lambda item: item[0] != APP_LAUNCHER_OPTION_NAME)
                for name, config, option in global_configs:
                    if getattr(option, "show_at_tab", False):
                        continue
                    card = GlobalConfigCard(config, option)
                    if name == "Basic Options":
                        card.setExpand(True)
                    self.basic_group.addSettingCard(card)
                    self.config_groups.append(card)

        def __showRestartTooltip(self) -> None:
            InfoBar.success(
                self.tr("Updated successfully"),
                self.tr("Configuration takes effect after restart"),
                duration=1500,
                parent=self,
            )

    setting_mod = _register_module(
        "ok.ui.qt.settings.SettingTab",
        {"SettingTab": SettingTab, "setTheme": qfluentwidgets.setTheme},
    )

    class StartCard(SettingCard):
        def __init__(self, exit_event=None) -> None:
            super().__init__(FluentIcon.PLAY, "", "")
            self.exit_event = exit_event
            self.status_bar = BodyLabel("", self)
            self.hBoxLayout.addWidget(self.status_bar, 0, Qt.AlignRight)
            self.capture_button = PushButton(FluentIcon.CAMERA, self.tr("Capture"), self)
            self.refresh_button = PushButton(FluentIcon.SYNC, self.tr("Refresh"), self)
            self.start_button = PrimaryPushButton(FluentIcon.PLAY, self.tr("Start"), self)
            for btn in (self.capture_button, self.refresh_button, self.start_button):
                self.hBoxLayout.addWidget(btn, 0, Qt.AlignRight)
                self.hBoxLayout.addSpacing(8)

        def update_status(self) -> None:
            pass

    _register_module("ok.ui.qt.start.StartCard", {"StartCard": StartCard})

    class StartTab(Tab):
        def __init__(self, config: dict | None = None, exit_event=None) -> None:
            super().__init__()
            self.config = config or {}
            self.exit_event = exit_event
            self.start_card = StartCard(exit_event)
            self.add_widget(self.start_card)

            self.selector_widget = QWidget(self.view)
            selector_layout = QHBoxLayout(self.selector_widget)
            selector_layout.setContentsMargins(0, 0, 0, 0)
            selector_layout.setSpacing(12)
            self.device_list = QListWidget(self.selector_widget)
            self.capture_list = QListWidget(self.selector_widget)
            self.interaction_list = QListWidget(self.selector_widget)
            for view in (self.device_list, self.capture_list, self.interaction_list):
                selector_layout.addWidget(view, 1)
            self.add_widget(self.selector_widget)

            self.debug_widget = QWidget(self.view)
            self.debug_layout = QHBoxLayout(self.debug_widget)
            self.debug_layout.setContentsMargins(0, 0, 0, 0)
            self.debug_layout.setSpacing(8)
            self.overlay_switch = SwitchButton(self.debug_widget)
            self.export_log_button = PushButton(FluentIcon.SAVE, self.tr("Export Logs"), self.debug_widget)
            self.debug_layout.addWidget(self.export_log_button)
            self.debug_layout.addWidget(self.overlay_switch)
            self.debug_layout.addStretch(1)
            self.add_card(self.tr("Debug"), self.debug_widget)

    _register_module("ok.ui.qt.start.StartTab", {"StartTab": StartTab})

    class LinksBar(QWidget):
        def __init__(self, app_config: dict) -> None:
            super().__init__()
            self.link_config = app_config.get("links") or {}
            self.layout = QHBoxLayout()
            self.layout.addItem(QSpacerItem(0, 0, QSizePolicy.Expanding, QSizePolicy.Minimum))
            self.version_label = BodyLabel()
            self.layout.addWidget(self.version_label)

            if github_url := self.get_url("github"):
                self.github_button = PushButton(self.tr("GitHub"), icon=FluentIcon.GITHUB)
                self.github_button.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(github_url)))
                self.layout.addWidget(self.github_button, alignment=Qt.AlignRight, stretch=0)
            if self.get_url("download"):
                self.download_button = PushButton(self.tr("Download"), icon=FluentIcon.DOWNLOAD)
                self.download_button.clicked.connect(lambda: self.open_url("download"))
                self.layout.addWidget(self.download_button, alignment=Qt.AlignRight, stretch=0)
            if self.get_url("discord"):
                self.discord_button = PushButton(self.tr("Discord"), icon=OKIcon.DISCORD)
                self.discord_button.clicked.connect(lambda: self.open_url("discord"))
                self.layout.addWidget(self.discord_button, alignment=Qt.AlignRight, stretch=0)
            if self.get_url("qq_group"):
                btn = PushButton("QQ群", icon=FluentIcon.CHAT)
                btn.clicked.connect(lambda: self.open_url("qq_group"))
                self.layout.addWidget(btn, alignment=Qt.AlignRight, stretch=0)
            if self.get_url("qq_channel"):
                btn = PushButton("QQ频道", icon=FluentIcon.CHAT)
                btn.clicked.connect(lambda: self.open_url("qq_channel"))
                self.layout.addWidget(btn, alignment=Qt.AlignRight, stretch=0)
            if self.get_url("faq"):
                btn = PushButton(self.tr("FAQ"), icon=FluentIcon.QUESTION)
                btn.clicked.connect(lambda: self.open_url("faq"))
                self.layout.addWidget(btn, alignment=Qt.AlignRight, stretch=0)
            if self.get_url("share"):
                self.share_button = PushButton(self.tr("Share"), icon=FluentIcon.SHARE)
                self.share_button.clicked.connect(self.share)
                self.layout.addWidget(self.share_button, alignment=Qt.AlignRight, stretch=0)
            if self.get_url("sponsor"):
                self.sponsor_button = PushButton(self.tr("Sponsor"), icon=OKIcon.HEART)
                self.sponsor_button.clicked.connect(lambda: self.open_url("sponsor"))
                self.layout.addWidget(self.sponsor_button, alignment=Qt.AlignRight, stretch=0)

            self.setLayout(self.layout)

        def share(self) -> None:
            app = QApplication.instance() or QApplication([])
            app.clipboard().setText(self.get_url("share") or "")
            alert_info(self.tr("Share Link copied to clipboard"))

        def open_url(self, url_name: str) -> None:
            if url := self.get_url(url_name):
                QDesktopServices.openUrl(QUrl(url))

        def get_url(self, url_name: str) -> str | None:
            if self.link_config:
                from ok.ui.qt.util.app import get_localized_app_config

                return get_localized_app_config(self.link_config, url_name)
            return None

    _register_module("ok.ui.qt.about.LinksBar", {"LinksBar": LinksBar})

    class ProjectCard(SettingCard):
        def __init__(self, name: str, url: str, website: str | None = None, parent=None) -> None:
            super().__init__(FluentIcon.GITHUB, name, url)
            self.setParent(parent)
            self.url = url
            self.iconLabel.hide()
            self.contentLabel.setMinimumWidth(0)
            self.contentLabel.setMaximumWidth(150)
            self.contentLabel.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
            self.contentLabel.setText(
                QFontMetrics(self.contentLabel.font()).elidedText(url, Qt.TextElideMode.ElideMiddle, 320)
            )
            self.contentLabel.setToolTip(url)
            self.setMinimumWidth(0)
            self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            for label in (self.titleLabel, self.contentLabel):
                font = label.font()
                font.setPointSize(7)
                label.setFont(font)
            self.hBoxLayout.setSpacing(6)
            self.github_button = PushButton(self.tr("GitHub"), self, icon=FluentIcon.GITHUB)
            self.github_button.clicked.connect(self.open_url)
            self.hBoxLayout.addWidget(self.github_button)
            self.website = website
            if website:
                self.download_button = PushButton(self.tr("Download"), self, icon=FluentIcon.DOWNLOAD)
                self.download_button.clicked.connect(self.open_website)
                self.hBoxLayout.addWidget(self.download_button)
            self.hBoxLayout.addSpacing(11)
            self.setFixedHeight(72)

        def open_url(self) -> None:
            QDesktopServices.openUrl(QUrl(self.url))

        def open_website(self) -> None:
            if self.website:
                QDesktopServices.openUrl(QUrl(self.website))

    _register_module("ok.ui.qt.about.ProjectCard", {"ProjectCard": ProjectCard})


def register_ok_qt_compat_finder() -> None:
    """Register the stdlib-only MetaPathFinder without importing Qt or ok."""
    global _FINDER_REGISTERED
    if not _FINDER_REGISTERED:
        if not any(isinstance(finder, _OkQtCompatFinder) for finder in sys.meta_path):
            sys.meta_path.insert(0, _OkQtCompatFinder())
        _FINDER_REGISTERED = True
    if "ok.ui.qt.common.config" in sys.modules and not _CONFIG_BRIDGED:
        _install_config_compat()
    if "ok.ui.qt.util.app" in sys.modules and not _UTIL_APP_PATCHED and not _EXECUTING_UTIL_APP:
        _patch_util_app_module(sys.modules["ok.ui.qt.util.app"])


def install_ok_qt_compat() -> None:
    """Idempotently install ok.gui forwarding and ok.ui.qt 2.x widget shims."""
    global _COMPAT_INSTALLED, _BUILDING_COMPAT
    register_ok_qt_compat_finder()
    if _COMPAT_INSTALLED or _BUILDING_COMPAT:
        return

    _BUILDING_COMPAT = True
    try:
        _mute_qfluent_promo()
        try:
            ok_pkg = importlib.import_module("ok")
            qt_pkg = importlib.import_module("ok.ui.qt")
        except Exception:
            return

        sys.modules.setdefault("ok.gui", qt_pkg)
        ok_pkg.gui = qt_pkg

        _install_config_compat()
        _install_common_and_widget_modules()
        _install_task_modules()
        _install_settings_start_about_modules()
        _COMPAT_INSTALLED = True
    finally:
        _BUILDING_COMPAT = False

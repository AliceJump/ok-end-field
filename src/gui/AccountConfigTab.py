from __future__ import annotations

import copy
from collections import OrderedDict
from typing import Any, ClassVar

from ok.ui.qt.Communicate import communicate
from ok.ui.qt.tasks.ConfigCard import ConfigCard, og
from ok.ui.qt.tasks.LabelAndWidget import LabelAndWidget
from ok.ui.qt.widget.CustomTab import CustomTab
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QBoxLayout, QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget
from qfluentwidgets import (
    BodyLabel,
    ComboBox,
    ExpandSettingCard,
    FluentIcon,
    LineEdit,
    NavigationItemPosition,
    PrimaryPushButton,
    PushButton,
    SwitchButton,
    TextEdit,
)

from src.core.base_mixin.account_override_mixin import AccountOverrideMixin
from src.core.global_config_store import (
    KEY_CONFIG_DEFAULTS,
    KEY_CONFIG_NAME,
    ZIP_LINE_CONFIG_DESCRIPTION,
    ZIP_LINE_CONFIG_NAME,
    ZIP_LINE_CONFIG_TYPE,
    ZIP_LINE_DEFAULT_CONFIG,
    get_global_config,
)
from src.icons import Icons
from src.tasks.account.account_scope_store import (
    get_account_map_content,
    load_overrides,
    parse_account_list_text,
    sync_account_list_text,
    update_overrides,
)

_MSG_SELECT_ACCOUNT_FIRST = "请先选择账号"
_MSG_SAVE_ACCOUNT_FAILED = "保存账号配置失败，请重试"


class GlobalZipLineConfigProxy:
    """Expose the global zipline schema in the per-account editor."""

    name = "滑索配置"
    icon = FluentIcon.SETTING
    account_override_name = ZIP_LINE_CONFIG_NAME
    support_multi_account = True
    running = False
    default_config = ZIP_LINE_DEFAULT_CONFIG
    config = get_global_config(ZIP_LINE_CONFIG_NAME)
    config_description = ZIP_LINE_CONFIG_DESCRIPTION
    config_type = ZIP_LINE_CONFIG_TYPE
    account_config_blacklist: ClassVar = set()
    account_config_whitelist: ClassVar = set()
    account_config_defaults: ClassVar = {}
    account_config_description: ClassVar = {}
    account_config_type: ClassVar = {}


class GlobalKeyConfigProxy:
    """Expose the global hotkey schema in the per-account editor."""

    name = "键位配置"
    icon = Icons.Keyboard
    account_override_name = KEY_CONFIG_NAME
    support_multi_account = True
    running = False
    default_config = KEY_CONFIG_DEFAULTS
    config = get_global_config(KEY_CONFIG_NAME)
    config_description: ClassVar = {}
    config_type: ClassVar = {}
    account_config_blacklist: ClassVar = set()
    account_config_whitelist: ClassVar = set()
    account_config_defaults: ClassVar = {}
    account_config_description: ClassVar = {}
    account_config_type: ClassVar = {}


class InMemoryConfig(dict):
    """A lightweight config object used by ConfigCard for account overrides."""

    def __init__(self, initial: dict[str, Any], defaults: dict[str, Any]):
        super().__init__(initial)
        self.default = defaults

    def get_default(self, key):
        """Get the default value for a configuration key."""
        return self.default.get(key)

    def has_user_config(self):
        """Check if any user-defined (non-internal) configuration keys exist."""
        return any(not str(key).startswith("_") for key in self.keys())


class AccountConfigTab(CustomTab):
    """Tab for managing per-account configuration overrides and account list."""

    ALWAYS_HIDDEN_CONFIG_KEYS: ClassVar = {"多账户模式", "多账户独立配置", "账号列表"}

    # 启动后空闲预热：提前完成账号页首屏构建，消除首次切换到本页的卡顿。
    # 与 GlobalConfigTab.PREBUILD_DELAY_MS 错开，避免两个页面的构建负载叠加。
    PREBUILD_DELAY_MS = 4500

    def __init__(self):
        super().__init__()
        self._loaded_once = False
        self._building = False
        QTimer.singleShot(self.PREBUILD_DELAY_MS, self, self._prewarm_refresh)

        self.overrides_data: dict[str, Any] = {"accounts": {}}
        self.task_map: dict[str, Any] = {}
        self.current_virtual_config: InMemoryConfig | None = None
        self.current_task = None
        self.current_account_key = ""
        self.current_account_name = ""
        self.current_editable_keys: list[str] = []
        self.current_original_values: dict[str, Any] = {}
        self.current_editor_card = None
        self.current_account_list_value = ""
        self.current_map_account_key = ""
        self.current_map_value = ""
        self._editor_cards: OrderedDict[tuple[Any, ...], ConfigCard] = OrderedDict()
        self._task_expand_state: dict[str, bool] = {}
        self.account_display_to_key: dict[str, str] = {}
        self.account_display_to_name: dict[str, str] = {}

        self._build_ui()
        communicate.task.connect(self._on_task_state_changed)

    @property
    def name(self):
        """Get the tab name key for translation."""
        # MainWindow 会对 tab 的 name 统一调用 self.app.tr(name)，
        # 这里必须返回源 key（"账号配置"）而非已翻译文本，
        # 否则会对翻译结果二次 tr()，把繁体 key 当作待翻译字符串收集进 ok.po。
        return "账号配置"

    @property
    def position(self):
        """Get the navigation position for this tab."""
        return NavigationItemPosition.TOP

    @property
    def add_after_default_tabs(self):
        """Indicate whether this tab should be added after default tabs."""
        return False

    @property
    def icon(self):
        """Get the icon for this tab."""
        return FluentIcon.PEOPLE

    def showEvent(self, event):
        """Handle widget show event, loading or syncing configuration data."""
        super().showEvent(event)
        if not self._loaded_once and self.executor is not None:
            self._loaded_once = True
            # 首次加载：选择器先立即就绪，重的编辑卡片渲染延后一拍，
            # 保证切换到本页瞬间不被阻塞。
            self.refresh_from_source(defer_render=True)
        elif self.executor is not None:
            self.sync_from_source()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        direction = QBoxLayout.TopToBottom if self.viewport().width() < 700 else QBoxLayout.LeftToRight
        for row in getattr(self, "_action_rows", ()):
            row.layout.setDirection(direction)

    def _prewarm_refresh(self):
        """启动空闲时预热账号页首屏，效果等同首次 showEvent 的加载。"""
        if self._loaded_once or self.executor is None:
            # executor 未注入（预热早于 MainWindow 初始化）时留待首次 showEvent 处理
            return
        self._loaded_once = True
        self.refresh_from_source()

    def sync_from_source(self):
        """Synchronize account configuration from the source without rebuilding task list."""
        if not self._flush_pending_changes_before_switch():
            return
        self._building = True
        try:
            self.overrides_data = load_overrides()
            account_list = str(self.overrides_data.get("account_list_text", "") or "")
            if self.account_list_edit.toPlainText() == self.current_account_list_value:
                self.account_list_edit.setPlainText(account_list)
            self.current_account_list_value = account_list
            self.rebuild_account_selector()
            self.rebuild_task_selector()
            self.load_current_map_content()
            self.render_task_editor()
        finally:
            self._building = False

    def _build_ui(self):
        tip = BodyLabel(
            og.app.tr(
                "按账号和任务配置独立参数。先选账号，再选任务，下面会自动出现该任务的属性控件。"
                "账号列表每行填写一个手机号；若一行包含逗号，只使用逗号前的账号内容。"
                "切换账号时按登录界面可见的手机号前三位和后四位匹配；若可见号码重复，则结合『最近』标识与切换前账号确认目标。"
            )
        )
        tip.setWordWrap(True)
        tip.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        tip.setObjectName("accountHint")
        self.vBoxLayout.addWidget(tip)

        base_widget = QWidget()
        base_layout = QVBoxLayout(base_widget)
        base_layout.setContentsMargins(0, 0, 0, 0)
        base_layout.setSpacing(0)

        account_list_row = LabelAndWidget("账号列表", "每行一个手机号；逗号后内容忽略")
        account_list_row.setProperty("configFirst", True)
        self.account_list_edit = TextEdit()
        self.account_list_edit.setMinimumWidth(160)
        self.account_list_edit.setMaximumWidth(420)
        self.account_list_edit.setFixedHeight(120)
        self.account_list_edit.setPlaceholderText(og.app.tr("手机号A\n手机号B"))
        account_list_row.add_widget(self.account_list_edit, stretch=0)
        base_layout.addWidget(account_list_row)

        base_action_row = LabelAndWidget("账号列表操作")
        base_action_layout = QHBoxLayout()
        base_action_layout.setContentsMargins(0, 0, 0, 0)
        base_action_layout.setSpacing(8)
        base_action_layout.addStretch(1)
        self.save_base_button = PrimaryPushButton(og.app.tr("保存账号列表"))
        base_action_layout.addWidget(self.save_base_button)
        base_action_row.add_layout(base_action_layout, stretch=1)
        base_layout.addWidget(base_action_row)

        self.base_card = ExpandSettingCard(FluentIcon.PEOPLE, og.app.tr("账号基础设置"), parent=self.view)
        self.base_card.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.base_card.viewLayout.addWidget(base_widget)
        self.base_card._endfield_commit = self.save_base_settings
        self.base_card._adjustViewSize()
        self.vBoxLayout.addWidget(self.base_card)

        selector_widget = QWidget()
        selector_layout = QVBoxLayout(selector_widget)
        selector_layout.setContentsMargins(0, 0, 0, 0)
        selector_layout.setSpacing(0)

        account_selector_row = LabelAndWidget("账号", "从账号列表或已有覆盖中选择")
        account_selector_row.setProperty("configFirst", True)
        self.account_selector = ComboBox()
        self.account_selector.setMinimumWidth(220)
        account_selector_row.add_widget(self.account_selector, stretch=0)
        selector_layout.addWidget(account_selector_row)

        map_content_row = LabelAndWidget(
            "地图同步 content",
            "当前账号的 hg/check data.content 值，用于官方地图位置同步",
        )
        map_content_layout = QHBoxLayout()
        map_content_layout.setContentsMargins(0, 0, 0, 0)
        map_content_layout.setSpacing(8)
        # 保留隐藏输入框承载当前账号已持久化的完整 content，避免破坏历史值与既有保存路径
        self.map_content_edit = LineEdit(self)
        self.map_content_edit.setEchoMode(LineEdit.EchoMode.Password)
        self.map_content_edit.hide()
        self.map_content_status_label = BodyLabel(og.app.tr("未选择账号"))
        self.fetch_map_content_button = PushButton(og.app.tr("登录森空岛绑定"))
        self.fetch_map_content_button.setIcon(FluentIcon.GLOBE)
        self.clear_map_content_button = PushButton(og.app.tr("清除绑定"))
        self.clear_map_content_button.setIcon(FluentIcon.DELETE)
        self.clear_map_content_button.setEnabled(False)
        map_content_layout.addWidget(self.map_content_status_label, stretch=0)
        map_content_layout.addWidget(self.fetch_map_content_button, stretch=0)
        map_content_layout.addWidget(self.clear_map_content_button, stretch=0)
        map_content_row.add_layout(map_content_layout, stretch=0)
        selector_layout.addWidget(map_content_row)

        task_selector_row = LabelAndWidget("任务", "选择任务后自动渲染属性控件")
        self.task_selector = ComboBox()
        self.task_selector.setMinimumWidth(280)
        task_selector_row.add_widget(self.task_selector, stretch=0)
        selector_layout.addWidget(task_selector_row)

        view_row = LabelAndWidget("视图", "开启后仅显示与原配置不同的项")
        self.only_diff_switch = SwitchButton()
        self.only_diff_switch.setOnText(og.app.tr("仅差异"))
        self.only_diff_switch.setOffText(og.app.tr("全部"))
        view_row.add_widget(self.only_diff_switch, stretch=0)
        selector_layout.addWidget(view_row)

        action_row = LabelAndWidget("账号任务覆盖操作")
        action_layout = QHBoxLayout()
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(8)
        action_layout.addStretch(1)
        self.save_current_config_button = PrimaryPushButton(og.app.tr("保存当前账号配置"))
        self.clear_task_override_button = PushButton(og.app.tr("清空当前任务覆盖"))
        self.clear_account_override_button = PushButton(og.app.tr("清空当前账号全部覆盖"))
        action_layout.addWidget(self.save_current_config_button)
        action_layout.addWidget(self.clear_task_override_button)
        action_layout.addWidget(self.clear_account_override_button)
        action_row.add_layout(action_layout, stretch=1)
        selector_layout.addWidget(action_row)
        self._action_rows = (base_action_row, action_row)

        self.selector_card = ExpandSettingCard(FluentIcon.SETTING, og.app.tr("账号任务选择"), parent=self.view)
        self.selector_card.viewLayout.setContentsMargins(0, 0, 0, 0)
        self.selector_card.viewLayout.addWidget(selector_widget)
        self.selector_card._adjustViewSize()
        self.vBoxLayout.addWidget(self.selector_card)
        for rows in (base_layout, selector_layout):
            for index in range(rows.count()):
                rows.itemAt(index).widget().setMinimumHeight(64)

        editor_widget = QWidget()
        editor_widget.setSizePolicy(QSizePolicy.Preferred, QSizePolicy.Maximum)
        self.editor_layout = QVBoxLayout(editor_widget)
        self.editor_layout.setAlignment(Qt.AlignTop)
        self.editor_layout.setContentsMargins(0, 0, 0, 0)
        self.editor_layout.setSpacing(8)
        self.editor_summary_label = BodyLabel()
        self.editor_empty_label = BodyLabel(og.app.tr("请先选择账号与任务"))
        self.editor_layout.addWidget(self.editor_summary_label)
        self.editor_layout.addWidget(self.editor_empty_label)
        self.editor_summary_label.hide()
        self.vBoxLayout.addWidget(editor_widget)

        status_widget = QWidget()
        status_layout = QVBoxLayout(status_widget)
        status_layout.setContentsMargins(0, 0, 0, 0)
        status_layout.setSpacing(4)
        self.status_label = BodyLabel(og.app.tr("就绪"))
        self.status_label.setWordWrap(True)
        status_layout.addWidget(self.status_label)
        self.add_card(og.app.tr("状态"), status_widget)

        self.save_base_button.clicked.connect(self.save_base_settings)
        self.fetch_map_content_button.clicked.connect(self.open_map_content_login_dialog)
        self.clear_map_content_button.clicked.connect(self.clear_current_map_content)
        self.account_selector.currentTextChanged.connect(self.on_account_changed)
        self.task_selector.currentTextChanged.connect(self.on_task_changed)
        self.only_diff_switch.checkedChanged.connect(self.on_view_mode_changed)
        self.save_current_config_button.clicked.connect(self.save_current_account_config)
        self.clear_task_override_button.clicked.connect(self.clear_current_task_override)
        self.clear_account_override_button.clicked.connect(self.clear_current_account_overrides)

    def _set_status(self, text: str):
        self.status_label.setText(text)

    def _ensure_executor(self):
        if self.executor is None:
            self._set_status(og.app.tr("界面初始化中，请稍候"))
            return False
        return True

    @staticmethod
    def _parse_accounts(account_list_text: str) -> list[dict[str, str]]:
        """Parse account list text into unique account dictionaries containing only usernames."""
        accounts: list[dict[str, str]] = []
        seen = set()
        for entry in parse_account_list_text(account_list_text):
            username = str(entry.get("username", "")).strip()
            if username and username not in seen:
                seen.add(username)
                accounts.append({"username": username})
        return accounts

    def _resolve_account_key_by_username(self, username: str) -> str:
        """Resolve the internal account key from a username by looking up the account registry."""
        username = username.strip()
        if not username:
            return ""

        registry = self.overrides_data.get("account_registry") or {}
        for account_id, meta in registry.items():
            if not isinstance(account_id, str) or not isinstance(meta, dict):
                continue

            current_name = str(meta.get("username", "") or "").strip()
            if username == current_name:
                return account_id

        return ""

    def _get_account_name_by_key(self, account_key: str) -> str:
        """Get the account display name (username) from the internal account key."""
        if not account_key:
            return ""

        registry = self.overrides_data.get("account_registry") or {}
        meta = registry.get(account_key)
        if isinstance(meta, dict):
            username = str(meta.get("username", "") or "").strip()
            if username:
                return username
        return account_key

    @staticmethod
    def _is_supported_value(value: Any) -> bool:
        """Check if a value is a supported configuration type."""
        return isinstance(value, (bool, int, float, str, list))

    @staticmethod
    def _config_key_set(task, attribute: str) -> set[str]:
        """Extract configuration keys from a task attribute, handling strings, lists, tuples, and sets."""
        value = getattr(task, attribute, None)
        if isinstance(value, str):
            return {value}
        if isinstance(value, (list, tuple, set)):
            return {str(key) for key in value}
        return set()

    @staticmethod
    def _task_storage_name(task) -> str:
        """Get the storage name for a task used in account override keys."""
        return str(getattr(task, "account_override_name", task.__class__.__name__))

    def _account_config_schema(self, task, task_override: dict[str, Any]) -> dict[str, Any]:
        """Build the configuration schema for a task including default and account-specific settings."""
        schema = dict(task.default_config)
        extra_defaults = getattr(task, "account_config_defaults", None)
        if isinstance(extra_defaults, dict):
            schema.update(extra_defaults)

        whitelist = self._config_key_set(task, "account_config_whitelist")
        for key in whitelist:
            if key in schema:
                continue
            if key in task_override:
                schema[key] = task_override[key]
            elif key in task.config:
                schema[key] = dict.get(task.config, key)
        return schema

    def _account_config_rules(self, task) -> tuple[set[str], set[str]]:
        """Determine configuration key blacklist and whitelist for account overrides."""
        blacklist = self.ALWAYS_HIDDEN_CONFIG_KEYS | self._config_key_set(task, "account_config_blacklist")
        whitelist = self._config_key_set(task, "account_config_whitelist")

        config_types = dict(task.config_type or {})
        config_types.update(getattr(task, "account_config_type", {}) or {})
        for key, type_meta in config_types.items():
            if not isinstance(type_meta, dict):
                continue
            if type_meta.get("type") == "button" or (
                "type" not in type_meta and ("buttons" in type_meta or "callback" in type_meta)
            ):
                blacklist.add(key)
            sub_configs = type_meta.get("sub_configs")
            if isinstance(sub_configs, dict):
                other_keys = sub_configs.get("其他配置", [])
                if isinstance(other_keys, str):
                    blacklist.add(other_keys)
                elif isinstance(other_keys, (list, tuple, set)):
                    blacklist.update(str(item) for item in other_keys)

        if "配置选择" in task.default_config or "配置选择" in config_types:
            whitelist.add("配置选择")

        whitelist -= blacklist
        return blacklist, whitelist

    @staticmethod
    def _account_config_base_value(task, key: str, default_value: Any) -> Any:
        """Get the base configuration value for a key, falling back to default if not in task config."""
        if key in task.config:
            return dict.get(task.config, key, default_value)
        provider = getattr(task, "get_account_config_base_value", None)
        if callable(provider):
            return provider(key, default_value)
        return default_value

    @staticmethod
    def _coerce_like(base_value: Any, value: Any) -> Any:
        """Coerce a value to match the type of the base value, with fallback for incompatible types."""
        return AccountOverrideMixin._coerce_override_value(base_value, value)

    def _collect_tasks(self):
        """Collect all tasks that support multi-account configuration from the executor."""
        if self.executor is None:
            return []

        tasks = []
        seen = set()
        for task in list(getattr(self.executor, "onetime_tasks", [])) + list(
            getattr(self.executor, "trigger_tasks", [])
        ):
            if not getattr(task, "support_multi_account", False):
                continue
            class_name = AccountConfigTab._task_storage_name(task)
            if class_name in seen:
                continue
            seen.add(class_name)
            tasks.append(task)
        tasks.append(GlobalZipLineConfigProxy)
        tasks.append(GlobalKeyConfigProxy)
        return tasks

    def refresh_from_source(self, defer_render: bool = False):
        """Fully refresh account configuration and task list from source data."""
        if not self._ensure_executor():
            return

        self._building = True
        try:
            self.overrides_data = load_overrides(force=True)
            self.current_account_list_value = str(self.overrides_data.get("account_list_text", "") or "")
            self.account_list_edit.setPlainText(self.current_account_list_value)

            tasks = self._collect_tasks()

            self.rebuild_account_selector(keep_selection=False)
            self.rebuild_task_selector(keep_selection=False)

            if defer_render:
                # 编辑卡片构建较重（数百个控件），放到下一轮事件循环构建
                QTimer.singleShot(0, self, self._finish_deferred_refresh)
            else:
                self.load_current_map_content()
                self.render_task_editor()

            if not tasks:
                self._set_status(og.app.tr("未找到 support_multi_account=True 的任务"))
            else:
                self._set_status(og.app.tr("已刷新账号与任务配置（账号页账号列表与任务账号列表独立）"))
        finally:
            self._building = False

    def _finish_deferred_refresh(self):
        """完成 refresh_from_source(defer_render=True) 延后的重渲染部分。"""
        self.load_current_map_content()
        self.render_task_editor()

    def save_base_settings(self):
        """Save the account list and synchronize account registry."""
        if not self._ensure_executor():
            return

        if not self._flush_pending_changes_before_switch():
            return
        account_list = self.account_list_edit.toPlainText().strip()

        summary = sync_account_list_text(account_list)
        self.overrides_data = load_overrides(force=True)
        self.current_account_list_value = str(self.overrides_data.get("account_list_text", "") or "")
        self.account_list_edit.setPlainText(self.current_account_list_value)

        self.rebuild_account_selector()
        self.load_current_map_content()
        self.render_task_editor()
        status = og.app.tr("账号列表已保存") + og.app.tr("（复用ID {reused}，新建ID {created}）").format(
            reused=summary.get("reused_count", 0),
            created=summary.get("created_count", 0),
        )
        status += og.app.tr("；账号名（手机号）是唯一ID，账号名变化会新建ID")
        status += og.app.tr("；若输入包含逗号，只保存逗号前的账号内容")

        invalid_count = int(summary.get("invalid_count", 0) or 0)
        if invalid_count > 0:
            status += og.app.tr("；忽略无效行 {count} 条").format(count=invalid_count)

        self._set_status(status)

    def _current_account_key(self) -> str:
        """Get the internal account key for the currently selected account."""
        display = self.account_selector.currentText().strip()
        return self.account_display_to_key.get(display, "")

    def _current_account_name(self) -> str:
        """Get the display name (username) for the currently selected account."""
        display = self.account_selector.currentText().strip()
        return self.account_display_to_name.get(display, "")

    def _current_task(self):
        """Get the task object for the currently selected task."""
        display = self.task_selector.currentText().strip()
        return self.task_map.get(display)

    def rebuild_account_selector(self, keep_selection: bool = True):
        """Rebuild the account selector dropdown, optionally preserving the current selection."""
        current_key = self._current_account_key() if keep_selection else ""

        raw_items: list[tuple[str, str]] = []
        for account_entry in self._parse_accounts(self.account_list_edit.toPlainText()):
            username = str(account_entry.get("username", "")).strip()
            if not username:
                continue
            account_key = self._resolve_account_key_by_username(username) or username
            raw_items.append((account_key, username))

        for account_key in self.overrides_data.get("accounts") or {}:
            display_name = self._get_account_name_by_key(account_key)
            raw_items.append((str(account_key), display_name))

        for account_key in self.overrides_data.get("map_contents") or {}:
            display_name = self._get_account_name_by_key(account_key)
            raw_items.append((str(account_key), display_name))

        dedup_items: list[tuple[str, str]] = []
        seen_keys = set()
        for account_key, account_name in raw_items:
            if not account_key or account_key in seen_keys:
                continue
            seen_keys.add(account_key)
            dedup_items.append((account_key, account_name))

        display_to_key = {}
        display_to_name = {}
        displays = []
        used_display = set()
        for account_key, account_name in dedup_items:
            display = account_name or account_key
            if display in used_display:
                display = f"{display} ({account_key[-6:]})"
            used_display.add(display)
            displays.append(display)
            display_to_key[display] = account_key
            display_to_name[display] = account_name or account_key

        selected_display = next(
            (display for display, key in display_to_key.items() if key == current_key),
            displays[0] if displays else "",
        )
        current_displays = [self.account_selector.itemText(i) for i in range(self.account_selector.count())]

        self.account_selector.blockSignals(True)
        try:
            if current_displays != displays:
                self.account_selector.clear()
                for display in displays:
                    self.account_selector.addItem(display)
            self.account_display_to_key = display_to_key
            self.account_display_to_name = display_to_name
            if selected_display and self.account_selector.currentText() != selected_display:
                self.account_selector.setCurrentText(selected_display)
        finally:
            self.account_selector.blockSignals(False)

    def rebuild_task_selector(self, keep_selection: bool = True):
        """Rebuild the task selector dropdown, optionally preserving the current selection."""
        current_task = self._current_task()
        current_class_name = (
            AccountConfigTab._task_storage_name(current_task) if keep_selection and current_task else ""
        )

        task_map = {}
        displays = []
        for task in self._collect_tasks():
            display = f"{og.app.tr(task.name)} ({AccountConfigTab._task_storage_name(task)})"
            task_map[display] = task
            displays.append(display)

        selected_display = next(
            (
                display
                for display, task in task_map.items()
                if AccountConfigTab._task_storage_name(task) == current_class_name
            ),
            displays[0] if displays else "",
        )
        current_displays = [self.task_selector.itemText(i) for i in range(self.task_selector.count())]

        self.task_selector.blockSignals(True)
        try:
            if current_displays != displays:
                self.task_selector.clear()
                for display in displays:
                    self.task_selector.addItem(display)
            self.task_map = task_map
            if selected_display and self.task_selector.currentText() != selected_display:
                self.task_selector.setCurrentText(selected_display)
        finally:
            self.task_selector.blockSignals(False)

    def _restore_account_selector_to_current(self):
        selector = getattr(self, "account_selector", None)
        if selector is None:
            return
        target_key = getattr(self, "current_account_key", "") or getattr(self, "current_map_account_key", "")
        display_map = getattr(self, "account_display_to_key", {}) or {}
        prev_display = next((disp for disp, key in display_map.items() if key == target_key), "")
        if not prev_display or selector.currentText() == prev_display:
            return
        selector.blockSignals(True)
        try:
            selector.setCurrentText(prev_display)
        finally:
            selector.blockSignals(False)

    def _restore_task_selector_to_current(self):
        selector = getattr(self, "task_selector", None)
        current_task = getattr(self, "current_task", None)
        if selector is None or current_task is None:
            return
        target_name = AccountConfigTab._task_storage_name(current_task)
        task_map = getattr(self, "task_map", {}) or {}
        prev_display = next(
            (disp for disp, task in task_map.items() if AccountConfigTab._task_storage_name(task) == target_name),
            "",
        )
        if not prev_display or selector.currentText() == prev_display:
            return
        selector.blockSignals(True)
        try:
            selector.setCurrentText(prev_display)
        finally:
            selector.blockSignals(False)

    def on_account_changed(self, _):
        """Handle account selector change event, saving pending changes and reloading task editor."""
        if self._building:
            return
        if not self._flush_pending_changes_before_switch():
            self._restore_account_selector_to_current()
            return
        self.load_current_map_content()
        self.render_task_editor()

    def _refresh_map_content_ui(self):
        """根据当前账号及已保存凭证刷新状态文案与按钮（不暴露明文凭证）。"""
        status_label = getattr(self, "map_content_status_label", None)
        fetch_btn = getattr(self, "fetch_map_content_button", None)
        clear_btn = getattr(self, "clear_map_content_button", None)
        has_account = bool(self.current_map_account_key)
        has_content = bool(str(self.current_map_value or "").strip())

        if status_label is not None:
            if not has_account:
                status_label.setText(og.app.tr("未选择账号"))
            elif has_content:
                status_label.setText(og.app.tr("已绑定"))
            else:
                status_label.setText(og.app.tr("未绑定"))

        if fetch_btn is not None:
            fetch_btn.setEnabled(has_account)
            fetch_btn.setText(og.app.tr("重新登录绑定" if has_content else "登录森空岛绑定"))

        if clear_btn is not None:
            clear_btn.setEnabled(has_account and has_content)

    def load_current_map_content(self):
        """Load the map sync content for the currently selected account."""
        account_key = self._current_account_key()
        account_name = self._current_account_name()
        self.current_map_account_key = account_key
        if not account_key:
            self.current_map_value = ""
            self.map_content_edit.setText("")
            self._refresh_map_content_ui()
            return
        self.current_map_value = get_account_map_content(account_key, account_name=account_name)
        self.map_content_edit.setText(self.current_map_value)
        self._refresh_map_content_ui()

    @staticmethod
    def _resolve_store_map_account_id(
        store_data: dict[str, Any],
        account_key: str,
        account_name: str = "",
    ) -> str:
        """在存储事务内将页面缓存的账号键（注册 ID 或未保存手机号）解析为注册账号 ID。"""
        raw_key = str(account_key or "").strip()
        raw_name = str(account_name or "").strip()
        registry = store_data.get("account_registry") or {}
        if raw_key and raw_key in registry:
            return raw_key
        for candidate in (raw_key, raw_name):
            if not candidate:
                continue
            exact_matches: list[str] = []
            alias_matches: list[str] = []
            for reg_id, meta in registry.items():
                if not isinstance(reg_id, str) or not isinstance(meta, dict):
                    continue
                if str(meta.get("username", "") or "").strip() == candidate:
                    exact_matches.append(reg_id)
                    continue
                aliases = meta.get("aliases", [])
                if isinstance(aliases, list) and any(str(a or "").strip() == candidate for a in aliases):
                    alias_matches.append(reg_id)
            if exact_matches:
                return sorted(exact_matches)[0]
            if alias_matches:
                return sorted(alias_matches)[0]
        return raw_key or raw_name

    @classmethod
    def _mutate_store_map_content(
        cls,
        store_data: dict[str, Any],
        account_key: str,
        account_name: str,
        content: str,
    ) -> bool:
        """仅修改待写入存储副本中的 map_contents，不提前修改界面基准值。"""
        cleaned = str(content or "").strip()
        target_id = cls._resolve_store_map_account_id(store_data, account_key, account_name)
        if not target_id:
            return False

        map_contents = store_data.setdefault("map_contents", {})
        candidate_keys = {
            key for key in (target_id, str(account_key or "").strip(), str(account_name or "").strip()) if key
        }
        if cleaned:
            stale_keys = [k for k in candidate_keys if k != target_id and k in map_contents]
            current_target = str(map_contents.get(target_id) or "").strip()
            for k in stale_keys:
                map_contents.pop(k, None)
            if current_target == cleaned and not stale_keys:
                return False
            map_contents[target_id] = cleaned
            return True

        removed = False
        for k in candidate_keys:
            if k in map_contents and str(map_contents.pop(k, "") or "").strip():
                removed = True
        return removed

    def _persist_map_content_only(self, content: str) -> tuple[bool, bool]:
        """仅持久化当前账号的地图同步绑定（不提交未保存的任务覆盖），写盘成功后再更新界面基准。"""
        if not self.current_map_account_key:
            return False, False
        cleaned = str(content or "").strip()
        account_key = self.current_map_account_key
        getter = getattr(self, "_get_account_name_by_key", None)
        account_name = getattr(self, "current_account_name", "") or (getter(account_key) if callable(getter) else "")
        state = {"changed": False}

        def apply_map_only(latest: dict[str, Any]) -> dict[str, Any]:
            state["changed"] = AccountConfigTab._mutate_store_map_content(latest, account_key, account_name, cleaned)
            return latest

        try:
            saved = update_overrides(apply_map_only)
        except OSError:
            self._set_status(og.app.tr("保存地图同步绑定失败，请重试"))
            return False, False

        self.overrides_data = saved
        resolved_id = AccountConfigTab._resolve_store_map_account_id(saved, account_key, account_name)
        persisted = str((saved.get("map_contents") or {}).get(resolved_id, "") or "").strip()
        self.current_map_value = persisted
        self.map_content_edit.setText(persisted)
        self._refresh_map_content_ui()
        return True, state["changed"]

    def _apply_captured_map_content(self, content: str, *, manual: bool = False) -> bool:
        """将获取到的 hg/check data.content 单独持久化到地图绑定，不影响未保存的任务编辑。"""
        cleaned = str(content or "").strip()
        if not cleaned or not self.current_map_account_key:
            return False
        ok, _changed = self._persist_map_content_only(cleaned)
        if not ok:
            return False
        account = self.current_account_name or self._get_account_name_by_key(self.current_map_account_key)
        message = og.app.tr("已保存地图同步 content" if manual else "已自动获取并保存地图同步 content")
        self._set_status(f"{message}：{account}" if account else message)
        return True

    def clear_current_map_content(self) -> bool:
        """在存储事务内解析注册账号 ID 并清除地图同步绑定，仅在实际删除成功时更新状态。"""
        if not self.current_map_account_key:
            self._set_status(og.app.tr(_MSG_SELECT_ACCOUNT_FIRST))
            return False
        if not str(self.current_map_value or "").strip():
            return False
        ok, changed = self._persist_map_content_only("")
        if not ok:
            return False
        if not changed:
            self._set_status(og.app.tr("当前账号未绑定地图同步 content"))
            return False
        account = self.current_account_name or self._get_account_name_by_key(self.current_map_account_key)
        message = og.app.tr("已清除地图同步绑定")
        self._set_status(f"{message}：{account}" if account else message)
        return True

    def open_map_content_login_dialog(self) -> bool:
        """打开森空岛绑定弹窗：优先使用内嵌网页自动拦截，缺少 QtWebEngine 时回退纯 Qt 手动绑定弹窗。"""
        if not self.current_map_account_key:
            self._set_status(og.app.tr(_MSG_SELECT_ACCOUNT_FIRST))
            return False
        from src.gui.WebViewDialog import SklandManualMapContentDialog, SklandMapContentDialog

        parent = self.window() if hasattr(self, "window") else None
        used_manual_fallback = False
        try:
            dialog = SklandMapContentDialog(parent=parent)
        except (ImportError, RuntimeError):
            used_manual_fallback = True
            self._set_status(og.app.tr("当前环境未安装内嵌网页组件，已切换为手动粘贴绑定"))
            dialog = SklandManualMapContentDialog(parent=parent)

        try:
            dialog.exec()
            captured = str(getattr(dialog, "captured_content", "") or "").strip()
        finally:
            delete_later = getattr(dialog, "deleteLater", None)
            if callable(delete_later):
                delete_later()

        if not captured:
            return False
        return self._apply_captured_map_content(captured, manual=used_manual_fallback)

    def on_task_changed(self, _):
        """Handle task selector change event, saving pending changes and reloading task editor."""
        if self._building:
            return
        if not self._flush_pending_changes_before_switch():
            self._restore_task_selector_to_current()
            return
        self.render_task_editor()

    def on_view_mode_changed(self, _):
        """Handle view mode switch change event (all config vs. diff only)."""
        if self._building:
            return
        if not self._flush_pending_changes_before_switch():
            switch = getattr(self, "only_diff_switch", None)
            if switch is not None:
                switch.blockSignals(True)
                try:
                    switch.setChecked(not bool(switch.isChecked()))
                finally:
                    switch.blockSignals(False)
            return
        self.render_task_editor()

    def _build_virtual_config(self, task, account_key: str, account_name: str, only_diff: bool = False):
        task_class = AccountConfigTab._task_storage_name(task)
        accounts = self.overrides_data.get("accounts") or {}
        account_map = accounts.get(account_key, {})
        if account_name and (not isinstance(account_map, dict) or (not account_map and account_name in accounts)):
            legacy_account_map = accounts.get(account_name, {})
            if isinstance(legacy_account_map, dict):
                account_map = legacy_account_map
        task_override = account_map.get(task_class, {}) if isinstance(account_map, dict) else {}

        defaults = {}
        initial = {}
        base_values = {}
        editable_keys = []
        total_supported_keys = 0
        blacklist, whitelist = self._account_config_rules(task)

        for key, default_value in self._account_config_schema(task, task_override).items():
            forced = key in whitelist
            if key in blacklist:
                continue
            if str(key).startswith("_") and not forced:
                continue

            type_meta = task.config_type.get(key) if task.config_type else None
            account_config_type = getattr(task, "account_config_type", None)
            if isinstance(account_config_type, dict) and key in account_config_type:
                type_meta = account_config_type.get(key)
            if type_meta and type_meta.get("type") in {"global", "button"} and not forced:
                continue

            if not self._is_supported_value(default_value):
                continue

            total_supported_keys += 1

            base_value = self._account_config_base_value(task, key, default_value)
            override_value = task_override.get(key, base_value)
            value = self._coerce_like(base_value, override_value)

            if only_diff and value == base_value and not forced:
                continue

            defaults[key] = default_value
            initial[key] = value
            base_values[key] = base_value
            editable_keys.append(key)

        return InMemoryConfig(initial, defaults), editable_keys, base_values, total_supported_keys

    def _hide_task_editor(self):
        if self.current_editor_card is not None:
            if self.current_task is not None:
                self._task_expand_state[AccountConfigTab._task_storage_name(self.current_task)] = bool(
                    self.current_editor_card.isExpand
                )
            self.current_editor_card.hide()
        self.current_editor_card = None
        self.editor_summary_label.hide()
        self.editor_empty_label.hide()

    def _set_current_task_editor_enabled(self, enabled: bool):
        if self.current_editor_card is not None:
            for widget in self.current_editor_card.config_widgets:
                widget.setEnabled(enabled)
            if self.current_editor_card.reset_config is not None:
                self.current_editor_card.reset_config.setEnabled(enabled)
        self.save_current_config_button.setEnabled(enabled)
        self.clear_task_override_button.setEnabled(enabled)
        self.clear_account_override_button.setEnabled(enabled)

    def _on_task_state_changed(self, _):
        task = self.current_task
        self._set_current_task_editor_enabled(not bool(task and task.running))

    def render_task_editor(self):
        """Render the task configuration editor for the currently selected account and task."""
        self._hide_task_editor()
        self.current_virtual_config = None
        self.current_task = None
        self.current_account_key = ""
        self.current_account_name = ""
        self.current_editable_keys = []
        self.current_original_values = {}

        account_key = self._current_account_key()
        account_name = self._current_account_name()
        if not account_key:
            self.editor_empty_label.setText(og.app.tr(_MSG_SELECT_ACCOUNT_FIRST))
            self.editor_empty_label.show()
            return

        task = self._current_task()
        if task is None:
            self.editor_empty_label.setText(og.app.tr("请先选择任务"))
            self.editor_empty_label.show()
            return

        only_diff = bool(self.only_diff_switch.isChecked())
        virtual_config, editable_keys, _base_values, _total_supported_keys = self._build_virtual_config(
            task,
            account_key,
            account_name,
            only_diff=only_diff,
        )
        if not editable_keys:
            empty_text = og.app.tr("当前账号在该任务下没有差异项") if only_diff else og.app.tr("该任务暂无可编辑配置项")
            self.editor_empty_label.setText(empty_text)
            self.editor_empty_label.show()
            return

        self.editor_summary_label.hide()

        config_description = dict(task.config_description or {})
        config_description.update(getattr(task, "account_config_description", {}) or {})
        config_type = dict(task.config_type or {})
        config_type.update(getattr(task, "account_config_type", {}) or {})
        config_type = {key: value for key, value in config_type.items() if key in editable_keys}

        cache_key = (
            id(task),
            tuple(editable_keys),
            repr(config_type),
            repr(config_description),
        )
        card = self._editor_cards.get(cache_key)
        if card is None:
            card = ConfigCard(
                None,
                task.name,
                virtual_config,
                "保存当前账号的完整任务配置快照。任务默认值变化不会影响已保存账号。",
                {},
                config_description,
                config_type,
                task.icon,
            )
            self._editor_cards[cache_key] = card
            self.editor_layout.addWidget(card)
            while len(self._editor_cards) > 8:
                _, stale_card = self._editor_cards.popitem(last=False)
                self.editor_layout.removeWidget(stale_card)
                stale_card.deleteLater()
        else:
            self._editor_cards.move_to_end(cache_key)
            card.config.clear()
            card.config.update(virtual_config)
            card.config.default = dict(virtual_config.default)
            card.update_config()

        card.card.setTitle(og.app.tr("任务属性配置"))
        card.card.setContent(og.app.tr(task.name))
        card._endfield_drawer_title = f"{og.app.tr(task.name)} - {account_name or account_key}"
        desired_expand_state = self._task_expand_state.get(AccountConfigTab._task_storage_name(task), card.isExpand)
        card.setExpand(desired_expand_state)
        card.show()

        self.current_virtual_config = card.config
        self.current_task = task
        self.current_account_key = account_key
        self.current_account_name = account_name
        self.current_editable_keys = editable_keys
        self.current_original_values = copy.deepcopy(dict(card.config))
        self.current_editor_card = card
        self._set_current_task_editor_enabled(not bool(task.running))

    def _apply_current_task_override(self, cleanup_blacklist: bool = False) -> bool:
        if self.current_virtual_config is None or self.current_task is None or not self.current_account_key:
            return False

        accounts = self.overrides_data.setdefault("accounts", {})
        account_map = accounts.setdefault(self.current_account_key, {})

        task_class = AccountConfigTab._task_storage_name(self.current_task)
        existing_config = account_map.get(task_class, {})
        snapshot, snapshot_keys, _, _ = self._build_virtual_config(
            self.current_task,
            self.current_account_key,
            getattr(self, "current_account_name", ""),
            only_diff=False,
        )
        full_config = {key: copy.deepcopy(snapshot[key]) for key in snapshot_keys if key in snapshot}
        for key in self.current_editable_keys:
            if key not in self.current_virtual_config:
                continue
            full_config[key] = copy.deepcopy(self.current_virtual_config[key])

        changed = full_config != existing_config
        if full_config:
            account_map[task_class] = full_config
        else:
            account_map.pop(task_class, None)

        if not account_map:
            accounts.pop(self.current_account_key, None)
        return changed

    def _apply_current_map_content(self, store_data: dict[str, Any] | None = None) -> bool:
        if not self.current_map_account_key:
            return False
        target_store = self.overrides_data if store_data is None else store_data
        getter = getattr(self, "_get_account_name_by_key", None)
        account_name = getattr(self, "current_account_name", "") or (
            getter(self.current_map_account_key) if callable(getter) else ""
        )
        return AccountConfigTab._mutate_store_map_content(
            target_store,
            self.current_map_account_key,
            account_name,
            self.map_content_edit.text(),
        )

    def _has_current_task_changes(self) -> bool:
        if self.current_virtual_config is None:
            return False
        return any(
            key in self.current_virtual_config
            and self.current_virtual_config[key] != self.current_original_values.get(key)
            for key in self.current_editable_keys
        )

    def _flush_pending_changes_before_switch(self) -> bool:
        """切换或刷新前尝试保存待提交修改；无变更或保存成功返回 True，写盘失败返回 False。"""
        self._save_pending_changes()
        return not getattr(self, "_last_save_failed", False)

    def _save_pending_changes(self, show_status: bool = False, cleanup_blacklist: bool = False) -> bool:
        self._last_save_failed = False
        task_dirty = self._has_current_task_changes()
        map_dirty = bool(
            self.current_map_account_key and self.map_content_edit.text().strip() != self.current_map_value
        )
        if not task_dirty and not map_dirty and not cleanup_blacklist:
            if show_status:
                self._set_status(og.app.tr("当前账号配置没有变化"))
            return False

        changes = {"task": False, "map": False}
        has_prev_overrides = hasattr(self, "overrides_data")
        previous_overrides = getattr(self, "overrides_data", None)

        def merge(latest):
            self.overrides_data = latest
            if task_dirty or cleanup_blacklist:
                changes["task"] = self._apply_current_task_override(cleanup_blacklist=cleanup_blacklist)
            if map_dirty:
                changes["map"] = self._apply_current_map_content(latest)
            return self.overrides_data

        try:
            saved_overrides = update_overrides(merge)
        except OSError:
            self._last_save_failed = True
            if has_prev_overrides:
                self.overrides_data = previous_overrides
            self._set_status(og.app.tr(_MSG_SAVE_ACCOUNT_FAILED))
            return False

        self.overrides_data = saved_overrides
        changed = changes["task"] or changes["map"]
        if task_dirty and self.current_virtual_config is not None:
            self.current_original_values = copy.deepcopy(dict(self.current_virtual_config))
        if map_dirty:
            self.current_map_value = self.map_content_edit.text().strip()

        if show_status:
            account = self.current_account_name or self._get_account_name_by_key(self.current_map_account_key)
            message = og.app.tr("已保存当前账号配置" if changed else "当前账号配置没有变化")
            self._set_status(f"{message}：{account}" if account else message)
        return changed

    def save_current_account_config(self):
        """Save the currently edited account configuration and map content."""
        if not self.current_map_account_key and not self.current_account_key:
            self._set_status(og.app.tr(_MSG_SELECT_ACCOUNT_FIRST))
            return
        self._save_pending_changes(show_status=True, cleanup_blacklist=True)

    def _clear_overrides_and_refresh(self, clear) -> bool:
        """保留未保存的地图编辑，清空指定覆盖，再刷新账号与任务界面；写盘失败返回 False。"""
        from src.gui.components.EndfieldTacticalDrawer import close_page_drawer

        # The clear action supersedes pending task edits in the borrowed form.
        close_page_drawer(self, save=False)
        map_dirty = bool(
            self.current_map_account_key and self.map_content_edit.text().strip() != self.current_map_value
        )
        has_prev_overrides = hasattr(self, "overrides_data")
        previous_overrides = getattr(self, "overrides_data", None)

        def apply(latest):
            self.overrides_data = latest
            if map_dirty:
                self._apply_current_map_content(latest)
            clear(self.overrides_data.get("accounts", {}))
            return self.overrides_data

        try:
            self.overrides_data = update_overrides(apply)
        except OSError:
            if has_prev_overrides:
                self.overrides_data = previous_overrides
            self._set_status(og.app.tr(_MSG_SAVE_ACCOUNT_FAILED))
            return False
        if map_dirty:
            self.current_map_value = self.map_content_edit.text().strip()
        self.rebuild_account_selector()
        self.load_current_map_content()
        self.render_task_editor()
        return True

    def clear_current_task_override(self):
        """Clear the configuration override for the current account and task combination."""
        account_key = self._current_account_key()
        account_name = self._current_account_name()
        task = self._current_task()
        if not account_key or task is None:
            self._set_status(og.app.tr("请先选择账号与任务"))
            return

        task_class = AccountConfigTab._task_storage_name(task)

        def clear_task(accounts):
            target_key = account_key
            account_map = accounts.get(target_key, {})
            if account_name and (not isinstance(account_map, dict) or (not account_map and account_name in accounts)):
                legacy_account_map = accounts.get(account_name, {})
                if isinstance(legacy_account_map, dict):
                    account_map = legacy_account_map
                    target_key = account_name
            account_map.pop(task_class, None)
            if not account_map:
                accounts.pop(target_key, None)

        if not self._clear_overrides_and_refresh(clear_task):
            return
        self._set_status(
            og.app.tr("已清空：{account} / {task} 覆盖").format(account=account_name or account_key, task=task.name)
        )

    def clear_current_account_overrides(self):
        """Clear all task configuration overrides for the currently selected account."""
        account_key = self._current_account_key()
        account_name = self._current_account_name()
        if not account_key:
            self._set_status(og.app.tr(_MSG_SELECT_ACCOUNT_FIRST))
            return

        def clear_account(accounts):
            if account_key in accounts:
                accounts.pop(account_key, None)
            elif account_name in accounts:
                accounts.pop(account_name, None)

        if not self._clear_overrides_and_refresh(clear_account):
            return
        self._set_status(og.app.tr("已清空账号全部覆盖：{account}").format(account=account_name or account_key))

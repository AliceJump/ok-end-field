"""配置导出/导入补丁。

在兼容层 StartTab 与 ok-script 3.x ConnectionPopover 中均提供“导出配置/导入配置”入口，
并保留 MainWindow 拖入 zip 导入配置功能。
"""

from __future__ import annotations

import shutil
import subprocess
import tempfile
import zipfile
from datetime import datetime
from pathlib import Path, PurePosixPath

from PySide6.QtWidgets import QApplication, QFileDialog, QHBoxLayout
from qfluentwidgets import FluentIcon, MessageBox, PushButton

from src.core.paths import config_path

_PATCH_INSTALLED = False

_EXCLUDED_DIR_NAMES = {"backup", "global_config_migration_backup"}

_ZIP_ROOT = PurePosixPath("configs")
_ZIP_IMPORT_PREFIX = f"{_ZIP_ROOT}/"
_STAGING_RELATIVE_DIR = Path("staging") / "configs"

_MAX_IMPORT_MEMBER_BYTES = 16 * 1024 * 1024
_MAX_IMPORT_TOTAL_BYTES = 256 * 1024 * 1024
_COPY_CHUNK_BYTES = 1024 * 1024


def get_configs_dir() -> Path:
    """返回当前应用的配置目录（目录名取 config_folder）。"""
    return Path(config_path())


def _is_excluded(rel_parts) -> bool:
    return any(part.casefold() in _EXCLUDED_DIR_NAMES for part in rel_parts)


def export_config_zip(configs_dir: Path, zip_path: Path) -> int:
    """把配置目录打包为 zip（条目以 configs/ 为根），返回导出的文件数。"""
    configs_dir = Path(configs_dir).resolve()
    count = 0
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(configs_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(configs_dir)
            if _is_excluded(rel.parts):
                continue
            zf.write(path, str(_ZIP_ROOT / rel.as_posix()))
            count += 1
    return count


def resolve_import_prefix(zip_path: Path) -> str | None:
    """解析 zip 内配置文件的公共前缀。"""
    try:
        with zipfile.ZipFile(zip_path) as zf:
            names = [name for name in zf.namelist() if not name.endswith("/")]
    except (zipfile.BadZipFile, OSError):
        return None

    for name in names:
        if ".." in PurePosixPath(name).parts:
            return None

    json_names = [name for name in names if name.lower().endswith(".json")]
    if not json_names:
        return None

    if any(name.startswith(_ZIP_IMPORT_PREFIX) for name in json_names):
        return _ZIP_IMPORT_PREFIX

    top_dirs = {name.split("/", 1)[0] for name in names if "/" in name}
    if len(top_dirs) == 1:
        prefix = f"{next(iter(top_dirs))}/"
        if any(name.startswith(prefix) for name in json_names):
            return prefix
    return ""


def apply_config_import(zip_path: Path, configs_dir: Path) -> Path:
    """把 zip 中的配置覆盖到配置目录，返回旧配置的备份目录。"""
    prefix = resolve_import_prefix(zip_path)
    if prefix is None:
        raise ValueError("zip is not a valid config package")

    configs_dir = Path(configs_dir).resolve()
    configs_dir.mkdir(parents=True, exist_ok=True)

    backup_root = configs_dir / "backup"
    backup_root.mkdir(parents=True, exist_ok=True)
    backup_name = f"import_backup_{datetime.now().strftime('%Y%m%d_%H%M%S_%f')}"
    suffix = 0
    while True:
        candidate_name = backup_name if suffix == 0 else f"{backup_name}_{suffix}"
        backup_dir = backup_root / candidate_name
        try:
            backup_dir.mkdir()
            break
        except FileExistsError:
            suffix += 1

    for path in sorted(configs_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(configs_dir)
        if _is_excluded(rel.parts):
            continue
        dest = backup_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)

    with tempfile.TemporaryDirectory(prefix=".config_import_", dir=configs_dir.parent) as tmp:
        staging_dir = Path(tmp) / _STAGING_RELATIVE_DIR
        staging_dir.mkdir(parents=True)
        staging_root = staging_dir.resolve()
        extracted = 0
        total_bytes = 0
        has_config_file = False

        with zipfile.ZipFile(zip_path) as zf:
            for member in zf.infolist():
                name = member.filename
                if member.is_dir() or not name.startswith(prefix):
                    continue
                rel = name[len(prefix) :]
                if not rel:
                    continue
                rel_path = PurePosixPath(rel)
                rel_parts = rel_path.parts
                if "\\" in rel or ".." in rel_parts or rel_path.is_absolute():
                    raise ValueError(f"illegal path in zip: {name}")
                if _is_excluded(rel_parts):
                    continue
                if member.file_size > _MAX_IMPORT_MEMBER_BYTES:
                    raise ValueError(f"config file is too large: {name}")
                if total_bytes + member.file_size > _MAX_IMPORT_TOTAL_BYTES:
                    raise ValueError("config package is too large")

                target = (staging_dir / Path(*rel_parts)).resolve()
                if not target.is_relative_to(staging_root):
                    raise ValueError(f"illegal path in zip: {name}")
                target.parent.mkdir(parents=True, exist_ok=True)
                member_bytes = 0
                with zf.open(member) as src, open(target, "wb") as dst:
                    while chunk := src.read(_COPY_CHUNK_BYTES):
                        member_bytes += len(chunk)
                        total_bytes += len(chunk)
                        if member_bytes > _MAX_IMPORT_MEMBER_BYTES:
                            raise ValueError(f"config file is too large: {name}")
                        if total_bytes > _MAX_IMPORT_TOTAL_BYTES:
                            raise ValueError("config package is too large")
                        dst.write(chunk)
                extracted += 1
                has_config_file = has_config_file or rel.lower().endswith(".json")

        if extracted == 0 or not has_config_file:
            raise ValueError("no config files in zip")

        try:
            _clear_active_config(configs_dir)
            for entry in staging_dir.iterdir():
                shutil.move(str(entry), configs_dir / entry.name)
        except Exception as replace_exc:
            try:
                _clear_active_config(configs_dir)
                _restore_config_backup(backup_dir, configs_dir)
            except Exception as restore_exc:
                raise RuntimeError(
                    f"config replacement failed and backup restore failed: {restore_exc}"
                ) from replace_exc
            raise
    return backup_dir


def _clear_active_config(configs_dir: Path):
    for entry in configs_dir.iterdir():
        if entry.name.casefold() in _EXCLUDED_DIR_NAMES:
            continue
        if entry.is_dir():
            shutil.rmtree(entry)
        else:
            entry.unlink()


def _restore_config_backup(backup_dir: Path, configs_dir: Path):
    for path in sorted(backup_dir.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(backup_dir)
        dest = configs_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, dest)


def _export_config_clicked():
    from ok import Logger, og
    from ok.gui.util.Alert import alert_error, alert_info
    from ok.util.explorer import reveal_in_explorer
    from ok.util.file import get_downloads_folder

    logger = Logger.get_logger(__name__)
    app_name = (og.config or {}).get("gui_title") or "config"
    downloads_path = Path(get_downloads_folder())
    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    zip_path = downloads_path / f"{app_name}-config-{timestamp}.zip"
    try:
        downloads_path.mkdir(parents=True, exist_ok=True)
        export_config_zip(get_configs_dir(), zip_path)
    except Exception as exc:
        logger.error("export config zip failed", exc)
        alert_error(f"{og.app.tr('导出失败')}: {exc}", tray=True)
        return

    alert_info(og.app.tr("配置已导出"), tray=True)
    try:
        reveal_in_explorer(zip_path)
    except Exception as exc:
        logger.warning(f"reveal exported config zip failed: {exc}")


def _collect_zip_paths(mime_data) -> list[Path]:
    paths = []
    for url in mime_data.urls():
        if not url.isLocalFile():
            continue
        path = Path(url.toLocalFile())
        if path.suffix.lower() == ".zip" and path.is_file():
            paths.append(path)
    return paths


def _pause_executor():
    from ok import og

    try:
        executor = getattr(og, "executor", None)
        if executor is not None and not executor.paused:
            executor.pause()
            return True
    except Exception:
        pass
    return False


def _resume_executor(paused_by_import: bool):
    if not paused_by_import:
        return
    from ok import og

    try:
        executor = getattr(og, "executor", None)
        if executor is not None:
            executor.start()
    except Exception:
        pass


def _restart_application():
    from ok import Logger, og
    from ok.gui.util.Alert import alert_error

    logger = Logger.get_logger(__name__)
    import ctypes
    import sys

    try:
        params = subprocess.list2cmdline(sys.argv)
        result = ctypes.windll.shell32.ShellExecuteW(None, "open", sys.executable, params, None, 0)
        if result <= 32:
            raise OSError(f"ShellExecuteW failed with code {result}")
        logger.info(f"config import restart application: {sys.executable} {params}")
    except Exception as exc:
        logger.error("restart application after config import failed", exc)
        alert_error(f"{og.app.tr('重启失败')}: {exc}", tray=True)
        return False

    app = getattr(og, "app", None)
    if app is not None:
        app.quit()
    return True


def _confirm_and_import(zip_path: Path):
    from ok import Logger, og
    from ok.gui.util.Alert import alert_error, alert_info

    logger = Logger.get_logger(__name__)
    if resolve_import_prefix(zip_path) is None:
        alert_error(og.app.tr("压缩包中未找到配置文件"), tray=True)
        return

    parent = QApplication.activeWindow()
    confirm_box = MessageBox(
        og.app.tr("配置导入"),
        og.app.tr("导入将覆盖当前配置文件，原配置会备份到 configs/backup 目录，重启应用后生效。是否继续？"),
        parent,
    )
    if not confirm_box.exec():
        return

    paused_by_import = _pause_executor()
    try:
        apply_config_import(zip_path, get_configs_dir())
    except Exception as exc:
        logger.error("import config failed", exc)
        alert_error(f"{og.app.tr('导入失败')}: {exc}", tray=True)
        _resume_executor(paused_by_import)
        return

    alert_info(og.app.tr("导入完成"), tray=True)
    restart_box = MessageBox(
        og.app.tr("导入完成"),
        og.app.tr("导入成功，配置将在重启应用后生效。是否立即重启？"),
        parent,
    )
    restart_box.yesButton.setText(og.app.tr("立即重启"))
    restart_box.cancelButton.setText(og.app.tr("稍后"))
    if restart_box.exec():
        if not _restart_application():
            _resume_executor(paused_by_import)
    else:
        _resume_executor(paused_by_import)


def _import_config_clicked():
    from ok import og
    from ok.util.file import get_downloads_folder

    parent = QApplication.activeWindow()
    downloads_path = Path(get_downloads_folder())
    app = getattr(og, "app", None)
    title = app.tr("选择配置压缩包") if app is not None else "选择配置压缩包"
    selected, _ = QFileDialog.getOpenFileName(
        parent,
        title,
        str(downloads_path),
        "Zip (*.zip);;All Files (*)",
    )
    if not selected:
        return
    _confirm_and_import(Path(selected))


def _drag_enter_event(self, event):
    if _collect_zip_paths(event.mimeData()):
        event.acceptProposedAction()
    else:
        event.ignore()


def _drop_event(self, event):
    zip_paths = _collect_zip_paths(event.mimeData())
    if not zip_paths:
        event.ignore()
        return
    event.acceptProposedAction()
    _confirm_and_import(zip_paths[0])


def _tr_label(text: str) -> str:
    try:
        from ok import og

        app = getattr(og, "app", None)
        if app is not None:
            return app.tr(text)
    except Exception:
        pass
    return text


def install_config_transfer_patch():
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return

    from ok.ui.qt.kit.buttons import Button
    from ok.ui.qt.MainWindow import MainWindow
    from ok.ui.qt.shell.connection import ConnectionPopover
    from ok.ui.qt.start.StartTab import StartTab

    original_start_init = StartTab.__init__

    def patched_start_init(self, *args, **kwargs):
        original_start_init(self, *args, **kwargs)
        self.export_config_button = PushButton(FluentIcon.SAVE, _tr_label("Export Config"))
        self.import_config_button = PushButton(FluentIcon.DOWNLOAD, _tr_label("Import Config"))
        self.export_config_button.clicked.connect(_export_config_clicked)
        self.import_config_button.clicked.connect(_import_config_clicked)

        try:
            count = self.debug_layout.count()
            insert_at = count
            if count > 0 and self.debug_layout.itemAt(count - 1).spacerItem() is not None:
                insert_at = count - 1
            self.debug_layout.insertWidget(insert_at, self.export_config_button)
            self.debug_layout.insertWidget(insert_at + 1, self.import_config_button)
        except Exception:
            self.debug_layout.addWidget(self.export_config_button)
            self.debug_layout.addWidget(self.import_config_button)

    StartTab.__init__ = patched_start_init

    if not getattr(ConnectionPopover.__init__, "_config_transfer_patched", False):
        original_popover_init = ConnectionPopover.__init__

        def patched_popover_init(self, *args, **kwargs):
            original_popover_init(self, *args, **kwargs)
            self.export_config_button = Button(_tr_label("Export Config"), "export", "subtle", "small")
            self.import_config_button = Button(_tr_label("Import Config"), "download", "subtle", "small")
            self.export_config_button.clicked.connect(_export_config_clicked)
            self.import_config_button.clicked.connect(_import_config_clicked)

            extra_tools = getattr(self, "_endfield_extra_tools_layout", None)
            if extra_tools is None:
                extra_tools = QHBoxLayout()
                extra_tools.setSpacing(6)
                extra_tools.addStretch(1)
                self._endfield_extra_tools_layout = extra_tools
                self.layout().addLayout(extra_tools)
            insert_pos = max(0, extra_tools.count() - 1)
            extra_tools.insertWidget(insert_pos, self.export_config_button)
            extra_tools.insertWidget(insert_pos + 1, self.import_config_button)

        patched_popover_init._config_transfer_patched = True  # type: ignore[attr-defined]
        ConnectionPopover.__init__ = patched_popover_init

    original_main_init = MainWindow.__init__

    def patched_main_init(self, *args, **kwargs):
        original_main_init(self, *args, **kwargs)
        self.setAcceptDrops(True)

    MainWindow.__init__ = patched_main_init
    MainWindow.dragEnterEvent = _drag_enter_event
    MainWindow.dropEvent = _drop_event

    _PATCH_INSTALLED = True

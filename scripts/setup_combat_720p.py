"""准备 Windows x64 的 720P 战斗运行包。使用项目 venv 的 Python 3.12 和 numpy。

    python scripts/setup_combat_720p.py
    python scripts/setup_combat_720p.py --archive D:/downloads/combat.zip
    python scripts/setup_combat_720p.py --offline-dir data/combat_720p/archives
    python scripts/setup_combat_720p.py --with-reference

离线目录保留三份压缩包的原文件名。默认仅安装 Python 引擎所需组件。已有版本只校验，
仅 --with-reference 可补入缺失的 Go 对照程序。客户端须在导入 maa 前
将 bindings 加到 sys.path 首位，并将进程的 MAAFW_BINARY_PATH 指向同级 maafw。
"""

import argparse
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path, PureWindowsPath
from typing import NamedTuple
from zipfile import ZipFile, ZipInfo

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT / "src/combat_720p"))
try:
    from bundle_info import RELEASE_URL, VERSION, installation_root
finally:
    sys.path.pop(0)

REFERENCE = "agent/go-service.exe"


class Archive(NamedTuple):
    url: str
    size: int
    sha256: str

    @property
    def name(self) -> str:
        return self.url.rsplit("/", 1)[1]

    @property
    def label(self) -> str:
        return "720P 战斗组件" if self.url == RELEASE_URL else self.name


# Release asset 935479389 and the two files from PyPI's versioned JSON APIs.
RELEASE = Archive(
    RELEASE_URL,
    337818474,
    "841e6f7bf3ec8208a1f677a0bf3de1696dada685917554227ece66d172121d55",
)
MAAFW = Archive(
    "https://files.pythonhosted.org/packages/0c/3c/e34649d3a2cc30499d56dd52741b9568629f8f2c391b681abdea4fe49ba4/"
    "maafw-6.1.0rc1-py3-none-win_amd64.whl",
    38776086,
    "3b8d33d7b6995ba9be0ed46a5fcebe7469f93563081a70ee796f72c3748f71dd",
)
STRENUM = Archive(
    "https://files.pythonhosted.org/packages/04/94/598975013306c83df1820bf6cf7424da43c98eff190d528b733be615e8c6/"
    "strenum-0.5.0-py3-none-any.whl",
    9101,
    "f23a35daa03c948885d616463f75ebb0f179cb13acd17c3ac3b2394bfc343967",
)


def download(archive: Archive, directory: Path) -> Path:
    path = directory / archive.name
    print(f"Downloading {archive.label}", flush=True)
    with urllib.request.urlopen(archive.url, timeout=120) as response, path.open("xb") as output:
        while chunk := response.read(1024 * 1024):
            if output.tell() + len(chunk) > archive.size:
                raise ValueError(f"Oversized download: {archive.label}")
            output.write(chunk)
    return path


def selected(archive: Archive, name: str, *, python_only: bool = True) -> bool:
    if archive == RELEASE:
        if name == REFERENCE:
            return not python_only
        return name in {"LICENSE", "interface.json"} or name.startswith(("maafw/", "resource/", "locales/"))
    # Only Win32 bindings. The separate MaaAgentBinary wheel contains Android tools, no Python modules.
    if archive == MAAFW:
        return (name.startswith("maa/") and not name.startswith("maa/bin/")) or name == (
            "maafw-6.1.0rc1.dist-info/licenses/LICENSE.md"
        )
    return name.startswith("strenum/") or name == "strenum-0.5.0.dist-info/licenses/LICENSE"


def member_path(base: Path, member: ZipInfo) -> Path:
    name = member.orig_filename.removesuffix("/")
    parts = name.split("/")
    if (
        any(c in name for c in "\x00\\:")
        or any(not p or p.endswith((" ", ".")) or PureWindowsPath(p).is_reserved() for p in parts)
        or stat.S_ISLNK(member.external_attr >> 16)
    ):
        raise ValueError(f"Unsafe ZIP member: {name!r}")
    return base.joinpath(*parts)


def _present(path: Path, *, directory: bool = False) -> bool:
    """Do not follow symlinks, dangling links or Windows directory junctions."""
    try:
        info = path.lstat()
    except FileNotFoundError:
        return False
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise ValueError(f"Unsafe installation path: {path}")
    return True


def _publish_reference(staged: Path, dest: Path) -> None:
    target = dest / REFERENCE
    # Recheck after preflight. Never use replace() or open the destination for writing.
    for folder in (dest.parent.parent, dest.parent, dest):
        if not _present(folder, directory=True):
            raise FileNotFoundError(folder)
    if not _present(target.parent, directory=True):
        target.parent.mkdir()
    if _present(target):
        raise FileExistsError(target)
    if os.name == "nt":
        staged.rename(target)  # Windows rename fails if another installer won the race.
    else:
        os.link(staged, target)  # POSIX rename would overwrite. The temp directory owns the first link.


def unpack(
    archive: Archive, path: Path, root: Path, verify_only: bool, *,
    python_only: bool = True, stage_reference: Path | None = None,
) -> None:
    base = root if archive == RELEASE else root / "bindings"
    count = 0
    with path.open("rb") as source:
        if (
            os.fstat(source.fileno()).st_size != archive.size
            or hashlib.file_digest(source, "sha256").hexdigest() != archive.sha256
        ):
            raise ValueError(f"Size or SHA256 mismatch: {path}")
        source.seek(0)
        with ZipFile(source) as package:
            if archive == RELEASE and not python_only and package.namelist().count(REFERENCE) != 1:
                raise ValueError(f"Expected exactly one {REFERENCE}")
            for member in package.infolist():
                if not selected(archive, member.filename, python_only=python_only):
                    continue
                target = member_path(base, member)
                if member.is_dir():
                    if not verify_only:
                        target.mkdir(parents=True, exist_ok=True)
                    continue
                if verify_only:
                    folder = root
                    for part in target.relative_to(root).parts[:-1]:
                        folder /= part
                        _present(folder, directory=True)
                    if not _present(target):
                        if archive != RELEASE or member.filename != REFERENCE or stage_reference is None:
                            raise FileNotFoundError(target)
                        target = stage_reference
                with package.open(member) as entry:
                    if verify_only and target != stage_reference:
                        with target.open("rb") as existing:
                            if (
                                hashlib.file_digest(entry, "sha256").digest()
                                != hashlib.file_digest(existing, "sha256").digest()
                            ):
                                raise ValueError(f"Existing file differs: {target}")
                    else:
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with target.open("xb") as output:
                            shutil.copyfileobj(entry, output, length=1024 * 1024)
                count += 1
    print(f"{archive.label}: SHA256 OK, {count} files")


def check_import(root: Path, work: Path, *, python_only: bool = True) -> None:
    # Exit the check process before publishing, so Windows releases all DLL handles.
    code = """
import sys
sys.path.insert(0, sys.argv[1])
import numpy, strenum, maa
import psutil, win32gui, win32process
from maa.controller import Win32Controller
from maa.custom_action import CustomAction
from maa.custom_recognition import CustomRecognition
from maa.pipeline import JCustomRecognition, JRecognitionType
from maa.resource import Resource
from maa.tasker import Tasker
maa.Library.toolkit()
print('MaaFramework', maa.Library.version(), 'numpy', numpy.__version__)
"""
    if not python_only:
        code += "from maa.agent_client import AgentClient\nmaa.Library.agent_client()\n"
    subprocess.run(
        [sys.executable, "-I", "-B", "-c", code, str(root / "bindings")],
        env={**os.environ, "MAAFW_BINARY_PATH": str(root / "maafw")},
        cwd=work,
        check=True,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter, allow_abbrev=False
    )
    parser.add_argument("--offline-dir", type=Path, help="三份原名压缩包所在目录，全程离线")
    parser.add_argument("--archive", type=Path, help="指定正式包 ZIP，优先于离线目录中的同名文件")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--python-only", action="store_true", help="仅安装 Python 所需组件（默认，兼容旧命令）")
    mode.add_argument("--with-reference", action="store_true", help="同时安装或补入 Go 对照程序")
    args = parser.parse_args()
    directory = installation_root(PROJECT)
    dest = directory / VERSION
    for folder in (directory.parent, directory):
        _present(folder, directory=True)
    directory.mkdir(parents=True, exist_ok=True)
    verify_only = _present(dest, directory=True)
    # Existing full installs are also checked for drift, without loading their AgentClient.
    reference = dest / REFERENCE
    has_reference = verify_only and _present(reference.parent, directory=True) and _present(reference)
    with tempfile.TemporaryDirectory(dir=directory, prefix="setup-") as tmp:
        work = Path(tmp)
        root = dest if verify_only else work / dest.name
        staged = work / "go-service.exe" if verify_only and args.with_reference and not has_reference else None
        for archive in (RELEASE, MAAFW, STRENUM):
            if archive == RELEASE and args.archive:
                source = args.archive
            elif args.offline_dir:
                source = args.offline_dir / archive.name
            else:
                source = download(archive, work)
            unpack(
                archive, source, root, verify_only,
                python_only=not (args.with_reference or has_reference), stage_reference=staged,
            )
        check_import(root, work, python_only=not args.with_reference)
        if not verify_only:
            root.rename(dest)
        elif staged is not None and _present(staged):
            _publish_reference(staged, dest)
            print(f"Added: {dest / REFERENCE}")
    print(f"{'Verified' if verify_only else 'Installed'}: {dest}")


if __name__ == "__main__":
    main()

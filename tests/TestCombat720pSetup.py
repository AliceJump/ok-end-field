"""Installer fixtures use only synthetic ZIPs, a temporary project and a mocked import check."""

import hashlib
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile, ZipInfo

from scripts import setup_combat_720p as setup


class TestCombat720pSetup(unittest.TestCase):
    def setUp(self):
        self.project = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(setup, "PROJECT", self.project))
        self.preflight = self.enterContext(patch.object(setup.subprocess, "run"))
        self.enterContext(patch.object(setup, "download", side_effect=AssertionError("unexpected download")))
        self.dest = self.project / "data/combat_720p" / setup.VERSION
        self.reference = self.dest / setup.REFERENCE
        self.files = {
            "LICENSE": b"license", "interface.json": b"{}", "maafw/MaaFramework.dll": b"native",
            "locales/zh_tw.json": b"tw", "resource/model/detect/test.onnx": b"model",
            "resource/pipeline/entry.json": b"entry", "resource/image/icon.png": b"icon",
        }
        self.archive("RELEASE", {setup.REFERENCE: b"go", "agent/other.exe": b"skip", **self.files})
        self.archive("MAAFW", {
            "maa/__init__.py": b"maa", "maa/bin/unneeded.dll": b"skip",
            "maafw-6.1.0rc1.dist-info/licenses/LICENSE.md": b"maa license",
        })
        self.archive("STRENUM", {
            "strenum/__init__.py": b"enum", "strenum-0.5.0.dist-info/licenses/LICENSE": b"enum license",
        })

    def archive(self, name, files):
        path = self.project / f"{name}.zip"
        with ZipFile(path, "w") as package:
            for filename, data in files.items():
                package.writestr(filename, data)
        raw = path.read_bytes()
        archive = setup.Archive(f"https://example.invalid/{path.name}", len(raw), hashlib.sha256(raw).hexdigest())
        self.enterContext(patch.object(setup, name, archive))

    def install(self, *args):
        with patch.object(sys, "argv", ["setup", "--offline-dir", str(self.project), *args]):
            setup.main()
        command = self.preflight.call_args.args[0]
        return command[command.index("-c") + 1]

    def snapshot(self):
        return {
            p.relative_to(self.dest).as_posix(): (p.stat().st_mtime_ns, p.read_bytes())
            for p in self.dest.rglob("*") if p.is_file()
        }

    def test_default_and_legacy_flag_keep_resources_without_agent(self):
        self.assertNotIn("agent_client", self.install())
        expected = {
            **self.files, "bindings/maa/__init__.py": b"maa", "bindings/strenum/__init__.py": b"enum",
            "bindings/maafw-6.1.0rc1.dist-info/licenses/LICENSE.md": b"maa license",
            "bindings/strenum-0.5.0.dist-info/licenses/LICENSE": b"enum license",
        }
        before = self.snapshot()
        self.assertEqual({name: data for name, (_, data) in before.items()}, expected)
        self.assertNotIn("AgentClient", self.install("--python-only"))
        self.assertEqual(self.snapshot(), before)
        self.assertFalse(self.reference.parent.exists())
        with self.assertRaises(SystemExit):
            self.install("--python-only", "--with-reference")

    def test_reference_is_published_only_after_checks_and_never_replaced(self):
        self.install()
        before = self.snapshot()
        self.preflight.side_effect = lambda *a, **kw: self.assertFalse(self.reference.parent.exists())
        self.assertIn("maa.Library.agent_client()", self.install("--with-reference"))
        self.preflight.side_effect = None
        after = self.snapshot()
        self.assertEqual(after.pop(setup.REFERENCE)[1], b"go")
        self.assertEqual(after, before)
        full = self.snapshot()
        self.assertNotIn("AgentClient", self.install())
        self.install("--with-reference")
        self.assertEqual(self.snapshot(), full)

    def test_full_install_rejects_existing_different_reference(self):
        self.assertIn("AgentClient", self.install("--with-reference"))
        self.reference.write_bytes(b"different")
        for flags in ((), ("--with-reference",)):
            with self.subTest(flags=flags), self.assertRaisesRegex(ValueError, "Existing file differs"):
                self.install(*flags)
            self.assertEqual(self.reference.read_bytes(), b"different")

    def test_failed_preflight_or_different_last_wheel_leaves_no_agent(self):
        self.install()
        self.preflight.side_effect = RuntimeError("import failed")
        with self.assertRaisesRegex(RuntimeError, "import failed"):
            self.install("--with-reference")
        self.assertFalse(self.reference.parent.exists())
        self.preflight.reset_mock(side_effect=True)
        (self.dest / "bindings/strenum/__init__.py").write_bytes(b"changed")
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, "Existing file differs"):
            self.install("--with-reference")
        self.assertFalse(self.reference.parent.exists())
        self.assertEqual(self.snapshot(), before)
        self.preflight.assert_not_called()

    def test_bad_archive_hash_cannot_publish_staged_reference(self):
        self.install()
        self.preflight.reset_mock()
        with patch.object(setup, "STRENUM", setup.STRENUM._replace(sha256="0" * 64)):
            with self.assertRaisesRegex(ValueError, "SHA256 mismatch"):
                self.install("--with-reference")
        self.assertFalse(self.reference.parent.exists())
        self.preflight.assert_not_called()

    def test_only_the_reference_may_be_missing(self):
        self.install()
        self.archive("RELEASE", {**self.files, setup.REFERENCE: b"go", "resource/missing": b"required"})
        with self.assertRaises(FileNotFoundError):
            self.install("--with-reference")
        self.assertFalse(self.reference.parent.exists())
        self.assertFalse((self.dest / "resource/missing").exists())

    def test_rejects_windows_path_aliases_links_and_junctions(self):
        for name in ("../agent/go-service.exe", "/agent/go-service.exe", "agent/../x", "agent/x:stream",
                     "agent/CON", "agent./x", "agent\\x", "agent/x\x00suffix"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                setup.member_path(self.dest, ZipInfo(name))
        link = ZipInfo(setup.REFERENCE)
        link.external_attr = stat.S_IFLNK << 16
        with self.assertRaises(ValueError):
            setup.member_path(self.dest, link)
        for mode in (stat.S_IFDIR, stat.S_IFREG):
            path = Mock()
            path.lstat.return_value = SimpleNamespace(st_mode=mode, st_file_attributes=stat.FILE_ATTRIBUTE_REPARSE_POINT)
            with self.assertRaises(ValueError):
                setup._present(path, directory=mode == stat.S_IFDIR)

    def test_concurrent_destination_creation_does_not_overwrite_winner(self):
        self.install()
        staged = self.project / "staged.exe"
        staged.write_bytes(b"go")
        present = setup._present

        def race(path, **kwargs):
            found = present(path, **kwargs)
            if path == self.reference and not found:
                with path.open("xb") as winner:
                    winner.write(b"winner")
            return found

        with patch.object(setup, "_present", side_effect=race), self.assertRaises(FileExistsError):
            setup._publish_reference(staged, self.dest)
        self.assertEqual(self.reference.read_bytes(), b"winner")

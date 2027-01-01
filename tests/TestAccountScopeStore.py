import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ok.util.config import Config

from src.tasks.account import account_scope_store


class TestAccountScopeStore(unittest.TestCase):
    def test_load_overrides_switches_paths_with_matching_mtimes(self):
        with tempfile.TemporaryDirectory() as tmp:
            first_dir = Path(tmp) / "first"
            second_dir = Path(tmp) / "second"
            first_dir.mkdir()
            second_dir.mkdir()
            for folder, value in ((first_dir, "first"), (second_dir, "second")):
                store = folder / "account_scoped_overrides.json"
                store.write_text(json.dumps({"account_list_text": value}), encoding="utf-8")
                os.utime(store, (1_700_000_000, 1_700_000_000))

            with (
                patch.object(account_scope_store, "_CACHE_PATH", None),
                patch.object(account_scope_store, "_CACHE_MTIME", object()),
                patch.object(account_scope_store, "_CACHE_DATA", {}),
            ):
                with patch.object(Config, "config_folder", str(first_dir)):
                    self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "first")
                with patch.object(Config, "config_folder", str(second_dir)):
                    self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "second")
                    self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "second")

    def test_parse_account_list_keeps_only_username_before_comma(self):
        self.assertEqual(
            account_scope_store.parse_account_list_text("13812345678,ignored\n13987654321"),
            [{"username": "13812345678"}, {"username": "13987654321"}],
        )

    def test_sync_account_list_does_not_persist_comma_suffix(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Config, "config_folder", tmp),
            patch.object(account_scope_store, "_CACHE_PATH", None),
            patch.object(account_scope_store, "_CACHE_MTIME", object()),
            patch.object(account_scope_store, "_CACHE_DATA", {}),
        ):
            summary = account_scope_store.sync_account_list_text("13812345678,ignored\n13987654321")
            stored = account_scope_store.load_overrides(force=True)

        self.assertEqual(summary["total_valid"], 2)
        self.assertNotIn("password_ignored_for_identity", summary)
        self.assertEqual(stored["account_list_text"], "13812345678\n13987654321")

    def test_post_replace_getmtime_failure_keeps_committed_result_and_invalidates_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_file = Path(tmp) / "account_scoped_overrides.json"
            store_file.write_text(
                json.dumps({"account_list_text": "old", "account_registry": {}, "accounts": {}, "map_contents": {}}),
                encoding="utf-8",
            )
            real_getmtime = os.path.getmtime
            real_replace = os.replace
            replaced = {"done": False}

            def tracking_replace(src, dst):
                real_replace(src, dst)
                if os.path.abspath(dst) == os.path.abspath(store_file):
                    replaced["done"] = True

            def fail_getmtime_after_replace(path):
                if replaced["done"] and os.path.abspath(path) == os.path.abspath(store_file):
                    raise PermissionError("stat blocked after replace")
                return real_getmtime(path)

            with (
                patch.object(Config, "config_folder", tmp),
                patch.object(account_scope_store, "_CACHE_PATH", None),
                patch.object(account_scope_store, "_CACHE_MTIME", object()),
                patch.object(account_scope_store, "_CACHE_DATA", {}),
            ):
                with (
                    patch.object(account_scope_store.os, "replace", side_effect=tracking_replace),
                    patch.object(account_scope_store.os.path, "getmtime", side_effect=fail_getmtime_after_replace),
                ):
                    committed = account_scope_store.update_overrides(lambda data: {**data, "account_list_text": "new"})

                self.assertEqual(committed["account_list_text"], "new")
                self.assertIsNone(account_scope_store._CACHE_PATH)
                self.assertEqual(json.loads(store_file.read_text(encoding="utf-8"))["account_list_text"], "new")
                # Next read misses invalidated cache and reloads committed file from disk.
                self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "new")

                replaced["done"] = False
                with (
                    patch.object(account_scope_store.os, "replace", side_effect=tracking_replace),
                    patch.object(account_scope_store.os.path, "getmtime", side_effect=fail_getmtime_after_replace),
                ):
                    saved = account_scope_store.save_overrides({"account_list_text": "saved-again"})
                self.assertEqual(saved["account_list_text"], "saved-again")
                self.assertIsNone(account_scope_store._CACHE_PATH)
                self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "saved-again")

    def test_unavailable_mtime_bypasses_cache_without_losing_readable_data(self):
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(Config, "config_folder", tmp),
            patch.object(account_scope_store, "_CACHE_PATH", None),
            patch.object(account_scope_store, "_CACHE_MTIME", object()),
            patch.object(account_scope_store, "_CACHE_DATA", {}),
        ):
            path = Path(account_scope_store.get_store_path())
            account_scope_store.save_overrides({"account_list_text": "old"})
            path.write_text(json.dumps({"account_list_text": "first"}), encoding="utf-8")
            with patch.object(os.path, "getmtime", side_effect=PermissionError("stat blocked")):
                self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "first")
                self.assertIsNone(account_scope_store._CACHE_PATH)
                path.write_text(json.dumps({"account_list_text": "second"}), encoding="utf-8")
                self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "second")
                self.assertEqual(account_scope_store.load_overrides(force=True)["account_list_text"], "second")
                saved = account_scope_store.update_overrides(
                    lambda data: {**data, "account_list_text": data["account_list_text"] + "-updated"}
                )
                self.assertEqual(saved["account_list_text"], "second-updated")
                self.assertIsNone(account_scope_store._CACHE_PATH)

                with patch("builtins.open", side_effect=PermissionError("read blocked")):
                    with self.assertRaisesRegex(PermissionError, "read blocked"):
                        account_scope_store.load_overrides()
                    with self.assertRaisesRegex(PermissionError, "read blocked"):
                        account_scope_store.update_overrides(lambda _: {})

            self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "second-updated")
            self.assertEqual(account_scope_store._CACHE_PATH, str(path))

    def test_replace_failure_propagates_oserror_and_preserves_disk_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            store_file = Path(tmp) / "account_scoped_overrides.json"
            store_file.write_text(
                json.dumps({"account_list_text": "old", "account_registry": {}, "accounts": {}, "map_contents": {}}),
                encoding="utf-8",
            )
            with (
                patch.object(Config, "config_folder", tmp),
                patch.object(account_scope_store, "_CACHE_PATH", None),
                patch.object(account_scope_store, "_CACHE_MTIME", object()),
                patch.object(account_scope_store, "_CACHE_DATA", {}),
            ):
                self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "old")
                with (
                    patch.object(account_scope_store.os, "replace", side_effect=PermissionError("replace failed")),
                    self.assertRaises(PermissionError),
                ):
                    account_scope_store.update_overrides(lambda data: {**data, "account_list_text": "should-fail"})

                self.assertEqual(json.loads(store_file.read_text(encoding="utf-8"))["account_list_text"], "old")
                self.assertEqual(account_scope_store.load_overrides()["account_list_text"], "old")


if __name__ == "__main__":
    unittest.main()

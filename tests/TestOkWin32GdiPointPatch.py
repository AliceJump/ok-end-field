"""ok 库 win32_gdi user32/gdi32 POINT argtypes 统一补丁的单元测试。"""

import ctypes
import unittest
from ctypes import wintypes

from ok.ui.overlay import win32_gdi

from src.patches import win32_gdi_point_patch


class TestOkWin32GdiPointPatch(unittest.TestCase):
    _cleanup_completed = False

    @classmethod
    def setUpClass(cls):
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        mod_user32 = getattr(win32_gdi, "user32", user32)
        mod_gdi32 = getattr(win32_gdi, "gdi32", gdi32)
        cls._orig_point = win32_gdi.POINT
        cls._orig_getcursorpos_argtypes = user32.GetCursorPos.argtypes
        cls._orig_updatelayeredwindow_argtypes = user32.UpdateLayeredWindow.argtypes
        cls._orig_movetoex_argtypes = gdi32.MoveToEx.argtypes
        cls._orig_mod_getcursorpos_argtypes = mod_user32.GetCursorPos.argtypes
        cls._orig_mod_updatelayeredwindow_argtypes = mod_user32.UpdateLayeredWindow.argtypes
        cls._orig_mod_movetoex_argtypes = mod_gdi32.MoveToEx.argtypes
        cls._original_flag = win32_gdi_point_patch._PATCH_INSTALLED
        cls.addClassCleanup(cls._assert_and_restore_patch_state)
        win32_gdi_point_patch._PATCH_INSTALLED = False
        win32_gdi_point_patch.install_win32_gdi_point_patch()

    @classmethod
    def _assert_and_restore_patch_state(cls):
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        mod_user32 = getattr(win32_gdi, "user32", user32)
        mod_gdi32 = getattr(win32_gdi, "gdi32", gdi32)
        win32_gdi.POINT = cls._orig_point
        user32.GetCursorPos.argtypes = cls._orig_getcursorpos_argtypes
        user32.UpdateLayeredWindow.argtypes = cls._orig_updatelayeredwindow_argtypes
        gdi32.MoveToEx.argtypes = cls._orig_movetoex_argtypes
        mod_user32.GetCursorPos.argtypes = cls._orig_mod_getcursorpos_argtypes
        mod_user32.UpdateLayeredWindow.argtypes = cls._orig_mod_updatelayeredwindow_argtypes
        mod_gdi32.MoveToEx.argtypes = cls._orig_mod_movetoex_argtypes
        win32_gdi_point_patch._PATCH_INSTALLED = cls._original_flag
        cls._cleanup_completed = True

    def test_point_replaced_with_wintypes(self):
        self.assertIs(win32_gdi.POINT, wintypes.POINT)

    def test_getcursorpos_argtypes_use_wintypes_point(self):
        for dll in {ctypes.windll.user32, getattr(win32_gdi, "user32", ctypes.windll.user32)}:
            self.assertEqual(
                dll.GetCursorPos.argtypes,
                [ctypes.POINTER(wintypes.POINT)],
            )

    def test_getcursorpos_works_with_wintypes_point(self):
        pt = wintypes.POINT()
        ok = ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
        self.assertTrue(ok)

    def test_getcursorpos_works_with_module_point(self):
        point = win32_gdi.POINT()
        mod_user32 = getattr(win32_gdi, "user32", ctypes.windll.user32)
        ok = mod_user32.GetCursorPos(ctypes.byref(point))
        self.assertTrue(ok)

    def test_updatelayeredwindow_argtypes_use_wintypes_point(self):
        orig_point_ptr = ctypes.POINTER(self._orig_point)
        for dll in {ctypes.windll.user32, getattr(win32_gdi, "user32", ctypes.windll.user32)}:
            if self._orig_point is not wintypes.POINT:
                self.assertNotIn(orig_point_ptr, dll.UpdateLayeredWindow.argtypes)
            self.assertIn(ctypes.POINTER(wintypes.POINT), dll.UpdateLayeredWindow.argtypes)

    def test_movetoex_argtypes_use_wintypes_point(self):
        for dll in {ctypes.windll.gdi32, getattr(win32_gdi, "gdi32", ctypes.windll.gdi32)}:
            self.assertEqual(
                dll.MoveToEx.argtypes,
                [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.POINTER(wintypes.POINT)],
            )


class TestZOkWin32GdiPointPatchStateRestored(unittest.TestCase):
    def test_global_state_restored_after_patch_tests(self):
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        mod_user32 = getattr(win32_gdi, "user32", user32)
        mod_gdi32 = getattr(win32_gdi, "gdi32", gdi32)
        self.assertTrue(TestOkWin32GdiPointPatch._cleanup_completed)
        self.assertIs(win32_gdi.POINT, TestOkWin32GdiPointPatch._orig_point)
        self.assertIs(user32.GetCursorPos.argtypes, TestOkWin32GdiPointPatch._orig_getcursorpos_argtypes)
        self.assertIs(
            user32.UpdateLayeredWindow.argtypes,
            TestOkWin32GdiPointPatch._orig_updatelayeredwindow_argtypes,
        )
        self.assertIs(gdi32.MoveToEx.argtypes, TestOkWin32GdiPointPatch._orig_movetoex_argtypes)
        self.assertIs(mod_user32.GetCursorPos.argtypes, TestOkWin32GdiPointPatch._orig_mod_getcursorpos_argtypes)
        self.assertIs(
            mod_user32.UpdateLayeredWindow.argtypes,
            TestOkWin32GdiPointPatch._orig_mod_updatelayeredwindow_argtypes,
        )
        self.assertIs(mod_gdi32.MoveToEx.argtypes, TestOkWin32GdiPointPatch._orig_mod_movetoex_argtypes)
        self.assertEqual(
            win32_gdi_point_patch._PATCH_INSTALLED,
            TestOkWin32GdiPointPatch._original_flag,
        )


if __name__ == "__main__":
    unittest.main()

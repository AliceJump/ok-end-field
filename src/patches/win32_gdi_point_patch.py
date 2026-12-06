from __future__ import annotations

_PATCH_INSTALLED = False


def _dll_pairs(ctypes_mod, win32_gdi_mod):
    pairs = [(ctypes_mod.windll.user32, ctypes_mod.windll.gdi32)]
    mod_user32 = getattr(win32_gdi_mod, "user32", None)
    mod_gdi32 = getattr(win32_gdi_mod, "gdi32", None)
    if mod_user32 is not None and mod_gdi32 is not None and (mod_user32, mod_gdi32) not in pairs:
        pairs.append((mod_user32, mod_gdi32))
    return pairs


def install_win32_gdi_point_patch():
    """根治 ok 库 win32_gdi 对 user32/gdi32 POINT argtypes 的类型不兼容问题。

    背景：ok 库 ok/ui/overlay/win32_gdi.py 模块加载时会自定义一个 POINT 结构
    （字段与 wintypes.POINT 一致但类型对象不同），并把 user32/gdi32 上引用 POINT
    的 argtypes 设为 POINTER(自定义POINT)。在 ok-script 3.x 中 win32_gdi 使用独立
    WinDLL('user32', use_last_error=True) / WinDLL('gdi32', use_last_error=True)，
    若仅替换 POINT 或仅修一侧 DLL，会导致第三方或 win32_gdi 内部调用报
    "expected LP_POINT instance instead of pointer to POINT"。

    本补丁把 win32_gdi.POINT 替换为标准 wintypes.POINT，并同步更新全局 windll 与
    win32_gdi 模块私有 WinDLL 上的 GetCursorPos / UpdateLayeredWindow / MoveToEx
    argtypes；任何一步失败都会原子回滚所有已修改的值。
    """
    global _PATCH_INSTALLED
    if _PATCH_INSTALLED:
        return
    try:
        import ctypes
        import ctypes.wintypes as wintypes

        from ok import Logger
        from ok.ui.overlay import win32_gdi
    except Exception:
        # ok 库不可用，跳过，不影响启动
        return
    logger = Logger.get_logger(__name__)
    pairs = _dll_pairs(ctypes, win32_gdi)
    orig_point = win32_gdi.POINT
    orig_dll_argtypes = [
        (
            u32,
            g32,
            u32.GetCursorPos.argtypes,
            u32.UpdateLayeredWindow.argtypes,
            g32.MoveToEx.argtypes,
        )
        for u32, g32 in pairs
    ]
    try:
        point_ptr = ctypes.POINTER(wintypes.POINT)
        win32_gdi.POINT = wintypes.POINT
        for u32, g32 in pairs:
            u32.GetCursorPos.argtypes = [point_ptr]
            u32.UpdateLayeredWindow.argtypes = [
                ctypes.c_void_p,
                ctypes.c_void_p,
                point_ptr,
                ctypes.POINTER(win32_gdi.SIZE),
                ctypes.c_void_p,
                point_ptr,
                wintypes.DWORD,
                ctypes.POINTER(win32_gdi.BLENDFUNCTION),
                wintypes.DWORD,
            ]
            g32.MoveToEx.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int, point_ptr]
    except Exception as exc:
        win32_gdi.POINT = orig_point
        for u32, g32, orig_cursor, orig_ulw, orig_move in orig_dll_argtypes:
            u32.GetCursorPos.argtypes = orig_cursor
            u32.UpdateLayeredWindow.argtypes = orig_ulw
            g32.MoveToEx.argtypes = orig_move
        logger.warning("win32_gdi_point_patch 安装失败，已回滚所有已修改的值: %s", exc)
        return
    _PATCH_INSTALLED = True

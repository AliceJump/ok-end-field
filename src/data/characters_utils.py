from functools import lru_cache
from typing import Any

import cv2
import numpy as np

from src.data.characters import characters
from src.data.lang import get_lang_module_value
from src.image.combo_skill_detector import load_combo_portraits


def _get_localized_character_name(lang_accessor: Any, char_key: str, fallback: str) -> str:
    """Get localized character name from self.lang.characters with fallback."""
    # Use centralized accessor to respect LangNode/build_matcher semantics.
    if lang_accessor is None:
        return fallback
    try:
        val = get_lang_module_value(lang_accessor, "characters", char_key, fallback)
        # Normalize to a string: prefer plain str, else extract pattern if regex-like.
        if isinstance(val, str):
            return val
        # compiled regex (has pattern attribute)
        if hasattr(val, "pattern"):
            try:
                return val.pattern
            except Exception:
                pass
        # list/terms or LangNode fallback to string conversion
        if val is not None:
            try:
                return str(val)
            except Exception:
                pass
    except Exception:
        pass
    return fallback


def get_contact_list_with_feature_list(lang_accessor=None) -> dict[str, str]:
    """Get a mapping of localized character names to their feature labels for contact interactions."""
    return {
        _get_localized_character_name(lang_accessor, key, info["zh"]): "contact_" + info["en"]
        for key, info in characters.items()
        if key != "endministrator"
    }


@lru_cache(maxsize=128)
def contact_portraits(name: str, screen_height: int) -> tuple[np.ndarray, ...]:
    """按游戏画面高度生成指定干员的 BGR 联络模板。"""
    bank = load_combo_portraits()
    (native_id,) = bank.aliases[name]
    portrait = bank.portraits[native_id]
    alpha = portrait[:, :, 3:] / 255
    image = (portrait[:, :, :3] * alpha + 230 * (1 - alpha)).astype(np.uint8)
    if name == "xaihi":
        # 赛希的联络立绘相对连携头像顺时针偏转约 10 度。
        image = cv2.warpAffine(image, cv2.getRotationMatrix2D((77, 77), -10, 1), (154, 154))
    crop = image[21:89, 40:114]
    # 所有干员共用同一组 1080p 裁剪宽度，优先匹配最常见的尺寸。
    unit = screen_height / (1080 * crop.shape[1])
    return tuple(
        cv2.resize(crop, None, fx=width * unit, fy=width * unit, interpolation=cv2.INTER_AREA)
        for width in (65, 71, 61, 55)
    )


def get_localized_name_by_canonical(lang_accessor: Any, canonical_zh: str) -> str | None:
    """Given a canonical Chinese name, return the localized display/pattern.

    Returns localized string when found, otherwise None.
    """
    if not canonical_zh:
        return None
    try:
        for char_key, info in characters.items():
            if canonical_zh == info.get("zh"):
                return _get_localized_character_name(lang_accessor, char_key, info.get("zh"))
    except Exception:
        pass
    return None

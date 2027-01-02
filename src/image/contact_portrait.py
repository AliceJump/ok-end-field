"""从连携头像生成联络卡片中未被状态栏遮挡的区域。"""

from functools import lru_cache

import cv2
import numpy as np

from src.image.combo_skill_detector import load_combo_portraits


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

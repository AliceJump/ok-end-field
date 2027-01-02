"""从连携头像生成联络卡片中未被状态栏遮挡的区域。"""

from functools import lru_cache

import cv2
import numpy as np

from src.image.combo_skill_detector import load_combo_portraits

# 联络卡立绘的缩放因干员而异，记录 1080p 下裁剪区域的宽度。
CONTACT_WIDTHS = {
    "akekuri": 69,
    "alesh": 68,
    "antal": 63,
    "arcane": 63,
    "arclight": 66,
    "ardelia": 62,
    "avywenna": 61,
    "camille": 65,
    "catcher": 67,
    "chen_qianyu": 62,
    "da_pan": 70,
    "ember": 70,
    "estella": 66,
    "fluorite": 69,
    "gilberta": 64,
    "kay": 56,
    "laevatain": 73,
    "last_rite": 70,
    "lifeng": 69,
    "liino": 63,
    "mi_fu": 64,
    "mimino": 60,
    "perlica": 66,
    "pogranichnik": 65,
    "purrchena": 52,
    "rossi": 69,
    "si": 62,
    "snowshine": 56,
    "tangtang": 65,
    "typhoeus": 62,
    "wulfgard": 68,
    "xaihi": 62,
    "yvonne": 72,
    "zhuang_fangyi": 68,
}


@lru_cache(maxsize=128)
def contact_portrait(name: str, screen_height: int) -> np.ndarray:
    """按游戏画面高度生成指定干员的 BGR 联络模板。"""
    bank = load_combo_portraits()
    (native_id,) = bank.aliases[name]
    portrait = bank.portraits[native_id]
    alpha = portrait[:, :, 3:] / 255
    image = (portrait[:, :, :3] * alpha + 230 * (1 - alpha)).astype(np.uint8)
    if name == "xaihi":
        # 赛希的联络立绘相对连携头像顺时针偏转约 10 度。
        image = cv2.warpAffine(image, cv2.getRotationMatrix2D((77, 77), -10, 1), (154, 154))
    crop = image[28:90, 40:114]
    scale = CONTACT_WIDTHS[name] * screen_height / (1080 * crop.shape[1])
    return cv2.resize(crop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)

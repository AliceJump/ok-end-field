"""将独立 PNG 和搜索区域加载为 ok-script 特征。"""

import json
from dataclasses import dataclass
from functools import cache, lru_cache
from pathlib import Path

import cv2
import numpy as np
from ok.feature.Box import Box
from ok.feature.Feature import Feature
from ok.feature.FeatureSet import adjust_coordinates

ROOT = Path(__file__).resolve().parents[2] / "assets/features"


class ImageFeature(Feature):
    def __init__(self, image, box, scale, threshold, mask):
        super().__init__(image, box.x, box.y, scale)
        self.search_box = box
        self.threshold = threshold
        self.mask = mask

    def mask_function(self, _template):
        return self.mask


@dataclass(frozen=True)
class ImageSpec:
    name: str
    path: Path
    size: tuple[int, int]
    roi: tuple[int, int, int, int]
    threshold: float
    mask_color: tuple[int, int, int] | None


@lru_cache(maxsize=128)
def load_image(spec: ImageSpec, width, height):
    image = cv2.imdecode(np.fromfile(spec.path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取模板 {spec.path}")
    h, w = image.shape[:2]
    if w > spec.roi[2] or h > spec.roi[3]:
        raise ValueError(f"模板大于搜索区域 {spec.name}")
    x, y, rw, rh, scale = adjust_coordinates(*spec.roi, width, height, *spec.size)
    box = Box(x, y, max(1, rw), max(1, rh), name=spec.name)
    mask = None
    if spec.mask_color is not None:
        mask = cv2.bitwise_not(cv2.inRange(image, spec.mask_color, spec.mask_color))
    if scale != 1:
        target = max(1, round(w * scale)), max(1, round(h * scale))
        image = cv2.resize(image, target, interpolation=cv2.INTER_AREA)
        if mask is not None:
            mask = cv2.resize(mask, target, interpolation=cv2.INTER_NEAREST)
    return ImageFeature(image, box, scale, spec.threshold, mask)


@cache
def image_specs(root=ROOT):
    specs = {}
    for manifest in sorted(root.glob("*/manifest.json")):
        data = json.loads(manifest.read_text(encoding="utf-8-sig"))
        iw, ih = data["size"]
        if min(iw, ih) <= 0:
            raise ValueError(f"无效基准尺寸 {manifest}")
        for name, item in data["features"].items():
            if not name or name in specs:
                raise ValueError(f"重复或空特征名 {name!r} in {manifest}")
            path = (manifest.parent / item["file"]).resolve()
            if path.suffix.lower() != ".png" or not path.is_relative_to(manifest.parent.resolve()):
                raise ValueError(f"无效模板路径 {path}")
            x, y, w, h = item.get("roi", (0, 0, iw, ih))
            if x < 0:
                x += iw
            if y < 0:
                y += ih
            if min(x, y) < 0 or min(w, h) <= 0 or x + w > iw or y + h > ih:
                raise ValueError(f"无效搜索区域 {name}")
            threshold = item.get("threshold", data.get("threshold", 0))
            if not 0 <= threshold <= 1:
                raise ValueError(f"无效匹配阈值 {name}")
            color = tuple(item["mask_color"]) if "mask_color" in item else None
            if color is not None and (len(color) != 3 or min(color) < 0 or max(color) > 255):
                raise ValueError(f"无效遮罩颜色 {name}")
            specs[name] = ImageSpec(name, path, (iw, ih), (x, y, w, h), threshold, color)
    return specs

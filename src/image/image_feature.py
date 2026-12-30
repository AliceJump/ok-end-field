"""将独立 PNG 和搜索区域加载为 ok-script 特征。"""

import json
from dataclasses import dataclass
from functools import cache, wraps
from inspect import signature
from pathlib import Path

import cv2
import numpy as np
from ok.feature.Box import Box
from ok.feature.Feature import Feature
from ok.feature.FeatureSet import FeatureSet, adjust_coordinates
from ok.util.file import get_path_relative_to_exe

_FEATURES_DIR = Path(get_path_relative_to_exe("assets/features"))


class ImageFeature(Feature):
    def __init__(self, image, box, scale, threshold, mask):
        super().__init__(image, box.x, box.y, scale)
        self.search_box = box
        self.threshold = threshold
        self.mask = mask


@dataclass(frozen=True)
class ImageSpec:
    name: str
    path: Path
    size: tuple[int, int]
    roi: tuple[int, int, int, int]
    threshold: float
    mask_color: tuple[int, int, int] | None


def load_image(spec: ImageSpec, width, height):
    image = cv2.imdecode(np.fromfile(spec.path, np.uint8), cv2.IMREAD_COLOR)
    if image is None:
        raise ValueError(f"无法读取模板 {spec.path}")
    h, w = image.shape[:2]
    if w > spec.roi[2] or h > spec.roi[3]:
        raise ValueError(f"模板大于搜索区域 {spec.name}")
    x, y, rw, rh, scale = adjust_coordinates(*spec.roi, width, height, *spec.size)
    # 起点和尺寸分别取整时，贴边的搜索框可能越界一像素。平移以保留完整模板。
    rw, rh = max(1, rw), max(1, rh)
    box = Box(min(x, width - rw), min(y, height - rh), rw, rh, name=spec.name)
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
def image_specs(root=_FEATURES_DIR):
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


def install_image_features():
    """将清单接入框架的按需加载与分辨率缓存，保留原生批量匹配。"""
    specs = image_specs()
    process = FeatureSet.process_data
    prepare = FeatureSet._prepare_match
    params = signature(prepare)

    @wraps(process)
    def process_data(self, feature_name=None):
        if feature_name not in specs:
            loaded = process(self, feature_name)
            if feature_name is not None:
                return loaded
        names = specs if feature_name is None else (feature_name,)
        for name in names:
            spec = specs[name]
            # 首次截图前 feature_exists 也可以查询，此时先用基准尺寸。
            size = (self.width, self.height) if self.width and self.height else spec.size
            image = load_image(spec, *size)
            self._merge_features({name: image}, {name: image.search_box})
        self.load_success = self.load_success or bool(specs)
        return self.load_success

    @wraps(prepare)
    def prepare_match(self, mat, category_name, *args, **kwargs):
        if category_name not in specs or mat is None:
            return prepare(self, mat, category_name, *args, **kwargs)

        # 框架单项用位置参数，批量用关键字参数。
        bound = params.bind(self, mat, category_name, *args, **kwargs)
        options = bound.arguments
        if options["template"] is None:
            image = self.get_feature_by_name(mat, category_name)
            if options["box"] is None and (options["x"] == -1 or options["y"] == -1):
                options["box"] = image.search_box
            options["threshold"] = options["threshold"] or image.threshold
            if options["mask_function"] is not None:
                # 显式遮罩仅用于本次查询，避免污染已注册的特征。
                options["template"] = image.mat
        return prepare(*bound.args, **bound.kwargs)

    FeatureSet.process_data = process_data
    FeatureSet._prepare_match = prepare_match

"""用当前 ok-ef 任务执行 MaaEnd 的 Pipeline 子集。所有识别框均使用 720p 坐标。"""

import re
from functools import cached_property
from pathlib import Path
from typing import NamedTuple

import cv2
import json5
import numpy as np
from ok.feature.Box import Box
from ok.feature.FeatureSet import FeatureSet

from src.image.stability import perceptual_hash

RESOURCE_DIR = Path(__file__).resolve().parents[3] / "assets/maalike"
HEIGHT = 720


class Rect(NamedTuple):
    x: int
    y: int
    w: int
    h: int


class RecognitionDetail(NamedTuple):
    name: str
    algorithm: str
    hit: bool
    box: Rect | None


class ActionDetail(NamedTuple):
    name: str
    action: str
    box: Rect
    success: bool


class NodeDetail(NamedTuple):
    name: str
    recognition: RecognitionDetail
    action: ActionDetail
    completed: bool = True


class TaskDetail(NamedTuple):
    entry: str
    nodes: list[NodeDetail]


def _parts(node, key, default):
    # MaaEnd 混用了扁平写法和 {"type": ..., "param": {...}} 写法。
    value = node.get(key, default)
    if isinstance(value, str):
        return value, node
    return value["type"], value.get("param", {})


def _region(params, boxes, frame):
    rect = params["roi"]
    if isinstance(rect, str):
        rect = boxes[rect]
    x, y, w, h = (v + d for v, d in zip(rect, params.get("roi_offset", (0, 0, 0, 0)), strict=True))
    height, width = frame.shape[:2]
    if x < 0:
        x += width
    if y < 0:
        y += height
    # 相对选中行向下搜索时可能只剩几行像素，不能让空框绕回列表顶部。
    w, h = min(w, width - x), min(h, height - y)
    if min(x, y) < 0 or min(w, h) <= 0:
        return None
    return Box(x, y, w, h)


def _green_mask(template):
    return cv2.bitwise_not(cv2.inRange(template, (0, 255, 0), (0, 255, 0)))


def _connected_colors(frame, roi, params):
    if not params.get("connected") or params["method"] != cv2.COLOR_BGR2HSV:
        raise NotImplementedError("ColorMatch 仅支持 HSV 连通区域")
    image = frame[roi.y : roi.y + roi.height, roi.x : roi.x + roi.width]
    mask = cv2.inRange(cv2.cvtColor(image, cv2.COLOR_BGR2HSV), tuple(params["lower"]), tuple(params["upper"]))
    stats = cv2.connectedComponentsWithStats(mask, connectivity=8)[2]
    return [
        Box(roi.x + int(x), roi.y + int(y), int(w), int(h)) for x, y, w, h, area in stats[1:] if area >= params["count"]
    ]


class MaaLikeMixin:
    """仅解释受信任的本地资源，截图、OCR、动作和暂停均由宿主任务管理。"""

    @cached_property
    def _maa_defaults(self):
        return json5.loads((RESOURCE_DIR / "default_pipeline.json").read_text(encoding="utf-8-sig"))["Default"]

    @cached_property
    def _maa_nodes(self):
        nodes = {}
        for path in sorted((RESOURCE_DIR / "pipeline").rglob("*.json")):
            entries = json5.loads(path.read_text(encoding="utf-8-sig"))
            if duplicates := nodes.keys() & entries.keys():
                raise ValueError(f"{path} 中的重复节点 {duplicates}")
            nodes.update(entries)
        return nodes

    @cached_property
    def _maa_features(self):
        # 独立维护 720p 缓存，避免改变宿主特征集的分辨率。
        return FeatureSet(False, None, 0.002, 0.002, template_folder=str(RESOURCE_DIR.parent / "templates"))

    @cached_property
    def _maa_templates(self):
        return {}

    def _template(self, name):
        if name not in self._maa_templates:
            images = (RESOURCE_DIR.parent / "patterns").resolve()
            path = (images / name).resolve()
            if not path.is_relative_to(images) or path.suffix.lower() != ".png":
                raise ValueError(f"无效模板路径 {name}")
            image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
            if image is None:
                raise ValueError(f"无法读取模板 {path}")
            self._maa_templates[name] = image
        return self._maa_templates[name]

    @staticmethod
    def _frame(image):
        height, width = image.shape[:2]
        image = image[:, :, :3]
        if height == HEIGHT:
            return image
        return cv2.resize(image, (round(width * HEIGHT / height), HEIGHT), interpolation=cv2.INTER_AREA)

    def _ocr_hits(self, params, roi, frame, nodes):
        patterns = [re.compile(text) for text in params.get("expected", [])]
        options = {}
        if params.get("only_rec"):
            options["det"] = False
        if color_filter := params.get("color_filter"):
            _, colors = _parts(nodes[color_filter], "recognition", "ColorMatch")

            def filter_text(image):
                converted = cv2.cvtColor(image, colors["method"])
                return cv2.bitwise_not(cv2.inRange(converted, tuple(colors["lower"]), tuple(colors["upper"])))

            options["frame_processor"] = filter_text
        return self.ocr(frame=frame, box=roi, match=patterns or None, **options)

    def _find(self, kind, params, roi, frame, nodes):
        if kind == "OCR":
            hits = self._ocr_hits(params, roi, frame, nodes)
        elif kind == "ColorMatch":
            hits = _connected_colors(frame, roi, params)
        elif kind == "TemplateMatch":
            names = params["template"]
            hits = []
            for name in [names] if isinstance(names, str) else names:
                template = self._template(name) if name.endswith(".png") else None
                if template is not None and (template.shape[0] > roi.height or template.shape[1] > roi.width):
                    continue
                hits.extend(
                    self._maa_features.find_feature(
                        frame,
                        category_name=name,
                        template=template,
                        box=roi,
                        threshold=params.get("threshold", 0.7),
                        mask_function=_green_mask if params.get("green_mask") else None,
                    )
                )
        else:
            raise NotImplementedError(f"不支持的识别方式 {kind}")
        hit = min(hits, key=lambda b: (b.y, b.x), default=None)
        return Rect(hit.x, hit.y, hit.width, hit.height) if hit else None

    def _number_at_least(self, params, frame, nodes):
        """仅支持 {OCR节点}>=整数，读不到有效数字时禁止落入后续点击分支。"""
        expr = params["custom_recognition_param"]["expression"]
        match = re.fullmatch(r"\{(\w+)\}>=(\d+)", expr)
        if not match:
            raise NotImplementedError(f"不支持的数值比较 {expr}")
        name, minimum = match.groups()
        kind, ocr = _parts(nodes[name], "recognition", "DirectHit")
        if kind != "OCR" or not ocr.get("only_rec"):
            raise NotImplementedError(f"数值比较需要单行 OCR 节点 {name}")
        roi = _region(ocr, {}, frame)
        hits = self._ocr_hits(ocr, roi, frame, nodes) if roi else []
        if len(hits) != 1 or not hits[0].name.isdecimal():
            raise TimeoutError(f"{name} 未能识别数值")
        return Rect(roi.x, roi.y, roi.width, roi.height) if int(hits[0].name) >= int(minimum) else None

    def _match(self, ref, frame, boxes, nodes):
        node = nodes[ref] if isinstance(ref, str) else ref
        kind, params = _parts(node, "recognition", "DirectHit")
        if kind == "DirectHit":
            return Rect(0, 0, 0, 0)
        if kind == "Custom" and params["custom_recognition"] == "ExpressionRecognition":
            return self._number_at_least(params, frame, nodes)
        if kind == "And":
            hits = []
            for child in params["all_of"]:
                hit = self._match(child, frame, boxes, nodes)
                if hit is None:
                    return None
                hits.append(hit)
            hit = hits[params.get("box_index", 0)]
        elif kind == "Or":
            for child in params["any_of"]:
                hit = self._match(child, frame, boxes.copy(), nodes)
                if hit is not None:
                    break
            else:
                return None
        else:
            roi = _region(params, boxes, frame)
            hit = self._find(kind, params, roi, frame, nodes) if roi else None
        name = ref if isinstance(ref, str) else node.get("sub_name")
        if name and hit is not None:
            boxes[name] = hit
        return hit

    def _pipeline(self, overrides):
        if not overrides:
            return self._maa_nodes
        return self._maa_nodes | {name: self._maa_nodes.get(name, {}) | patch for name, patch in overrides.items()}

    def _recognize(self, entry, frame, nodes):
        kind, _ = _parts(nodes[entry], "recognition", "DirectHit")
        box = self._match(entry, frame, {}, nodes)
        return RecognitionDetail(entry, kind, box is not None, box)

    def run_recognition(self, entry, image, pipeline_override=None):
        """单帧识别，不产生输入。"""
        return self._recognize(entry, self._frame(image), self._pipeline(pipeline_override))

    def _point(self, x, y):
        scale = self.height / HEIGHT
        x, y = round(x * scale), round(y * scale)
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise ValueError(f"坐标超出画面 {(x, y)}")
        return x, y

    def _act(self, kind, params, box):
        if kind == "DoNothing":
            return
        if kind == "ClickKey":
            return self.press_key(chr(params["key"]).lower())
        if kind == "Custom" and params["custom_action"] == "EnsureMain":
            return self.ensure_main()
        if kind == "Custom" and params["custom_action"] == "ClearHitCount":
            # 计数由 run_task 按本次运行管理，独立调用动作时没有历史计数。
            return
        if kind == "Swipe":
            start, end = self._point(*params["begin"]), self._point(*params["end"])
            return self.swipe(
                *start,
                *end,
                duration=params.get("duration", 500) / 1000,
                settle_time=params.get("end_hold", 0) / 1000,
                after_sleep=0,
            )
        if "target" in params:
            x, y, w, h = params["target"]
            box = Rect(x + round(self.width * HEIGHT / self.height) if x < 0 else x, y + HEIGHT if y < 0 else y, w, h)
        if not box or min(box[2:]) <= 0:
            raise ValueError(f"{kind} 缺少有效的识别框")
        x, y, w, h = (v + d for v, d in zip(box, params.get("target_offset", (0, 0, 0, 0)), strict=True))
        if kind in ("Click", "TouchMove"):
            action = self.click if kind == "Click" else self.move
            return action(*self._point(x + w / 2, y + h / 2))
        if kind == "Custom" and params["custom_action"] == "SceneManagerMenuListClickItemAction":
            # MaaEnd 的菜单点位取文字上边中点再上移 15px，点到图标上。
            return self.click(*self._point(x + w / 2, y - 15))
        if kind == "Custom" and params["custom_action"] == "AutoAltClickAction":
            point = self._point(x + w / 2, y + h / 2)
            try:
                return self.click_with_alt(*point)
            except Exception:
                # 中途停止时任务层已禁用，仍须释放刚按下的 Alt。
                self.executor.interaction.send_key_up("alt")
                raise
        raise NotImplementedError(f"不支持的动作 {params.get('custom_action', kind)}")

    def _wait_freezes(self, wait):
        """按 Pipeline 的毫秒参数比较目标区域，超时只结束等待。"""
        if isinstance(wait, int):
            wait = {"time": wait}
        duration = wait["time"] / 1000
        if duration <= 0:
            return
        interval = min(duration, wait.get("rate_limit", 1000) / 1000)
        timeout = wait.get("timeout", 20000) / 1000
        threshold = wait.get("threshold", 0.95)
        x, y, w, h = wait.get("target", (0, 0, 0, 0))

        def capture():
            frame = self._frame(self.next_frame())
            left = x + frame.shape[1] if x < 0 else x
            top = y + frame.shape[0] if y < 0 else y
            return frame[top : top + (h or HEIGHT), left : left + (w or frame.shape[1])].copy()

        reference = capture()
        start = stable_since = self.active_time()
        while self.active_time() - start < timeout:
            self.sleep(interval)
            current = capture()
            if not current.size or current.shape != reference.shape:
                return
            score = cv2.matchTemplate(current, reference, cv2.TM_CCOEFF_NORMED)[0, 0]
            if score < threshold:
                reference = current
                stable_since = self.active_time()
            elif self.active_time() - stable_since >= duration:
                return
        self.log_info("等待画面稳定超时，继续识别")

    def run_action(self, entry, box=(0, 0, 0, 0), reco_detail="", pipeline_override=None):
        """执行单个节点的动作，box 与 run_recognition 的返回值使用同一坐标系。"""
        if reco_detail:
            raise NotImplementedError("不支持依赖序列化识别结果的动作")
        node = self._maa_defaults | self._pipeline(pipeline_override)[entry]
        kind, params = _parts(node, "action", "DoNothing")
        if wait := node.get("pre_wait_freezes"):
            self._wait_freezes(wait)
        self.sleep(node["pre_delay"] / 1000)
        success = self._act(kind, params, box) is not False
        if wait := node.get("post_wait_freezes"):
            self._wait_freezes(wait)
        self.sleep(node["post_delay"] / 1000)
        return ActionDetail(entry, kind, Rect(*box), success)

    def run_task(self, entry, pipeline_override=None):
        """按 next 顺序在同一帧上选择分支，JumpBack 子流程结束后重新识别父节点的 next。"""
        nodes = self._pipeline(pipeline_override)
        parent = {"next": [entry]}
        parents, results = [], []
        counts, anchors = {}, {}
        last_match, repeats = None, 0

        def choose():
            frame = self._frame(self.frame)
            for ref in parent["next"]:
                name = ref.removeprefix("[JumpBack]")
                if name.startswith("[Anchor]"):
                    name = anchors.get(name.removeprefix("[Anchor]"))
                if not name or counts.get(name, 0) >= nodes[name].get("max_hit", float("inf")):
                    continue
                recognition = self._recognize(name, frame, nodes)
                if recognition.hit:
                    return ref, recognition, perceptual_hash(frame, hash_size=16)
            return None

        while True:
            interval = parent.get("rate_limit", self._maa_defaults["rate_limit"]) / 1000
            choice = self.wait_until(
                choose,
                time_out=parent.get("timeout", 10000) / 1000,
                settle_time=0,
                post_action=lambda delay=interval: self.sleep(delay),
            )
            if not choice:
                if parent.get("on_error"):
                    parent = {"next": parent["on_error"]}
                    continue
                break
            ref, recognition, frame_hash = choice
            name = recognition.name
            # 无动作节点和鼠标复位可能夹在两次点击之间，不能打断对重复点击的检查。
            kind, _ = _parts(nodes[name], "action", "DoNothing")
            if kind not in ("DoNothing", "TouchMove"):
                current = (recognition, frame_hash)
                repeats = repeats + 1 if current == last_match else 0
                if repeats >= 3 and "max_hit" not in nodes[name]:
                    raise TimeoutError(f"{name} 重试后画面仍未变化")
                last_match = current
            if ref.startswith("[JumpBack]"):
                parents.append(parent)
            self.logger.info(f"MaaLike {name} {recognition.box}")
            action = self.run_action(name, recognition.box, pipeline_override=pipeline_override)
            if not action.success:
                raise RuntimeError(f"{name} 执行动作失败")
            counts[name] = counts.get(name, 0) + 1
            anchors.update(nodes[name].get("anchor", {}))
            if action.action == "Custom":
                _, params = _parts(nodes[name], "action", "DoNothing")
                if params["custom_action"] == "ClearHitCount":
                    for target in params["custom_action_param"]["nodes"]:
                        counts.pop(target, None)
            results.append(NodeDetail(name, recognition, action))
            if nodes[name].get("next"):
                parent = nodes[name]
            elif parents:
                parent = parents.pop()
            else:
                return TaskDetail(entry, results)
        previous = results[-1].name if results else entry
        raise TimeoutError(f"{previous} 后等待节点超时 {parent['next']}")

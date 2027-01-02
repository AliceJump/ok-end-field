"""用当前 ok-ef 任务执行 MaaFramework 的 Pipeline 协议子集。所有识别框均使用 720p 坐标。"""

import re
from functools import cached_property
from pathlib import Path
from typing import NamedTuple

import cv2
import json5
import numpy as np
from ok.feature.Box import Box
from ok.feature.FeatureSet import FeatureSet

from src.image.frame_processes import isolate_by_hsv_ranges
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
    template: str | None = None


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
    # 兼容扁平写法和 {"type": ..., "param": {...}} 写法。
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


def _color_matches(frame, roi, params):
    if params["method"] != cv2.COLOR_BGR2HSV:
        raise NotImplementedError("ColorMatch 仅支持 HSV")
    image = frame[roi.y : roi.y + roi.height, roi.x : roi.x + roi.width]
    lower, upper = params["lower"], params["upper"]
    if isinstance(lower[0], int):
        lower, upper = [lower], [upper]
    ranges = zip(lower, upper, strict=True)
    mask = isolate_by_hsv_ranges(image, ranges, invert=False, kernel_size=0)[:, :, 0]
    if not params.get("connected"):
        if cv2.countNonZero(mask) < params["count"]:
            return []
        x, y, w, h = cv2.boundingRect(mask)
        return [Box(roi.x + x, roi.y + y, w, h)]
    stats = cv2.connectedComponentsWithStats(mask, connectivity=8)[2]
    return [
        Box(roi.x + int(x), roi.y + int(y), int(w), int(h)) for x, y, w, h, area in stats[1:] if area >= params["count"]
    ]


class PipelineMixin:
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

    def _find_all(self, kind, params, roi, frame):
        if kind == "OCR":
            patterns = [re.compile(text) for text in params["expected"]]
            hits = self.ocr(frame=frame, box=roi, match=patterns)
        elif kind == "ColorMatch":
            hits = _color_matches(frame, roi, params)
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
                    )
                )
        else:
            raise NotImplementedError(f"不支持的识别方式 {kind}")
        for hit in sorted(hits, key=lambda b: (b.y, b.x)):
            yield Rect(hit.x, hit.y, hit.width, hit.height), hit.name if kind == "TemplateMatch" else None

    def _custom_recognition(self, params, roi, frame, state):
        raise NotImplementedError(params["custom_recognition"])

    def _matches(self, ref, frame, boxes, nodes, states):
        node = nodes[ref] if isinstance(ref, str) else ref
        kind, params = _parts(node, "recognition", "DirectHit")
        if kind == "DirectHit":
            yield Rect(0, 0, 0, 0), None
        elif kind == "And":
            yield from self._match_all(params["all_of"], params.get("box_index", 0), frame, boxes, nodes, states)
        elif kind == "Or":
            for child in params["any_of"]:
                match = next(self._matches(child, frame, boxes, nodes, states), None)
                if match:
                    yield match
                    return
        else:
            roi = _region(params, boxes, frame)
            if roi and kind == "Custom":
                if hit := self._custom_recognition(params, roi, frame, states.setdefault(id(node), {})):
                    yield hit, None
            elif roi:
                yield from self._find_all(kind, params, roi, frame)

    def _match_all(self, children, index, frame, boxes, nodes, states):
        """按顺序验证相对区域，后续条件不满足时继续检查下一个候选框。"""
        child, *rest = children
        for box, template in self._matches(child, frame, boxes, nodes, states):
            if not rest:
                yield box, template
                continue
            scope = boxes | {child: box} if isinstance(child, str) else boxes
            for other, name in self._match_all(rest, index - 1, frame, scope, nodes, states):
                yield (box if index == 0 else other), template or name
            # 只有后续搜索区域依赖当前框时，才需要换候选重试。
            if not isinstance(child, str) or not any(
                _parts(nodes[ref] if isinstance(ref, str) else ref, "recognition", "DirectHit")[1].get("roi") == child
                for ref in rest
            ):
                return

    def _pipeline(self, overrides):
        if not overrides:
            return self._maa_nodes

        def merge(base, patch):
            if isinstance(base, dict) and isinstance(patch, dict):
                return base | {key: merge(base.get(key), value) for key, value in patch.items()}
            return patch

        return merge(self._maa_nodes, overrides)

    def _recognize(self, entry, frame, nodes, states):
        kind, _ = _parts(nodes[entry], "recognition", "DirectHit")
        box, template = next(self._matches(entry, frame, {}, nodes, states), (None, None))
        return RecognitionDetail(entry, kind, box is not None, box, template)

    def run_recognition(self, entry, image, pipeline_override=None):
        """单帧识别，不产生输入。"""
        return self._recognize(entry, self._frame(image), self._pipeline(pipeline_override), {})

    def _point(self, x, y):
        scale = self.height / HEIGHT
        x, y = round(x * scale), round(y * scale)
        if not (0 <= x < self.width and 0 <= y < self.height):
            raise ValueError(f"坐标超出画面 {(x, y)}")
        return x, y

    def _act(self, kind, params, box):
        if kind == "DoNothing":
            return
        if kind == "Swipe":

            def endpoint(key):
                if params[key] is not True:
                    return self._point(*params[key])
                if not box or min(box[2:]) <= 0:
                    raise ValueError("相对滑动缺少有效的识别框")
                x, y, w, h = box
                dx, dy, dw, dh = params.get(key + "_offset", (0, 0, 0, 0))
                return self._point(x + dx + (w + dw) / 2, y + dy + (h + dh) / 2)

            start, end = endpoint("begin"), endpoint("end")
            return self.swipe(
                *start,
                *end,
                duration=params.get("duration", 500) / 1000,
                settle_time=params.get("end_hold", 0) / 1000,
                after_sleep=0,
            )
        if kind == "Click":
            x, y, w, h = self._target_box(params, box)
            return self.click(*self._point(x + w / 2, y + h / 2))
        raise NotImplementedError(f"不支持的动作 {kind}")

    @staticmethod
    def _target_box(params, box):
        if not box or min(box[2:]) <= 0:
            raise ValueError("点击缺少有效的识别框")
        return Rect(*(v + d for v, d in zip(box, params.get("target_offset", (0, 0, 0, 0)), strict=True)))

    def _custom_action(self, params, box, nodes, counts):
        """子类可在当前流程上下文中执行自定义动作。"""
        raise NotImplementedError(f"不支持的动作 {params['custom_action']}")

    def _wait_freezes(self, wait):
        """按 Pipeline 的毫秒参数比较目标区域，超时只结束等待。"""
        duration = wait["time"] / 1000
        if duration <= 0:
            return
        interval = min(duration, wait.get("rate_limit", 1000) / 1000)
        timeout = wait.get("timeout", 20000) / 1000
        threshold = wait.get("threshold", 0.95)
        x, y, w, h = wait["target"]

        def capture():
            return self._frame(self.next_frame())[y : y + h, x : x + w].copy()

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
        return self._run_action(entry, box, self._pipeline(pipeline_override), {})

    def _run_action(self, entry, box, nodes, counts):
        node = self._maa_defaults | nodes[entry]
        kind, params = _parts(node, "action", "DoNothing")
        self.sleep(node["pre_delay"] / 1000)
        if kind == "Custom":
            success = self._custom_action(params, box, nodes, counts) is not False
        else:
            success = self._act(kind, params, box) is not False
        if wait := node.get("post_wait_freezes"):
            self._wait_freezes(wait)
        self.sleep(node["post_delay"] / 1000)
        return ActionDetail(entry, kind, Rect(*box), success)

    def run_task(self, entry, pipeline_override=None):
        """按 next 顺序在同一帧上选择分支，JumpBack 子流程结束后重新识别父节点的 next。"""
        return self._run_pipeline(entry, self._pipeline(pipeline_override), {})

    def _run_pipeline(self, entry, nodes, counts):
        parent = {"next": [entry]}
        parents, results = [], []
        states = {}
        last_match, repeats = None, 0

        def choose():
            frame = self._frame(self.frame)
            for ref in parent["next"]:
                name = ref.removeprefix("[JumpBack]")
                limit = nodes[name].get("max_hit")
                if limit is not None and counts.get(name, 0) >= limit:
                    continue
                recognition = self._recognize(name, frame, nodes, states)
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
                break
            ref, recognition, frame_hash = choice
            name = recognition.name
            # 连续翻页允许反复命中相同坐标，只在整幅画面也没有变化时停止重试。
            current = (recognition, frame_hash)
            repeats = repeats + 1 if current == last_match else 0
            if repeats >= 3:
                raise TimeoutError(f"{name} 重试后画面仍未变化")
            last_match = current
            if ref.startswith("[JumpBack]"):
                parents.append(parent)
            self.logger.info(f"MaaLike {name} {recognition.box}")
            counts[name] = counts.get(name, 0) + 1
            action = self._run_action(name, recognition.box, nodes, counts)
            if not action.success:
                raise RuntimeError(f"{name} 执行动作失败")
            results.append(NodeDetail(name, recognition, action))
            if nodes[name].get("next"):
                parent = nodes[name]
            elif parents:
                parent = parents.pop()
            else:
                return TaskDetail(entry, results)
        previous = results[-1].name if results else entry
        raise TimeoutError(f"{previous} 后等待节点超时 {parent['next']}")

"""Bind Python decisions to the PC resource nodes. SDK imports stay inside the worker."""

import logging
import time

from . import FrameUnavailable
from .analyzer import Detection
from .config import DEFAULT_ATTACH
from .engine import INSTANT_ACTIONS, LEVEL, REQUIRED_NODES, SCREEN, Engine

LOG = logging.getLogger(__name__)
ACTION_BOX = (600, 320, 80, 80)
LEVEL_CROP = "__Okef720LevelCrop"


def _register_level_crop(resource):
    # Copy the installed OCR rules once. The cropped array supplies the entire ROI.
    try:
        node = resource.get_node_data(LEVEL)
        recognition = node.get("recognition") if isinstance(node, dict) else None
        if not isinstance(recognition, dict) or recognition.get("type") != "OCR":
            return False
        param = recognition.get("param")
        if not isinstance(param, dict) or param.get("only_rec") is not True:
            return False
        local = {**param, "roi": [0, 0, 0, 0], "roi_offset": [0, 0, 0, 0]}
        return resource.override_pipeline({LEVEL_CROP: {"recognition": {**recognition, "param": local}}})
    except InterruptedError:
        raise
    except (AttributeError, TypeError, RuntimeError, OSError, ValueError):
        LOG.warning("720P 等级 OCR 裁剪节点不可用，保留原识别路径", exc_info=True)
        return False


def _level_pixels(image, overrides):
    # Leave negative coordinates, clipping and nonstandard overrides to Maa.
    if overrides.keys() != {"roi", "roi_offset"}:
        return None
    roi = overrides["roi"]
    if not isinstance(roi, list) or len(roi) != 4 or not all(type(v) is int for v in roi):
        return None
    x, y, w, h = roi
    offset = overrides["roi_offset"]
    if offset != [-25, h + 35, 20, 4] or x < 0 or y < 0 or w <= 0 or h <= 0:
        return None
    x, y, w, h = (v + delta for v, delta in zip(roi, offset))
    if x < 0 or y < 0 or x + w > 1280 or y + h > 720:
        return None
    return image[y:y + h, x:x + w].copy()


class ContextPort:
    def __init__(self, session, context, *, level_crop=False):
        self.session = session
        self.context = context
        self.level_crop = level_crop

    def check(self):
        self.session.guard()
        if self.session.tasker.stopping:
            raise InterruptedError("720P 战斗已停止")

    def capture(self):
        self.check()
        return self.session.capture()

    def _recognize(self, name, image, overrides):
        self.check()
        if image is None or image.shape[:2] != (720, 1280):
            raise ValueError("战斗识别仅支持原生 1280×720 画面")
        if self.level_crop and name == LEVEL and overrides:
            pixels = _level_pixels(image, overrides)
            if pixels is not None:
                try:
                    detail = self.context.run_recognition(LEVEL_CROP, pixels)
                except InterruptedError:
                    raise
                except (AttributeError, TypeError, RuntimeError, OSError, ValueError):
                    detail = None
                self.check()
                if detail is not None:  # A valid OCR miss is final, too.
                    return detail
                self.level_crop = False
        patch = {name: overrides} if overrides else None
        try:
            detail = self.context.run_recognition(name, image, patch)
        except InterruptedError:
            raise
        except (RuntimeError, OSError, ValueError):
            # Only auxiliary node failures are recoverable. Never mask a failed guard or model.
            self.check()
            if name == SCREEN:
                raise
            LOG.warning("720P 辅助识别调用失败 %s", name, exc_info=True)
            return None
        self.check()
        if detail is None:
            if name == SCREEN:
                raise FrameUnavailable(f"720P 识别节点无结果 {name}")
            LOG.warning("720P 辅助识别节点无结果 %s", name)
        return detail

    def detect(self, image):
        detail = self._recognize(SCREEN, image, None)
        if not detail.hit or detail.all_results is None:
            return None
        # The SDK can pass raw JSON arrays or iterable Rect objects. Use the full detector output.
        detections = []
        for item in detail.all_results:
            if not hasattr(item, "label") or not hasattr(item, "box") or not hasattr(item, "score"):
                continue
            x, y, width, height = item.box
            detections.append(Detection(item.label, (x, y, width, height), item.score))
        return detections

    def hit(self, name, image, **overrides):
        detail = self._recognize(name, image, overrides)
        return None if detail is None else bool(detail.hit)

    def action(self, name, *, release=False):
        if release:
            # post_stop owns auto_up once cancellation reaches the controller.
            if self.session.tasker.stopping:
                return
        else:
            self.check()
        result = self.context.run_action(name, ACTION_BOX)
        if not result or not result.success:
            if release and self.session.tasker.stopping:
                return
            if not release and name in INSTANT_ACTIONS:
                # A missed one-shot action must not discard the rest of this frame's queue.
                self.check()
                LOG.warning("720P 单次动作未完成 %s", name)
                return
            raise RuntimeError(f"720P 动作未完成 {name}")

    def sleep(self, seconds):
        until = time.monotonic() + seconds
        while True:
            self.check()
            remaining = until - time.monotonic()
            if remaining <= 0:
                return
            time.sleep(min(remaining, 0.025))


class Callbacks:
    """One analyzer per session. Store failures so a native miss cannot mask a Python exception."""

    def __init__(self, session):
        self.session = session
        self.engine = Engine()
        self.failure = None

    def register(self, entry_name, action_name):
        from maa.custom_action import CustomAction
        from maa.custom_recognition import CustomRecognition

        resource = self.session.resource
        missing = REQUIRED_NODES.difference(resource.node_list)
        if missing:
            raise RuntimeError(f"720P 战斗组件缺少节点 {sorted(missing)}")
        callbacks = self
        level_crop = _register_level_crop(resource)

        class Entry(CustomRecognition):
            def analyze(self, context, argv):
                try:
                    if argv is None or argv.image is None:
                        return None
                    port = ContextPort(callbacks.session, context)
                    return argv.roi if callbacks.engine.entry(port, argv.image) else None
                except BaseException as exc:
                    callbacks.fail(exc)
                    return None

        class Fight(CustomAction):
            def run(self, context, argv):
                try:
                    if callbacks.failure is not None:
                        return False
                    node = context.get_node_data(argv.node_name)
                    attach = node["attach"]
                    if set(attach) - {"pause_exit_nodes"} != set(DEFAULT_ATTACH):
                        raise ValueError("720P 战斗配置不完整")
                    port = ContextPort(callbacks.session, context, level_crop=level_crop)
                    reason = callbacks.engine.fight(port, attach)
                    LOG.info("720P 自动战斗退出 %s", reason)
                    return True
                except BaseException as exc:
                    callbacks.fail(exc)
                    return False

        if not resource.register_custom_recognition(entry_name, Entry()):
            raise RuntimeError("720P 开战识别注册失败")
        if not resource.register_custom_action(action_name, Fight()):
            raise RuntimeError("720P 战斗动作注册失败")

    def fail(self, exc):
        # Never let exceptions escape through a ctypes callback. A failed worker is retired by the host.
        if self.session.tasker.stopping:
            return
        if self.failure is None:
            self.failure = exc
            if not isinstance(exc, InterruptedError):
                LOG.exception("720P 战斗回调异常")

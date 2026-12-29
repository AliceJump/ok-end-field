# SPDX-License-Identifier: AGPL-3.0-only
"""PC interaction, hit counters and reward OCR. See docs/zh-CN/第三方组件声明.md for sources."""

import json
import logging
import time

from . import FrameUnavailable, movement
from .callbacks import ContextPort

LOG = logging.getLogger(__name__)
ALT_DOWN = "__AutoAltClickAltKeyDownAction"
ALT_CLICK = "__AutoAltClickMouseClickAction"
ALT_UP = "__AutoAltClickAltKeyUpAction"
ALT_ACTION = "AutoAltClickAction"
UNTIL_FOUND = "RepeatUntilFoundAction"
UNTIL_GONE = "RepeatUntilNotFoundAction"
INNER = "__RepeatUntilActionInner"
REQUIRED_NODES = {ALT_DOWN, ALT_CLICK, ALT_UP, *movement.REQUIRED_NODES}


class StagePort(ContextPort):
    def action(self, name, box=(0, 0, 0, 0), overrides=None, *, release=False):
        if release:
            if self.session.tasker.stopping:
                return False  # The controller's auto-up takes over during post_stop.
        else:
            self.check()
        try:
            result = self.context.run_action(name, box, pipeline_override=overrides)
        except InterruptedError:
            raise
        except (RuntimeError, OSError, ValueError):
            if release:
                raise
            self.check()
            LOG.warning("720P 副本动作调用失败 %s", name, exc_info=True)
            return False
        if not result or not result.success:
            if release and not self.session.tasker.stopping:
                raise RuntimeError(f"720P 副本按键未释放 {name}")
            return False
        return True


def alt_click(port, box, params):
    offset = params.get("target_offset") if isinstance(params, dict) else None
    if isinstance(offset, list) and len(offset) == 4 and all(type(v) is int for v in offset):
        box = tuple(a + b for a, b in zip(box, offset))
    try:
        success = port.action(ALT_DOWN) and port.action(ALT_CLICK, box)
    finally:
        released = port.action(ALT_UP, release=True)
    return success and released


def _inner(port, box, params):
    custom = params.get("custom_action")
    if custom == ALT_ACTION:
        # Nested Python callbacks need a real recognition ID. Use the original outer box directly.
        return alt_click(port, box, params.get("custom_action_param"))
    if custom:
        param = {"custom_action": custom}
        if "custom_action_param" in params:
            param["custom_action_param"] = params["custom_action_param"]
        action = {"type": "Custom", "param": param}
    else:
        action = {"type": params["action"], "param": {}}
    node = {"action": action, "pre_delay": 0, "post_delay": 0, "rate_limit": 0}
    return port.action(INNER, box, {INNER: node})


def repeat_until(port, box, params, *, found, clock=time.monotonic_ns):
    """Keep the initial action box. Poll on one fresh image per tick, including the deadline tick."""
    if not isinstance(params, dict) or any(
        key in params and params[key] is not None and not isinstance(params[key], str)
        for key in ("action", "custom_action")
    ):
        return False
    nodes = params.get("wait_nodes") if found else [params.get("wait_node")]
    count = params.get("repeat_count", 0)
    interval = params.get("interval_ms", 0)
    if (not isinstance(nodes, list) or not nodes or not all(isinstance(n, str) and n for n in nodes)
            or type(count) is not int or type(interval) is not int or interval < 0
            or not (params.get("action") or params.get("custom_action"))):
        return False
    for _ in range(count if count > 0 else 3):
        port.check()
        if not _inner(port, box, params):
            LOG.warning("720P 副本动作未完成，继续检查画面")
        deadline = clock() + (interval or 3000) * 1_000_000
        while (remaining := deadline - clock()) > 0:
            port.sleep(min(remaining, 500_000_000) / 1_000_000_000)
            port.check()
            try:
                image = port.capture()
            except FrameUnavailable:
                continue
            if found:
                if any(port.hit(node, image) for node in nodes):
                    return True
            elif not port.hit(nodes[0], image):
                return True
    return False


def clear_hit_count(context, params):
    nodes = params.get("nodes")
    strict = params.get("strict")
    if not isinstance(nodes, list) or not nodes or (strict is not None and type(strict) is not bool):
        return False
    if any(not isinstance(name, str) for name in nodes):
        return False
    success = True
    for name in nodes:
        if not name or not context.clear_hit_count(name):
            LOG.warning("720P 清除节点命中次数失败 %s", name)
            success = False
    return success or not strict


def _ocr_detail(context, name, detail):
    """Follow And.box_index, including named children, as in pkg/recogtarget.SelectDetail."""
    visited = set()
    while name and name not in visited:
        visited.add(name)
        node = context.get_node_data(name)
        if not isinstance(node, dict):
            return None
        recognition = node.get("recognition", node.get("type"))
        if isinstance(recognition, dict):
            node = recognition.get("param", recognition)
            recognition = recognition.get("type")
        if recognition != "And":
            return detail
        if not isinstance(node, dict):
            return None
        children = node.get("all_of")
        results = getattr(detail.best_result, "sub_results", None)
        index = node.get("box_index", 0)
        if not isinstance(children, list) or not isinstance(results, list):
            return None
        if type(index) is not int or not 0 <= index < min(len(children), len(results)):
            return None
        detail = results[index]
        if not isinstance(children[index], str) or detail is None:
            return detail
        name = children[index].strip()
    return None


def focus_ocr(port, params):
    name = params.get("node")
    focus = params.get("focus") or ""
    if not isinstance(name, str) or not name.strip() or not isinstance(focus, str):
        return False
    name = name.strip()
    try:
        detail = port._recognize(name, port.capture(), None)
    except FrameUnavailable:
        return False
    if not detail or not detail.hit:
        return False
    selected = _ocr_detail(port.context, name, detail)
    if selected is None:
        return False
    for item in selected.filtered_results or selected.all_results or ():
        text = getattr(item, "text", "")
        if isinstance(text, str) and text.strip():
            # The PC reward nodes use one %s. The host keeps its own stamina accounting.
            LOG.info("%s", (focus.strip() or "%s").replace("%s", text.strip(), 1))
            return True
    return False


ACTIONS = {ALT_ACTION, UNTIL_FOUND, UNTIL_GONE, "ClearHitCount", "FocusOCRAction", *movement.ACTIONS}


def register(callbacks):
    from maa.custom_action import CustomAction

    motion = movement.Movement()

    class StageAction(CustomAction):
        def run(self, context, argv):
            try:
                if callbacks.failure is not None:
                    return False
                port = StagePort(callbacks.session, context)
                port.check()
                name = argv.custom_action_name
                try:
                    params = json.loads(argv.custom_action_param or "{}")
                except (TypeError, ValueError):
                    if name != ALT_ACTION:
                        return False
                    params = {}
                box = tuple(argv.box)
                if name == ALT_ACTION:
                    return alt_click(port, box, params)
                if params is None:
                    params = {}
                if not isinstance(params, dict):
                    return False
                if name == "ClearHitCount":
                    return clear_hit_count(context, params)
                if name == "FocusOCRAction":
                    return focus_ocr(port, params)
                if name in (UNTIL_FOUND, UNTIL_GONE):
                    return repeat_until(port, box, params, found=name == UNTIL_FOUND)
                if name == "CharacterMoveToTargetAction" and not argv.reco_detail.hit:
                    return False
                return motion.run(name, port, box, params)
            except BaseException as exc:
                callbacks.fail(exc)
                return False

    resource = callbacks.session.resource
    for name in sorted(ACTIONS):
        if not resource.register_custom_action(name, StageAction()):
            raise RuntimeError(f"720P 副本动作注册失败 {name}")

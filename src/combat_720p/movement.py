"""PC 开战移动。移植自 v3.7.0 的 common/charactercontroller/controller.go，许可见第三方组件声明。"""

# SPDX-License-Identifier: AGPL-3.0-only

_AXIS = "CharacterControllerForwardAxisAction"
_YAW = "CharacterControllerYawDeltaAction"
_PITCH = "CharacterControllerPitchDeltaAction"
_TARGET = "CharacterMoveToTargetAction"
_LOST = "CharacterMoveToTargetNotFoundAction"
_PARAMETERS = {
    _AXIS: ("axis",),
    _YAW: ("delta",),
    _PITCH: ("delta",),
    _TARGET: ("align_threshold", "far_target_width"),
    _LOST: ("delta",),
}
ACTIONS = frozenset(_PARAMETERS)

_FORWARD = "__CharacterControllerAxisLongPressForwardAction"
_BACKWARD = "__CharacterControllerAxisLongPressBackwardAction"
_SPRINT = "__CharacterControllerShiftClickAction"
_SWIPE = "__CharacterControllerDeltaSwipeAction"
_ALT_DOWN = "__CharacterControllerDeltaAltKeyDownAction"
_CENTER = "__CharacterControllerDeltaClickCenterAction"
_ALT_UP = "__CharacterControllerDeltaAltKeyUpAction"
REQUIRED_NODES = frozenset({_FORWARD, _BACKWARD, _SPRINT, _SWIPE, _ALT_DOWN, _CENTER, _ALT_UP})


def _div(value: int, divisor: int) -> int:
    # Go 的有符号整数除法向零截断，左转时不能用向下取整。
    return value // divisor if value >= 0 else -(-value // divisor)


def _move_axis(port, duration: int) -> None:
    if duration:
        node = _FORWARD if duration > 0 else _BACKWARD
        port.action(node, overrides={node: {"duration": abs(duration)}})


class Movement:
    """每个工作会话保留自己的视角偏移及最近一次光球命中。"""

    def __init__(self):
        self._cursor_x = self._cursor_y = 0
        self._last_target: tuple[int, int, int | None] | None = None

    def _rotate(self, port, dx: int, dy: int) -> None:
        # 只在下一次旋转前检查上次累计偏移，恰好位于边界时仍从原位置拖动。
        if abs(self._cursor_x) > 320 or abs(self._cursor_y) > 180:
            try:
                port.action(_ALT_DOWN)
                port.check()
                port.action(_CENTER)
            finally:
                port.action(_ALT_UP, release=True)
            self._cursor_x = self._cursor_y = 0
            port.check()

        x, y = 640 + self._cursor_x, 360 + self._cursor_y
        swipe = {
            "begin": [x, y, 1, 1],
            "end": [x + dx, y + dy, 1, 1],
            "custom_action_param": {"dx": dx, "dy": dy},
        }
        port.action(_SWIPE, overrides={_SWIPE: swipe})
        self._cursor_x += dx
        self._cursor_y += dy

    def _approach(self, port, box, threshold: int, far_width: int | None) -> None:
        x, y, width, height = box
        offset = x + _div(width, 2) - 640
        self._last_target = (offset, width, far_width)
        if far_width is not None and width < far_width:
            _move_axis(port, 200)
            port.sleep(0.3)
            port.check()
            port.action(_SPRINT)
            port.sleep(2.0)
            port.check()
            port.action(_SPRINT)
        elif abs(offset) > threshold:
            self._rotate(port, _div(offset, 3), 0)
        elif y + _div(height, 2) > 480:
            _move_axis(port, -200)
        else:
            _move_axis(port, 200)

    def run(self, name: str, port, box: tuple[int, int, int, int], params: dict) -> bool:
        """调用方提供已命中的框。与原版相同，单次动作返回值不决定回调结果，停止异常向外传播。"""
        if name not in ACTIONS or not isinstance(params, dict):
            return False
        for key in _PARAMETERS[name]:
            value = params.get(key)
            if value is not None and (type(value) is not int or not -(1 << 63) <= value < (1 << 63)):
                return False

        port.check()
        if name == _AXIS:
            _move_axis(port, 100 * (params.get("axis") or 0))
        elif name == _TARGET:
            threshold = params.get("align_threshold")
            self._approach(port, box, 120 if threshold is None else threshold, params.get("far_target_width"))
        else:
            delta = params.get("delta") or 0
            delta -= _div(delta, 360) * 360
            if name == _LOST:
                last, self._last_target = self._last_target, None
                delta = abs(delta)
                if last is not None:
                    offset, width, far_width = last
                    if offset < 0 and (far_width is None or width >= far_width):
                        delta = -delta
            if name == _PITCH:
                self._rotate(port, 0, 2 * delta)
            else:
                self._rotate(port, 2 * delta, 0)
        return True

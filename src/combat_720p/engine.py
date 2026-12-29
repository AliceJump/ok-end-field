# SPDX-License-Identifier: AGPL-3.0-only
"""PC fight loop adapted from v3.7.0. See docs/zh-CN/第三方组件声明.md for source and changes."""

import logging
import time
from typing import Protocol

from . import FrameUnavailable
from .analyzer import CHARACTER_REGIONS, Analyzer, Detection
from .strategy import Strategy
from .timeline import Timeline

LOG = logging.getLogger(__name__)
SCREEN = "__AutoFightRecognitionScreen"
LEVEL = "__AutoFightRecognitionCharactorLevelShow"  # Pipeline spelling.
DISPLACING = "__AutoFightRecognitionSwitchOffOperator"
GATE = "__AutoFightRecognitionProtocolSpaceMechanicsGate"
RESTART = "__AutoFightRecognitionProtocolSpaceRestart"
PREFIX = "__AutoFightAction"
SIMPLE = {"attack": "AttackClick", "dodge": "Dodge", "lock": "LockTarget", "combo": "ComboClick"}
SLOTTED = {"switch": "SwitchCharacterOperators", "skill": "SkillOperators", "ultimate": "EndSkillOperators"}
DIRECTIONS = {"back": "MoveBack", "forward": "MoveForward", "left": "MoveLeft", "right": "MoveRight"}
INSTANT_ACTIONS = {
    *(PREFIX + name for name in SIMPLE.values()),
    *(f"{PREFIX}{name}{slot}" for name in SLOTTED.values() for slot in range(1, 5)),
}
REQUIRED_NODES = {
    SCREEN, LEVEL, DISPLACING, GATE, RESTART,
    PREFIX + "AttackTouchDown", PREFIX + "AttackTouchUp", *INSTANT_ACTIONS,
    *(PREFIX + name + end for name in DIRECTIONS.values() for end in ("KeyDown", "KeyUp")),
}


class Port(Protocol):
    """All external operations belong to one callback. No controller in the strategy or analyzer."""

    def check(self) -> None: ...
    def capture(self) -> object: ...
    def detect(self, image: object) -> list[Detection] | None: ...
    def hit(self, name: str, image: object, **overrides) -> bool | None: ...
    def action(self, name: str, *, release: bool = False) -> None: ...
    def sleep(self, seconds: float) -> None: ...


def execute(port: Port, actions: list[tuple[str, int]]) -> None:
    for kind, slot in actions:
        port.check()
        if kind == "sleep":
            port.sleep(1.0)
        elif kind in DIRECTIONS:
            move = PREFIX + DIRECTIONS[kind]
            port.action(move + "KeyDown")
            try:
                port.action(PREFIX + "Dodge")
            finally:
                port.action(move + "KeyUp", release=True)
        elif kind in SLOTTED and 1 <= slot <= 4:
            port.action(f"{PREFIX}{SLOTTED[kind]}{slot}")
        elif kind in SIMPLE:
            port.action(PREFIX + SIMPLE[kind])
        else:
            raise ValueError(f"无效的 720P 战斗动作 {kind} {slot}")


class Engine:
    """Analyzer history survives entry polls. Each fight gets a new queue, clock origin and timeline."""

    def __init__(self, clock=time.monotonic):
        self.clock = clock
        self.analyzer = Analyzer()
        self._window_start_ns = None
        self._elapsed_ns = 0
        self._samples = 0

    def _now_ns(self):
        return round(self.clock() * 1_000_000_000)

    def _observe(self, port, image):
        detections = port.detect(image)
        self.analyzer.update(self.clock(), detections or [], hit=detections is not None)

    def _frame(self, port):
        start = self._now_ns()
        try:
            image = port.capture()
            self._observe(port, image)
            return image
        finally:
            # captureAndUpdateScreenDetail defers recording even when a frame fails.
            self._record_capture(start)

    def _record_capture(self, start_ns):
        now = self._now_ns()
        if self._window_start_ns is None:
            self._window_start_ns = now
        self._elapsed_ns += now - start_ns
        self._samples += 1
        if now - self._window_start_ns >= 5_000_000_000:
            average_ms = self._elapsed_ns // self._samples // 1_000_000
            if average_ms > 500:
                LOG.warning("720P 截图与识别平均用时 %d ms", average_ms)
            self._window_start_ns = now
            self._elapsed_ns = 0
            self._samples = 0

    def entry(self, port: Port, image: object) -> bool:
        for extra in range(3):
            port.check()
            try:
                if extra:
                    image = port.capture()
                if image is None:
                    return False
                self._observe(port, image)
            except FrameUnavailable:
                # Failed entry observations produce a miss, without adding a blank vote.
                port.check()
                return False
            decision = self.analyzer.entry(extra)
            if decision is not None:
                return decision
        return False

    def _wait_restart(self, port):
        try:
            image = port.capture()
            if not port.hit(GATE, image):
                return
            deadline = self._now_ns() + 5_000_000_000
            # Only an actual miss should wait. A failed optional recognition ends this gate.
            while port.hit(RESTART, image) is False and self._now_ns() <= deadline:
                port.sleep(1.0)
                image = port.capture()
        except FrameUnavailable:
            # This pre-fight countdown is optional even if its first capture fails.
            port.check()

    def _fight(self, port, strategy, exit_nodes):
        pause_start_ns = None
        last_level_check_ns = None
        state = self.analyzer
        while True:
            port.check()
            image = self._frame(port)
            selected = state.get_character_select()
            if not selected:
                strategy.pause(self.clock())
                if pause_start_ns is None:
                    pause_start_ns = self._now_ns()
                if self._now_ns() - pause_start_ns >= 10_000_000_000:
                    return "hud_timeout"
                for node in exit_nodes:
                    if port.hit(node, image):
                        return node
                continue
            pause_start_ns = None
            combos = state.get_character_combo_full()
            if (
                state.get_character_level()
                and not state.get_enemy_target(now=self.clock())
                and not state.get_enemy_facing_left()
                and not state.get_enemy_facing_right()
                and not state.get_enemy_facing_back()
                and not combos
            ):
                return "level"
            if last_level_check_ns is None or self._now_ns() - last_level_check_ns >= 5_000_000_000:
                last_level_check_ns = self._now_ns()
                box = state.get_character_select_box()
                if box and port.hit(LEVEL, image, roi=list(box), roi_offset=[-25, box[3] + 35, 20, 4]):
                    return "level_ocr"
            execute(port, strategy.step(self.clock(), state, selected=selected, combos=combos))

    def _exit_frame(self, port):
        # Post-fight observations are optional. A lost window or cancellation still stops the job.
        try:
            return self._frame(port)
        except FrameUnavailable as exc:
            port.check()
            LOG.warning("720P 退战观察跳过缺失帧 %s", exc)
            return None

    def _switch_off(self, port):
        image = self._exit_frame(port)
        if image is None:
            return
        slot = self.analyzer.get_character_select()
        if slot and port.hit(DISPLACING, image, roi=list(CHARACTER_REGIONS[slot - 1])):
            execute(port, [("switch", 2 if slot == 1 else 1)])

    def fight(self, port: Port, attach: dict) -> str:
        code = attach["end_axis_timeline_code"]
        timeline = Timeline.from_code(code, clock=self.clock) if code else None
        if code and timeline is None:
            LOG.warning("排轴数据无效，使用默认战斗策略")
        elif timeline is not None and not timeline.has_ultimate_free_scenario:
            LOG.warning("当前排轴的所有方案都需要终结技")
        self._wait_restart(port)
        strategy = Strategy(attach, self.clock(), timeline=timeline, clock=self.clock)
        if 1 <= attach["start_operator"] <= 4:
            execute(port, [("switch", attach["start_operator"])])
        attack = attach["enable_attack"]
        if attack:
            port.action(PREFIX + "AttackTouchDown")
        failure = None
        try:
            reason = self._fight(port, strategy, attach.get("pause_exit_nodes", ()))
        except FrameUnavailable as exc:
            # The Go result stays false, but only switching operators depends on success.
            failure = exc
        else:
            port.check()
            self._switch_off(port)
        finally:
            if attack:
                port.action(PREFIX + "AttackTouchUp", release=True)

        # Allow the final movement to settle even after a failed main frame. Never act on cancellation.
        deadline = self._now_ns() + 3_000_000_000
        while self._now_ns() < deadline:
            port.check()
            if self._exit_frame(port) is None:
                break
        port.check()
        if self.analyzer.get_enemy_locked_reliable():
            execute(port, strategy.finish(self.clock()))
        if failure is not None:
            raise failure
        return reason

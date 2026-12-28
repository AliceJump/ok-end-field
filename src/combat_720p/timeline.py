"""PC 战斗排轴。移植来源、版本及技能帧表许可见 docs/zh-CN/第三方组件声明.md。"""

# SPDX-License-Identifier: AGPL-3.0-only
from __future__ import annotations

import base64
import json
import logging
import math
import re
import time
import zlib
from collections import defaultdict, deque
from dataclasses import dataclass
from functools import cache
from pathlib import Path


_BASE = 300  # 旧格式预备阶段占 300 帧，战斗开始为第 300 帧。
_FPS = 60
_MAX_BYTES = 5 << 20
_DEFAULT_WIDTH = {"basicAttack": 21, "skill": 39, "comboSkill": 43, "ultimate": 86}
_INT_MIN = -(1 << 63)
_INT_MAX = (1 << 63) - 1
_LOG = logging.getLogger(__name__)
_LAST_NOTICE: dict[str, float] = {}


def _notice(message: str) -> None:
    # 上游按完整提示内容在进程内限频，工作进程用日志传达相同的等待原因。
    if not _LOG.isEnabledFor(logging.INFO):
        return
    now = time.monotonic()
    if message not in _LAST_NOTICE or now - _LAST_NOTICE[message] >= 3:
        _LAST_NOTICE[message] = now
        _LOG.info("%s", message)


@dataclass(frozen=True, slots=True)
class Action:
    kind: str
    slot: int
    start: int
    duration: int
    name: str
    id: str
    no_energy_cost: bool = False


@dataclass(frozen=True, slots=True)
class _Scenario:
    id: str
    name: str
    actions: tuple[Action, ...]
    ultimate_slots: frozenset[int]
    end: int
    skipped_casts: int


@dataclass(frozen=True, slots=True)
class _Cast:
    id: str
    key: str
    kind: str
    no_energy_cost: bool
    start: int | None
    after: str


@cache
def _block_frames() -> dict[str, int]:
    try:
        frames = json.loads(Path(__file__).with_name("endaxis_block_frames.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(frames, dict) or any(type(width) is not int for width in frames.values()):
        return {}
    return frames


def _struct(pairs: list[tuple[str, object]]) -> dict:
    # encoding/json 对结构字段忽略大小写，重复字段按输入顺序解码。字符串值仍区分大小写。
    fields = {}
    for key, value in pairs:
        fields.setdefault(key.lower().replace("ſ", "s"), []).append(value)
    return fields


def _field(obj: dict, key: str, expected: type, *, pointer: bool = False):
    """Go 的 null 清空指针和切片；对非指针结构及标量保留已有值。"""
    result = None if pointer else expected()
    for value in obj.get(key.lower(), ()):
        if value is None:
            if pointer or expected is list:
                result = None if pointer else []
            continue
        if type(value) is not expected or (expected is int and not _INT_MIN <= value <= _INT_MAX):
            raise ValueError(key)
        if expected is dict:
            if not result:
                result = value
            else:
                # 重复的 source / placement / battle 等对象合并其子字段。
                for name, values in value.items():
                    result.setdefault(name, []).extend(values)
        elif expected is str:
            result = re.sub(r"[\ud800-\udfff]", "\ufffd", value)
        else:
            result = value
    return result


def _objects(obj: dict, key: str):
    for item in _field(obj, key, list):
        if item is not None and not isinstance(item, dict):
            raise ValueError(key)
        yield item or {}  # 空轨保留原来的槽位。


def _parse_cast(raw: dict) -> _Cast:
    source = _field(raw, "source", dict)
    placement = _field(raw, "placement", dict)
    group = _field(source, "skillGroupKey", str)
    kind = _field(source, "action", str)
    if not kind:
        kind = "skill" if group in ("battleSkill", "enhancedBattleSkill", "stanceTermination") else group
    elif kind == "battleSkill":
        kind = "skill"
    return _Cast(
        _field(raw, "id", str), _field(source, "skillKey", str), kind, group == "stanceTermination",
        _field(placement, "startFrame", int, pointer=True),
        _field(placement, "afterCastId", str),
    )


def _resolve_starts(casts: list[_Cast], widths: dict[str, int]) -> dict[str, int]:
    # 从有绝对起点的技能向后传播。成环、缺失前驱、前驱无真实块宽均留作未解析。
    by_id = {cast.id: cast for cast in casts}
    starts = {}
    followers = defaultdict(list)
    for cast in by_id.values():
        if cast.start is not None:
            starts[cast.id] = cast.start
        elif cast.after:
            followers[cast.after].append(cast.id)
    pending = deque(starts)
    while pending:
        previous = pending.popleft()
        width = widths.get(by_id[previous].key)
        if width is not None:
            for child in followers.get(previous, ()):
                starts[child] = _add_frames(starts[previous], width)
                pending.append(child)
    return starts


def _add_frames(frame: int, offset: int) -> int:
    # PC 版 Go 的 int 为有符号 64 位；异常数据的溢出不能让队列无限等待。
    return (frame + offset - _INT_MIN) % (1 << 64) + _INT_MIN


def _frames(value: int, fps: int) -> int:
    # 保留原版先转 float64、乘 60、除 FPS 的顺序，math.Round 在半帧时远离零。
    fraction, whole = math.modf(float(value) * _FPS / float(fps))
    frames = int(whole) + (1 if fraction >= 0.5 else -1 if fraction <= -0.5 else 0)
    return frames if _INT_MIN <= frames <= _INT_MAX else _INT_MIN


def _parse_scenario(raw: dict, fps: int | None) -> _Scenario:
    actions = []
    end = _BASE
    skipped = 0
    if fps is None:
        data = _field(raw, "data", dict)
        for slot, track in enumerate(_objects(data, "tracks"), 1):
            _field(track, "id", str)
            for item in _objects(track, "actions"):
                kind = _field(item, "type", str)
                actions.append(Action(
                    "skill" if kind == "battleSkill" else kind, slot,
                    _field(item, "startTime", int), _field(item, "duration", int),
                    _field(item, "name", str), _field(item, "id", str),
                ))
    else:
        widths = _block_frames()
        for slot, track in enumerate(_objects(raw, "tracks"), 1):
            casts = [_parse_cast(item) for item in _objects(track, "skillCasts")]
            starts = _resolve_starts(casts, widths)
            for cast in casts:
                if cast.id not in starts:
                    skipped += 1
                    _LOG.debug("排轴跳过第 %d 轨动作 %r，前驱 %r 未能解析", slot, cast.id, cast.after)
                    continue
                width = widths.get(cast.key, _DEFAULT_WIDTH.get(cast.kind, 0))
                if cast.key not in widths and cast.kind in _DEFAULT_WIDTH:
                    _LOG.debug("排轴技能 %r 使用默认块宽 %d", cast.key, width)
                actions.append(Action(
                    cast.kind, slot, _add_frames(_BASE, _frames(starts[cast.id], fps)), _frames(width, fps),
                    cast.key, cast.id, cast.no_energy_cost,
                ))

    # 尾部普攻、连携等也占时间，但仅战技和终结技进入队列。终止线不截断队列。
    for action in actions:
        end = max(end, _add_frames(action.start, action.duration))
    if fps is not None:
        simulation = _field(_field(raw, "battle", dict), "simulationRange", dict, pointer=True)
        end_frame = _field(simulation or {}, "endFrame", int, pointer=True)
        if end_frame is not None:
            end = _add_frames(_BASE, _frames(end_frame, fps))
    queue = [a for a in actions if a.kind in ("skill", "ultimate")]
    queue.sort(key=lambda a: (a.start, a.slot))
    return _Scenario(
        _field(raw, "id", str), _field(raw, "name", str), tuple(queue),
        frozenset(a.slot for a in queue if a.kind == "ultimate"), end, skipped,
    )


def _reject_constant(value: str):
    # Python 的 JSON 默认接受 NaN 与正负 Infinity，分享码只允许标准 JSON。
    raise ValueError(value)


def _gunzip(data: bytes) -> bytearray:
    # Go gzip.Reader 允许连续成员，但不忽略最后一个成员之后的零字节或截断头。
    plain = bytearray()
    offset = 0
    while offset < len(data):
        stream = zlib.decompressobj(16 + zlib.MAX_WBITS)
        while not stream.eof:
            chunk = data[offset:offset + 65536]
            if not chunk:
                raise ValueError("truncated gzip member")
            plain.extend(stream.decompress(chunk, _MAX_BYTES + 1 - len(plain)))
            if len(plain) > _MAX_BYTES:
                raise ValueError("timeline exceeds 5 MiB")
            offset += len(chunk) - len(stream.unused_data)
    return plain


def _decode(code: str) -> dict:
    # Go strings.TrimSpace 不会去除 Python str.strip 额外接受的 U+001C 至 U+001F。
    encoded = code.strip().rstrip("=").replace("\r", "").replace("\n", "")
    if not encoded or re.search(r"[\x1c-\x1f]", code) or any(c in encoded for c in "+/="):
        raise ValueError("invalid base64url")
    data = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
    plain = _gunzip(data)
    root = json.loads(
        plain.decode("utf-8", errors="replace"), object_pairs_hook=_struct, parse_constant=_reject_constant,
        # 未使用的扩展字段允许任意长度的 JSON 整数；已知 int 字段仍须通过 64 位检查。
        parse_int=lambda text: int(text) if len(text) <= 20 else object(),
    )
    if root is None:  # json.Unmarshal(null, &struct) 成功，保留结构零值。
        return {}
    if not isinstance(root, dict):
        raise ValueError("invalid timeline")
    return root


class Timeline:
    """实时模式在读帧、暂停和恢复时取时。无时钟时由回放的 update 推进。"""

    def __init__(self, scenarios: list[_Scenario] | None = None, *, clock=None):
        self._clock = clock
        self._scenarios = scenarios
        self._queue: deque[Action] = deque()
        self._reset()

    def _reset(self) -> None:
        self._selected: _Scenario | None = None
        self._queue.clear()
        self._now = 0.0
        self._origin_ns = 0
        self._paused_at_ns: int | None = None
        self.energy_level = 0

    @classmethod
    def from_code(cls, code: str, *, clock=None) -> Timeline | None:
        timeline = cls(clock=clock)
        return timeline if timeline.set_timeline_code(code) else None

    def set_timeline_code(self, code: str) -> bool:
        """重新载入时清除旧方案及暂停状态；解码或解析失败也不会继续派发旧队列。"""
        self._reset()
        self._scenarios = None
        if not isinstance(code, str):
            return False
        try:
            root = _decode(code)
            if _field(root, "kind", str) == "EndaxisProject":
                fps = _field(root, "fps", int)
                if fps <= 0:
                    return False
                scenarios = _objects(root, "scenarios")
            else:
                fps = None
                scenarios = _objects(root, "scenarioList")
            self._scenarios = [_parse_scenario(raw, fps) for raw in scenarios]
        except (ValueError, OSError, zlib.error, RecursionError):
            return False
        _LOG.info("排轴已载入 %d 个方案，跳过 %d 个动作", len(self._scenarios), sum(
            scenario.skipped_casts for scenario in self._scenarios
        ))
        return True

    @property
    def has_ultimate_free_scenario(self) -> bool:
        return any(s.actions and not s.ultimate_slots for s in self._scenarios or ())

    @property
    def selected_name(self) -> str:
        return self._selected.name if self._selected else ""

    @property
    def skipped_casts(self) -> int:
        return self._selected.skipped_casts if self._selected else 0

    def select(self, now: float, count: int, combos: list[int], ultimates: list[int],
               energy: int, skip_cooldown: bool) -> bool:
        self._reset()
        if self._scenarios is None:
            return False
        self._now = now
        if not skip_cooldown and any(slot not in combos for slot in range(1, count + 1)):
            _notice("排轴等待连携技冷却完成")
            return False
        for scenario in self._scenarios:
            # 匹配时只检查队内轨道，队外动作仍按时间入队，由决策层到时跳过。
            if any(slot <= count and slot not in ultimates for slot in scenario.ultimate_slots):
                _notice(f"跳过排轴方案 {scenario.name!r}，终结技未充能完毕")
                continue
            if not scenario.actions:
                _notice(f"跳过排轴方案 {scenario.name!r}，没有战技或终结技")
                continue
            self._selected = scenario
            self._queue.extend(scenario.actions)
            self.energy_level = energy
            self._origin_ns = self._sample_ns()
            _LOG.info("选中排轴方案 %r，动作数 %d，结束帧 %d", scenario.name, len(self._queue), scenario.end)
            if scenario.skipped_casts:
                _LOG.info("排轴方案 %r 跳过 %d 个未解析的动作", scenario.name, scenario.skipped_casts)
            return True
        _notice("未找到符合条件的排轴方案")
        return False

    def update(self, now: float) -> None:
        self._now = now

    def _sample_ns(self) -> int:
        seconds = self._now if self._clock is None else self._clock()
        return round(seconds * 1_000_000_000)

    def _reached(self, frame: int) -> bool:
        # currentFrame 在暂停时分别采样两次 time.Since，恰好落在帧边界时会影响本次派发。
        elapsed_ns = self._sample_ns() - self._origin_ns
        if self._paused_at_ns is not None:
            elapsed_ns -= self._sample_ns() - self._paused_at_ns
        # Go Duration.Seconds() 先分离整秒和余数，负值也向零截断。
        seconds, nanos = divmod(abs(elapsed_ns), 1_000_000_000)
        elapsed = int((seconds + nanos / 1_000_000_000) * _FPS)
        return _BASE + (-elapsed if elapsed_ns < 0 else elapsed) >= frame

    @property
    def finished(self) -> bool:
        return self._selected is None or (not self._queue and self._reached(self._selected.end))

    @property
    def front(self) -> Action | None:
        """第一次命中即冻结时间，等待目标、技力或充能时重复返回同一个动作。"""
        if not self._queue or not self._reached(self._queue[0].start):
            return None
        if self._paused_at_ns is None:
            self._paused_at_ns = self._sample_ns()
        return self._queue[0]

    def pop(self) -> None:
        if not self._queue:
            return
        self._queue.popleft()
        if self._paused_at_ns is not None:
            self._origin_ns += self._sample_ns() - self._paused_at_ns
            self._paused_at_ns = None

# SPDX-License-Identifier: AGPL-3.0-only
# 2026-12-27 移植 PC 画面分析与入口判断，原作者及许可见 docs/zh-CN/第三方组件声明.md。
"""1280×720 PC 画面分析。时间统一使用 time.monotonic() 秒，框按 (x, y, w, h) 记录。"""

from collections import deque
from dataclasses import dataclass, field
from itertools import islice

Box = tuple[int, int, int, int]
_NS_PER_SECOND = 1_000_000_000
_HISTORY_NS = 30 * _NS_PER_SECOND


def _ns(seconds: float) -> int:
    # 和 Go 的 time.Time 一样先固定时间戳精度，再减去窗口，避免 3.1 - 3 > 0.1。
    return round(seconds * _NS_PER_SECOND)


CHARACTER_REGIONS = (
    (15, 580, 80, 100),
    (95, 580, 80, 100),
    (175, 580, 80, 100),
    (255, 580, 80, 100),
)
END_SKILL_REGIONS = (
    (1020, 535, 65, 100),
    (1082, 535, 65, 100),
    (1146, 535, 67, 65),
    (1208, 535, 68, 65),
)
ENERGY_REGIONS = ((540, 600, 50, 80), (615, 600, 50, 80), (690, 600, 50, 80))

_FACING_LEFT = (330, 200, 320, 400)
_FACING_RIGHT = (650, 200, 320, 400)
_FACING_BACK = (330, 480, 640, 150)
_TARGET_CENTER = (340, 0, 600, 720)
_DODGE_IGNORE = (500, 265, 280, 325)


def _intersects(a: Box, b: Box) -> bool:
    return (a[0] < b[0] + b[2] and b[0] < a[0] + a[2]
            and a[1] < b[1] + b[3] and b[1] < a[1] + a[3])


@dataclass(frozen=True, slots=True)
class Detection:
    label: str
    box: Box
    score: float


@dataclass(slots=True)
class _Frame:
    timestamp_ns: int
    detections: tuple[Detection, ...]
    used: set[str] = field(default_factory=set)

    def first_box(self, label: str, region: Box | None = None) -> Box | None:
        for det in self.detections:
            if det.label == label and (region is None or _intersects(det.box, region)):
                return det.box
        return None


class Analyzer:
    """每次成功识别后按时间顺序更新。查询省略 now 时，以最近一帧的时间为准。"""

    def __init__(self) -> None:
        self._frames: deque[_Frame] = deque()
        self._now_ns = 0

    def update(self, now: float, detections: list[Detection], *, hit: bool | None = None) -> None:
        """未命中也占一帧。SDK 命中但没有可用的框时仍要清理过期历史。"""
        self._now_ns = _ns(now)
        if hit is None:
            hit = bool(detections)
        # UpdateScreenDetail 在未命中时忽略全部候选框，记录空帧后直接返回。
        self._frames.append(_Frame(self._now_ns, tuple(detections) if hit else ()))
        if hit:
            cutoff = self._now_ns - _HISTORY_NS
            while self._frames and self._frames[0].timestamp_ns <= cutoff:
                self._frames.popleft()

    def frame_count(self, now: float | None = None) -> int:
        # FrameCount 使用 Before，恰满 30 秒的帧在这里保留，在命中更新时移除。
        cutoff = (self._now_ns if now is None else _ns(now)) - _HISTORY_NS
        while self._frames and self._frames[0].timestamp_ns < cutoff:
            self._frames.popleft()
        return len(self._frames)

    def has_label_in_frames(self, label: str, n: int, unused: bool = False, region: Box | None = None) -> bool:
        """最近至多 n 帧严格过半。每帧最多一票，已消耗的帧仍计入分母。"""
        total = min(n, len(self._frames))
        if total <= 0:
            return False
        hits = 0
        for frame in islice(reversed(self._frames), total):
            if unused and label in frame.used:
                continue
            if frame.first_box(label, region) is not None:
                hits += 1
        return hits * 2 > total

    def mark_label_used(self, label: str) -> None:
        """同时消耗所有历史帧的同名框，不影响后续帧或其他标签。"""
        for frame in self._frames:
            frame.used.add(label)

    def has_label_in_duration(self, label: str, duration: float, region: Box | None = None,
                              now: float | None = None) -> bool:
        cutoff = (self._now_ns if now is None else _ns(now)) - _ns(duration)
        for frame in reversed(self._frames):
            if frame.timestamp_ns < cutoff:
                break
            if frame.first_box(label, region) is not None:
                return True
        return False

    def entry(self, extra: int = 0) -> bool | None:
        """首帧更新后传 0。仅返回 None 时采集并更新下一帧，再传 extra + 1。"""
        if self.get_energy_level() >= 0 and not self.get_character_level():
            return True
        if extra >= 2 or not (self.has_label_in_frames('EnergyLevelFull', 1)
                              or self.has_label_in_frames('EnergyLevelEmpty', 1)):
            return False
        return None

    def get_energy_level(self, unused: bool = False) -> int:
        level = sum(self.has_label_in_frames('EnergyLevelFull', 5, unused, region) for region in ENERGY_REGIONS)
        if level:
            return level
        return 0 if self.has_label_in_frames('EnergyLevelEmpty', 5, unused, ENERGY_REGIONS[0]) else -1

    def get_enemy_facing_left(self) -> bool:
        return self.has_label_in_frames('EnemyFacing', 3, region=_FACING_LEFT)

    def get_enemy_facing_right(self) -> bool:
        return self.has_label_in_frames('EnemyFacing', 3, region=_FACING_RIGHT)

    def get_enemy_facing_back(self) -> bool:
        return self.has_label_in_frames('EnemyFacing', 3, region=_FACING_BACK)

    def get_enemy_target(self, now: float | None = None) -> bool:
        return self.has_label_in_duration('EnemyTarget', 5, now=now)

    def get_enemy_locked(self) -> bool:
        return self.has_label_in_frames('EnemyLocked', 1)

    def get_enemy_locked_reliable(self) -> bool:
        return self.has_label_in_frames('EnemyLocked', 5)

    def get_enemy_boss_health(self, now: float | None = None) -> bool:
        return self.has_label_in_duration('EnemyBossHealth', 5, now=now)

    def get_enemy_target_center(self, now: float | None = None) -> bool:
        return self.has_label_in_duration('EnemyTarget', 3, _TARGET_CENTER, now)

    def get_enemy_dodge(self) -> bool:
        return self.has_label_in_frames('EnemyDodge', 1)

    def _latest_label_box(self, label: str, n: int, region: Box | None = None) -> Box | None:
        """最近 n 帧按新到旧检索。同帧取首个匹配框，不投票，也不排除已用标签。"""
        for frame in islice(reversed(self._frames), max(0, n)):
            box = frame.first_box(label, region)
            if box is not None:
                return box
        return None

    def get_enemy_dodge_compat(self) -> bool:
        box = self._latest_label_box('EnemyDodge', 1)
        if box is None:
            return False
        cx, cy = box[0] + box[2] // 2, box[1] + box[3] // 2
        x, y, w, h = _DODGE_IGNORE
        return not (x <= cx < x + w and y <= cy < y + h)

    def get_enemy_attack_ground_dodge(self) -> bool:
        return self.has_label_in_frames('EnemyAttackGroundDodge', 1)

    def get_enemy_accumulating_power(self, unused: bool = False) -> bool:
        return self.has_label_in_frames('EnemyAccumulatingPower', 5, unused)

    def get_character_combo_active(self) -> bool:
        return self.has_label_in_frames('CharacterComboActive', 1)

    def _slots(self, label: str, n: int, unused: bool = False, regions: tuple[Box, ...] = CHARACTER_REGIONS) -> list[int]:
        return [slot for slot, region in enumerate(regions, 1) if self.has_label_in_frames(label, n, unused, region)]

    def get_end_skill_full(self, unused: bool = False) -> list[int]:
        return self._slots('EndSkillFull', 5, unused, END_SKILL_REGIONS)

    def get_character_select(self) -> int:
        for slot, region in enumerate(CHARACTER_REGIONS, 1):
            if self.has_label_in_frames('CharacterSelect', 5, region=region):
                return slot
        return 0

    def get_character_select_box(self) -> Box | None:
        slot = self.get_character_select()
        if not slot:
            return None
        return self._latest_label_box('CharacterSelect', len(self._frames), CHARACTER_REGIONS[slot - 1])

    def get_character_died(self) -> list[int]:
        return self._slots('CharacterDied', 5)

    def get_character_combo_full(self) -> list[int]:
        return self._slots('CharacterComboFull', 3)

    def get_character_combo_empty(self) -> list[int]:
        return self._slots('CharacterComboEmpty', 3)

    def get_character_health_normal(self) -> list[int]:
        return self._slots('CharacterHealthNormal', 3)

    def get_character_health_dangerous(self) -> list[int]:
        return self._slots('CharacterHealthDangerous', 3)

    def get_character_level(self) -> bool:
        return self.has_label_in_frames('CharacterLevel', 5)

    def get_menu_list(self) -> bool:
        return self.has_label_in_frames('MenuList', 3)

    def get_menu_operators(self) -> bool:
        return self.has_label_in_frames('MenuOperators', 3)

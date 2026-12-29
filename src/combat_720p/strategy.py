# SPDX-License-Identifier: AGPL-3.0-only
# 2026-12-27 移植 PC 战斗决策，原作者及许可见 docs/zh-CN/第三方组件声明.md。
"""720P PC 战斗决策与动作队列。"""

from bisect import insort_right
from operator import itemgetter

_SECOND = 1_000_000_000
_MILLISECOND = 1_000_000
_DEADLINE = itemgetter(0)


def _ns(seconds: float) -> int:
    return round(seconds * _SECOND)


class Strategy:
    """每场战斗创建一个实例。时间均为单调时钟秒数，动作槽位从 1 开始，无槽位用 0。"""

    def __init__(self, attach: dict, now: float, timeline=None, *, clock=None):
        self._clock = clock
        self.attach = attach
        self.timeline = timeline
        self.character_count = -1
        self._skill_modes = [attach.get(f"skill_mode_{i}", "cycle") for i in range(1, 5)]
        self._used_once = set()
        self._next_skill = 0
        self._queue: list[tuple[int, tuple[str, int]]] = []  # 单调时钟纳秒，避免毫秒边界被浮点加法推迟。
        self._last_dodge_ns = _ns(now)
        self._no_lock_start_ns: int | None = None
        self._last_lock_attempt_ns: int | None = None
        self._no_lock_frames = 0
        self._first_lock = True
        self._recovering = False

    def _time(self, frame_time: float) -> float:
        # 无时钟的逐帧回放使用输入时间。实时决策与原版一样在各个动作点取时。
        return self._clock() if self._clock is not None else frame_time

    def pause(self, now: float):
        self._no_lock_start_ns = _ns(now)
        self._recovering = False

    def _enqueue(self, now: float, kind: str, slot: int = 0, *, delay_ms: int = 0):
        self._schedule(self._time(now), kind, slot, delay_ms=delay_ms)

    def _schedule(self, now: float, kind: str, slot: int = 0, *, delay_ms: int = 0) -> int:
        # enqueueAction 在取 lastDodgeAt 和出队截止时间前排好队，同一截止时刻按入队顺序。
        deadline_ns = _ns(now) + delay_ms * _MILLISECOND
        insort_right(self._queue, (deadline_ns, (kind, slot)), key=_DEADLINE)
        if kind in ("dodge", "back", "left", "right", "forward"):
            self._last_dodge_ns = _ns(self._time(now))
        return deadline_ns

    def drain(self, now: float) -> list[tuple[str, int]]:
        # 未到时的切人和找敌动作留给下一帧。
        cutoff_ns = _ns(now)
        ready = []
        for deadline_ns, action in self._queue:
            if deadline_ns > cutoff_ns:
                break
            ready.append(action)
        del self._queue[:len(ready)]
        return ready

    def finish(self, now: float) -> list[tuple[str, int]]:
        # 退战仍锁定时，先把解锁加入队列，再取一次截止时间。两次取时之间到期的动作也要出队。
        self._schedule(now, "lock")
        return self.drain(self._time(now))

    def _lock(self, now, analyzer):
        if not analyzer.has_label_in_frames("CharacterSelect", 1, False):
            self.pause(self._time(now))
            return
        locked = analyzer.get_enemy_locked()
        now = self._time(now)
        if locked:
            self.pause(now)
            self._no_lock_frames = 0
            self._first_lock = False
            # Go 在更新 noLockStart 后另取一次 time.Since(lastDodgeAt)。
            if _ns(self._time(now)) - self._last_dodge_ns >= 5 * _SECOND:
                self._enqueue(now, "forward")
            return

        self._no_lock_frames += 1
        # 按单调时间差判断 1/3/5 秒边界，避免 0.14 + 1 > 1.14 导致错过当帧。
        now_ns = _ns(now)
        if self._no_lock_start_ns is None or now_ns - self._no_lock_start_ns >= 5 * _SECOND:
            self.pause(now)
            elapsed_ns = 0
        else:
            elapsed_ns = now_ns - self._no_lock_start_ns
        if elapsed_ns < 3 * _SECOND:
            # 开局立即锁定。之后需持续丢锁一秒，且距上次按键至少一秒、三帧。
            if self._first_lock or (
                elapsed_ns >= _SECOND
                and (self._last_lock_attempt_ns is None or now_ns - self._last_lock_attempt_ns >= _SECOND)
                and self._no_lock_frames >= 3
            ):
                self._last_lock_attempt_ns = self._schedule(now, "lock")
                self._no_lock_frames = 0
                self._first_lock = False
            return
        if self._recovering:
            return

        # 与原版一致，先读完三个方向再入队，按后、左、右的优先级选方向。
        back = analyzer.get_enemy_facing_back()
        left = analyzer.get_enemy_facing_left()
        right = analyzer.get_enemy_facing_right()
        if back:
            direction = "back"
        elif left:
            direction = "left"
        elif right:
            direction = "right"
        else:
            direction = "forward"
        self._schedule(now, direction, delay_ms=1)
        lock_delay = 2
        if direction != "forward":
            self._schedule(now, "sleep", delay_ms=2)
            self._schedule(now, "sleep", delay_ms=3)
            lock_delay = 4
        self._last_lock_attempt_ns = self._schedule(now, "lock", delay_ms=lock_delay)
        self._no_lock_frames = 0
        self._recovering = True

    def _cycle_skill(self, now):
        count = self.character_count if 1 <= self.character_count <= 4 else 4
        for offset in range(count):
            index = (self._next_skill + offset) % count
            mode = self._skill_modes[index]
            if mode == "never" or (mode == "once" and index in self._used_once):
                continue
            if mode == "once":
                self._used_once.add(index)
            self._enqueue(now, "skill", index + 1)
            self._next_skill = index + 1
            break

    def _skills(self, now, analyzer, has_target, ultimates, energy):
        if self.attach.get("enable_combo") and analyzer.get_character_combo_active():
            self._enqueue(now, "combo")
        if self.attach.get("enable_end_skill") and has_target and ultimates:
            # 上游只看第一个亮起的屏幕槽位，即使它落在队伍范围外也消耗这次识别。
            analyzer.mark_label_used("EndSkillFull")
            slot = ultimates[0] + self.character_count - 4
            if slot >= 1:
                self._enqueue(now, "ultimate", slot)
        if self.attach.get("enable_skill") and energy >= 1:
            interrupt = (
                self.attach.get("enable_break_accumulating_power") and analyzer.get_enemy_accumulating_power(True)
            )
            if interrupt or (energy > self.attach.get("reserve_skill_level", 0) and has_target):
                self._cycle_skill(now)
            # 常规分支即使因预留、丢锁或轮转无候选而未释放，也标记本次技力识别。
            analyzer.mark_label_used("EnergyLevelFull")

    def _timeline_skills(self, now, analyzer, has_target, combos, ultimates, energy):
        timeline = self.timeline
        count = self.character_count
        timeline.update(now)
        if has_target and timeline.finished:
            timeline.select(now, count, combos, ultimates, energy, self.attach.get("skip_combo_cooldown", False))
        if analyzer.get_character_combo_active() and not timeline.finished:
            # 排轴分支按原版在 ActionFinish 后复读同帧连携状态，不受常规连携开关限制。
            if analyzer.get_character_combo_active():
                self._enqueue(now, "combo")

        # 每帧最多处理一个队首。缺少目标或资源时保留，超出实际队伍的动作直接跳过。
        action = timeline.front
        if action is None:
            return
        if not 1 <= action.slot <= count:
            timeline.pop()
        elif has_target and action.kind == "ultimate" and action.slot + 4 - count in ultimates:
            self._enqueue(now, "ultimate", action.slot)
            analyzer.mark_label_used("EndSkillFull")
            timeline.pop()
        elif has_target and action.kind == "skill" and (energy >= 1 or action.no_energy_cost):
            self._enqueue(now, "skill", action.slot)
            if not action.no_energy_cost:
                analyzer.mark_label_used("EnergyLevelFull")
            timeline.pop()

    def step(
        self, now: float, analyzer, *, selected: int | None = None, combos: list[int] | None = None,
    ) -> list[tuple[str, int]]:
        # 主循环在退战判定前已经采样，保留同一帧的空连携列表。单独调用时才自行读取。
        if selected is None:
            selected = analyzer.get_character_select()
        if combos is None:
            combos = analyzer.get_character_combo_full()
        normal = analyzer.get_character_health_normal()
        dangerous = analyzer.get_character_health_dangerous()
        if self.character_count == -1:
            # 正常和危险血量可能同时命中同一槽位，首帧估算最多取四人。
            self.character_count = min(4, max(len(normal) + len(dangerous), len(combos)))

        if self.attach.get("enable_dodge"):
            dodge = (
                analyzer.get_enemy_dodge_compat if self.attach.get("enable_dodge_compat") else analyzer.get_enemy_dodge
            )
            if analyzer.get_enemy_attack_ground_dodge() or dodge():
                self._enqueue(now, "dodge")

        has_target = True
        if self.attach.get("enable_lock_target"):
            self._lock(now, analyzer)
            has_target = analyzer.has_label_in_duration("EnemyLocked", 3, now=self._time(now))

        if self.attach.get("enable_health_dangerous_switch") and selected > 0 and selected in dangerous and normal:
            self._enqueue(now, "switch", normal[0], delay_ms=1)

        ultimates = analyzer.get_end_skill_full(True)
        energy = analyzer.get_energy_level(True)
        if self.timeline is None:
            self._skills(now, analyzer, has_target, ultimates, energy)
        else:
            self._timeline_skills(now, analyzer, has_target, combos, ultimates, energy)
        # 原版在决策完成后重新取时，一次出队使用同一个截止时刻。
        return self.drain(self._time(now))

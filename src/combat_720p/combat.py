"""OKEF owns navigation and settlement. Only the combat worker owns input while a fight is running."""

import time

from src.core.BattleConfig import DEFAULT_COMPLETE_NOTIFY, KEY_COMPLETE_NOTIFY
from src.core.learning.policy import without_learning

from .client import CombatError, Paused, check_task, request
from .config import build_attach


def fight_parameters(task):
    attach = build_attach(task)
    if exit_node := getattr(task, "combat_720p_pause_exit_node", None):
        attach["pause_exit_nodes"] = [exit_node]
    return attach


def _request(task, operation, **kwargs):
    try:
        return request(task, operation, **kwargs)
    except Paused:
        # The worker has stopped. Blocking here cannot strand an active controller.
        task.sleep(0.1)
        return "paused"
    except OSError as exc:
        raise CombatError(f"720P 客户端通信失败 {exc}") from exc


def _failed(task, exc):
    task.log_error(f"720P 自动战斗已停止。{exc}", notify=True)
    return False


@without_learning("battle")
def trigger(task):
    # Direct run() calls can bypass the executor's should_trigger() check.
    if time.monotonic() < getattr(task, "_combat_720p_retry_at", 0):
        return False
    try:
        result = _request(task, "fight", attach=fight_parameters(task), background=True)
    except CombatError as exc:
        task._combat_720p_retry_at = time.monotonic() + 30
        return _failed(task, exc)
    if result == "finished":
        task.log_info(
            "720P 自动战斗已退出", notify=task.get_battle_config(KEY_COMPLETE_NOTIFY, DEFAULT_COMPLETE_NOTIFY)
        )
        return True
    if result == "idle":
        # The SDK miss already waited 200 ms. Defer only the former host delay, also throttling unfocused scans.
        task._combat_720p_retry_at = time.monotonic() + 0.1
    return False


def in_space(task):
    """Single observation for activity page detection. Let the caller own the wait loop."""
    return _request(task, "space") == "space"


def wait_space(task, transition_recovery, time_out):
    if time_out <= 0 or not _stage(task, "ready", None, {"ready"}):
        return False
    deadline = task.active_time() + time_out
    try:
        while task.active_time() < deadline:
            result = _request(task, "space", deadline=deadline)
            if result == "space":
                task.log_info("720P 已确认进入协议空间")
                return True
            if result == "idle" and transition_recovery is not None:
                task.next_frame()
                # A slow capture may outlast the budget or leave us with a pre-pause frame.
                try:
                    check_task(task, deadline)
                except Paused:
                    task.sleep(0.1)
                    continue
                transition_recovery()
    except CombatError as exc:
        return _failed(task, exc)
    return False


_CHALLENGE_OPERATIONS = {
    "WarEchoFightFinished": "approach_war_echo",
    "UmbralMonumentFightFinished": "approach_umbral",
}


def start_challenge(task):
    # The worker may have gone idle since the last space observation.
    if not _stage(task, "ready", None, {"ready"}):
        return False
    deadline = task.active_time() + 60
    exit_node = getattr(task, "combat_720p_pause_exit_node", None)
    operation = _CHALLENGE_OPERATIONS.get(exit_node, "approach")
    return _stage(task, operation, deadline, {"combat", "started"})


@without_learning("battle")
def prepare_trial(task):
    # A trial can be the first request. Allow model startup before counting team selection time.
    if not _stage(task, "ready", None, {"ready"}):
        return False
    return _stage(task, "trial_prepare", task.active_time() + 45, {"prepared"})


@without_learning("post_battle")
def trial_won(task):
    return _stage(task, "trial_result", task.active_time() + 15, {"won"})


@without_learning("battle")
def fight_to_reward(task):
    # One pipeline alternates combat and exit detection. Never submit the host's reward choices.
    return _stage(task, "space_fight", task.active_time() + 420, {"reward"}, attach=fight_parameters(task))


def _stage(task, operation, deadline, success, **kwargs):
    try:
        while deadline is None or task.active_time() < deadline:
            # One SDK task owns the movement counters, prompt box and confirmation window.
            result = _request(task, operation, deadline=deadline, **kwargs)
            if result == "paused":
                continue
            try:
                check_task(task, deadline)
            except Paused:
                task.sleep(0.1)
                continue
            if result in success:
                return True
            if result == "failed":
                raise CombatError("协议空间行动失败，已停止寻找奖励点")
            if result == "reward_confirm":
                raise CombatError("协议空间出现直接领取确认弹窗，未进入单倍奖励选择页，已停止本轮")
            if result == "lost":
                raise CombatError("演算战斗失败，已停止重新挑战")
            raise CombatError(f"720P 副本流程未完成 {operation} {result}")
    except CombatError as exc:
        return _failed(task, exc)
    return False


def battle(task, no_battle, deadline):
    last_exit = None
    trial_closed = False
    try:
        while task.active_time() < deadline:
            # A short fight can settle before admission. Only the task knows its result screen.
            task.next_frame()
            if task.is_battle_settlement():
                try:
                    check_task(task, deadline)
                except Paused:
                    task.sleep(0.1)
                    continue
                task.log_info("720P 已检测到结算画面，交回副本任务核对结果")
                return True
            if no_battle:
                # Do not submit a combat action, even with enable_attack disabled.
                result = _request(task, "observe", deadline=deadline)
                if result == "combat":
                    last_exit = task.active_time()
                task.sleep(0.3)
            else:
                # A successful repeat action already consumed a full close sequence for this fight.
                operation = "trial_guarded_fight" if trial_closed else "fight"
                result = _request(task, operation, attach=fight_parameters(task), deadline=deadline)
                if result == "settled":
                    return True
                if result in {"trial_close", "trial_wait"}:
                    if trial_closed:
                        raise CombatError("演算挑战目标弹窗关闭后再次出现")
                    trial_closed = result == "trial_close"
                    task.sleep(0.5)
                    continue
                if result == "finished":
                    last_exit = task.active_time()
                    task.log_info("720P 战斗循环退出，等待结算或下一波")
            if result == "idle" and last_exit is not None and task.active_time() - last_exit >= 15:
                task.log_info("720P 已退战 15 秒，交回副本任务核对结果")
                return True
    except CombatError as exc:
        return _failed(task, exc)
    task.log_info("720P 自动战斗超时")
    return False

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterable, Mapping

from ok import TaskDisabledException

from src.cloud.device import browser_selected, close_cloud_browser

TaskItem = tuple[str, Callable[[], object]]
# 可选的第三元素：开关谓词。提供时替代默认的 config.get(key) 判断（例如多开关 OR 逻辑）。
TaskItemWithSwitch = tuple[str, Callable[[], object], Callable[[], bool]]
TaskItemWithPolicy = tuple[
    str,
    Callable[[], object],
    Callable[[], bool] | None,
    Callable[[], bool | None],
]


def _new_task_status(task_items: Iterable[TaskItem | TaskItemWithSwitch | TaskItemWithPolicy]) -> dict[str, list[str]]:
    return {"success": [], "failed": [], "skipped": [], "all": [item[0] for item in task_items]}


class DailyTaskRunner:
    """DailyTask 的编排执行器。"""

    def __init__(
        self,
        task,
        task_items: Iterable[TaskItem],
        shared_state_task_keys: Iterable[str] = (),
        fatal_task_keys: Iterable[str] = (),
        fatal_task_predicates: Mapping[str, Callable[[], bool | None]] | None = None,
    ):
        self.task = task
        self.task_items = list(task_items)
        self.shared_state_task_keys = set(shared_state_task_keys)
        self.fatal_task_keys = set(fatal_task_keys)
        self.fatal_task_predicates = dict(fatal_task_predicates or {})
        self.task_status = _new_task_status(self.task_items)
        self.current_task_key: str | None = None
        self.failure_details: dict[str, dict[str, str]] = {}
        self.failure_screenshot_tasks: set[str] = set()
        self.final_summary: dict = {
            "status": "未开始",
            "actual_repeat_total": 0,
            "all_fail_tasks": [],
            "per_round": [],
            "exception": "",
            "current_task": "",
            "failure_details": self.failure_details,
        }
        self._current_round_index: int | None = None
        self._current_repeat_total: int = 0

    def _reset_shared_task_state(self):
        self.task._daily_boat_state_confirmed = False

    def _prepare_shared_task_state(self, key):
        if key not in self.shared_state_task_keys:
            self._reset_shared_task_state()

    def _has_managed_fatal_policy(self, key: str, predicate=None) -> bool:
        return predicate is not None or key in self.fatal_task_keys or key in self.fatal_task_predicates

    def _failure_is_fatal(self, key: str, predicate=None) -> bool:
        if predicate is None:
            predicate = self.fatal_task_predicates.get(key)
        if predicate is None:
            return key in self.fatal_task_keys
        try:
            result = predicate()
            if result is None:
                return key in self.fatal_task_keys
            return bool(result)
        except TaskDisabledException:
            raise
        except Exception as e:
            self.task.log_info(
                self.task.tr("关键失败判定异常，按 fatal 处理 | {key}: {err}").format(key=self.task.tr(key), err=e),
                notify=True,
            )
            return True

    def get_current_task_name(self) -> str:
        return str(self.current_task_key or self.final_summary.get("current_task", "") or "")

    def _exception_reason(self, error: Exception) -> str:
        message = str(error).strip()
        if isinstance(error, TaskDisabledException):
            return message or self.task.tr("任务已停止")
        return self.task.tr("异常: {err}").format(err=message or type(error).__name__)

    def set_task_failure(self, message: str, task_name: str | None = None, screenshot_taken: bool = False):
        """手动标记当前任务失败消息。

        Args:
            message: 失败消息文本。
            task_name: 任务名；为空时自动取当前正在执行的任务。
        """
        resolved_task_name = str(task_name or self.get_current_task_name() or "").strip()
        if not resolved_task_name:
            return
        resolved_message = str(message)
        if screenshot_taken:
            self.failure_screenshot_tasks.add(resolved_task_name)
        # 按 account_id 分组存储失败消息
        account_id = self._current_account_info().get("account_id", "")
        if not account_id:
            account_id = ""
        if account_id not in self.failure_details:
            self.failure_details[account_id] = {}
        self.failure_details[account_id].setdefault(resolved_task_name, resolved_message)
        with contextlib.suppress(Exception):
            # 任务名/失败消息为运行时标识与文本，不过内层 tr
            self.task.log_info(
                self.task.tr("任务失败标记 | {name}: {message}").format(
                    name=self.task.tr(resolved_task_name), message=resolved_message
                )
            )

    def _current_account_info(self) -> dict[str, str]:
        return {
            "account_user": str(getattr(self.task, "current_user", "") or ""),
            "account_id": str(getattr(self.task, "current_account_id", "") or ""),
        }

    def _append_round_summary(self, repeat_idx: int, repeat_total: int):
        account_info = self._current_account_info()
        round_summary = {
            "round": repeat_idx,
            "repeat_total": repeat_total,
            **account_info,
            "success": list(self.task_status.get("success", [])),
            "failed": list(self.task_status.get("failed", [])),
            "skipped": list(self.task_status.get("skipped", [])),
            "all": list(self.task_status.get("all", [])),
        }
        self.final_summary.setdefault("per_round", []).append(round_summary)
        if round_summary["failed"]:
            self.final_summary.setdefault("all_fail_tasks", []).append((repeat_idx, list(round_summary["failed"])))
        return round_summary

    def _mark_round_context(self, repeat_idx: int, repeat_total: int):
        self._current_round_index = repeat_idx
        self._current_repeat_total = repeat_total
        self.final_summary["actual_repeat_total"] = repeat_total

    def _reset_task_status(self):
        self.task_status = _new_task_status(self.task_items)

    def _sync_task_status_info(self):
        info_map = (
            ("failed", "已失败的任务列表"),
            ("success", "已完成的任务列表"),
            ("skipped", "已跳过的任务列表"),
            ("all", "未处理的任务列表"),
        )
        for status_key, info_key in info_map:
            values = self.task_status.get(status_key)
            if values:
                self.task.info_set(info_key, values)
        self._reset_task_status()

    def has_summary_data(self) -> bool:
        return bool(
            self.final_summary.get("per_round")
            or self.final_summary.get("all_fail_tasks")
            or self.failure_details
            or self.final_summary.get("actual_repeat_total", 0) > 0
            or self.final_summary.get("current_task")
        )

    def execute_task(self, key, func, predicate=None):
        self.task_status["all"].remove(key)
        self._prepare_shared_task_state(key)
        if predicate is not None:
            enabled = bool(predicate())
        else:
            enabled = self.task.config.get(key, False) if isinstance(key, str) else False
        if not enabled:
            self.task_status["skipped"].append(key)
            return True

        self.current_task_key = key
        self.failure_screenshot_tasks.discard(key)
        # 实际重跑时才清除旧原因，跳过任务时保留上次失败详情。
        account_id = self._current_account_info()["account_id"]
        self.failure_details.get(account_id, {}).pop(key, None)
        self.final_summary["current_task"] = key
        self.task.log_info(self.task.tr("开始任务: {key}").format(key=self.task.tr(key)))
        self.task.ensure_main()
        self.task.send_key("shift")  # 确认使用send_key：shift为奔跑切换键，游戏固定不可配置键
        result = func()

        if result is False:
            self.task_status["failed"].append(key)
            self.set_task_failure(self.task.tr("任务返回 False"), task_name=key)
            if key not in self.failure_screenshot_tasks:
                self.task.screenshot(f"DailyTask_FailTask_{key}")
            self.task.log_info(self.task.tr("任务 {key} 执行失败").format(key=self.task.tr(key)), notify=True)
            return False

        self.task_status["success"].append(key)
        # 任务成功，移除对应失败记录
        self.failure_details.get(account_id, {}).pop(key, None)
        self.current_task_key = None
        self.final_summary["current_task"] = ""
        return True

    def _abort_current_round_after_fatal_failure(self, key: str) -> None:
        remaining = list(self.task_status.get("all", []))
        self.task_status["all"].clear()
        self.task_status["skipped"].extend(remaining)
        self.final_summary["status"] = "关键任务失败"
        self.final_summary["current_task"] = key
        self.task.log_info(
            self.task.tr("关键任务 {key} 失败，已跳过当前账号后续任务").format(key=self.task.tr(key)),
            notify=True,
        )

    def run(self, repeat_times: int = 1):
        self.task.log_info("开始执行日常任务...", notify=True)
        self.final_summary["status"] = "运行中"
        self._reset_task_status()
        try:
            for repeat_idx, repeat_total in self.task.iter_multi_account_context(
                repeat_times=repeat_times,
                empty_accounts_message="多账户模式已开启，但账号列表为空，日常任务结束",
                account_log_suffix=self.task.tr("任务执行"),
            ):
                self._mark_round_context(repeat_idx + 1, repeat_total)
                if not self.task.config.get("多账户模式", False) and self.task.debug:
                    self.task.log_info(
                        self.task.tr("调试模式，第 {idx}/{total} 轮").format(idx=repeat_idx + 1, total=repeat_total)
                    )

                if not self.task._logged_in:
                    self.task.ensure_main(time_out=600)
                else:
                    self.task.ensure_main()
                self._reset_shared_task_state()
                self.task.log_info(
                    self.task.tr("开始第 {idx}/{total} 轮任务执行").format(idx=repeat_idx + 1, total=repeat_total)
                )

                round_aborted = False
                for item in self.task_items:
                    key, func = item[0], item[1]
                    predicate = item[2] if len(item) > 2 else None
                    fatal_predicate = item[3] if len(item) > 3 else None
                    try:
                        success = self.execute_task(key, func, predicate)
                    except Exception as e:
                        if key not in self.task_status["failed"]:
                            self.task_status["failed"].append(key)
                        if isinstance(e, TaskDisabledException) or not self._has_managed_fatal_policy(
                            key, fatal_predicate
                        ):
                            self.current_task_key = key
                            raise
                        self.set_task_failure(self._exception_reason(e), task_name=key)
                        if key not in self.failure_screenshot_tasks:
                            try:
                                self.task.screenshot(f"DailyTask_FatalTask_{key}")
                            except TaskDisabledException:
                                raise
                            except Exception:
                                pass
                        if self._failure_is_fatal(key, fatal_predicate):
                            self._abort_current_round_after_fatal_failure(key)
                            round_aborted = True
                            break
                        self.task.log_info(
                            self.task.tr("任务 {key} 异常失败，但未满足终止条件，继续当前账号后续任务").format(
                                key=self.task.tr(key)
                            ),
                            notify=True,
                        )
                        continue

                    if success is False and self._failure_is_fatal(key, fatal_predicate):
                        self._abort_current_round_after_fatal_failure(key)
                        round_aborted = True
                        break

                if round_aborted:
                    self.task.log_info(
                        self.task.tr("第 {idx} 轮 | 关键任务失败，已跳过当前账号后续任务").format(idx=repeat_idx + 1),
                        notify=True,
                    )
                elif self.task_status["failed"]:
                    self.task.log_info(
                        self.task.tr("第 {idx} 轮 | 失败任务: {failed}").format(
                            idx=repeat_idx + 1, failed=[self.task.tr(k) for k in self.task_status["failed"]]
                        ),
                        notify=True,
                    )
                else:
                    self.task.log_info(self.task.tr("第 {idx} 轮 | 日常完成!").format(idx=repeat_idx + 1), notify=True)

                self._append_round_summary(repeat_idx + 1, repeat_total)
                self._sync_task_status_info()
                if round_aborted:
                    self.current_task_key = None
                    self.final_summary["current_task"] = ""

            if self.final_summary.get("all_fail_tasks"):
                self.final_summary["status"] = "部分失败"
            else:
                self.final_summary["status"] = "完成"
            if self.final_summary["actual_repeat_total"] > 1:
                if self.final_summary["all_fail_tasks"]:
                    self.task.log_info(
                        self.task.tr("执行完成，失败统计: {failed}").format(
                            failed=[
                                (idx, [self.task.tr(k) for k in keys])
                                for idx, keys in self.final_summary["all_fail_tasks"]
                            ]
                        ),
                        notify=True,
                    )
                else:
                    self.task.log_info("所有任务均成功完成!", notify=True)

            if self.task.config.get("仅退出游戏", False):
                self.final_summary["status"] = "完成后退出"
                if browser_selected(getattr(self.task, "executor", None)):
                    close_cloud_browser(self.task.executor.device_manager)
                else:
                    self.task.kill_game()
                raise Exception("任务完成，仅退出游戏, 终止其他过程")
        except Exception as e:
            self.handle_exception(e)

    def handle_exception(self, e: Exception):
        self.final_summary["status"] = "异常结束"
        reason = self._exception_reason(e)
        self.final_summary["exception"] = str(e).strip() or reason
        self.final_summary["current_task"] = self.current_task_key or self.final_summary.get("current_task", "")
        if self.current_task_key:
            self.set_task_failure(reason, task_name=self.current_task_key)
        if self._current_round_index is not None:
            already_captured = any(
                round_item.get("round") == self._current_round_index
                and round_item.get("account_id") == self._current_account_info().get("account_id")
                for round_item in self.final_summary.get("per_round", [])
            )
            if not already_captured:
                self.task_status["skipped"].extend(self.task_status["all"])
                self.task_status["all"].clear()
                self._append_round_summary(self._current_round_index, self._current_repeat_total)

        self._sync_task_status_info()
        if self.current_task_key:
            account_id = self._current_account_info()["account_id"]
            current_message = self.failure_details.get(account_id, {}).get(self.current_task_key, "")
            if current_message:
                self.task.info_set(
                    "当前失败的任务",
                    self.task.tr("{key}: {message}").format(
                        key=self.task.tr(self.current_task_key), message=current_message
                    ),
                )
            else:
                self.task.info_set("当前失败的任务", self.current_task_key)

        with contextlib.suppress(Exception):
            self.task.screenshot("DailyTask_Exception")

        if not self.task.config.get("发生异常时终止游戏", False):
            self.task.log_info("发生异常，继续游戏", notify=True)
            raise e

        if isinstance(e, TaskDisabledException):
            self.task.log_info("发生异常，继续游戏", notify=True)
            raise e

        self.task.log_info("发生异常，终止游戏", notify=True)

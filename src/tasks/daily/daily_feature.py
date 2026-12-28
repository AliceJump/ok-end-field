"""日常子任务包装器：把独立任务接进日常任务清单，日常任务不继承业务 mixin。

骨架移植自 ok-ap 的 ``DailyFeature``（PR#30），注入逻辑适配 ok-end-field 的
账号覆盖机制，差异点：

- ok-ap 注入 ``_account_override_provider`` 供子任务经 ``_sub_task_cfg`` 显式取参；
  本仓库的账号覆盖走 ``AccountOverrideMixin._bind_account_aware_config_get``
  对 ``config.get`` 的自动补丁，读取闸门是 ``self.running``，因此这里注入
  ``running=True`` + ``set_current_account(...)``（绑定宿主账号上下文），
  业务 mixin 方法体无需任何改动；
- 帝江号共享状态 ``_daily_boat_state_confirmed`` 由 DailyTaskRunner 维护在
  宿主上（shared_state_task_keys），子任务拆成独立实例后由本包装器在执行
  前后做 host↔impl 同步，保证「整理/收菜共享帝江号状态」语义不变。

机制：
- 执行时从 executor 已注册的一次性任务实例里找到子任务实例——框架已替它把
  ``configs/<类名>.json`` 加载成内存配置，参数读取直接用那份（真正的
  「沿用子任务的配置」），无需再读文件；
- 执行前把宿主的账号上下文注入子任务实例，使「多账户独立配置」对子任务
  参数生效；执行后恢复原状（try/finally）；
- 子任务未注册时记日志并把该项记为失败（返回 False），不中断日常其余任务。

用法（DailyTask）::

    self.mail_feature = DailyFeature(self, MailTask, switch_key="⭐收邮件")
    # build_task_plan 里：
    return [self.mail_feature.plan_item(), ...]
"""

from __future__ import annotations

from contextlib import contextmanager

# 帝江号共享状态属性名：与 LiaisonMixin / DailyTaskRunner 的约定保持一致
_BOAT_STATE_ATTR = "_daily_boat_state_confirmed"
_MISSING = object()


class DailyFeature:
    """把一个独立任务包装成 ``DailyTaskRunner`` 任务清单的子任务项。"""

    def __init__(self, host, task_class, switch_key: str, run_method: str = "run", predicate=None, *, instance=None):
        """
        Args:
            host: 日常宿主任务实例（DailyTask），提供 executor 与账号上下文。
            task_class: 子任务类（如 MailTask），须已在 ``onetime_tasks`` 注册。
            switch_key: 日常配置里控制本子任务的开关键名。
            instance: 插件按注册实例区分，避免同类任务串用配置。
            run_method: 执行时调用的子任务方法名，默认 ``run``。
            predicate: 可选开关谓词。提供时替代 runner 默认的
                ``config.get(switch_key)`` 判定（例如多开关 OR 语义、
                以子任务自身配置的非空列表值作为开关）。
        """
        self.host = host
        self.task_class = task_class
        self.instance = instance
        self.switch_key = switch_key
        self.run_method = run_method
        self.predicate = predicate

    def plan_item(self):
        """返回 runner 任务项；支持动态 fatal 的子任务附带第四个失败谓词。"""
        if hasattr(self.task_class, "daily_failure_is_fatal"):
            return (self.switch_key, self.run, self.predicate, self.failure_is_fatal)
        if self.predicate is not None:
            return (self.switch_key, self.run, self.predicate)
        return (self.switch_key, self.run)

    def _resolve_impl(self):
        """从 executor 已注册的一次性任务实例里找子任务实例，找不到返回 None。"""
        tasks = getattr(self.host.executor, "onetime_tasks", []) or []
        if self.instance is not None:
            return next((task for task in tasks if task is self.instance), None)
        for task in tasks:
            if isinstance(task, self.task_class):
                return task
        return None

    @contextmanager
    def _account_context(self, impl):
        """让子任务临时使用日常宿主的运行状态和账号覆盖。"""
        backup = (
            getattr(impl, "running", False),
            getattr(impl, "current_account_id", ""),
            getattr(impl, "current_user", ""),
        )
        previous_override_policy = getattr(impl, "_daily_host_account_overrides_enabled", _MISSING)
        try:
            host_override_checker = getattr(self.host, "_is_account_override_enabled", None)
            impl._daily_host_account_overrides_enabled = (
                bool(host_override_checker()) if callable(host_override_checker) else True
            )
            impl.running = True
            if hasattr(impl, "set_current_account"):
                impl.set_current_account(
                    getattr(self.host, "current_user", "") or "",
                    getattr(self.host, "current_account_id", "") or "",
                )
            yield
        finally:
            impl.running, impl.current_account_id, impl.current_user = backup
            self._restore_attr(impl, "_daily_host_account_overrides_enabled", previous_override_policy)

    @staticmethod
    def _restore_attr(impl, name, previous):
        """恢复临时注入的属性，包括原本不存在的情况。"""
        if previous is _MISSING:
            if hasattr(impl, name):
                delattr(impl, name)
        else:
            setattr(impl, name, previous)

    def impl_config(self, key, default=None):
        """读取已注册子任务实例的配置值；实例缺失时返回 default。

        供任务清单的开关谓词使用：参数迁到子任务卡片后，宿主侧的
        开关判定（如多选列表非空即启用、多开关 OR）改读子任务配置。
        """
        impl = self._resolve_impl()
        if impl is None:
            return default
        with self._account_context(impl):
            return impl.config.get(key, default)

    def failure_is_fatal(self) -> bool | None:
        """询问子任务当前失败是否 fatal；未实现动态策略时返回 None。"""
        impl = self._resolve_impl()
        if impl is None:
            return None
        checker = getattr(impl, "daily_failure_is_fatal", None)
        if not callable(checker):
            return None
        with self._account_context(impl):
            return bool(checker())

    def run(self):
        """在子任务实例上执行业务流程，前后注入/恢复宿主的账号上下文。"""
        impl = self._resolve_impl()
        if impl is None:
            self.host.log_info(
                self.host.tr("未找到 {task_class} 的已注册实例，{switch_key} 记为失败").format(
                    task_class=self.task_class.__name__,
                    switch_key=self.host.tr(self.switch_key),
                ),
                notify=True,
            )
            return False

        host_boat_state = getattr(self.host, _BOAT_STATE_ATTR, False)
        previous_boat_state = getattr(impl, _BOAT_STATE_ATTR, _MISSING)
        previous_runner = getattr(impl, "daily_runner", _MISSING)
        with self._account_context(impl):
            # 日常 runner 负责汇总失败详情；帝江号状态只在本次组合执行中共享。
            impl.daily_runner = getattr(self.host, "daily_runner", None)
            setattr(impl, _BOAT_STATE_ATTR, host_boat_state)
            try:
                return getattr(impl, self.run_method)()
            finally:
                setattr(self.host, _BOAT_STATE_ATTR, getattr(impl, _BOAT_STATE_ATTR, host_boat_state))
                self._restore_attr(impl, _BOAT_STATE_ATTR, previous_boat_state)
                self._restore_attr(impl, "daily_runner", previous_runner)

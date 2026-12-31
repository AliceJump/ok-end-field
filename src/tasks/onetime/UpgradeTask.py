from qfluentwidgets import FluentIcon  # 复用任务图标

from src.core.BaseEfTask import BaseEfTask  # 使用 OK-EF 的前台和按键管理
from src.tasks.mixin.MaaLikeMixin import MaaLikeMixin  # 执行升级流程


class _UpgradeTask(MaaLikeMixin, BaseEfTask):  # 两项升级共用启动流程
    def __init__(self, *args, **kwargs):  # 两项升级都归入日常任务
        super().__init__(*args, **kwargs)  # 初始化宿主任务
        self.group_name = "日常任务"  # 和其他日常子任务保持一致
        self.group_icon = FluentIcon.CALENDAR  # 日常分组图标

    def run(self):  # 仅运行用户选择的任务
        if not self.active_and_send_mouse_delta(0, 0, activate=True, only_activate=True):  # 先激活游戏
            self.mark_task_failure("无法激活游戏窗口", self.name)  # 避免向其他窗口发送按键
            return False  # 终止任务
        self.ensure_main()  # 从大世界进入对应菜单
        try:  # 保留节点名便于定位超时
            self.run_task(self.entry)  # 选取和升级规则沿用 Pipeline
        except TimeoutError as exc:  # 未识别到下一步时不重跑整个流程
            self.mark_task_failure(str(exc), self.name)  # 展示失败节点
            return False  # 通知调度器失败
        return True  # 流程已结束


class WeaponUpgradeTask(_UpgradeTask):  # 武器升级入口
    entry = "WeaponUpgradeStart"  # MaaEnd 武器任务入口

    def __init__(self, *args, **kwargs):  # 注册任务信息
        super().__init__(*args, **kwargs)  # 沿用宿主任务配置
        self.name = "武器升级"  # 任务名称
        self.icon = FluentIcon.UP  # 升级图标
        self.description = "按等级升序选择武器，消耗材料升级一次。"  # 提示会消耗材料


class LevelUpOperatorTask(_UpgradeTask):  # 干员升级入口
    entry = "OperatorLevelUpStart"  # MaaEnd 干员任务入口

    def __init__(self, *args, **kwargs):  # 注册任务信息
        super().__init__(*args, **kwargs)  # 沿用宿主任务配置
        self.name = "干员升级"  # 任务名称
        self.icon = FluentIcon.PEOPLE  # 干员图标
        self.description = "选择一名低于80级且可升级的干员，消耗材料升级一次。"  # 说明等级限制和消耗

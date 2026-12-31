from qfluentwidgets import FluentIcon

from src.core.BaseEfTask import BaseEfTask
from src.tasks.mixin.MaaEndMixin import MaaEndMixin


class ReadWikiTask(MaaEndMixin, BaseEfTask):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "清理百科红点"
        self.group_name = "收尾"
        self.icon = FluentIcon.BOOK_SHELF
        self.description = "自动阅读终末地百科中的未读词条。"

    def run(self):
        if not self.active_and_send_mouse_delta(0, 0, activate=True, only_activate=True):
            self.mark_task_failure("无法激活游戏窗口", self.name)
            return False
        self.ensure_main()
        self.log_info("开始清理百科红点")
        try:
            self.run_task("WikiReadAll", pipeline_override={"WikiExitButton": {"action": "DoNothing"}})
        except TimeoutError as exc:
            self.mark_task_failure(str(exc), self.name)
            return False

        self.log_info("百科红点清理完成")
        return True

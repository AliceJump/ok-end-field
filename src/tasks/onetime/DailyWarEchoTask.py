from qfluentwidgets import FluentIcon

from src.tasks.onetime.WarEchoTask import WarEchoTask


class DailyWarEchoTask(WarEchoTask):
    """一键日常的战争回响入口，独立保存账号配置。"""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.name = "日常战争回响"
        self.group_name = "日常任务"
        self.group_icon = FluentIcon.CALENDAR
        self.support_multi_account = True

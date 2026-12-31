import os

import numpy as np
from ok import Box

from src.core.email_config import email_config_option
from src.interaction.EfInteraction import EfInteraction
from src.tasks.daily.finally_file import decode

version = "dev"


def blur_area(width, height):
    """在屏幕上遮挡 UID，区域与截图遮挡一致。"""
    return Box(width * 0.054, height * 0.966, to_x=width * 0.126, to_y=height)


# 不需要修改version, Github Action打包会自动修改
def make_bottom_left_black(frame):  # 可选. 某些游戏截图时遮挡UID使用
    """
    将图像左下角的一部分像素修改为黑色。

    参数:
        frame: 来自 OpenCV 的输入图像 (NumPy 数组)。

    返回:
        左下角被遮挡后的图像。如果发生错误（例如无效图像），则返回原始图像。
    """
    try:
        height, width = frame.shape[:2]  # 获取高度和宽度

        # 计算黑色矩形的大小
        black_width = int(0.072 * width)
        black_height = int(0.034 * height)

        # 计算左下角矩形的起始坐标
        start_x = int(0.054 * width)
        start_y = height - black_height

        # 创建黑色矩形 (NumPy 0 数组)
        black_rect = np.zeros((black_height, black_width, frame.shape[2]), dtype=frame.dtype)  # 确保数据类型一致

        # 用黑色矩形替换图像的左下角部分
        frame[start_y:height, start_x : start_x + black_width] = black_rect

        return frame
    except Exception as e:
        print(f"Error processing frame: {e}")
        return frame


config = {
    "custom_tasks": True,
    "plugin": True,
    "debug": False,  # Optional, default: False
    "use_gui": True,  # 目前只支持True
    # 注册到 ok 的“设置”页（可调整 UI 颜色/主题的页面），邮件配置显示在那里。
    "global_configs": [email_config_option],
    "config_folder": "configs",  # 最好不要修改
    "screenshot_processor": make_bottom_left_black,  # 在截图的时候对frame进行修改, 可选
    "blur_area": blur_area,  # 设置 → 基础选项 → 启用模糊
    "gui_icon": "icons/icon.png",  # 窗口图标, 最好不需要修改文件名
    "wait_until_settle_time": 0,  # 调用 wait_until时候, 在第一次满足条件的时候, 会等待再次检测, 以避免某些滑动动画没到预定位置就在动画路径中被检测到
    "ocr": {
        "lib": "onnxocr",
        "params": {
            "use_openvino": True,
            "use_npu": True,
        },
    },
    "template_tab": {
        # 是否生成标签枚举
        "generate_label_enum": True,
        # 标签枚举的相对路径
        "label_enum_relative_path": "src/data/FeatureList",
    },
    "item_map": {
        # 物品地图数据的相对路径
        "summary_json": os.path.join("assets", "items", "map", "summary.json"),
        "item_names_json": os.path.join("assets", "items", "map", "item_names.json"),
    },
    "windows": {  # Windows游戏请填写此设置
        "exe": ["Endfield.exe"],
        "hwnd_class": "UnityWndClass",  # 增加重名检查准确度
        # GUI 需要可迭代配置；设备管理器需要类对象，使用包装器同时满足两者。
        "interaction": [EfInteraction],
        # Genshin:某些操作可以后台, 部分游戏支持 PostMessage:可后台点击, 极少游戏支持 ForegroundPostMessage:前台使用PostMessage Pynput/PyDirect:仅支持前台使用
        "capture_method": ["WGC", "BitBlt_RenderFull"],
        # Windows版本支持的话, 优先使用WGC, 否则使用BitBlt_Full. 支持的capture有 BitBlt, WGC, BitBlt_RenderFull, DXGI
        "check_hdr": False,  # 当用户开启AutoHDR时候提示用户, 但不禁止使用
        "force_no_hdr": False,  # True=当用户开启AutoHDR时候禁止使用
        "require_bg": True,  # 要求使用后台截图
    },
    "browser": {
        "url": "https://endfield.hypergryph.com/cloud",
        "resolution": (1920, 1080),
        "channels": ["chrome", "msedge"],
        "navigation_timeout": 120,
        "capture": "webrtc",
        "nick": "云·终末地（持续优化中）",
    },
    "start_timeout": 120,  # 首次启动的 SDK/反作弊初始化可能超过 60 秒
    "window_size": {"width": 1440, "height": 900, "min_width": 600, "min_height": 450},  # ok-script窗口大小
    "supported_resolution": {
        "ratio": "16:9",  # 支持的游戏分辨率
        "min_size": (1600, 900),  # 支持的最低游戏分辨率（900P）
        # 'resize_to': [(2560, 1440), (1920, 1080), (1600, 900), (1280, 720)],  # 可选, 如果非16:9自动缩放为 resize_to
    },
    "links": {  # 关于里显示的链接, 可选
        "default": {
            "github": "https://github.com/AliceJump/ok-end-field",
            "discord": "https://discord.gg/vVyCatEBgA",
            "sponsor": "https://www.paypal.com/ncp/payment/JWQBH7JZKNGCQ",
            "qq_group": "https://qm.qq.com/q/NcWHQU6q8k",
            "share": "https://1drv.ms/f/c/0c7567d06cc5b5f3/IgAudOtrzHPVT6sJgWeWSiByAZNvwAzcehIdj3hEcprRlP0?e=nsEBmm",
            "faq": "https://ok-script.com/ok-end-field/en/docs/guides/troubleshooting/",
            "qq_channel": "https://pd.qq.com/s/djmm6l44y",
        },
        "zh_CN": {
            "github": "https://github.com/AliceJump/ok-end-field",
            "discord": "https://discord.gg/vVyCatEBgA",
            "sponsor": "https://afdian.com/a/AliceJump",
            "share": "https://1drv.ms/f/c/0c7567d06cc5b5f3/IgAudOtrzHPVT6sJgWeWSiByAZNvwAzcehIdj3hEcprRlP0?e=nsEBmm",
            "faq": "https://ok-script.com/ok-end-field/docs/guides/troubleshooting/",
            "qq_group": "https://qm.qq.com/q/NcWHQU6q8k",
            "qq_channel": "https://pd.qq.com/s/djmm6l44y",
        },
    },
    "screenshots_folder": "screenshots",  # 截图存放目录, 每次重新启动会清空目录
    "log_upload_api": decode("PSEhJW96emFie2RlZHtgbHtkZWxvbWVlZXogJTk6NDE="),  # 日志上传接口, 留空表示不启用上传
    "yolo": {
        "default_model": "battle_end_default",
    },  # YOLO 配置；模型与labels请维护在 src/yolo/models.py
    "gui_title": "ok-ef",  # 窗口名
    "template_matching": {  # 可选, 如使用OpenCV的模板匹配
        "template_folder": os.path.join("assets", "templates"),
        "default_horizontal_variance": 0.002,  # 默认x偏移, 查找不传box的时候, 会根据coco坐标, match偏移box内的
        "default_vertical_variance": 0.002,  # 默认y偏移
        "default_threshold": 0.8,  # 默认threshold
        "hcenter_features": ["default_link_skill", "pick_f", "skip_dialog_confirm"],
        "vcenter_features": ["default_link_skill", "skip_dialog_confirm"],
    },
    "version": version,  # 版本
    "my_app": ["src.globals", "Globals"],  # 可选. 全局单例对象, 可以存放加载的模型, 使用og.my_app调用
    "onetime_tasks": [  # 执行一轮后结束的任务（日常子任务在前，调试/测试任务在后）
        ["src.tasks.onetime.DailyTask", "DailyTask"],
        # 日常子任务独立任务类：顺序与一键日常的固定执行块保持一致，也可单独运行
        ["src.tasks.onetime.LiaisonGiftTask", "LiaisonGiftTask"],
        ["src.tasks.onetime.BoatOrganizeTask", "BoatOrganizeTask"],
        ["src.tasks.onetime.BoatHarvestTask", "BoatHarvestTask"],
        ["src.tasks.onetime.MailTask", "MailTask"],
        ["src.tasks.onetime.MatrixCleanTask", "MatrixCleanTask"],
        ["src.tasks.onetime.DeliverySendTask", "DeliverySendTask"],
        ["src.tasks.onetime.RegionalBuildTask", "RegionalBuildTask"],
        [
            "src.tasks.onetime.EnvironmentMonitoringPhotoTask",
            "EnvironmentMonitoringPhotoTask",
        ],  # 环境监测日常拍照，可在一键日常手动启用
        ["src.tasks.onetime.CraftWeaponTask", "CraftWeaponTask"],
        ["src.tasks.onetime.CreditCollectTask", "CreditCollectTask"],
        ["src.tasks.onetime.CreditShopTask", "CreditShopTask"],
        ["src.tasks.onetime.DailyBattleTask", "DailyBattleTask"],
        ["src.tasks.onetime.DemoBattleTask", "DemoBattleTask"],
        ["src.tasks.onetime.DailyWarEchoTask", "DailyWarEchoTask"],
        ["src.tasks.onetime.ActivityRewardTask", "ActivityRewardTask"],
        ["src.tasks.onetime.DailyRewardTask", "DailyRewardTask"],
        ["src.tasks.onetime.DailyDeliveryTask", "DailyDeliveryTask"],
        ["src.tasks.onetime.HomePointTask", "HomePointTask"],
        # 其他一次性业务任务
        ["src.tasks.onetime.TakeDeliveryTask", "TakeDeliveryTask"],
        ["src.tasks.onetime.WarehouseTransferTask", "WarehouseTransferTask"],
        ["src.tasks.onetime.MatrixCleanTask", "MatrixCleanOnceTask"],
        ["src.tasks.onetime.ReadWikiTask", "ReadWikiTask"],
        ["src.tasks.onetime.DeliveryTask", "DeliveryTask"],
        ["src.tasks.onetime.BattleTask", "BattleTask"],
        ["src.tasks.onetime.DemoDrawTask", "DemoDrawTask"],
        ["src.tasks.onetime.WarEchoTask", "WarEchoTask"],
        ["src.tasks.onetime.BatchRemarkFriendsTask", "BatchRemarkFriendsTask"],
        ["src.tasks.onetime.ExchangeRemarkFriendsTask", "ExchangeRemarkFriendsTask"],
        ["src.tasks.onetime.VisitorExchangeAuditTask", "VisitorExchangeAuditTask"],
        ["src.tasks.onetime.VisitorExchangeRemarkTask", "VisitorExchangeRemarkTask"],
        ["src.tasks.onetime.FriendExchangeRemarkTask", "FriendExchangeRemarkTask"],
        ["src.tasks.onetime.TestStartGame", "TestStartGame"],
        ["src.tasks.test.TestReloginTask", "TestReloginTask"],
        ["src.tasks.test.RealtimeDetectTask", "RealtimeYoloScanTask"],
        ["src.tasks.test.RealtimeDetectTask", "RealtimeDetectTask"],
        ["src.tasks.test.ZipLineScanDebugTask", "ZipLineScanDebugTask"],
        ["src.tasks.test.ZipLineReplayDebugTask", "ZipLineReplayDebugTask"],
        ["src.tasks.test.GatherNavigationTestTask", "GatherNavigationTestTask"],
        ["src.tasks.test.BattleRewardRescanTestTask", "BattleRewardRescanTestTask"],
        ["src.tasks.test.LiaisonAlignmentTestTask", "LiaisonAlignmentTestTask"],
        ["src.tasks.test.PeriodicScreenshotTask", "PeriodicScreenshotTask"],
        ["src.tasks.test.DiagnosisTask", "DiagnosisTask"],
        ["src.tasks.test.MouseRotationCalibration", "MouseRotationCalibration"],
        ["src.tasks.localization.MinimapRealtimePosition", "MinimapRealtimePosition"],
        ["src.tasks.localization.MinimapRegionCheck", "MinimapRegionCheck"],
        ["src.tasks.localization.MinimapScaleCapture", "MinimapScaleCapture"],
        ["src.tasks.localization.MinimapPositionRecorder", "MinimapPositionRecorder"],
        ["src.tasks.localization.MinimapTurnToHeading", "MinimapTurnToHeading"],
        ["src.tasks.navigation.MinimapNavigateToPoint", "MinimapNavigateToPoint"],
        ["src.tasks.test.TestArrowAngle", "TestArrowAngle"],
        ["src.tasks.test.TestCircularPulseDetect", "TestCircularPulseDetect"],
        ["src.tasks.test.TeamCompositionDetectTask", "TeamCompositionDetectTask"],
        ["src.tasks.onetime.FarmRelatedTask", "FarmRelatedTask"],
    ],
    "custom_tabs": [
        ["src.gui.GlobalConfigTab", "GlobalConfigTab"],
        ["src.gui.AccountConfigTab", "AccountConfigTab"],
    ],
    "trigger_tasks": [  # 不断执行的触发式任务
        ["src.tasks.trigger.AutoCombatTask", "AutoCombatTask"],
        ["src.tasks.trigger.AutoInteractionTask", "AutoInteractionTask"],
        ["src.tasks.trigger.AutoPickTask", "AutoPickTask"],
        ["src.tasks.trigger.ItemNavigatorTask", "ItemNavigatorTask"],
        ["src.tasks.trigger.TemplateMonitorTask", "TemplateMonitorTask"],
    ],
}

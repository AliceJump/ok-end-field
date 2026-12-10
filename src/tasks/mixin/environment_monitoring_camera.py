from src.data.FeatureList import FeatureList as fL


class EnvironmentMonitoringCameraMixin:
    """Camera controls and capture checks for environment monitoring."""

    def _wait_camera_open(self, time_out=5, settle_time=0):
        return bool(self.wait_until(self._check_camera_open, time_out=time_out, settle_time=settle_time))

    def _check_camera_open(self, frame=None):
        frame = self.frame if frame is None else frame
        return bool(
            self.find_one(fL.esc, box=self.box_of_screen(0.90, 0.55, 0.96, 0.61), frame=frame)
            and self.find_one(fL.plus_button, box=self.box_of_screen(0.59, 0.90, 0.64, 0.96), frame=frame)
        )

    def _camera_wheel_selected(self):  # 左上指针和亮弧同时出现表示选中相机
        white = {"r": (220, 255), "g": (220, 255), "b": (220, 255)}  # 截图中的白色指针和亮弧
        frame = self.frame  # 两个区域必须使用同一帧
        regions = (  # 根据 1920x1080 截图估计指针及亮弧内部区域
            (794, 373, 806, 385),  # 白色指针
            (778, 431, 786, 439),  # 亮弧下段
            (814, 385, 822, 393),  # 亮弧中段
            (855, 355, 863, 363),  # 亮弧上段
        )
        return all(  # 所有区域必须在同一帧达到默认白色占比
            self.find_color(
                white, self.box_of_screen(x1 / 1920, y1 / 1080, x2 / 1920, y2 / 1080), frame=frame
            )  # 按屏幕尺寸换算
            for x1, y1, x2, y2 in regions  # 依次检查指针和亮弧
        )

    def open_camera(self):  # 选择工具与进入拍照分开验证
        if self._wait_camera_open():  # 已在相机时不再按 R 切换视角
            return  # 保持当前取景状态
        self._require_input_focus()  # 轮盘悬停使用真实光标
        tool_key = self._resolve_config_key("r", "common")  # 遵循快捷工具键设置
        self.send_key_down(tool_key)  # 长按打开工具轮盘
        try:  # 中止或异常也要释放工具键
            white = {"r": (220, 255), "g": (220, 255), "b": (220, 255)}  # 相机图标白色主体
            icon = self.box_of_screen(735 / 1920, 319 / 1080, 786 / 1920, 355 / 1080)  # 截图估计的图标区域
            if not self.wait_color(
                white, icon, threshold=0.45, time_out=5, settle_time=0.2, raise_if_not_found=False
            ):  # 等待相机图标出现
                raise RuntimeError("工具轮盘未展开")  # 识别失败不移动光标
            self._require_input_focus()  # 真实光标移动前再次检查目标窗口
            self.smooth_drag((0.5, 0.5), (0.396, 0.312), duration=0.3)  # 实测左上相机位置；此接口仅移动光标，不按鼠标
            if not self.wait_until(
                self._camera_wheel_selected, time_out=3, settle_time=0.2, raise_if_not_found=False
            ):  # 等待相机扇区亮起
                raise RuntimeError("工具轮盘未选中相机")  # 选中失败不按拍照键
        finally:  # 不留下长按状态
            self.send_key_up(tool_key)  # 松开确认工具选择
        if not self._wait_camera_open():  # 松键后逐帧验证是否直接进入相机
            self._require_input_focus()  # 确认短按可送达
            self.press_key("r", down_time=0.15)  # 装备完成后再短按进入相机
            if not self._wait_camera_open():  # 短按后验证相机双模板
                raise RuntimeError("未进入拍照界面")  # 不将固定输入当作成功打开相机

    def photo_condition_met(self, frame=None):  # 仅检查相机界面与条件圆勾
        if not self._check_camera_open(frame):  # 排除大世界或轮盘
            return False  # 非相机界面不能报告条件满足
        marker = self.find_one(  # 识别相机目标行的圆勾模板
            fL.photo_target_checked, box=self.box_of_screen(0.02, 0.655, 0.055, 0.715), frame=frame
        )  # 只在目标标记区域寻找圆勾
        return bool(marker)  # 圆勾出现表示拍摄条件满足

    def rotate_photo_view(self, direction="right", step_scale=1.0):  # 按点位步长拖动镜头
        if direction not in ("left", "right", "up", "down"):  # 仅支持已注册的取景方向
            raise ValueError(f"不支持的取景方向：{direction}")  # 禁止静默执行未知方向
        self._require_input_focus()  # 旋转视角需要实际光标移动
        if not self._wait_camera_open():  # 手势前确认仍在相机
            raise RuntimeError("调整视角前相机界面已关闭")  # 禁止在大世界发出鼠标手势
        start, end = (0.5, 0.45), (0.625, 0.45)  # 画面中央横向一小段，远离快门和左下目标
        if direction == "left":  # 普通源石虫向左搜索
            end = (0.375, 0.45)  # 与右移等幅，保持纵坐标不变
        elif direction == "up":  # 瀑布向上搜索
            end = (0.5, 0.325)  # 小步上移，实际方向和幅度待游戏内验证
        elif direction == "down":  # 涂鸦向下搜索
            end = (0.5, 0.575)  # 与上移等幅
        end = tuple(a + (b - a) * step_scale for a, b in zip(start, end, strict=True))  # 保持方向并缩放拖动距离
        self.mouse_down(*self.normalize_pos(start), key="left")  # 按住旋转视角用的左键
        try:  # 中止也必须释放鼠标
            self.smooth_drag(start, end, duration=0.3)  # 复用已有客户端坐标移动接口
        finally:  # 清理旋转手势
            self.mouse_up(key="left")  # 松开后才能检查稳定画面

    def adjust_photo_view(self):  # 有界寻找满足条件的朝向，不移动角色
        direction = self.navigation.photo_direction  # 使用当前观察点路线的取景方向
        if not self._wait_camera_open(settle_time=0.5):  # 确认相机界面已就绪
            raise RuntimeError("相机界面未就绪")  # 不在过渡画面判断或转动
        step_scale = self.navigation.photo_step_scale  # 读取点位取景步长
        max_steps = round(8 / step_scale)  # 小步搜索保持原有总转动幅度
        self.next_frame()  # 先检查初始角度的新画面
        if self.photo_condition_met():  # 已满足条件时不转动
            return True  # 保留当前角度
        for step in range(max_steps):  # 有界微调并等待每次调整后的圆勾
            self.log_info(
                f"[environment-monitoring] 取景条件未识别，向{direction}调整：{step + 1}/{max_steps}"
            )  # 记录转动原因
            self.rotate_photo_view(direction=direction, step_scale=step_scale)  # 旋转后检查拍摄条件
            if self.wait_until(
                self.photo_condition_met, time_out=1, settle_time=0, raise_if_not_found=False
            ):  # 等待拍照条件
                return True  # 圆勾出现后停止调整
        return False  # 有限范围内未找到时如实返回

    def prepare_photo(self):  # 进入相机并检查取景条件
        name = (self.selected_observation or {}).get("name", "")  # 返回实际观察点名称，不绑定小池荷
        self.open_camera()  # 装备并进入相机
        self.adjust_photo_view()  # 先检查条件，必要时小步转动镜头
        if not self._wait_camera_open():  # 检查最后一次调整后实际保留的界面
            raise RuntimeError("取景结束时相机界面已关闭")  # 不返回与现场不符的 camera_open=True
        ready = bool(
            self.wait_until(  # 等待圆勾恢复，避免用过渡帧直接判失败
                self.photo_condition_met, time_out=2, settle_time=0, raise_if_not_found=False
            )
        )
        self.log_info(
            f"[environment-monitoring] camera_open=True target={name} photo_ready={ready} shutter=False"
        )  # 如实记录取景状态
        return {
            "name": name,  # 保留入口实际识别结果
            "camera_open": True,
            "photo_ready": ready,
            "photo_taken": False,
        }  # 不触发快门或提交委托

    def take_photo(self):  # 已取景后拍照并关闭照片预览，不返回终端确认收录
        self._require_input_focus()  # 快门点击前确认焦点
        white = {"r": (220, 255), "g": (220, 255), "b": (220, 255)}
        shutter_icon = self.box_of_screen(1612 / 1920, 851 / 1080, 1622 / 1920, 883 / 1080)
        if not self.wait_color(white, shutter_icon, time_out=2, raise_if_not_found=False):
            raise RuntimeError("拍照前未识别到快门图标")
        if not self.wait_until(
            self.photo_condition_met, time_out=2, settle_time=0, raise_if_not_found=False
        ):  # 等待相机与目标黄勾
            raise RuntimeError("拍照前目标条件已失效")  # 不根据旧取景结果盲拍
        self.click_relative(0.856, 0.803)  # 相机布局已确认，点击固定快门位置
        if not self.wait_click_feature(
            fL.close,
            box=self.box_of_screen(0.94, 0, 0.98, 0.08),
            use_gray_scale=True,
            time_out=8,
            raise_if_not_found=False,
        ):
            raise RuntimeError("拍照后未出现照片预览关闭按钮")  # 不将输入发送成功当作拍照成功
        if not self.wait_until(
            lambda: self._check_camera_open() or self.in_world(), time_out=5, raise_if_not_found=False
        ):  # 等待离开照片预览
            raise RuntimeError("拍照后照片预览未关闭")  # 关闭失败须如实报告

    def photograph_observation(self):  # 共用取景与拍照流程
        if not self.prepare_photo()["photo_ready"]:  # 未满足条件时不拍照
            return False  # 由循环记录当前点位失败
        self.take_photo()  # 拍照并关闭照片预览
        return True  # 预览关闭后才报告成功

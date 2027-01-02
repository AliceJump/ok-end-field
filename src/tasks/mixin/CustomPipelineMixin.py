"""用当前 ok-ef 任务执行 MaaEnd 风格的 Pipeline 子集。所有识别框均使用 720p 坐标。"""

from src.tasks.mixin.PipelineMixin import PipelineMixin


class CustomPipelineMixin(PipelineMixin):
    """提供跨任务复用的自定义识别与动作。"""

    def _custom_action(self, params, box, nodes, counts):
        name = params["custom_action"]
        config = params.get("custom_action_param", {})
        if name == "SubTask":
            entries = [key for key in config.get("sub", []) if key in nodes and nodes[key].get("enabled", True)]
            if not entries:
                return False
            for entry in entries:
                self._run_pipeline(entry, nodes, counts)
            return True
        if name == "ClearHitCount":
            targets = config.get("nodes")
            if not targets:
                return False
            for target in targets:
                counts.pop(target, None)
            return True

        if name == "SceneManagerMenuListClickItemAction":
            x, y, w, _ = self._target_box(params, box)
            # MaaEnd 的菜单点位取文字上边中点再上移 15px，点到图标上。
            return self.click(*self._point(x + w / 2, y - 15))
        if name == "AutoAltClickAction":
            x, y, w, h = self._target_box(params, box)
            point = self._point(x + w / 2, y + h / 2)
            try:
                return self.click_with_alt(*point)
            except Exception:
                # 中途停止时任务层已禁用，仍须释放刚按下的 Alt。
                self.executor.interaction.send_key_up("alt")
                raise
        return super()._custom_action(params, box, nodes, counts)

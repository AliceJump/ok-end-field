"""用当前 ok-ef 任务执行 MaaEnd 风格的 Pipeline 子集。所有识别框均使用 720p 坐标。"""

import cv2

from src.image.combo_skill_detector import load_combo_portraits
from src.tasks.mixin.PipelineMixin import PipelineMixin, Rect


class CustomPipelineMixin(PipelineMixin):
    """提供跨任务复用的自定义识别与动作。"""

    @staticmethod
    def _sidebar_avatar(roi, frame, config):
        """以连携技头像中心匹配侧栏卡片，避开圆形边框。"""
        view = cv2.cvtColor(roi.crop_frame(frame), cv2.COLOR_BGR2GRAY)
        best, result = config.get("threshold", 0.74), None
        for key in config["char_ids"]:
            portrait = load_combo_portraits().portraits[key]
            for size in (70, 76, 82, 86, 90, 94):
                center, radius = size // 2, round(size * 0.27)
                face = slice(center - radius, center + radius)
                template = cv2.cvtColor(cv2.resize(portrait, (size, size))[face, face], cv2.COLOR_BGRA2GRAY)
                scores = cv2.matchTemplate(view, template, cv2.TM_CCOEFF_NORMED)
                _, score, _, (x, y) = cv2.minMaxLoc(scores)
                if score >= best:
                    best = score
                    result = Rect(roi.x + x, roi.y + y, radius * 2, radius * 2)
        return result

    def _custom_recognition(self, params, roi, frame, state):
        name = params["custom_recognition"]
        config = params.get("custom_recognition_param", {})
        if name == "CharacterRecognition" and config.get("grid_type") == "character_sidebar":
            return self._sidebar_avatar(roi, frame, config)
        if name == "ListCompleteRecognition":
            current = roi.crop_frame(frame)
            previous = state.get("previous")
            if previous is not None and previous.shape == current.shape:
                score = cv2.matchTemplate(current, previous, cv2.TM_CCOEFF_NORMED)[0, 0]
                if score >= (config.get("threshold") or 0.9):
                    return Rect(roi.x, roi.y, roi.width, roi.height)
            state["previous"] = current.copy()
            return None
        return super()._custom_recognition(params, roi, frame, state)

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

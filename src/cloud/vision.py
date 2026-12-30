"""Recognition strategies for the compressed browser video stream."""

import re

import cv2
import numpy as np
from ok import Box

from src.image.skill_bar_expected_probe import SkillBarState, probe_skill_bar_slot


def skill_bar_progress(task):
    """Read the three bars from one frame, rejecting inconsistent observations."""
    frame = task.frame
    if frame is None or not frame.size:
        return -1.0
    bars = [probe_skill_bar_slot(task, frame, index) for index in range(3)]
    full = 0
    while full < 3 and bars[full].state == SkillBarState.FULL:
        full += 1
    if full == 3:
        return 3.0
    current = bars[full]
    if any(bar.state != SkillBarState.EMPTY for bar in bars[full + 1 :]):
        return -1.0
    if current.state == SkillBarState.EMPTY:
        if full == 0:
            # All three slots also look empty when the HUD is absent.
            from src.tasks.mixin.battle_mixin import SKILL_BAR_AREA_4K, has_rectangles

            area = task.box_of_screen_scaled(3840, 2160, *SKILL_BAR_AREA_4K).crop_frame(frame)
            return 0.0 if area is not None and area.size and has_rectangles(area) else -1.0
        return float(full)
    if current.state == SkillBarState.PARTIAL:
        return full + min(max(current.ratio, 0.0), 0.999)
    return -1.0


def _zip_line_tiles(width, height):
    """Overlapping tiles, with the aiming area searched first."""
    tile_w, tile_h = min(width, round(width * 800 / 1920)), min(height, round(height * 500 / 1080))
    xs = (max(0, (width - tile_w) // 2), 0, width - tile_w)
    ys = (max(0, (height - tile_h) // 2), 0, height - tile_h)
    return [(x, y, tile_w, tile_h) for y in ys for x in xs]


def zip_line_distance_boxes(task, frame, pattern, *, centered=False, deadline=None):
    """Read raw enlarged tiles and return distance text boxes in frame coordinates."""
    if frame is None or not frame.size or frame.ndim != 3:
        return []
    height, width = frame.shape[:2]
    if centered:
        # Include the text below the screen center as well as the allowed aim error.
        x1, y1 = round(width * 0.44), round(height * 0.45)
        x2, y2 = round(width * 0.56), round(height * 0.61)
        tiles = [(x1, y1, x2 - x1, y2 - y1)]
    else:
        tiles = _zip_line_tiles(width, height)
    matches = []
    for x, y, w, h in tiles:
        if deadline is not None and task.active_time() >= deadline:
            break
        if w <= 0 or h <= 0:
            continue
        crop = frame[y : y + h, x : x + w]
        enlarged = cv2.resize(crop, None, fx=2, fy=2, interpolation=cv2.INTER_CUBIC)
        boxes, _ = task.onnx_ocr(Box(x, y, w, h), enlarged, task.fix_match_regex(pattern), 2.0, 0.5, "default")
        for box in boxes:
            # Distance labels include the unit. Reject other HUD numbers.
            if not re.search(r"m\b", str(box.name), re.IGNORECASE):
                continue
            icon_x = box.x + box.width / 2
            icon_y = box.y + box.height / 2 - height * 39 / 1080
            if ((icon_x - width / 2) / (width * 720 / 1920)) ** 2 + (
                (icon_y - height / 2) / (height * 405 / 1080)
            ) ** 2 > 1:
                continue
            matches.append(box)
        if matches and not centered:
            break
    cx, cy = width / 2, height / 2
    offset = height * 39 / 1080
    matches.sort(key=lambda b: (b.x + b.width / 2 - cx) ** 2 + (b.y + b.height / 2 - offset - cy) ** 2)
    return matches


def zip_line_gold_text(frame, box):
    """Check the recognized label for the selected state's yellow text."""
    height, width = frame.shape[:2]
    x1, y1 = max(0, box.x), max(0, box.y)
    x2, y2 = min(width, box.x + box.width), min(height, box.y + box.height)
    if x2 <= x1 or y2 <= y1:
        return False
    hsv = cv2.cvtColor(frame[y1:y2, x1:x2], cv2.COLOR_BGR2HSV)
    # The cloud stream desaturates the pale yellow label.
    mask = cv2.inRange(hsv, (15, 15, 160), (60, 180, 255))
    return bool(np.count_nonzero(mask) >= max(3, mask.size * 0.12))

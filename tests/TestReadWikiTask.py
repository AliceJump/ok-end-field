import unittest
from unittest.mock import Mock, call

import cv2
import numpy as np
from ok.feature.Box import Box
from ok.task.exceptions import TaskDisabledException

from src.image.combo_skill_detector import load_combo_portraits
from src.tasks.mixin.CustomPipelineMixin import CustomPipelineMixin
from src.tasks.mixin.PipelineMixin import RESOURCE_DIR, PipelineMixin


def screen(icon=None, x=1210, y=6):
    frame = np.full((720, 1280, 3), 231, np.uint8)
    if icon:
        stamp(frame, icon, x, y)
    return frame


def stamp(frame, icon, x, y):
    path = RESOURCE_DIR.parent / "patterns" / f"{icon}.png"
    image = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
    h, w = image.shape[:2]
    frame[y : y + h, x : x + w] = image


def badge(frame, x, y):
    cv2.circle(frame, (x, y), 6, (0, 119, 255), -1)


class ReplayTask(CustomPipelineMixin, Mock):
    """用模拟的宿主输入回放百科页面。"""


class TestReadWikiTask(unittest.TestCase):
    def setUp(self):
        self.host = ReplayTask(width=1280, height=720)
        self.host.active_time.return_value = 0
        self.host.ocr.return_value = []
        self.host.wait_until.side_effect = lambda condition, **_: condition()

    def feature_screen(self, name, x=1210, y=6):
        frame = screen()
        image = self.host._maa_features.get_feature_by_name(frame, name).mat
        h, w = image.shape[:2]
        frame[y : y + h, x : x + w] = image
        return frame

    def replay(self, *frames):
        # 每次输入后才切换画面。同一轮所有候选识别都必须使用同一帧。
        self.host._wait_freezes = Mock()
        remaining = iter(frames)

        def advance(*args, **kwargs):
            # 模拟连续阅读超过五分钟，每个节点仍能及时命中。
            self.host.active_time.return_value += 60
            self.host.frame = next(remaining, None)

        advance()
        self.host.click.side_effect = advance
        self.host.click_with_alt.side_effect = advance
        self.host.swipe.side_effect = advance
        detail = self.host.run_task("WikiReadAll")
        self.assertIsNone(self.host.frame)
        return [step.name for step in detail.nodes]

    def test_color_ranges_count_separate_regions(self):
        frame = screen()
        frame[12:14, 12:14] = (0, 0, 255)
        frame[18:20, 18:20] = (30, 0, 255)
        params = {
            "roi": [10, 10, 20, 20],
            "method": cv2.COLOR_BGR2HSV,
            "lower": [[0, 80, 130], [175, 80, 130]],
            "upper": [[5, 255, 255], [180, 255, 255]],
            "count": 8,
            "connected": True,
        }
        self.host._maa_nodes = {"Red": {"recognition": {"type": "ColorMatch", "param": params}}}
        self.assertFalse(self.host.run_recognition("Red", frame).hit)
        patch = {"Red": {"recognition": {"param": {"connected": False}}}}
        self.assertEqual(self.host.run_recognition("Red", frame, patch).box, (12, 12, 8, 8))
        self.assertFalse(self.host.run_recognition("Red", frame).hit)

    def test_max_hit_skips_exhausted_branch_and_resets_per_run(self):
        self.host.frame = screen()
        self.host._maa_nodes = {
            "Start": {"next": ["[JumpBack]Scroll", "End"]},
            "Scroll": {"max_hit": 2},
            "End": {},
        }
        for _ in range(2):
            result = self.host.run_task("Start")
            self.assertEqual([node.name for node in result.nodes], ["Start", "Scroll", "Scroll", "End"])

    def test_relative_color_checks_each_template_hit(self):
        icon = "ReadWiki/WikiNextPage"
        frame = screen(icon, 200, 100)
        stamp(frame, icon, 400, 100)
        frame[132:136, 405:409] = (0, 0, 255)
        self.host._maa_nodes = {
            "Icon": {
                "recognition": "TemplateMatch",
                "template": ["ReadWiki/WikiBackButton.png", icon + ".png"],
                "roi": [100, 50, 500, 150],
            },
            "Mark": {
                "recognition": "ColorMatch",
                "roi": "Icon",
                "roi_offset": [0, 30, 0, 0],
                "method": cv2.COLOR_BGR2HSV,
                "lower": [0, 200, 200],
                "upper": [5, 255, 255],
                "count": 8,
            },
            "Marked": {"recognition": "And", "all_of": ["Icon", "Mark"], "box_index": 1},
        }
        self.assertEqual(self.host.run_recognition("Icon", frame).box.x, 200)
        result = self.host.run_recognition("Marked", frame)
        self.assertEqual(result.template, icon + ".png")
        self.assertEqual(result.box, (405, 132, 4, 4))
        self.assertEqual(self.host.run_recognition("Marked", frame, {"Marked": {"box_index": 0}}).box.x, 400)

    def test_relative_swipe(self):
        self.host.width, self.host.height = 1920, 1080
        self.host._maa_nodes = {
            "Drag": {
                "action": "Swipe",
                "begin": True,
                "begin_offset": [20, 0, 0, 0],
                "end": True,
                "end_offset": [100, 0, 0, 0],
            },
        }
        with self.assertRaises(ValueError):
            self.host.run_action("Drag")
        self.host.run_action("Drag", box=(100, 200, 40, 20))
        self.assertEqual(self.host.swipe.call_args.args, (210, 315, 330, 315))

    def test_wait_timeout_does_not_fail_swipe(self):
        self.host.active_time.side_effect = [0, 0, 0.05, 0.06]
        self.host.next_frame.side_effect = [screen("ReadWiki/WikiNextPage", 756, 675), screen()]
        wait = {"time": 50, "target": [756, 675, 30, 11], "timeout": 60, "threshold": 0.95}
        result = self.host.run_action("WikiNextPage", pipeline_override={"WikiNextPage": {"post_wait_freezes": wait}})
        self.assertTrue(result.success)
        self.host.log_info.assert_called_once()
        self.host.swipe.assert_called_once_with(700, 400, 700, 200, duration=0.5, settle_time=0.2, after_sleep=0)

    def test_sidebar_uses_combo_portrait_inside_roi(self):
        self.host._maa_nodes = {
            "Avatar": {
                "recognition": "Custom",
                "custom_recognition": "CharacterRecognition",
                "custom_recognition_param": {"grid_type": "character_sidebar", "char_ids": ["chr_0004_pelica"]},
                "roi": [30, 70, 350, 565],
            }
        }
        tile = cv2.resize(load_combo_portraits().portraits["chr_0004_pelica"], (86, 86))[:, :, :3]
        frame = screen()
        frame[160:246, 800:886] = tile
        self.assertFalse(self.host.run_recognition("Avatar", frame).hit)
        frame[160:246, 120:206] = tile
        self.assertEqual(self.host.run_recognition("Avatar", frame).box[:2], (140, 180))

    def test_scroll_compares_previous_view_only_within_run(self):
        self.host._maa_nodes = {
            "Scroll": {"action": "Swipe", "begin": [100, 300], "end": [100, 500], "next": ["Done", "Scroll"]},
            "Done": {"recognition": "Custom", "custom_recognition": "ListCompleteRecognition", "roi": [0, 0, 200, 200]},
        }
        first, last = screen(), screen()
        first[:100, :100] = 0
        last[100:200, :100] = 0
        for frames in ([first, last, last], [last, last]):
            self.host.frame = first
            remaining = iter(frames)
            self.host.swipe.side_effect = lambda *args, it=remaining, **kwargs: setattr(self.host, "frame", next(it))
            result = self.host.run_task("Scroll")
            self.assertEqual([node.name for node in result.nodes], ["Scroll"] * len(frames) + ["Done"])

    def test_world_menu_and_no_unread_at_1080p(self):
        world = self.feature_screen("terminal_enter", 1215, 19)
        menu = screen()
        home = self.feature_screen("wiki_exit")
        self.host.width, self.host.height = 1920, 1080

        def ocr(*, frame, box, match):
            if box.x == 880 and any(pattern.search("百科") for pattern in match):
                return [Box(1085, 467, 48, 23)]
            if frame[0, 0, 0] == 1 and any(pattern.search("終末地百科") for pattern in match):
                return [Box(35, 16, 110, 20)]
            return []

        self.host.ocr.side_effect = ocr
        home[:4, :4] = 1
        trace = self.replay(
            *(cv2.resize(f, (1920, 1080), interpolation=cv2.INTER_NEAREST) for f in [world, menu, home])
        )
        self.assertEqual(
            trace, ["WikiReadAll", "SceneEnterMenuWiki", "MenuListEnterMenuWiki", "WikiOnHomePage", "WikiExitButton"]
        )
        self.host.click_with_alt.assert_called_once()
        self.assertEqual(self.host.click.call_count, 2)
        self.assertEqual(self.host.click.call_args_list[0], call(1664, 678))
        self.host.swipe.assert_not_called()

    def test_open_wiki_skips_selected_row_reads_pages_and_scrolls(self):
        self.host.ocr.return_value = [Box(35, 16, 110, 20)]
        home = self.feature_screen("wiki_exit")
        unread = home.copy()
        badge(unread, 600, 310)
        back = screen("ReadWiki/WikiBackButton")
        back[144:196, 208:254] = 111
        rows = back.copy()
        badge(rows, 250, 163)
        badge(rows, 250, 244)
        page = back.copy()
        stamp(page, "ReadWiki/WikiNextPage", 758, 676)
        entry = back.copy()
        stamp(entry, "ReadWiki/WikiNewBadge", 280, 333)
        hint = back.copy()
        stamp(hint, "ReadWiki/WikiNextPage", 170, 665)
        badge(hint, 103, 77)
        selected = back.copy()
        badge(selected, 250, 163)
        stamp(selected, "ReadWiki/WikiNextPage", 758, 676)
        trace = self.replay(unread, rows, page, page, entry, hint, selected, page, back, home)
        self.host.click_with_alt.assert_not_called()
        self.assertEqual(self.host.click.call_args_list[1], call(190, 244))
        self.assertEqual(trace.count("WikiNextPage"), 3)
        self.assertEqual(trace.count("WikiClickRealUnreadPage"), 2)
        self.assertEqual(
            trace[-5:],
            [
                "WikiScrollListForNextUnread",
                "WikiClickTopUnreadDot",
                "WikiNextPage",
                "WikiClickBackToHome",
                "WikiExitButton",
            ],
        )
        self.assertEqual(
            [c.args for c in self.host.swipe.call_args_list],
            [(700, 400, 700, 200)] * 2 + [(150, 600, 150, 200), (700, 400, 700, 200)],
        )

    def test_stuck_chapter_stops_repeating_the_same_click(self):
        self.host.ocr.return_value = [Box(35, 16, 110, 20)]
        self.host.frame = screen("ReadWiki/WikiBackButton")
        badge(self.host.frame, 103, 77)
        with self.assertRaisesRegex(TimeoutError, "WikiClickChapterUnreadBadge"):
            self.host.run_task("WikiReadAll")
        self.assertEqual(self.host.click.call_count, 3)

    def test_unknown_page_with_close_button_does_not_click(self):
        self.host.frame = self.feature_screen("wiki_exit")
        with self.assertRaisesRegex(TimeoutError, "WikiOnHomePage"):
            self.host.run_task("WikiReadAll")
        self.host.click.assert_not_called()
        self.host.click_with_alt.assert_not_called()

    def test_subtask_resets_only_named_hit_counts_with_parent_overrides(self):
        self.host.frame = screen()
        self.host._maa_nodes = {
            "Start": {"next": ["[JumpBack]Scroll", "[JumpBack]Reset", "End"]},
            "Scroll": {"max_hit": 1},
            "Reset": {
                "max_hit": 1,
                "action": "Custom",
                "custom_action": "SubTask",
                "custom_action_param": {"sub": ["Clear"]},
            },
            "Clear": {"action": "Custom", "custom_action": "ClearHitCount"},
            "End": {},
        }
        patch = {"Clear": {"custom_action_param": {"nodes": ["Scroll"]}}}
        result = self.host.run_task("Start", patch)
        self.assertEqual([node.name for node in result.nodes], ["Start", "Scroll", "Reset", "Scroll", "End"])
        self.host.click.assert_not_called()

    def test_pipeline_without_extensions_rejects_menu_action(self):
        host = PipelineMixin()
        host.sleep = Mock()
        with self.assertRaisesRegex(NotImplementedError, "AutoAltClickAction"):
            host.run_action("SceneEnterMenuWiki", (1215, 19, 51, 42))

    def test_cancel_during_alt_click_releases_key(self):
        self.host.click_with_alt.side_effect = TaskDisabledException()
        with self.assertRaises(TaskDisabledException):
            self.host.run_action("SceneEnterMenuWiki", (1215, 19, 51, 42))
        self.host.executor.interaction.send_key_up.assert_called_once_with("alt")

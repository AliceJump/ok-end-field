import unittest
from pathlib import Path

import cv2
import numpy as np

from src.tasks.onetime.visitor_grid import (
    check_visitor_card_boundaries,
    detect_disconnected_visitor_rows,
    detect_visitor_rows,
    exchange_icon_match,
    exchange_icon_score,
    expanded_detail_bottom,
    match_visitor_page_overlap,
    safe_work_rows,
    suspicious_visitor_row_gaps,
    unexplained_visitor_row_gaps,
    visitor_scrollbar,
)

TEMPLATE_DIR = Path(__file__).resolve().parents[1] / "assets" / "templates" / "visitor_exchange"


class TestVisitorCoverage(unittest.TestCase):
    @staticmethod
    def row(y, state="collapsed", fully_visible=True):
        return {"arrow_y": y, "top": y - 50, "bottom": y + 46, "state": state, "fully_visible": fully_visible}

    def test_gap_threshold_and_unsorted_input(self):
        rows = [self.row(421), self.row(100), self.row(203), self.row(318)]
        self.assertEqual(suspicious_visitor_row_gaps(rows), [])
        rows[0] = self.row(434)
        self.assertEqual(
            suspicious_visitor_row_gaps(rows),
            [
                {"first_index": 3, "second_index": 0, "first_y": 318, "second_y": 434, "distance": 116},
            ],
        )

    def test_expanded_and_partial_rows_are_boundaries(self):
        rows = [
            self.row(100),
            self.row(250, "expanded"),
            self.row(450),
            self.row(500, fully_visible=False),
            self.row(620),
        ]
        self.assertEqual(suspicious_visitor_row_gaps(rows), [])

    def test_disconnected_cards_and_clipped_card(self):
        from types import SimpleNamespace

        rows = [self.row(167), self.row(373), self.row(476)]
        boxes = [
            SimpleNamespace(name="账号已失联", x=138, y=259, width=80, height=18, confidence=0.99),
            SimpleNamespace(name="帳號已失聯", x=138, y=568, width=80, height=18, confidence=0.99),
        ]
        disconnected = detect_disconnected_visitor_rows(boxes, rows)
        self.assertEqual(
            [(r["top"], r["bottom"], r["fully_visible"]) for r in disconnected], [(220, 316, True), (529, 625, False)]
        )
        self.assertEqual(unexplained_visitor_row_gaps(rows, disconnected), [])

    def test_missing_invalid_and_ambiguous_evidence_leaves_gaps(self):
        from types import SimpleNamespace

        rows = [self.row(167), self.row(476)]

        def box(text, x, y):
            return SimpleNamespace(name=text, x=x, y=y, width=80, height=18, confidence=0.99)

        for invalid in (box("账号已失联x", 138, 259), box("账号已失联", 400, 259), box("账号已失联", 138, 285)):
            self.assertEqual(detect_disconnected_visitor_rows([invalid], rows), [])
        first = box("账号已失联", 138, 259)
        one = detect_disconnected_visitor_rows([first], rows)
        self.assertEqual(len(unexplained_visitor_row_gaps(rows, one)), 1)
        both = detect_disconnected_visitor_rows([first, box("帳號已失聯", 138, 362)], rows)
        self.assertEqual(len(both), 2)
        self.assertEqual(unexplained_visitor_row_gaps(rows, both), [])
        self.assertEqual(len(unexplained_visitor_row_gaps(rows, both[:1])), 1)
        self.assertEqual(len(detect_disconnected_visitor_rows([first, first], rows)), 1)
        self.assertEqual(
            detect_disconnected_visitor_rows([first], [self.row(167), self.row(373, "expanded")]),
            [
                {
                    "state": "disconnected",
                    "arrow_y": 270,
                    "top": 220,
                    "bottom": 316,
                    "fully_visible": True,
                    "text": "账号已失联",
                }
            ],
        )
        self.assertEqual(
            detect_disconnected_visitor_rows([box("账号已失联", 138, 362)], [self.row(167), self.row(270, "expanded")]),
            [],
        )

    def test_unique_ordered_match_disambiguates_local_intersections(self):
        result = match_visitor_page_overlap([{"a", "b"}, {"b"}], [{"a"}, {"b"}])
        self.assertEqual(result, {"status": "matched", "matches": [0, 1], "missing": [], "ambiguous": {}})

    def test_missing_and_empty_identity(self):
        result = match_visitor_page_overlap([{"a"}, set(), {"c"}], [{"a"}, {"b"}])
        self.assertEqual(result["status"], "missing")
        self.assertEqual(result["missing"], [1, 2])
        self.assertIsNone(result["matches"])

    def test_duplicate_or_reversed_rows_are_order_conflicts(self):
        for previous, following in (([{"a"}, {"a"}], [{"a"}]), ([{"a"}, {"b"}], [{"b"}, {"a"}])):
            with self.subTest(previous=previous, following=following):
                result = match_visitor_page_overlap(previous, following)
                self.assertEqual(result["status"], "order_conflict")
                self.assertEqual(result["missing"], [])

    def test_ambiguous_complete_match_reports_viable_rows(self):
        result = match_visitor_page_overlap([{"a"}, {"b"}], [{"a"}, {"a"}, {"b"}, {"b"}])
        self.assertEqual(result["status"], "ambiguous")
        self.assertEqual(result["ambiguous"], {0: [0, 1], 1: [2, 3]})
        self.assertIsNone(result["matches"])

    def test_empty_previous_and_extra_next_rows(self):
        self.assertEqual(match_visitor_page_overlap([], [{"a"}])["matches"], [])
        self.assertEqual(match_visitor_page_overlap([{"a"}, {"b"}], [{"x"}, {"a"}, {"y"}, {"b"}])["matches"], [1, 3])


class TestVisitorGrid(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.collapsed = cv2.imread(str(TEMPLATE_DIR / "arrow_collapsed.png"), cv2.IMREAD_COLOR)
        cls.expanded = cv2.imread(str(TEMPLATE_DIR / "arrow_expanded.png"), cv2.IMREAD_COLOR)
        cls.exchange = cv2.imread(str(TEMPLATE_DIR / "exchange_icon.png"), cv2.IMREAD_COLOR)
        for name in ("collapsed", "expanded", "exchange"):
            if getattr(cls, name) is None:
                raise AssertionError(f"Missing image template: {name}")

    def setUp(self):
        self.frame = np.zeros((720, 1280, 3), dtype=np.uint8)

    def paste(self, image, x, y):
        height, width = image.shape[:2]
        self.frame[y : y + height, x : x + width] = image

    def test_disconnected_geometry_with_supplied_ocr_boxes(self):
        from types import SimpleNamespace

        for center in (167, 373, 476):
            self.paste(self.collapsed, 1180, center - self.collapsed.shape[0] // 2)
        rows = detect_visitor_rows(self.frame, self.collapsed, self.expanded)
        self.assertEqual([r["arrow_y"] for r in rows], [167, 373, 476])
        boxes = [
            SimpleNamespace(name="账号已失联", x=138, y=y, width=80, height=18, confidence=0.99) for y in (259, 568)
        ]
        disconnected = detect_disconnected_visitor_rows(boxes, rows)
        self.assertEqual(
            [(r["top"], r["bottom"], r["fully_visible"]) for r in disconnected], [(220, 316, True), (529, 625, False)]
        )
        self.assertEqual(unexplained_visitor_row_gaps(rows, disconnected), [])

    def test_single_collapsed_row_and_threshold(self):
        self.paste(self.collapsed, 1180, 200)
        rows = detect_visitor_rows(self.frame, self.collapsed, self.expanded)
        self.assertEqual(len(rows), 1)
        row = rows[0]
        self.assertEqual(row["state"], "collapsed")
        self.assertEqual(row["arrow_x"], 1180 + self.collapsed.shape[1] // 2)
        self.assertEqual(row["arrow_y"], 200 + self.collapsed.shape[0] // 2)
        self.assertEqual(row["top"], row["arrow_y"] - 50)
        self.assertEqual(row["bottom"], row["top"] + 96)
        self.assertTrue(row["fully_visible"])
        self.assertGreaterEqual(row["confidence"], 0.93)
        self.assertEqual(detect_visitor_rows(self.frame, self.collapsed, self.expanded, threshold=1.001), [])

    def test_expanded_and_collapsed_rows_sorted_and_edge_visibility(self):
        self.paste(self.expanded, 1180, 115)
        self.paste(self.collapsed, 1180, 300)
        rows = detect_visitor_rows(self.frame, self.collapsed, self.expanded)
        self.assertEqual([row["state"] for row in rows], ["expanded", "collapsed"])
        self.assertFalse(rows[0]["fully_visible"])
        self.assertTrue(rows[1]["fully_visible"])

    def test_work_rows_keep_lower_row_for_scroll_overlap(self):
        for y in (155, 258, 361, 464, 567):
            self.paste(self.collapsed, 1179, y)
        rows = detect_visitor_rows(self.frame, self.collapsed, self.expanded)
        self.assertEqual([row["arrow_y"] for row in safe_work_rows(rows, False)], [167, 270, 373])
        self.assertEqual([row["arrow_y"] for row in safe_work_rows(rows, True)], [167, 270, 373, 476])

    def test_card_boundaries_match_and_detect_missing_and_extra_arrows(self):
        for top in (120, 223, 326):
            self.frame[top : top + 96, 1210:1235] = 50
        rows = [
            TestVisitorCoverage.row(170),
            TestVisitorCoverage.row(376),
            TestVisitorCoverage.row(377),
            TestVisitorCoverage.row(500),
        ]
        result = check_visitor_card_boundaries(self.frame, rows)
        self.assertEqual([segment["kind"] for segment in result["segments"]], ["complete", "complete", "complete"])
        self.assertEqual(result["segments"][0], {"top": 120, "bottom": 216, "kind": "complete", "arrow_indices": [0]})
        self.assertEqual(
            result["mismatches"],
            [
                {"type": "card_arrow_count", "segment_index": 1, "arrow_indices": []},
                {"type": "card_arrow_count", "segment_index": 2, "arrow_indices": [1, 2]},
                {"type": "arrow_without_complete_card", "arrow_index": 3},
            ],
        )

    def test_card_boundaries_clipped_threshold_and_irregular(self):
        self.frame[102:150, 1210:1235] = 45
        self.frame[200:290, 1210:1235] = 45
        self.frame[320:418, 1210:1235] = 45
        self.frame[450:539, 1210:1235] = 45
        self.frame[600:622, 1210:1235] = 45
        self.frame[550:570, 1210:1235] = 44
        rows = [
            TestVisitorCoverage.row(120, fully_visible=False),
            TestVisitorCoverage.row(245),
            TestVisitorCoverage.row(370),
            TestVisitorCoverage.row(610, fully_visible=False),
        ]
        result = check_visitor_card_boundaries(self.frame, rows)
        self.assertEqual(
            [segment["kind"] for segment in result["segments"]],
            ["clipped", "complete", "complete", "irregular", "clipped"],
        )
        self.assertEqual(result["mismatches"], [{"type": "irregular_segment", "segment_index": 3}])
        self.assertIsNone(check_visitor_card_boundaries(None, rows))

    def test_card_boundary_uses_row_median_and_flags_visible_arrow_in_clipped(self):
        self.frame[102:180, 1210:1222] = 255
        self.assertEqual(check_visitor_card_boundaries(self.frame, [])["segments"], [])
        self.frame[102:180, 1222] = 255
        result = check_visitor_card_boundaries(self.frame, [TestVisitorCoverage.row(150)])
        self.assertEqual(result["segments"][0]["kind"], "clipped")
        self.assertEqual(result["mismatches"], [{"type": "arrow_without_complete_card", "arrow_index": 0}])

    def test_scrollbar_top_bottom_absent_and_short_noise(self):
        self.assertIsNone(visitor_scrollbar(self.frame))
        self.frame[100:107, 1251:1254] = 255
        self.assertIsNone(visitor_scrollbar(self.frame))
        self.frame[:] = 0
        self.frame[100:140, 1251:1254] = 255
        self.assertEqual(visitor_scrollbar(self.frame), {"top": 100, "bottom": 139, "at_top": True, "at_bottom": False})
        self.frame[:] = 0
        self.frame[580:622, 1251:1254] = 255
        self.assertEqual(visitor_scrollbar(self.frame), {"top": 580, "bottom": 621, "at_top": False, "at_bottom": True})

    def test_detail_boundary_with_next_row_and_clipped_detail(self):
        self.assertEqual(expanded_detail_bottom(self.frame, 200, next_top=300), 300)
        self.assertIsNone(expanded_detail_bottom(self.frame, 200, next_top=225))
        self.assertIsNone(expanded_detail_bottom(self.frame, 600, next_top=700))

    def test_last_detail_requires_visible_edge_and_bottom_scrollbar(self):
        self.frame[200:350, 47:65] = 80
        # The four-row median sees this edge one pixel before the transition.
        self.assertEqual(expanded_detail_bottom(self.frame, 200), 349)
        self.assertEqual(expanded_detail_bottom(self.frame, 200, scrollbar={"at_bottom": True}), 349)
        self.assertIsNone(expanded_detail_bottom(self.frame, 200, scrollbar={"at_bottom": False}))
        self.frame[350:622, 47:65] = 80
        self.assertIsNone(expanded_detail_bottom(self.frame, 200, scrollbar={"at_bottom": True}))

    def test_purple_exchange_icon_present_absent_and_outside_detail(self):
        self.paste(self.exchange, 112, 250)
        self.assertGreater(exchange_icon_score(self.frame, 200, 300, self.exchange), 0.99)
        self.assertLess(exchange_icon_score(self.frame, 300, 400, self.exchange), 0.93)
        self.frame[:] = 0
        self.assertLess(exchange_icon_score(self.frame, 200, 300, self.exchange), 0.93)
        self.assertIsNone(exchange_icon_score(self.frame, 200, 210, self.exchange))

    def test_same_icon_shape_in_another_color_is_not_valid(self):
        hsv = cv2.cvtColor(self.exchange, cv2.COLOR_BGR2HSV)
        colored = hsv[:, :, 1] > 60
        hsv[:, :, 0][colored] = 60
        nonpurple = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        self.paste(nonpurple, 112, 250)
        score = exchange_icon_score(self.frame, 200, 300, self.exchange)
        self.assertTrue(score is None or score < 0.93)

    def test_lower_purple_match_survives_higher_nonpurple_peak(self):
        hsv = cv2.cvtColor(self.exchange, cv2.COLOR_BGR2HSV)
        hsv[:, :, 0][hsv[:, :, 1] > 60] = 60
        nonpurple = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        rng = np.random.default_rng(9)
        noise = rng.normal(0, 85, self.exchange.shape)
        degraded = np.clip(self.exchange.astype(np.float32) + noise, 0, 255).astype(np.uint8)
        self.paste(nonpurple, 110, 230)
        self.paste(degraded, 110, 330)
        region = self.frame[200:400, 108:138]
        scores = cv2.matchTemplate(region, self.exchange, cv2.TM_CCOEFF_NORMED)
        _, peak, _, peak_location = cv2.minMaxLoc(scores)
        match = exchange_icon_match(self.frame, 200, 400, self.exchange)
        self.assertLess(200 + peak_location[1], 300)
        self.assertIsNotNone(match)
        self.assertGreaterEqual(match["score"], 0.65)
        self.assertLess(match["score"], peak)
        self.assertEqual((match["x"], match["y"]), (110, 330))
        self.assertEqual(exchange_icon_score(self.frame, 200, 400, self.exchange), match["score"])

    def test_icon_match_low_score_and_high_nonpurple_uncertainty(self):
        match = exchange_icon_match(self.frame, 200, 300, self.exchange)
        self.assertLess(match["score"], 0.65)
        self.assertGreaterEqual(match["x"], 108)
        self.assertGreaterEqual(match["y"], 200)
        hsv = cv2.cvtColor(self.exchange, cv2.COLOR_BGR2HSV)
        hsv[:, :, 0][hsv[:, :, 1] > 60] = 60
        nonpurple = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        self.paste(nonpurple, 110, 230)
        peak = cv2.minMaxLoc(cv2.matchTemplate(self.frame[200:300, 108:138], self.exchange, cv2.TM_CCOEFF_NORMED))[1]
        self.assertGreaterEqual(peak, 0.65)
        self.assertIsNone(exchange_icon_match(self.frame, 200, 300, self.exchange))
        self.assertIsNone(exchange_icon_score(self.frame, 200, 300, self.exchange))

    def test_invalid_frames_and_missing_templates(self):
        wrong_size = np.zeros((100, 100, 3), dtype=np.uint8)
        for frame in (None, wrong_size):
            with self.subTest(frame_is_none=frame is None):
                self.assertEqual(detect_visitor_rows(frame, self.collapsed, self.expanded), [])
                self.assertIsNone(visitor_scrollbar(frame))
                self.assertIsNone(expanded_detail_bottom(frame, 200))
                self.assertIsNone(exchange_icon_score(frame, 200, 300, self.exchange))
        self.assertEqual(detect_visitor_rows(self.frame, None, None), [])
        self.assertIsNone(exchange_icon_score(self.frame, 200, 300, None))


if __name__ == "__main__":
    unittest.main()

"""Synthetic checks for detecting exchange-list card edges."""

import unittest

import cv2
import numpy as np

from src.tasks.onetime.exchange_grid import detect_exchange_grid, scrollbar_at_bottom


def frame_with_cards(rows_by_column):
    frame = np.zeros((720, 1280, 3), dtype=np.uint8)
    for col, rows in enumerate(rows_by_column):
        x1, x2 = ((330, 636), (643, 949))[col]
        for y1, y2 in rows:
            cv2.rectangle(frame, (x1, y1), (x2 - 1, y2 - 1), (75, 75, 75), -1)
    return frame


class TestExchangeGrid(unittest.TestCase):
    def test_detects_two_columns_and_clipped_last_row(self):
        rows = [(210, 283), (290, 364), (371, 444), (451, 530)]
        cards = detect_exchange_grid(frame_with_cards((rows, rows)))
        self.assertEqual(len(cards), 8)
        self.assertEqual([c["column"] for c in cards].count(0), 4)
        self.assertEqual([c["column"] for c in cards].count(1), 4)
        self.assertLessEqual(abs(cards[0]["y1"] - 210), 2)

    def test_detects_scrolled_page_and_empty_cell(self):
        left = [(190, 270), (277, 350), (357, 431), (438, 511)]
        right = left[:3]
        cards = detect_exchange_grid(frame_with_cards((left, right)))
        self.assertEqual(len(cards), 7)
        self.assertEqual([c["column"] for c in cards].count(0), 4)
        self.assertEqual([c["column"] for c in cards].count(1), 3)
        self.assertLessEqual(abs(cards[-1]["y1"] - 438), 2)

    def test_detects_edges_with_different_card_colors(self):
        frame = np.zeros((720, 1280, 3), dtype=np.uint8)
        colors = [(60, 100, 170), (170, 80, 60), (70, 150, 80), (130, 100, 60)]
        for col, (x1, x2) in enumerate(((330, 636), (643, 949))):
            for i, (y1, y2) in enumerate(((210, 283), (290, 364), (371, 444), (451, 530))):
                cv2.rectangle(frame, (x1, y1), (x2 - 1, y2 - 1), colors[(i + col) % len(colors)], -1)
        self.assertEqual(len(detect_exchange_grid(frame)), 8)

    def test_detects_a_single_left_column_card(self):
        cards = detect_exchange_grid(frame_with_cards(([(210, 283)], [])))
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["column"], 0)

    def test_rejects_non_list_and_wrong_aspect_ratio(self):
        self.assertEqual(detect_exchange_grid(np.zeros((720, 1280, 3), dtype=np.uint8)), [])
        self.assertEqual(detect_exchange_grid(np.zeros((500, 500, 3), dtype=np.uint8)), [])

    def test_scrollbar_top_bottom_and_absent(self):
        top = np.zeros((720, 1280, 3), dtype=np.uint8)
        bottom = top.copy()
        top[211:355, 953:956] = 220
        bottom[373:516, 953:956] = 220
        self.assertIs(scrollbar_at_bottom(top), False)
        self.assertIs(scrollbar_at_bottom(bottom), True)
        self.assertIsNone(scrollbar_at_bottom(np.zeros_like(top)))


if __name__ == "__main__":
    unittest.main()

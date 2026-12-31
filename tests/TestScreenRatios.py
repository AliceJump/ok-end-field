import unittest
from fractions import Fraction as Frac
from types import SimpleNamespace
from unittest.mock import Mock

from src.core.BaseEfTask import BaseEfTask


class TestScreenRatios(unittest.TestCase):
    def setUp(self):
        self.task = object.__new__(BaseEfTask)
        self.task._executor = SimpleNamespace(
            method=SimpleNamespace(width=1280, height=720), device_manager=SimpleNamespace(supported_ratio=16 / 9)
        )
        self.task.click = Mock()

    def test_fraction_round_trips_each_axis_at_720p(self):
        for x in range(1280):
            y = x % 720
            rx, ry = Frac(x, 1280), Frac(y, 720)
            self.task.click_relative(rx, ry)
            self.assertEqual(self.task.click.call_args.args[:2], (x, y))
            box = self.task.box_of_screen(rx, ry, Frac(x + 1, 1280), Frac(y + 1, 720))
            self.assertEqual((box.x, box.y, box.width, box.height), (x, y, 1, 1))

    def test_float_calls_keep_three_decimal_rounding(self):
        self.task.click_relative(86 / 1280, 607 / 720)
        self.assertEqual(self.task.click.call_args.args[:2], (85, 606))
        box = self.task.box_of_screen(1150 / 1280, 138 / 720, width=86 / 1280, height=46 / 720)
        self.assertEqual((box.x, box.y, box.width, box.height), (1149, 138, 86, 46))

    def test_fraction_and_float_can_be_mixed(self):
        self.task.click_relative(Frac(86, 1280), 607 / 720)
        self.assertEqual(self.task.click.call_args.args[:2], (86, 606))

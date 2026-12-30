import unittest
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import Mock, patch

import cv2
import numpy as np
from ok.feature.Box import Box
from ok.feature.Feature import Feature
from ok.feature.FeatureSet import FeatureSet
from ok.task.task import FindFeature

from src.core.base_mixin.runtime_mixin import RuntimeMixin, feature_values
from src.image.image_feature import image_specs, install_image_features, load_image


class Task(RuntimeMixin, FindFeature):
    def __init__(self, frame):
        self._executor = SimpleNamespace(
            frame=frame,
            feature_set=FeatureSet(False, None, 0, 0),
            method=SimpleNamespace(width=frame.shape[1], height=frame.shape[0]),
        )


class TestImageFeature(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.addClassCleanup(setattr, FeatureSet, "process_data", FeatureSet.process_data)
        cls.addClassCleanup(setattr, FeatureSet, "_prepare_match", FeatureSet._prepare_match)
        install_image_features()

    def test_registered_images(self):
        task = Task(np.zeros((720, 1280, 3), np.uint8))
        self.assertIn("wiki_back_button", image_specs())
        for name, spec in image_specs().items():
            with self.subTest(name=name):
                self.assertNotIn(name, feature_values)
                self.assertTrue(task.feature_exists(name))
                image = task.get_feature_by_name(name)
                self.assertIsInstance(image, Feature)
                self.assertIs(task.get_feature_by_name(name), image)
                self.assertEqual(task.get_box_by_name(name).width, spec.roi[2])
                self.assertEqual(image.search_box.name, name)

    def test_reload_after_resize(self):
        fs = FeatureSet(False, None, 0, 0)
        self.assertTrue(fs.process_data())
        self.assertEqual(fs.box_dict["wiki_exit_button"].width, 116)
        self.assertEqual(fs.get_box_for_size(1920, 1080, "wiki_exit_button").width, 174)
        self.assertEqual(fs.get_box_for_size(1280, 720, "wiki_exit_button").width, 116)

    def test_named_search_and_explicit_box(self):
        frame = np.zeros((720, 1280, 3), np.uint8)
        task = Task(frame)
        image = load_image(image_specs()["wiki_exit_button"], 1280, 720)
        frame[10 : 10 + image.height, 10 : 10 + image.width] = image.mat
        self.assertIsNone(task.find_one("wiki_exit_button"))
        self.assertEqual(task.find_one("wiki_exit_button", box=Box(0, 0, 100, 100)).x, 10)
        frame[10 : 10 + image.height, 1210 : 1210 + image.width] = image.mat
        task.wait_until = lambda fn, **kwargs: fn()
        task.click_box = Mock()
        self.assertTrue(task.wait_click_feature("wiki_exit_button"))
        self.assertEqual(task.click_box.call_args.args[0].x, 1210)

    def test_mixed_batch_with_mask_and_scaled_roi(self):
        frame = np.zeros((1080, 1920, 3), np.uint8)
        task = Task(frame)
        icon = load_image(image_specs()["wiki_world_menu"], 1920, 1080)
        self.assertEqual(icon.search_box.x, 1620)
        self.assertEqual(icon.mask.shape, icon.mat.shape[:2])
        target = frame[20 : 20 + icon.height, 1800 : 1800 + icon.width]
        target[:] = icon.mat
        target[icon.mask == 0] = (255, 0, 255)
        self.assertIsNone(task.find_one("wiki_world_menu", threshold=0.99, mask_function=lambda _: None))
        self.assertIsNotNone(task.find_one("wiki_world_menu", threshold=0.99))
        fs = task.executor.feature_set
        fs.check_size(frame)
        other = np.random.default_rng(1).integers(0, 255, (20, 20, 3), dtype=np.uint8)
        frame[500:520, 100:120] = other
        fs.feature_dict["assist_friend"] = Feature(other, 100, 500)
        hits = task.find_feature(["assist_friend", "wiki_world_menu"])
        self.assertEqual([b.name for b in hits], ["wiki_world_menu", "assist_friend"])
        self.assertEqual(hits[0].x, 1800)

    def test_bottom_edge_rounding_preserves_template_height(self):
        spec = replace(image_specs()["wiki_exit_button"], roi=(0, 120, 80, 600))
        pixels = np.random.default_rng(1).integers(0, 255, (600, 80, 3), dtype=np.uint8)
        with patch("src.image.image_feature.cv2.imdecode", return_value=pixels):
            image = load_image(spec, 1680, 945)
        box = image.search_box
        self.assertEqual(box.height, image.height)
        self.assertEqual(box.y + box.height, 945)

    def test_real_template_upscale(self):
        image = load_image(image_specs()["wiki_next_page"], 1280, 720)
        frame = np.zeros((720, 1280, 3), np.uint8)
        frame[676 : 676 + image.height, 758 : 758 + image.width] = image.mat
        scaled = cv2.resize(frame, (1920, 1080))
        self.assertIsNotNone(Task(scaled).find_one("wiki_next_page"))

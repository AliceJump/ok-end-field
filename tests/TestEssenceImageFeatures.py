import json
import unittest
from pathlib import Path

import cv2
import numpy as np
from ok.feature.FeatureSet import FeatureSet, crop_filename

from src.config import config
from src.data.FeatureList import FeatureList
from src.image.contact_portrait import contact_portraits

ROOT = Path(__file__).resolve().parents[1]


class TestEssenceImageFeatures(unittest.TestCase):
    def test_split_templates_cover_feature_list(self):
        settings = config["template_matching"]
        folder = ROOT / settings["template_folder"]
        features = FeatureSet(False, None, **settings)
        self.assertTrue(features.process_data())
        self.assertCountEqual(features.feature_dict.keys(), [label.value for label in FeatureList])
        self.assertEqual(len(list(folder.glob("*.png"))), len(FeatureList))
        self.assertFalse((folder.parent / "coco_annotations.json").exists())

    def test_export_matches_source_annotations(self):
        source = ROOT / "ok_templates"
        data = json.loads((source / "coco_annotations.json").read_text(encoding="utf-8"))
        images = {image["id"]: image for image in data["images"]}
        names = {category["id"]: category["name"] for category in data["categories"]}
        folder = ROOT / config["template_matching"]["template_folder"]
        expected = []
        annotations = {}
        for annotation in data["annotations"]:
            annotations.setdefault(annotation["image_id"], []).append(annotation)
        for image_id, boxes in annotations.items():
            image = images[image_id]
            frame = cv2.imdecode(np.fromfile(source / image["file_name"], np.uint8), cv2.IMREAD_COLOR)
            height, width = frame.shape[:2]
            self.assertEqual((width, height), (image["width"], image["height"]), image["file_name"])
            for annotation in boxes:
                name = names[annotation["category_id"]]
                x, y, w, h = annotation["bbox"]
                filename = crop_filename(name, width, height, round(x), round(y))
                expected.append(filename)
                crop = frame[round(y) : round(y + h), round(x) : round(x + w)]
                if name.startswith("box_"):
                    crop = np.full_like(crop, 255)
                exported = cv2.imdecode(np.fromfile(folder / filename, np.uint8), cv2.IMREAD_COLOR)
                np.testing.assert_array_equal(exported, crop, err_msg=filename)
        self.assertCountEqual(expected, [path.name for path in folder.glob("*.png")])

    def test_contact_portraits_match_liaison_cards(self):
        for filename, name, center_x in (
            ("Windows Graphics Capture_1920x1080_1770919195152.9165_original.png", "xaihi", 900),
            ("contact_mimino_kay_purrchena.png", "kay", 1193),
            ("contact_mimino_kay_purrchena.png", "purrchena", 1306),
        ):
            with self.subTest(name=name):
                frame = cv2.imdecode(np.fromfile(ROOT / "ok_templates" / filename, np.uint8), cv2.IMREAD_COLOR)
                matches = []
                for template in contact_portraits(name, frame.shape[0]):
                    scores = cv2.matchTemplate(frame, template, cv2.TM_CCOEFF_NORMED)
                    _, score, _, (x, _) = cv2.minMaxLoc(scores)
                    matches.append((score, x + template.shape[1] / 2))
                best, center = max(matches)
                self.assertGreater(best, 0.8)
                self.assertAlmostEqual(center, center_x, delta=40)

    def test_release_excludes_template_sources(self):
        entries = (ROOT / "deploy.txt").read_text(encoding="utf-8").splitlines()
        paths = {Path(line.strip()) for line in entries if line.strip() and not line.lstrip().startswith("#")}
        self.assertIn(Path("assets"), paths)
        self.assertNotIn(Path("."), paths)
        self.assertFalse(any(path.is_relative_to("ok_templates") for path in paths))

    def test_essence_features_match_at_exported_positions(self):
        settings = config["template_matching"]
        folder = ROOT / settings["template_folder"]
        features = FeatureSet(False, None, **settings)
        gold = [label.value for label in FeatureList if label.value.startswith("essence_quality_gold")]
        self.assertTrue(gold)
        for name in ["essence_ui_marker", "essence_locked", "essence_unlocked", *gold]:
            with self.subTest(name=name):
                (path,) = folder.glob(f"{name}_[0-9]*x[0-9]*_*.png")
                _, size, left, top = path.stem.rsplit("_", 3)
                width, height = map(int, size.split("x"))
                x, y = int(left), int(top)
                crop = cv2.imdecode(np.fromfile(path, np.uint8), cv2.IMREAD_COLOR)
                frame = np.zeros((height, width, 3), np.uint8)
                frame[y : y + crop.shape[0], x : x + crop.shape[1]] = crop
                hits = features.find_one_feature(frame, name, threshold=0.75)
                self.assertTrue(hits)
                hit = max(hits, key=lambda box: box.confidence)
                self.assertEqual((hit.x, hit.y), (x, y))

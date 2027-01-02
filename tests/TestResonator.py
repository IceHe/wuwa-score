import unittest
from unittest.mock import Mock, patch

import cv2
import numpy as np
from PIL import Image

from wuwa_score.ocr import EchoReader
from wuwa_score.recognition import Echo, TextBox
from wuwa_score.resonator import ResonatorTracker, portrait_fingerprints, selected_portrait


def labels(*texts):
    return [TextBox(text, .8, .91, .94, .012) for text in texts]


def overview(selected):
    pixels = np.zeros((768, 1366, 3), np.uint8)
    textures = {role: texture for role, texture, _ in portrait_fingerprints()}
    x = 1292
    for y, role in ((435, "1511"), (528, "1308")):
        cv2.circle(pixels, (x, y), 30, (180, 180, 180), 2)
        cv2.circle(pixels, (x, y), 26, (128, 128, 128), -1)
        texture = np.clip(128 + textures[role] * 3, 0, 255).astype(np.uint8)
        pixels[y - 18:y + 18, x - 18:x + 18] = texture[:, :, None]
        if role == selected:
            for start, end in ((126, 166), (304, 345)):
                cv2.ellipse(pixels, (x, y), (39, 39), 0, start, end, (220, 175, 75), 2)
    return Image.fromarray(pixels)


class TestResonator(unittest.TestCase):
    def setUp(self):
        with patch("wuwa_score.ocr.DetailOcr"):
            self.reader = EchoReader()
        self.blank = Image.new("RGB", (1366, 768))
        self.header = {"声骸"}
        self.badge = labels("卸下")
        self.reader._left_header = Mock(side_effect=lambda *_: self.header)
        self.reader._read_boxes = Mock(side_effect=lambda key, *_args, **_kw: (
            self.badge if key == "equipped" else labels("替换", "声骸推荐")
        ))
        self.reader._read_panel = Mock(side_effect=lambda *_args, tuning, **_kw: None if tuning else Echo(3, (), ()))

    def select(self, role):
        self.header = {"声骸"}
        self.assertIsNone(self.reader.read(overview(role)))
        self.assertTrue(self.reader.roster_seen)
        self.header = set()

    def test_character_switch_requires_two_observations(self):
        self.select("1308")
        self.select("1308")
        self.assertEqual("丽贝卡", self.reader.read(self.blank).automatic_template)

        self.select("1511")
        self.assertEqual("丽贝卡", self.reader.read(self.blank).automatic_template)
        self.select("1511")
        self.select("1511")
        self.assertEqual("露西", self.reader.read(self.blank).automatic_template)

    def test_selected_role_survives_replacement_and_other_wearers_until_backpack(self):
        self.header = {"属性"}
        for _ in range(2):
            self.assertIsNone(self.reader.read(overview("1308")))
        self.header = {"替换声骸"}
        self.badge = labels("露西装配中")
        echo = self.reader.read(self.blank)
        self.assertEqual("露西", echo.equipped_template)
        self.assertEqual("丽贝卡", echo.automatic_template)
        self.reader.reset_layouts()
        self.badge = []
        self.assertEqual("丽贝卡", self.reader.read(self.blank).automatic_template)

        self.header = {"背包"}
        for name in ("露西", "锁暝", "弗洛洛"):
            self.badge = labels(name + "装配中")
            self.assertEqual(name, self.reader.read(self.blank).automatic_template)
        self.badge = []
        self.assertIsNone(self.reader.read(self.blank).automatic_template)

    def test_first_wearer_fills_missed_overview_until_portrait_confirmed(self):
        self.header = {"COST", "12/12"}
        self.badge = []
        self.assertIsNone(self.reader.read(self.blank).automatic_template)
        self.badge = labels("锁暝装配中")
        self.assertEqual("锁暝", self.reader.read(self.blank).automatic_template)
        self.header = {"COST", "13/12"}
        for badge in ([], labels("弗洛洛装配中")):
            self.badge = badge
            self.assertEqual("锁暝", self.reader.read(self.blank).automatic_template)
        self.select("1511")
        self.select("1511")
        self.assertEqual("露西", self.reader.read(self.blank).automatic_template)

    def test_slot_context_survives_a_short_transition_into_tuning(self):
        self.select("1308")
        self.select("1308")
        self.reader.read(self.blank)
        self.reader._read_panel.side_effect = None
        self.reader._read_panel.return_value = None
        for _ in range(5):
            self.assertIsNone(self.reader.read(self.blank))
        self.reader._read_panel.return_value = Echo(3, (), ())
        self.assertEqual("丽贝卡", self.reader.read(self.blank).automatic_template)

    def test_rover_portrait_groups_forms_and_keeps_priority_over_wearer(self):
        from wuwa_score.resonator import _icons
        for gender, roles in (("男漂", ("1605", "1406", "1309", "1501")),
                              ("女漂", ("1604", "1408", "1310", "1502"))):
            self.reader.reset_resonator()
            self.header = {"属性"}
            with patch("wuwa_score.resonator._portrait_scores",
                       return_value=[(.8, role) for role in roles] + [(.3, "1511")]):
                for _ in range(2):
                    self.reader.read(overview("1308"))
            self.header = {"替换声骸"}
            self.badge = labels("露西装配中")
            previous = None
            for icon, name in zip(_icons()["recommendation"], ("暗主", "风主", "雷主", "光主")):
                frame = Image.new("RGB", (1600, 900))
                frame.paste(Image.fromarray(icon), (878, 39))
                if previous:
                    self.assertEqual(previous, self.reader.read(frame).automatic_template)
                    self.assertTrue(self.reader.resonator.pending_role)
                previous = f"{name}（{gender}）"
                self.assertEqual(previous, self.reader.read(frame).automatic_template)
                self.assertIsNone(self.reader.resonator.pending_role)

    def test_backpack_uses_card_attribute_and_does_not_lock_rover(self):
        from wuwa_score.resonator import _icons
        self.header = {"背包"}
        self.badge = labels("自定义名字装配中")
        with patch("wuwa_score.ocr._selected_card", return_value=(112.5, 48)), patch(
                "wuwa_score.resonator._small_rover", return_value="女漂"):
            for icon, name in zip(_icons()["attribute"], ("暗主", "风主", "雷主", "光主")):
                frame = Image.new("RGB", (1600, 900))
                frame.paste(Image.fromarray(icon), (182, 166))
                frame.paste(Image.fromarray(_icons()["recommendation"][0]), (878, 39))
                self.assertEqual(f"{name}（女漂）", self.reader.read(frame).automatic_template)
        self.badge = labels("露西装配中")
        self.assertEqual("露西", self.reader.read(self.blank).automatic_template)

    def test_head_cannot_confirm_a_portrait_from_a_blank_model_area(self):
        frame = overview("1308")
        tracker = ResonatorTracker()
        portrait = selected_portrait(frame)
        for _ in range(3):
            tracker.observe(frame, portrait)
        self.assertEqual("1308", tracker.confirmed)
        with patch("wuwa_score.resonator._portrait_scores", return_value=[(.52, "1308"), (.40, "1511")]):
            tracker.observe(frame, portrait)
        self.assertIsNone(tracker.confirmed)

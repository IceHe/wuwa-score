from dataclasses import replace
from queue import SimpleQueue
import unittest
from unittest.mock import Mock, patch

import numpy as np

from PIL import Image, ImageDraw

from wuwa_score import layout
from wuwa_score.capture import GameWindow
from wuwa_score.recognition import Echo, StatAnchor, StatRow
from wuwa_score.review import CHECKING, UNCERTAIN, Review, Votes, provisional, valid_row
from wuwa_score.scanner import scan_live


def example():
    return Echo(3, (StatRow("攻击%", 30, "30.0%"), StatRow("攻击", 100, "100")),
                (StatRow("暴击", 8.1, "8.1%"),),
                anchors=tuple(StatAnchor(.8, y, .85, .96) for y in (.23, .265, .30)),
                stat_end=.35, confidences=(.98, .99, .71))


def frame(value=0):
    image = Image.new("RGB", (1600, 900))
    ImageDraw.Draw(image).rectangle((1480, 265, 1495, 275), fill=(value,)*3)
    return image


class TestReview(unittest.TestCase):
    def test_grouped_votes_reject_cached_or_correlated_majority(self):
        votes = Votes()
        first = example().sub_rows[0]
        other = StatRow("暴击", 8.7, "8.7%")
        votes.add(0, "panel", first, .76)
        votes.add(0, "original", other, .99)
        for _ in range(20):
            votes.add(0, "panel", first, .99)
        self.assertIsNone(votes.winner())
        votes.add(0, "contrast", first, .96)
        self.assertIsNone(votes.winner())
        votes.add(1, "original", other, .98)
        self.assertEqual(votes.winner(), other)

    def test_inline_low_confidence_and_same_image_conflicts(self):
        panel = example()
        inline = replace(panel, anchors=panel.anchors[:2] + (replace(panel.anchors[2], label_right=None),))
        image = frame()
        model = Mock()
        model.text_recognizer.return_value = [("暴击8.1%", .99)]
        self.assertFalse(Review(provisional(inline), image).step(image, model).review)
        clash = replace(panel, confidences=(1.,)*3, conflicts=((2, StatRow("暴击", 8.7, "8.7%"), .99),))
        review = Review(provisional(clash), image)
        model.text_recognizer.return_value = [("暴击", .99), ("8.1%", .99)]
        self.assertEqual(review.step(image, model).review, CHECKING)
        self.assertEqual(review.step(image, model).review, UNCERTAIN)

    def test_low_confidence_is_corrected_from_independent_pixels(self):
        pending = provisional(example())
        self.assertEqual(pending.review, CHECKING)
        review = Review(pending, frame())
        model = Mock()
        model.text_recognizer.return_value = [("暴击", .98), ("8.7%", .98)]
        self.assertEqual(review.step(frame(), model).review, CHECKING)
        final = review.step(frame(30), model)
        self.assertEqual(final.review, "")
        self.assertEqual(final.sub_rows[0].value, 8.7)

    def test_invalid_reread_is_never_snapped_or_promoted(self):
        image = frame()
        review = Review(provisional(example()), image)
        model = Mock()
        model.text_recognizer.return_value = [("暴击", .99), ("8.4%", .99)]
        review.step(image, model)
        self.assertEqual(review.step(image, model).review, UNCERTAIN)
        self.assertFalse(valid_row(3, 0, StatRow("攻击%", 90, "90%")))

    def test_left_and_right_resolve_independently(self):
        image = frame()
        echo = replace(example(), confidences=(1.,)*3, comparison_left=example())
        pending = provisional(echo)
        self.assertEqual(pending.review, "")
        self.assertEqual(pending.comparison_left.review, CHECKING)
        model = Mock()
        model.text_recognizer.return_value = [("暴击", .99), ("8.1%", .99)]
        result = Review(pending, image).step(image, model)
        self.assertEqual(result.comparison_left.review, "")

    def test_scanner_publishes_same_value_again_on_confirmation(self):
        frames = [frame()] * 6
        queue = SimpleQueue()
        game = GameWindow(1, (0, 0, 1600, 900))
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.return_value = example()
        reader.model.text_recognizer.return_value = [("暴击", .99), ("8.1%", .99)]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(queue, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(), game))
        events = [queue.get_nowait() for _ in range(queue.qsize())]
        self.assertEqual([e.echo.review for e in events if e.echo], [CHECKING, ""])
        self.assertEqual([e.sequence for e in events], [1, 2, 3])
        reader.read.assert_called_once()

    def test_scanner_discards_verification_after_switch(self):
        game = GameWindow(1, (0, 0, 1600, 900))
        frames = [frame()] * 4 + [frame(255)]
        queue = SimpleQueue()
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.return_value = example()
        reader.model.text_recognizer.return_value = [("暴击", .99), ("8.1%", .99)]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(queue, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), game))
        events = [queue.get_nowait() for _ in range(queue.qsize())]
        self.assertEqual([e.echo.review for e in events if e.echo], [CHECKING])
        self.assertTrue(events[-1].clear)

    def test_keeps_recognized_left_when_first_right_read_fails(self):
        reader = Mock(equipped_names=(), panel_seen=True, visible_left=replace(example(), confidences=(1.,)*3))
        reader.read.return_value = None
        game = GameWindow(1, (0, 0, 1600, 900))
        frames = [frame()] * 3
        queue = SimpleQueue()
        with (patch("wuwa_score.ocr.EchoReader", return_value=reader),
              patch("wuwa_score.ocr.comparison_icons_visible", return_value=True)):
            scan_live(queue, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(), game))
        queue.get_nowait()
        result = queue.get_nowait()
        self.assertEqual(result.left_only, reader.visible_left)
        self.assertIsNone(result.echo)

    def test_cell_cache_deduplicates_only_reliable_pixels_and_bounds_memory(self):
        model = Mock()
        model.text_recognizer.side_effect = lambda cells: [("8.1%", .98) for _ in cells]
        cache = layout.CellCache(model)
        cell = np.zeros((8, 8, 3), dtype=np.uint8)
        self.assertEqual(cache.text_recognizer([cell, cell]), [("8.1%", .98)] * 2)
        self.assertEqual(len(model.text_recognizer.call_args.args[0]), 1)
        cache.text_recognizer([cell])
        model.text_recognizer.assert_called_once()
        for i in range(1, 140):
            cache.text_recognizer([cell+i])
        self.assertEqual(len(cache.results), 128)
        model.text_recognizer.side_effect = lambda cells: [("8.7%", .7)]
        cache.text_recognizer([cell])
        cache.text_recognizer([cell])
        self.assertEqual(model.text_recognizer.call_count, 142)

    def test_grid_validates_cost_heading_and_count(self):
        from scripts.benchmark_ocr import synthetic
        image, _ = synthetic(0)
        model = Mock()
        words = ["攻击", "30.0%", "攻击", "100", "暴击", "6.3%", "暴击伤害", "15.0%",
                 "重击伤害加成", "7.1%", "声骸技能", "COST 3"]
        model.text_recognizer.return_value = [(w, .99) for w in words]
        self.assertEqual(layout.read_grid(image, model).cost, 3)
        for index, word in ((-1, "COST 1"), (-2, "攻击"), (5, "8.4%")):
            invalid = list(words)
            invalid[index] = word
            model.text_recognizer.return_value = [(w, .99) for w in invalid]
            self.assertIsNone(layout.read_grid(image, model))
        model.text_recognizer.return_value = []
        self.assertIsNone(layout.read_grid(image, model))

    def test_layout_recognizes_changed_digits_and_rejects_new_rows(self):
        echo = replace(example(), confidences=(1.,)*3)
        saved = layout.remember(frame(), echo, 1040, 1600)
        model = Mock()
        model.text_recognizer.return_value = [("8.7%", .99)]
        self.assertEqual(layout.reuse(frame(220), saved, 1040, 1600, model).sub_rows[0].value, 8.7)
        self.assertEqual(len(model.text_recognizer.call_args.args[0]), 1)
        model.text_recognizer.return_value = [("8.4%", .99)]
        self.assertIsNone(layout.reuse(frame(220), saved, 1040, 1600, model))
        for point in ((1300, 270), (1300, 301), (1500, 310), (1400, 152)):
            changed = frame()
            changed.putpixel(point, (255,)*3)
            self.assertIsNone(layout.reuse(changed, saved, 1040, 1600, model))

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

    def test_manual_rescan_reads_same_panel_again(self):
        from threading import Event
        request = Event()
        frames = [frame()] * 14
        queue = SimpleQueue()
        game = GameWindow(1, (0, 0, 1600, 900))
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.return_value = replace(example(), confidences=(1.,)*3)

        def capture():
            if len(frames) == 7:
                request.set()
            return (frames.pop(), game) if frames else None

        with patch("wuwa_score.ocr.EchoReader", return_value=reader):
            scan_live(queue, Mock(is_set=lambda: not frames), capture=capture, rescan=request)
        self.assertEqual(reader.read.call_count, 2)
        self.assertIsNone(reader.read.call_args.kwargs["reference"])

    def test_full_read_after_failed_crops_requires_matching_values(self):
        panel = example()
        confirmed = replace(panel, confidences=(1.,)*3)
        changed = replace(confirmed, sub_rows=(StatRow("暴击", 8.7, "8.7%"),))
        for fresh, expected in ((confirmed, ""), (changed, UNCERTAIN), (panel, UNCERTAIN)):
            with self.subTest(fresh=fresh):
                frames = [frame()] * 18
                queue = SimpleQueue()
                game = GameWindow(1, (0, 0, 1600, 900))
                reader = Mock(equipped_names=(), panel_seen=True)
                reader.read.side_effect = [panel, fresh]
                reader.model.text_recognizer.return_value = []
                with patch("wuwa_score.ocr.EchoReader", return_value=reader), patch(
                        "wuwa_score.scanner.time.monotonic", side_effect=lambda: 20 - len(frames)):
                    scan_live(queue, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(), game))
                events = [queue.get_nowait() for _ in range(queue.qsize())]
                self.assertEqual([e.echo.review for e in events if e.echo][-1], expected)
                self.assertEqual(reader.read.call_count, 2)

    def test_retry_uncertain_on_stable_panel(self):
        frames = [frame()] * 14
        queue = SimpleQueue()
        game = GameWindow(1, (0, 0, 1600, 900))
        reader = Mock(equipped_names=(), panel_seen=True)
        reader.read.return_value = example()
        reader.model.text_recognizer.side_effect = [[], [], [("暴击", .99), ("8.1%", .99)]]
        with patch("wuwa_score.ocr.EchoReader", return_value=reader), patch(
                "wuwa_score.scanner.time.monotonic", side_effect=lambda: 20 - len(frames)):
            scan_live(queue, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(), game))
        events = [queue.get_nowait() for _ in range(queue.qsize())]
        states = [event.echo.review for event in events if event.echo]
        self.assertIn(UNCERTAIN, states)
        self.assertEqual(states[-1], "")
        reader.read.assert_called_once()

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

    def test_detector_is_lazy_and_only_successful_initialization_is_cached(self):
        from wuwa_score.predictors import DetailOcr
        model = DetailOcr.__new__(DetailOcr)
        model.recognizer_type = Mock()
        model.detector_type = Mock(side_effect=[RuntimeError("failed"), object()])
        params = Mock(drop_score=.5)
        model._initialize_models(params)
        model.recognizer_type.assert_called_once_with(params)
        model.detector_type.assert_not_called()
        with self.assertRaises(RuntimeError):
            _ = model.text_detector
        self.assertIs(model.text_detector, model.text_detector)
        self.assertEqual(model.detector_type.call_count, 2)

    def test_detected_text_cache_does_not_replace_the_original_recognizer(self):
        from wuwa_score.predictors import DetailOcr, ONNXPaddleOcr
        model = DetailOcr.__new__(DetailOcr)
        model.text_detector = Mock()
        raw = model.text_recognizer = Mock(return_value=[("150", .99)])
        cache = layout.CellCache(model)
        crop = np.ones((24, 70, 3), np.uint8)

        def detect(view, image, cls):
            self.assertIs(view.text_detector, model.text_detector)
            return view.text_recognizer([image])

        with patch.object(ONNXPaddleOcr, "__call__", detect):
            model.detect_panel(crop, cache)
            model.detect_panel(crop, cache)
            raw.assert_called_once()
            model.detect_panel(crop + 1, cache)
            self.assertEqual(raw.call_count, 2)
            self.assertIs(model.text_recognizer, raw)
            large = np.ones((256, 256, 3), np.uint8)
            model.detect_panel(large, cache)
            model.detect_panel(large, cache)
            self.assertEqual(raw.call_count, 4)

    def test_grid_cache_ignores_only_bounded_dark_motion_against_original(self):
        model = Mock()
        model.text_recognizer.side_effect = lambda cells: [("8.1%", .99) for _ in cells]
        cache = layout.CellCache(model)
        original = np.full((14, 32, 3), 22, np.uint8)
        original[3:10, 12] = 205
        cache.grid_recognizer([original])
        np.testing.assert_array_equal(model.text_recognizer.call_args.args[0][0], original)
        moving = original.copy()
        moving[0] += 12
        self.assertEqual(cache.grid_recognizer([moving]), [("8.1%", .99)])
        self.assertEqual(model.text_recognizer.call_count, 1)
        moving[0] += 12
        cache.grid_recognizer([moving])
        self.assertEqual(model.text_recognizer.call_count, 2)
        changed = moving.copy()
        changed[4, 12, 0] -= 1
        cache.grid_recognizer([changed])
        self.assertEqual(model.text_recognizer.call_count, 3)
        model.text_recognizer.side_effect = lambda cells: [("8.7%", .95) for _ in cells]
        changed[5, 12] = 210
        cache.grid_recognizer([changed])
        cache.grid_recognizer([changed + 0])  # Exact pixel reuse remains available.
        changed = changed.copy()
        changed[0] += 2
        cache.grid_recognizer([changed])
        self.assertEqual(model.text_recognizer.call_count, 5)
        cache.clear()
        self.assertFalse(cache.grid)
        self.assertFalse(cache.results)

    def test_equipped_shortcut_requires_strong_badge_and_matching_button(self):
        image = frame()
        draw = ImageDraw.Draw(image)
        draw.rectangle((1289, 787, 1373, 799), fill="white")
        draw.rectangle((1295, 815, 1349, 845), fill="white")
        model = Mock()
        model.text_recognizer.return_value = [("千咲装配中", .99), ("卸下", .99)]
        self.assertEqual([box.text for box in layout.equipped_badge(image, model)], ["千咲装配中", "卸下"])
        for name, action, confidence in (("千咲装配中", "装备", .99), ("千咲", "卸下", .99),
                                         ("千咲装配中", "卸下", .7)):
            model.text_recognizer.return_value = [(name, confidence), (action, .99)]
            self.assertIsNone(layout.equipped_badge(image, model))

    def test_grid_separates_title_stat_icons_and_shortcut_from_cost(self):
        image = frame()
        draw = ImageDraw.Draw(image)
        for box in [(1256, 128, 1343, 145), (1260, 163, 1323, 174), (1426, 160, 1443, 178),
                    (1256, 288, 1323, 303)]:
            draw.rectangle(box, outline="white", width=3)
        for y in (208, 238):
            for x, right in [(1263, 1278), (1287, 1320), (1495, 1535)]:
                draw.rectangle((x, y-7, right, y+7), outline="white", width=2)
        model = Mock()
        model.text_recognizer.return_value = [(text, .99) for text in
                                              ("暴击伤害", "44.0%", "攻击", "150", "声骸技能", "COST 4")]
        echo = layout.read_grid(image, model)
        self.assertEqual(echo.cost, 4)
        self.assertAlmostEqual(echo.title.x * image.width, 1256)
        self.assertGreater(echo.anchors[0].left * image.width, 1280)
        cells = model.text_recognizer.call_args.args[0]
        self.assertLess(cells[-1].shape[1], 80)
        self.assertLess(cells[0].shape[1], 45)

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

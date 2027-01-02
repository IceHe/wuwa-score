from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from wuwa_score.ocr import EchoReader, comparison_icons_visible, echo_panel_changed, echo_panel_signature
from wuwa_score.overlay import ScoreOverlay
from wuwa_score.recognition import TextBox, find_echo
from wuwa_score.scanner import _echo_values
from wuwa_score.scoring import calculate_echo_score, default_template


def panel(rows):
    boxes = [TextBox("COST3", .08, .17, .24, .02), TextBox("声骸技能", .07, .35, .31, .02)]
    for index, (name, value) in enumerate([("冷凝伤害加成", "30.0%"), ("攻击", "100"), *rows]):
        y = .22 + index * .033
        boxes.extend([TextBox(name, .1, y, .5, .02), TextBox(value, .76, y, .92, .02)])
    return boxes


class TestComparison(unittest.TestCase):
    @patch("wuwa_score.overlay.font.Font")
    def test_pinned_difference_on_single_panel(self, face):
        face.return_value.metrics.return_value = 20
        face.return_value.measure.return_value = 60
        face.return_value.cget.return_value = -17
        face.return_value.copy.return_value = face.return_value
        overlay = ScoreOverlay.__new__(ScoreOverlay)
        overlay.canvas = Mock()
        overlay.canvas.bbox.return_value = (674, 0, 734, 20)
        echo = find_echo(panel([]), tuning=False)
        score = calculate_echo_score(default_template(), echo.cost, echo.main_rows, echo.sub_rows)
        overlay._paint(1600, 900, echo, replace(score, current_score=33.22),
                       "模板", pinned_score=Mock(current_score=35))
        labels = [call.kwargs["text"] for call in overlay.canvas.create_text.call_args_list]
        self.assertIn("较固定 -1.78 分", labels)

    @patch("wuwa_score.ocr.selected_portrait", return_value=None)
    @patch("wuwa_score.ocr.comparison_icons_visible", return_value=True)
    def test_unreadable_left_keeps_right_crop_isolated(self, _icons, _portrait):
        image = Image.new("RGB", (1600, 900))
        reader = EchoReader(Mock())
        right = panel([("重击", "9.4%")])

        def boxes(key, crop, *_args, **_kwargs):
            if key in (("panel", "right"), ("stats", "right")):
                self.assertEqual(crop.width, round(1600 * .223))
                return right
            self.assertNotEqual(key, ("panel", False))
            return []

        reader._read_boxes = boxes
        echo = reader.read(image, prefer_tuning=False)
        self.assertTrue(echo.comparison_pending)
        self.assertIsNone(echo.comparison_left)
        self.assertEqual(echo.sub_rows[0].value, 9.4)
        changed = image.copy()
        ImageDraw.Draw(changed).rectangle((1190, 255, 1210, 275), fill="white")
        self.assertTrue(echo_panel_changed(echo_panel_signature(image, echo),
                                           echo_panel_signature(changed, echo)))

    @patch("wuwa_score.ocr.selected_portrait", return_value=None)
    def test_independent_columns_and_left_only_changes(self, _portrait):
        image = Image.new("RGB", (1600, 900))
        reader = EchoReader.__new__(EchoReader)
        reader.equipped_names = ()
        reader.resonator = Mock(role=None)
        reader.resonator.open_slot.return_value = None
        left = panel([("暴击", "7.5%"), ("重击", "8.6%")])
        right = panel([("重击", "9.4%"), ("暴击", "6.3%")])
        adjacent = [TextBox("30.0%", .22, .22, .32, .02), TextBox("100", .24, .25, .32, .02)]

        left_reads = []

        def read(key, *_args, **_kwargs):
            if key == ("panel", False):
                return adjacent + right
            if key == "equipped":
                return []
            if key == ("panel", "left"):
                left_reads.append(key)
            return left if key[1] == "left" else right

        reader._read_boxes = read
        for y in (208, 238):
            ImageDraw.Draw(image).rectangle((950, y - 4, 960, y + 4), fill="white")
        echo = reader.read(image, prefer_tuning=False)
        self.assertEqual([7.5, 8.6], [row.value for row in echo.comparison_left.sub_rows])
        self.assertEqual([9.4, 6.3], [row.value for row in echo.sub_rows])
        self.assertLess(echo.comparison_left.anchors[0].left, echo.anchors[0].left)
        switched = image.copy()
        draw = ImageDraw.Draw(switched)
        draw.rectangle((1300, 200, 1500, 240), fill="white")
        draw.rectangle((945, 500, 1200, 600), fill="white")
        self.assertIs(reader.read(switched, prefer_tuning=False).comparison_left, echo.comparison_left)
        self.assertEqual(len(left_reads), 1)
        draw.rectangle((1190, 255, 1210, 275), fill="white")
        reader.read(switched, prefer_tuning=False)
        self.assertEqual(len(left_reads), 2)
        single = replace(echo, comparison_left=None)
        self.assertNotEqual(_echo_values(single), _echo_values(echo))
        changed = image.copy()
        ImageDraw.Draw(changed).rectangle((1190, 255, 1210, 275), fill="white")
        self.assertTrue(echo_panel_changed(echo_panel_signature(image, echo),
                                           echo_panel_signature(changed, echo)))
        self.assertFalse(echo_panel_changed(echo_panel_signature(image, single),
                                            echo_panel_signature(changed, single)))
        ImageDraw.Draw(image).rectangle((945, 195, 966, 252), fill="black")
        self.assertIsNone(reader.read(image, prefer_tuning=False, reference=echo).comparison_left)
        # Old score badges can survive the toggle while the numbers are obscured.
        ImageDraw.Draw(image).rectangle((1190, 195, 1247, 282), fill="white")
        self.assertFalse(comparison_icons_visible(image))
        for y in (208, 238):
            ImageDraw.Draw(image).rectangle((950, y - 4, 960, y + 4), fill="white")
        self.assertTrue(comparison_icons_visible(image))
        self.assertIsNotNone(reader.read(image, prefer_tuning=False, reference=single).comparison_left)

    @patch("wuwa_score.overlay.font.Font")
    def test_overlay_follows_each_panel_in_game_order(self, font):
        font.return_value.metrics.return_value = 22
        font.return_value.measure.side_effect = lambda text: len(text) * 8
        left = find_echo(panel([("暴击", "7.5%"), ("重击", "8.6%")]), tuning=False)
        right = find_echo(panel([("重击", "9.4%"), ("暴击", "6.3%")]), tuning=False)
        echo = replace(right, comparison_left=left)
        overlay = ScoreOverlay.__new__(ScoreOverlay)
        overlay.canvas = Mock()
        scores = Mock(current_score=30.97, row_scores=(4, 1, 2, 8.10))
        other = Mock(current_score=34.58, row_scores=(4, 1, 9.64, 0))

        for result in (scores, other):
            result.main_warning = ""
            result.row_styles = ("main", "main", "core", "muted")

        def render(candidate=scores):
            overlay.canvas.reset_mock()
            overlay._paint(1600, 900, echo, candidate, "安娜 (指定)", left_score=other)
            return {call.kwargs["text"]: call.args for call in overlay.canvas.create_text.call_args_list}

        waiting = render(None)
        self.assertIn("安娜 (指定)", waiting)
        self.assertIn("9.64", waiting)
        self.assertNotIn("8.10", waiting)
        labels = render()
        self.assertIn("安娜 (指定)", labels)
        for value, label, color in ((30.97, "-3.61", "#FF7272"), (35.58, "+1.00", "#65ED96"),
                                    (34.58, "0.00", "#FFFFFF")):
            scores.current_score = value
            render()
            colors = [(call.kwargs["text"], call.kwargs["fill"]) for call in overlay.canvas.create_text.call_args_list]
            self.assertIn((label, color), colors)
        self.assertEqual(108, labels["34.58 分 · B"][1])
        self.assertLess(labels["34.58 分 · B"][0], labels["30.97 分 · B"][0])
        self.assertLess(labels["9.64"][0], 936)
        self.assertGreater(labels["8.10"][0], 1547)
        self.assertEqual(round(left.anchors[2].center_y * 900), labels["9.64"][1])
        self.assertEqual(round(right.anchors[3].center_y * 900), labels["8.10"][1])
        self.assertIn("3", labels)
        echo = replace(echo, comparison_left=replace(left, review="复核中"))
        self.assertIn("暂估 0.00", render())
        self.assertIn("复核中", render())

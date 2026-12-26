from dataclasses import replace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from wuwa_score.ocr import EchoReader, echo_panel_changed, echo_panel_signature
from wuwa_score.overlay import ScoreOverlay
from wuwa_score.recognition import TextBox, find_echo
from wuwa_score.scanner import _echo_values


def panel(rows):
    boxes = [TextBox("COST3", .08, .17, .24, .02), TextBox("声骸技能", .07, .35, .31, .02)]
    for index, (name, value) in enumerate([("冷凝伤害加成", "30.0%"), ("攻击", "100"), *rows]):
        y = .22 + index * .033
        boxes.extend([TextBox(name, .1, y, .5, .02), TextBox(value, .76, y, .92, .02)])
    return boxes


class TestComparison(unittest.TestCase):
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

        def read(key, *_args, **_kwargs):
            if key == ("panel", False):
                return adjacent + right
            if key == "equipped":
                return []
            return left if key[1] == "left" else right

        reader._read_boxes = read
        echo = reader.read(image, prefer_tuning=False)
        self.assertEqual([7.5, 8.6], [row.value for row in echo.comparison_left.sub_rows])
        self.assertEqual([9.4, 6.3], [row.value for row in echo.sub_rows])
        self.assertLess(echo.comparison_left.anchors[0].left, echo.anchors[0].left)
        single = replace(echo, comparison_left=None)
        self.assertNotEqual(_echo_values(single), _echo_values(echo))
        changed = image.copy()
        ImageDraw.Draw(changed).rectangle((1190, 255, 1210, 275), fill="white")
        self.assertTrue(echo_panel_changed(echo_panel_signature(image, echo),
                                           echo_panel_signature(changed, echo)))
        self.assertFalse(echo_panel_changed(echo_panel_signature(image, single),
                                            echo_panel_signature(changed, single)))
        adjacent.clear()
        self.assertIsNone(reader.read(image, prefer_tuning=False).comparison_left)

    @patch("wuwa_score.overlay.font.Font")
    def test_overlay_aligns_stats_and_shows_right_minus_left(self, font):
        font.return_value.metrics.return_value = 22
        left = find_echo(panel([("暴击", "7.5%"), ("重击", "8.6%")]), tuning=False)
        right = find_echo(panel([("重击", "9.4%"), ("暴击", "6.3%")]), tuning=False)
        echo = replace(right, comparison_left=left)
        overlay = ScoreOverlay.__new__(ScoreOverlay)
        overlay.canvas = Mock()
        scores = Mock(current_score=30.97, row_scores=(4, 1, 2, 8.10))
        other = Mock(current_score=34.58, row_scores=(4, 1, 9.64, 0))

        def render(mode):
            overlay.canvas.reset_mock()
            overlay._paint(1600, 900, echo, scores, "安娜-通用（用户指定）", mode=mode, left_score=other)
            return {call.kwargs["text"]: call.args for call in overlay.canvas.create_text.call_args_list}

        labels = render("详细")
        self.assertIn("-3.61", labels)
        self.assertIn("安娜-通用", labels)
        for points in ("9.64", "8.10"):
            x, y = next(pos for text, pos in labels.items() if text.endswith(points))
            self.assertEqual(y, labels["暴击"][1])
            self.assertTrue(500 < x < 930)
        self.assertNotIn("暴击", render("极简"))

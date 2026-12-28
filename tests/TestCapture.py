import unittest
from unittest.mock import patch

from wuwa_score.capture import GameWindow, capture_game


class TestCapture(unittest.TestCase):
    @patch("wuwa_score.capture._user32.GetSystemMetrics", side_effect=lambda index: (1920, 1080)[index])
    @patch("wuwa_score.capture.ImageGrab.grab")
    @patch("wuwa_score.capture.foreground_game")
    def test_only_expand_capture_for_secondary_or_spanning_windows(self, foreground, grab, _metrics):
        for bounds, extended in (((0, 0, 1920, 1080), False), ((100, 80, 1700, 980), False),
                                 ((-1600, 0, 0, 900), True), ((0, -900, 1600, 0), True),
                                 ((900, 0, 2500, 900), True), ((0, 900, 1600, 1800), True)):
            game = GameWindow(1, bounds)
            foreground.return_value = game
            self.assertEqual(capture_game(), (grab.return_value, game))
            grab.assert_called_with(bbox=bounds, all_screens=extended)
        foreground.side_effect = [game, None]
        self.assertIsNone(capture_game())

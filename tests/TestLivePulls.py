import json
from pathlib import Path
import queue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from wuwa_score.app import scan_live
from wuwa_score.capture import GameWindow
from wuwa_score.convene import ConveneReader, Pulls


class TestLivePulls(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "cache" / "convene-balances.json"
        blank = Image.new("RGB", (1600, 900))
        bar = blank.copy()
        draw = ImageDraw.Draw(bar)
        for x in (755, 1046, 1337):
            draw.line((x, 44, x, 64), fill="white", width=3)
            draw.rectangle((x - 60, 45, x - 50, 61), fill="white")
        self.bar = bar
        self.blank = blank

    def test_unknown_ticket_and_combined_remainder(self):
        partial = Pulls(110, 50, 0)
        self.assertFalse(partial.limited_complete)
        self.assertEqual(partial.limited_total, 1)
        complete = Pulls(56024, 34845, 0, 12, 80)
        self.assertTrue(complete.limited_complete)
        self.assertEqual(complete.limited_total, 579)

    def test_account_change_and_partial_ocr(self):
        reader = ConveneReader(self.path)
        model = Mock()

        def read(uid, pool, count):
            model.text_recognizer.return_value = [
                (text, 0.99) for text in ("唤取", pool, uid, "160", "0", count)
            ]
            return reader.read(self.bar, model)

        first = "123456789"
        second = "987654321"
        self.assertEqual(read("", "角色活动唤取", "20"), Pulls(160, 0, 20))
        self.assertFalse(self.path.exists())
        self.assertEqual(read(first, "角色活动唤取", "?"), Pulls(160, 0))
        read(first, "角色活动唤取", "6")
        self.assertEqual(read("", "角色活动唤取", "20"), Pulls(160, 0, 6))
        self.assertEqual(read(first, "角色活动唤取", "?"), Pulls(160, 0, 6))
        self.assertEqual(read(second, "武器活动唤取", "2"), Pulls(160, 0, None, 2))

        reader = ConveneReader(self.path)
        self.assertEqual(read(first, "武器活动唤取", "0"), Pulls(160, 0, 6, 0))
        self.assertEqual(read(second, "角色活动唤取", "?"), Pulls(160, 0, None, 2))
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(set(saved), {first, second})
        self.assertEqual(saved[first]["weapon"], 0)
        self.assertEqual(saved[second]["weapon"], 2)

    def test_switch_and_exit(self):
        game = GameWindow(1, (0, 0, 1600, 900))
        bar, blank = self.bar, self.blank
        frames = [blank, bar, blank, bar, bar, bar, blank, blank, bar]
        updates = queue.SimpleQueue()
        reader = Mock(equipped_names=(), roster_seen=False)
        reader.read.return_value = None
        reader.model.text_recognizer.side_effect = [
            [(value, 0.99) for value in ("唤取", pool, "123456789", "56024", "34845", count)]
            for pool, count in (("角色活动唤取", "0"), ("武器活动唤取", "12"),
                                ("角色常驻唤取", "5"), ("武器常驻唤取", "4"),
                                ("角色活动唤取", "1"))
        ]
        with (patch("wuwa_score.ocr.EchoReader", return_value=reader),
              patch("wuwa_score.app.PULL_BALANCES", self.path)):
            scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), game))
        self.assertEqual(reader.read.call_count, 1)
        self.assertEqual([updates.get().pulls for _ in range(updates.qsize())], [
            None, Pulls(56024, 34845, 0), Pulls(56024, 34845, 0, 12),
            Pulls(56024, 34845, 0, 12, 5), Pulls(56024, 34845, 0, 12, 4),
            None, Pulls(56024, 34845, 1, 12, 4),
        ])

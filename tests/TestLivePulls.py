import json
from pathlib import Path
import queue
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from wuwa_score.scanner import scan_live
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
            # Simulate a changed bar so a new OCR observation is requested.
            self.bar.putpixel((90, 50), (model.text_recognizer.call_count, 0, 0))
            return reader.read(self.bar, model)

        first = "123456789"
        second = "987654321"
        role, weapon = "角色活动唤取", "武器活动唤取"
        self.assertEqual(read("", role, "20"), Pulls())
        self.assertEqual(read(first, role, "6"), Pulls())
        self.assertFalse(self.path.exists())
        self.assertEqual(read(first, role, "6"), Pulls(160, 0, 6))
        self.assertEqual(read(first, role, "60"), Pulls(160, 0, 6))
        self.assertEqual(read(first, role, "?"), Pulls(160, 0, 6))
        self.assertEqual(read(second, weapon, "2"), Pulls())
        self.assertEqual(read("", weapon, "2"), Pulls())
        self.assertEqual(read(second, weapon, "2"), Pulls())
        self.assertNotIn(second, json.loads(self.path.read_text()))
        self.assertEqual(read(second, weapon, "2"), Pulls(160, 0, None, 2))
        self.assertEqual(read("", role, "20"), Pulls(160, 0, None, 2))
        self.assertEqual(read("", role, "20"), Pulls())

        reader = ConveneReader(self.path)
        read(first, weapon, "0")
        self.assertEqual(read(first, weapon, "0"), Pulls(160, 0, 6, 0, cached=frozenset({"character"})))
        saved = json.loads(self.path.read_text())
        self.assertEqual(saved[first]["weapon"], 0)
        self.assertEqual(saved[second]["weapon"], 2)
        self.assertEqual(saved[first]["character"], 6)
        with patch("wuwa_score.convene.time.time", return_value=saved[first]["updated"]["character"] + 86400):
            reader = ConveneReader(self.path)
            read(first, weapon, "0")
            self.assertEqual(read(first, weapon, "0"), Pulls(160, 0, None, 0))

    def test_undated_legacy_values_are_ignored_and_unseen_ticket_ages(self):
        uid = "123456789"
        self.path.parent.mkdir()
        self.path.write_text(json.dumps({uid: {"weapon": 50}}))
        reader = ConveneReader(self.path)
        model = Mock()

        def observe(pool):
            model.text_recognizer.return_value = [
                (text, .99) for text in ("唤取", pool, uid, "160", "0", "3")
            ]
            self.bar.putpixel((400, 145), (model.text_recognizer.call_count, 0, 0))
            reader.read(self.bar, model)
            return reader.read(self.bar, model)

        with patch("wuwa_score.convene.time.time", return_value=1000) as clock:
            self.assertIsNone(observe("角色活动唤取").weapon)
            clock.return_value += 61
            self.assertEqual(observe("武器活动唤取").cached, {"character"})
            clock.return_value += 86400
            self.assertIsNone(observe("武器活动唤取").character)

    def test_stable_bar_skips_ocr_until_recheck_or_pixel_change(self):
        reader = ConveneReader()
        model = Mock()
        model.text_recognizer.return_value = [
            (text, .99) for text in ("唤取", "角色活动唤取", "123456789", "160", "0", "3")
        ]
        with patch("wuwa_score.convene.time.monotonic", return_value=10) as clock:
            for _ in range(12):
                reader.read(self.bar, model)
            self.assertEqual(model.text_recognizer.call_count, 2)
            clock.return_value = 16
            reader.read(self.bar, model)
            self.assertEqual(model.text_recognizer.call_count, 3)
            self.bar.putpixel((400, 145), (255, 255, 255))
            reader.read(self.bar, model)
            self.assertEqual(model.text_recognizer.call_count, 4)

    def test_stable_balance_slows_down_until_bar_changes(self):
        game = GameWindow(1, (0, 0, 1600, 900))
        changed = self.bar.copy()
        changed.putpixel((400, 145), (255, 255, 255))
        frames = [self.bar] * 5 + [changed]
        stop = Mock(is_set=lambda: not frames)
        reader = Mock()
        reader.model.text_recognizer.return_value = [
            (value, .99) for value in ("唤取", "角色活动唤取", "123456789", "160", "0", "3")
        ]
        with (patch("wuwa_score.ocr.EchoReader", return_value=reader),
              patch("wuwa_score.scanner.PULL_BALANCES", self.path),
              patch("wuwa_score.scanner.time") as clock):
            clock.monotonic.side_effect = [0, 0, 10]
            scan_live(queue.SimpleQueue(), stop, capture=lambda: (frames.pop(0), game))
        self.assertEqual([call.args[0] for call in stop.wait.call_args_list],
                         [0.15, 0.15, 0.15, 0.5, 0.15])

    def test_switch_and_exit(self):
        game = GameWindow(1, (0, 0, 1600, 900))
        bar, blank = self.bar, self.blank
        frames = [blank]
        for i in range(5):
            image = bar.copy()
            image.putpixel((400, 145), (i, 0, 0))
            if i == 1:
                frames.append(blank)
            if i == 4:
                frames.extend([blank, blank])
            frames.extend([image, image])
        updates = queue.SimpleQueue()
        reader = Mock(equipped_names=(), roster_seen=False)
        reader.read.return_value = None
        reader.model.text_recognizer.side_effect = [
            [(value, 0.99) for value in ("唤取", pool, "123456789", "56024", "34845", count)]
            for pool, count in (("角色活动唤取", "0"), ("武器活动唤取", "12"),
                                ("角色常驻唤取", "5"), ("武器常驻唤取", "4"),
                                ("角色活动唤取", "1")) for _ in range(2)
        ]
        with (patch("wuwa_score.ocr.EchoReader", return_value=reader),
              patch("wuwa_score.scanner.PULL_BALANCES", self.path)):
            scan_live(updates, Mock(is_set=lambda: not frames), capture=lambda: (frames.pop(0), game))
        self.assertEqual(reader.read.call_count, 1)
        self.assertEqual([updates.get().pulls for _ in range(updates.qsize())], [
            None, Pulls(), Pulls(56024, 34845, 0), Pulls(56024, 34845, 0, 12),
            Pulls(56024, 34845, 0, 12, 5), Pulls(56024, 34845, 0, 12, 4),
            None, Pulls(), Pulls(56024, 34845, 1, 12, 4, frozenset({"weapon", "standard"})),
        ])

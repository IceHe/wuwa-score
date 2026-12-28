from pathlib import Path
from tempfile import TemporaryDirectory
import json
import unittest

from PIL import Image, ImageDraw

from scripts.benchmark_ocr import summary
from scripts.benchmark_templates import evaluate
from wuwa_score.timing import Timings


class TestOcrBench(unittest.TestCase):
    def test_timings_and_rejections(self):
        times = Timings()
        times.enabled = True
        times.end("read", times.start())
        self.assertEqual(times.summary()["read"]["n"], 1)
        report = summary([("wrong", 250), ("correct", 100), ("miss", 400)])
        self.assertEqual(report, dict(wrong=1, correct=1, miss=1, read_p50_ms=250, read_p95_ms=400))

    def test_icon_experiment_rejects_unknown_and_session_leakage(self):
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            rows = []
            for split in ("train", "test"):
                for label in ("circle", "cross", "unknown"):
                    image = Image.new("L", (32, 32))
                    draw = ImageDraw.Draw(image)
                    if label == "circle":
                        draw.ellipse((3, 3, 29, 29), outline=240, width=3)
                    elif label == "cross":
                        draw.line((3, 3, 29, 29), fill=200, width=4)
                    path = root / (split + label + ".png")
                    image.save(path)
                    rows.append(dict(path=path.name, label=label, split=split, session=split))
            manifest = root / "dataset.jsonl"
            manifest.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
            stats = evaluate(manifest, "icon")
            self.assertEqual((stats["correct"], stats["rejected"]), (2, 1))
            rows[0]["session"] = "test"
            manifest.write_text("\n".join(map(json.dumps, rows)), encoding="utf8")
            with self.assertRaises(ValueError):
                evaluate(manifest, "icon")

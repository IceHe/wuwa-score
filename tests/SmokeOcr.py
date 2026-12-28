"""Opt-in real OCR check on a generated two-column panel, without opening the game."""

from pathlib import Path
import os
import unittest

from PIL import Image, ImageDraw, ImageFont

from wuwa_score.ocr import EchoReader, load_gpu_model


def comparison_image():
    font = ImageFont.truetype(str(Path(os.environ["WINDIR"]) / "Fonts" / "msyh.ttc"), 26)
    image = Image.new("RGB", (1920, 1080), "#181b22")
    draw = ImageDraw.Draw(image)
    for x, crit in ((1160, "6.3%"), (1540, "7.5%")):
        draw.text((x, 166), "COST 3", font=font)
        rows = [("攻击", "30.0%"), ("攻击", "100"), ("暴击", crit),
                ("暴击伤害", "15.0%"), ("重击伤害加成", "7.1%")]
        for index, (name, value) in enumerate(rows):
            y = 249 + 36 * index
            draw.text((x, y), name, font=font, anchor="lm")
            draw.text((x + 290, y), value, font=font, anchor="rm")
        draw.text((x, 455), "声骸技能", font=font)
    for y in (249, 285):
        draw.rectangle((1137, y - 7, 1151, y + 7), fill="white")
    return image


class SmokeOcr(unittest.TestCase):
    def check_model(self, reader):
        echo = reader.read(comparison_image())
        self.assertIsNotNone(echo)
        self.assertIsNotNone(echo.comparison_left)
        for item, crit in ((echo.comparison_left, 6.3), (echo, 7.5)):
            self.assertEqual(item.cost, 3)
            self.assertEqual([(r.stat_name, r.value) for r in item.main_rows],
                             [("攻击%", 30), ("攻击", 100)])
            self.assertEqual([(r.stat_name, r.value) for r in item.sub_rows],
                             [("暴击", crit), ("暴击伤害", 15), ("重击", 7.1)])

    def test_openvino(self):
        self.check_model(EchoReader())

    def test_directml(self):
        gpu = load_gpu_model()
        self.assertIsNotNone(gpu, "DirectML model unavailable")
        self.check_model(EchoReader(gpu))

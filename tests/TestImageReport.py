from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
import json
import unittest
from unittest.mock import patch

import main
from wuwa_score.recognition import Echo, StatRow
from wuwa_score.scoring import default_template


class TestImageReport(unittest.TestCase):
    def test_report_includes_per_side_cutoffs(self):
        main_rows = (StatRow("暴击", 22, ""), StatRow("攻击", 150, ""))
        echo = Echo(4, main_rows, (StatRow("暴击", 7.5, ""),), comparison_left=Echo(4, main_rows, ()))
        report = main.image_report(echo, detailed=False)
        self.assertEqual(report["threshold_mode"], "auto")
        self.assertAlmostEqual(report["threshold"], report["left"]["score"]["threshold_percent"] * .8)
        self.assertGreater(report["threshold"], 0)
        fixed = main.image_report(echo, threshold=20, detailed=False)
        self.assertEqual((fixed["threshold_mode"], fixed["threshold"]), ("fixed", 20))

    def test_report_uses_one_template_and_no_equipment_context(self):
        left = Echo(3, (), (), equipped_names=("露西",))
        echo = Echo(3, (), (StatRow("暴击", 7.5, "7.5%"),), equipped_names=("丽贝卡",),
                    comparison_left=left)
        result = main.image_report(echo, target=0)
        self.assertEqual(result["template"], "丽贝卡-通用")
        self.assertEqual(result["difference"], result["current"]["score"]["current_score"])
        self.assertEqual(result["current"]["score"]["target_probability"], 1)
        self.assertEqual(len(result["next_rolls"]), 12)
        self.assertNotIn("equipped_names", json.dumps(result))
        single = main.image_report(replace(echo, comparison_left=None, comparison_pending=True), default_template())
        self.assertTrue(single["comparison_pending"])
        self.assertNotIn("difference", single)

    def test_json_stdout_and_error_exit(self):
        output = StringIO()
        with (patch("PIL.Image.open"), patch("wuwa_score.ocr.EchoReader") as reader,
              redirect_stdout(output), redirect_stderr(StringIO())):
            reader.return_value.read.return_value = Echo(3, (), ())
            self.assertEqual(main.score_image("test.png", None, json_output=True), 0)
            self.assertEqual(json.loads(output.getvalue())["template"], default_template())
            reader.return_value.read.return_value = None
            self.assertEqual(main.score_image("test.png", None, json_output=True), 1)

    def test_reject_invalid_goals_before_running_ocr(self):
        for args in (["--json"], ["--image", "test.png", "--target", "nan"],
                     ["--image", "test.png", "--threshold", "101"]):
            with patch("sys.argv", ["main.py", *args]), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as ex:
                main.main()
            self.assertEqual(ex.exception.code, 2)

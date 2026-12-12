from contextlib import contextmanager
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import patch

from wuwa_score import app
from wuwa_score.recognition import Echo, StatRow
from wuwa_score.scoring import calculate_echo_score, default_template


@contextmanager
def score_window(template=None):
    root = tk.Tk()
    root.withdraw()
    try:
        yield app.ScoreWindow(root, template, SimpleQueue())
    finally:
        root.destroy()


class TestTemplatePreferences(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "cache" / "score-preferences.json"
        self.enterContext(patch.object(app, "TEMPLATE_PREFERENCES", self.path))

    def test_unmatched_echo_uses_last_match_until_a_new_role_is_recognized(self):
        echo = Echo(3, (), (StatRow("暴击", 10.5, "10.5%"),))
        with score_window() as window:
            window.echo = echo
            window.render()
            self.assertEqual(default_template(), window.applied_template_label)

            window.echo = Echo(3, (), (), context_role_id="1308")
            window.render()
            self.assertEqual("丽贝卡-通用（自动匹配）", window.applied_template_label)

            window.echo = None
            window.render()
            window.echo = echo
            window.render()
            self.assertEqual("丽贝卡-通用（自动匹配）", window.applied_template_label)
            self.assertEqual(calculate_echo_score("丽贝卡-通用", 3, (), echo.sub_rows), window.score)

            window.echo = Echo(3, (), (), equipped_names=("露西",), context_role_id="1308")
            window.render()
            window.echo = echo
            window.render()
            self.assertEqual("露西-通用（自动匹配）", window.applied_template_label)
            self.assertFalse(self.path.exists())

    def test_goal_changes_recalculate_and_survive_restart(self):
        with score_window() as window:
            window.echo = Echo(3, (), ())
            window.target_input.set("39.25")
            window.threshold_input.set("12.5")
            window.apply_goals()
            self.assertEqual(window.score.target, 39.25)
            self.assertIn("39.25", window.forecast.get())
            window.echo = None
            window.render()
            self.assertFalse(window.advice.get())
        with score_window() as window:
            self.assertEqual((window.target, window.threshold), (39.25, 12.5))
            window.target_input.set("nan")
            with patch.object(app.messagebox, "showerror") as error:
                window.apply_goals()
                error.assert_called_once()
            self.assertEqual(window.target, 39.25)

    def test_manual_template_and_automatic_toggle_survive_restart(self):
        echo = Echo(3, (), (), equipped_names=("露西",))
        with score_window() as window:
            window.echo = echo
            window.render()
            window.auto_match.set(False)
            window.apply_template_preferences()
            window.selector._choose("守岸人-通用")
            self.assertEqual("守岸人-通用（用户指定）", window.applied_template_label)

        with score_window() as window:
            self.assertEqual("守岸人-通用", window.selector.get())
            self.assertFalse(window.auto_match.get())
            window.echo = echo
            window.render()
            self.assertEqual("守岸人-通用（用户指定）", window.applied_template_label)

        with score_window("丽贝卡-通用") as window:
            self.assertEqual("丽贝卡-通用", window.selector.get())
            window.auto_match.set(True)
            window.apply_template_preferences()

        with score_window() as window:
            self.assertEqual("守岸人-通用", window.selector.get())
            self.assertTrue(window.auto_match.get())

    def test_weight_reload_discards_a_removed_automatic_template(self):
        with score_window() as window:
            window.echo = Echo(3, (), (), equipped_names=("露西",))
            window.render()
            window.echo = Echo(3, (), ())
            with (patch.object(app, "reload_templates", return_value=True),
                  patch.object(app, "template_names", return_value=[default_template()])):
                window.reload_updated_templates("更新角色权重")
            self.assertEqual(default_template(), window.applied_template_label)

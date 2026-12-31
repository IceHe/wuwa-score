from contextlib import contextmanager
from dataclasses import replace
from pathlib import Path
from queue import SimpleQueue
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import patch

from wuwa_score import app
from wuwa_score.recognition import Echo, StatAnchor, StatRow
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

    def test_legacy_default_migrates_but_explicit_fixed_threshold_survives(self):
        self.path.parent.mkdir()
        self.path.write_text('{"threshold": 20, "target": 42}', encoding="utf-8")
        with score_window() as window:
            self.assertEqual((window.threshold_input.get(), window.target), ("自动", 42))
            window.threshold_input.set("20")
            window.apply_goals()
        with score_window() as window:
            self.assertEqual(window.threshold, 20)
            window.threshold_input.set("自动")
            window.apply_goals()
        with score_window() as window:
            self.assertIsNone(window.threshold)
        self.path.write_text('{"threshold": 0}', encoding="utf-8")
        with score_window() as window:
            self.assertEqual(window.threshold, 0)

    def test_compact_dashboard_and_settings(self):
        self.path.parent.mkdir()
        self.path.write_text('{"overlay_mode":"极简"}', encoding="utf-8")
        with score_window() as window:
            self.assertEqual(app.MODES, ("标准", "详细"))
            self.assertEqual(window.overlay_mode.get(), "标准")
            self.assertEqual(window.settings.state(), "withdrawn")
            window.open_settings()
            window.echo = Echo(3, (StatRow("导电伤害加成", 6, ""), StatRow("攻击", 20, "")), (),
                               anchors=(StatAnchor(.13, .25), StatAnchor(.13, .29)))
            window.target_input.set("35")
            window.apply_goals()
            self.assertEqual(window.settings.state(), "withdrawn")
            self.assertIn("达标率", window.forecast.get())
            self.assertNotIn("期望", window.forecast.get())
            self.assertEqual(window.advice.get(), "建议继续")
            self.assertGreater(window.score.threshold_percent, 0)
            for mode in app.MODES:
                window.overlay._paint(1600, 900, window.echo, window.score, "模板", mode=mode)
                canvas = window.overlay.canvas
                lines = [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]
                self.assertIn("建议继续", lines)
                self.assertFalse(any("期望" in line or "门槛" in line for line in lines))

    def test_restore_switches_before_scanner_starts(self):
        with score_window() as window:
            window.topmost.set(True)
            window.toggle_topmost()
            window.overlay_enabled.set(False)
            window.toggle_overlay()
            window.gpu_selected.set(True)
            window.select_gpu()
        with score_window() as window:
            self.assertTrue(window.root.attributes("-topmost"))
            self.assertFalse(window.overlay_enabled.get())
            self.assertTrue(window.prefer_gpu.is_set())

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
            self.assertEqual("丽贝卡-通用（沿用上次）", window.applied_template_label)
            self.assertEqual(calculate_echo_score("丽贝卡-通用", 3, (), echo.sub_rows), window.score)

            window.echo = Echo(3, (), (), equipped_names=("露西",), context_role_id="1308")
            window.render()
            window.echo = echo
            window.render()
            self.assertEqual("露西-通用（沿用上次）", window.applied_template_label)
            self.assertFalse(self.path.exists())

    def test_analysis_tracks_current_template_and_pin_across_transitions(self):
        from types import SimpleNamespace
        with score_window() as window:
            window.open_analysis()
            view = window.analysis
            self.assertFalse(view.table.get_children())
            first = Echo(3, (), (StatRow("暴击", 7.5, "7.5%"),))
            window.echo = first
            window.render()
            top = view.table.get_children()[0]
            name = view.table.item(top, "values")[1]
            view.table.focus(top)
            view.choose(SimpleNamespace(keysym="Return"))
            self.assertEqual(window.manual_template, name)
            self.assertFalse(window.auto_match.get())
            view.switch(1)
            self.assertEqual(len(view.table.get_children()), 12)
            window.toggle_pin()
            self.assertEqual(view.index, 2)
            window.echo = None
            window.render()
            self.assertIsNone(window.pinned_score)
            self.assertFalse(view.table.get_children())
            window.echo = Echo(4, (), ())
            window.select_template("露西-通用")
            self.assertEqual(window.pinned_score, calculate_echo_score("露西-通用", 3, (), first.sub_rows))
            self.assertEqual(len(view.table.get_children()), 4)
            window.toggle_pin()
            self.assertIsNone(window.pinned)
            view.close()
            self.assertIsNone(window.analysis)

    def test_recent_stats_are_bounded_deduplicated_and_pinnable_without_live_echo(self):
        from types import SimpleNamespace
        with score_window() as window:
            for i in range(101):
                window.remember_echo(Echo(3, (StatRow("攻击", i, str(i)),), (), equipped_names=("露西",)))
            self.assertEqual(len(window.history), 100)
            oldest = window.history[-1]
            self.assertEqual(oldest.equipped_names, ())
            self.assertEqual(oldest.main_rows[0].value, 1)
            window.remember_echo(oldest)
            self.assertEqual(len(window.history), 100)
            window.open_analysis()
            view = window.analysis
            view.switch(3)
            self.assertEqual(len(view.table.get_children()), 100)
            view.table.selection_set(view.table.get_children()[0])
            view.preview_history(None)
            self.assertIn("攻击 1", view.note.get())
            view.table.focus(view.table.get_children()[0])
            view.choose(SimpleNamespace(keysym="Return"))
            self.assertEqual(window.pinned, oldest)
            view.switch(3)
            view.clear_history()
            self.assertFalse(window.history)
            self.assertFalse(view.table.get_children())
            self.assertEqual(window.pinned, oldest)

    def test_preview_does_not_leak_into_forecasts_pin_or_history(self):
        from dataclasses import replace
        from wuwa_score.scanner import Update
        echo = Echo(3, (), (StatRow("暴击", 7.5, "7.5%"),))
        with score_window() as window:
            window.echo = echo
            window.render()
            window.open_analysis()
            window.analysis.switch(1)
            preview = replace(echo, review="复核中")
            window.updates.put(Update("暂估", echo=preview, sequence=2))
            with patch.object(app, "calculate_echo_score", side_effect=AssertionError):
                window.poll()
            self.assertFalse(window.analysis.table.get_children())
            self.assertFalse(window.history)
            self.assertEqual(window.forecast.get(), "—")
            self.assertEqual(window.potential.get(), "—")
            self.assertIn("复核中", window.advice.get())
            window.toggle_pin()
            self.assertIsNone(window.pinned)
            window.updates.put(Update("确认", echo=echo, sequence=3))
            window.updates.put(Update("过期", echo=preview, sequence=1))
            window.poll()
            self.assertEqual(window.history, [echo])
            self.assertNotEqual(window.forecast.get(), "—")
            self.assertTrue(window.analysis.table.get_children())
            self.assertEqual(window.status.get(), "确认")

    def test_switch_clears_old_score_and_polls_quickly_until_idle(self):
        from wuwa_score.scanner import Update
        from wuwa_score.capture import GameWindow
        game = GameWindow(1, (0, 0, 1600, 900))
        with score_window() as window, patch.object(window, "refresh_overlay"), patch.object(window.root, "after") as after:
            window.echo = Echo(3, (), (StatRow("暴击", 7.5, "7.5%"),))
            window.render()
            self.assertIsNotNone(window.score)
            window.updates.put(Update("正在分析新声骸", game=game, clear=True, analyzing=True, sequence=1))
            window.poll()
            self.assertIsNone(window.echo)
            self.assertIsNone(window.score)
            self.assertEqual(window.current.get(), "—")
            self.assertEqual(after.call_args.args[0], 16)
            for _ in range(window.quick_polls):
                window.poll()
            self.assertEqual(after.call_args.args[0], 60)

    def test_grades_and_boundaries(self):
        for points, expected in [(45, "SSS"), (44.99, "SS"), (42, "SS"), (40, "S"),
                                 (35, "A"), (30, "B"), (29.99, "C")]:
            self.assertEqual(app.score_grade(points)[0], expected)
        for invalid in ([40, 40, 30, 20, 10], [51, 42, 40, 30, 10], [45, 42, 40, 35, 0]):
            with self.assertRaises(ValueError):
                app.parse_limits(invalid)

    def test_grade_dialog_and_mode_survive_restart(self):
        with score_window() as window:
            self.assertEqual(window.overlay_mode.get(), "详细")
            window.overlay_mode.set("标准")
            window.edit_grades()
            dialog = window.root.grab_current()
            entry = dialog.grid_slaves(row=1, column=1)[0]
            entry.delete(0, "end")
            entry.insert(0, "46.5")
            dialog.grid_slaves(row=7, column=1)[0].invoke()
        with score_window() as window:
            self.assertEqual(window.overlay_mode.get(), "标准")
            self.assertEqual(window.limits[0], 46.5)
            self.assertEqual(app.score_grade(45, window.limits)[0], "SS")

    def test_overlay_content_and_grade_colors(self):
        with score_window() as window:
            window.echo = Echo(3, (), (StatRow("暴击", 10.5, "10.5%"),
                                       StatRow("暴击伤害", 21, "21%")),
                               anchors=(StatAnchor(.8, .4), StatAnchor(.8, .45)))
            window.render()
            grade, color = app.score_grade(window.score.current_score)
            self.assertEqual(window.grade.cget("text"), grade)
            self.assertEqual(window.current_label.cget("fg"), color)
            for mode, count in (("详细", 10), ("标准", 4), ("极简", 1)):
                window.overlay._paint(1600, 900, window.echo, window.score, "模板", mode=mode)
                canvas = window.overlay.canvas
                labels = [(canvas.itemcget(i, "text"), canvas.itemcget(i, "fill"))
                          for i in canvas.find_all() if canvas.type(i) == "text"]
                self.assertEqual(len(labels), count)
                self.assertIn("· " + grade, labels[0][0])
                self.assertEqual(labels[0][1], color)
                if mode != "详细":
                    self.assertIn("双暴", labels[0][0])
                if mode != "极简":
                    self.assertIn(window.score.advice, [text for text, _ in labels])
            window.echo = None
            window.render()
            self.assertEqual(window.grade.cget("text"), "")

    def test_enhancement_summary_stays_between_stats_and_inventory(self):
        echo = Echo(3, (StatRow("导电伤害加成", 6, ""), StatRow("攻击", 20, "")), (),
                    anchors=(StatAnchor(.13, .25), StatAnchor(.13, .29)))
        result = calculate_echo_score(default_template(), 3, echo.main_rows, (), target=35)
        score = replace(result, potential_score=49.97, potential_score_probability=.000001)
        template = "雷主-通用（1309）（沿用上次）"
        with score_window() as window:
            overlay = window.overlay
            canvas = overlay.canvas
            for w, h in ((640, 360), (1280, 720), (1600, 900), (1920, 1080), (3440, 1440), (3840, 2160)):
                for mode in ("分析", "暂估", "极简", "标准", "详细"):
                    with self.subTest(size=(w, h), mode=mode):
                        if mode == "分析":
                            overlay._paint(w, h, None, None, None, status="正在分析新声骸…")
                        elif mode == "暂估":
                            overlay._paint(w, h, replace(echo, review="复核中"), score, template)
                        else:
                            overlay._paint(w, h, echo, score, template, mode=mode)
                        items = canvas.find_all()
                        box = [i for i in items if canvas.type(i) == "rectangle"][-1]
                        x1, _, x2, _ = canvas.coords(box)
                        self.assertGreaterEqual(x1, round(w * .35))
                        self.assertLessEqual(x2, round(w * .525))
                        texts = items[items.index(box)+1:]
                        for item in texts:
                            left, _, right, _ = canvas.bbox(item)
                            self.assertGreaterEqual(left, x1)
                            self.assertLessEqual(right, x2)
                        if mode in ("标准", "详细"):
                            self.assertIn("理论最高 49.97  达成概率 < 0.001%",
                                          [canvas.itemcget(i, "text") for i in texts])

    def test_completed_echo_keeps_summary_centered_on_details(self):
        echo = Echo(3, (), (), anchors=(StatAnchor(.8, .3),))
        score = replace(calculate_echo_score(default_template(), 3, (), ()),
                        potential_score=6.88, potential_score_probability=1)
        with score_window() as window:
            overlay = window.overlay
            overlay._paint(1600, 900, echo, score, "安娜-通用（沿用上次）")
            lines = [i for i in overlay.canvas.find_all() if overlay.canvas.type(i) == "text"]
            merged = [i for i in lines if "理论最高" in overlay.canvas.itemcget(i, "text")]
            self.assertEqual(len(merged), 1)
            self.assertEqual(overlay.canvas.itemcget(merged[0], "text"), "理论最高 6.88  达成概率 100.00%")
            self.assertEqual(overlay.canvas.coords(merged[0])[0], 800)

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
            window.selector.choose("守岸人-通用")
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

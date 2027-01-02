from contextlib import contextmanager
from dataclasses import replace
import json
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
        for timer in root.tk.call("after", "info"):
            root.after_cancel(timer)
        root.destroy()


class TestTemplatePreferences(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.path = Path(directory) / "cache" / "score-preferences.json"
        self.enterContext(patch.object(app, "TEMPLATE_PREFERENCES", self.path))

    def test_loadout_temporarily_overrides_manual_template(self):
        with score_window() as window:
            window.select_template("安娜")
            before = self.path.read_bytes()
            window.open_loadout()
            window.loadout.set_account("123456789")
            self.assertTrue(window.effective_auto_match)
            self.assertTrue(window.selector.instate(["disabled"]))
            self.assertEqual(window.selector.get(), "自动匹配 · 角色声骸总分")
            window.select_template("自动匹配")
            for role, name in (("1312", "锁暝"), ("1511", "露西")):
                echo = Echo(3, (StatRow("攻击", 100, "100"),), (),
                            context_role_id=role, equipped_slot=0)
                window.loadout.observe(echo)
                self.assertEqual(window.loadout.data.template, name)
            window.loadout.close()
            self.assertFalse(window.effective_auto_match)
            self.assertFalse(window.selector.instate(["disabled"]))
            self.assertEqual(window.selector.get(), "安娜")
            self.assertEqual(self.path.read_bytes(), before)

    def test_restore_on_secondary_and_reset_when_outside_work_area(self):
        primary = (0, 0, 1920, 1040)
        secondary = (-1600, -200, 0, 700)
        for point in ((-1600, -200), (-400, 100), (1520, 440)):
            self.assertEqual(app.startup_position(point, 400, 600, [primary, secondary]), point)
        for point in (None, (-400, 100), (1521, 440), (20, 441), (30, -1)):
            self.assertEqual(app.startup_position(point, 400, 600, [primary]), (760, 48))

    def test_main_window_remembers_last_move_and_resets_invalid_coordinates(self):
        with score_window() as window:
            root = window.root
            root.deiconify()
            root.update_idletasks()
            root.geometry("+51+53")
            root.update_idletasks()
            window.remember_position()
        with score_window() as window:
            self.assertTrue(window.root.geometry().endswith("+51+53"))
            window.save_preferences()
        saved = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(saved["window_position"], [51, 53])
        for invalid in ([99999, -99999], ["x", 3], [False, 12], [1]):
            saved["window_position"] = invalid
            self.path.write_text(json.dumps(saved), encoding="utf-8")
            with score_window() as window:
                self.assertTrue(window.root.geometry().endswith("+48"))

    def test_legacy_thresholds_are_ignored_and_removed_on_save(self):
        self.path.parent.mkdir()
        for value in (0, 20, 100, "invalid"):
            self.path.write_text(json.dumps(dict(threshold=value, threshold_mode="fixed", target=42)),
                                 encoding="utf-8")
            with score_window() as window:
                self.assertEqual(window.target, 42)
                self.assertFalse(hasattr(window, "threshold_input"))
                window.echo = Echo(3, (), ())
                window.apply_goals()
                self.assertTrue(window.score.continue_tuning)
                self.assertIn("建议继续", window.score.advice)
            saved = json.loads(self.path.read_text(encoding="utf-8"))
            self.assertNotIn("threshold", saved)
            self.assertNotIn("threshold_mode", saved)

    def test_about_checks_both_sources_on_each_visit(self):
        with score_window() as window, patch("threading.Thread") as worker:
            window.root.deiconify()
            window.root.update()
            window.open_about()
            window.root.update()
            self.assertEqual(window.checking, {"program", "templates"})
            window.start_checks()
            self.assertEqual(worker.call_count, 2)
            window.update_checks.put(("program", False))
            window.update_checks.put(("templates", True))
            window.poll()
            self.assertEqual(window.update_status.get(), "")
            self.assertEqual(window.program_button.cget("text"), "更新软件")
            self.assertEqual(window.update_button.cget("text"), "●  更新角色评分模板")
            window.open_settings()
            window.root.update()
            window.open_about()
            window.root.update()
            self.assertEqual(worker.call_count, 4)
            window.update_checks.put(("program", None))
            window.update_checks.put(("templates", False))
            window.poll()
            self.assertEqual(window.update_status.get(), "软件检查失败")
            self.assertEqual(window.update_button.cget("text"), "更新角色评分模板")
            self.assertFalse(window.available_updates)

    def test_template_check_delivers_notice_and_ignores_late_results(self):
        with score_window() as window, patch.object(app, "find_git", return_value=Path("git.exe")), \
                patch.object(app.subprocess, "check_output", return_value=b"AVAILABLE") as check:
            window.checking.add("templates")
            window.check_templates()
            self.assertIn("--check-installed", check.call_args.args[0])
            self.assertFalse(window.available_updates)
            window.poll()
            self.assertEqual(window.update_notice.cget("text"), "评分模板有更新")
            window.show_update_notice("templates", False)
            window.update_checks.put(("templates", True))
            window.poll()
            self.assertFalse(window.available_updates)
            check.side_effect = OSError("offline")
            window.check_templates()
            self.assertEqual(window.update_checks.get_nowait(), ("templates", None))

    def test_template_picker_arrow_has_a_larger_click_target(self):
        with score_window() as window:
            root, selector = window.root, window.selector
            root.deiconify()
            root.update()
            y = selector.winfo_height() // 2
            arrow = [x for x in range(selector.winfo_width()) if selector.identify(x, y).endswith("downarrow")]
            self.assertGreaterEqual(len(arrow), 22)
            selector.event_generate("<ButtonPress-1>", x=arrow[0] + 1, y=y)
            self.assertTrue(selector._is_open())
            self.assertEqual(selector.suggestions.get(0), "自动匹配")
            self.assertEqual(selector.suggestions.get(1), "露希尔")

    def test_template_selector_clears_selection_and_restores_text_on_blur(self):
        with score_window() as window:
            root, selector = window.root, window.selector
            root.deiconify()
            root.update()

            selector.focus_force()
            root.update()
            self.assertTrue(selector.selection_present())
            window.goal_button.focus_set()
            root.update()
            self.assertEqual(root.focus_get(), window.goal_button)
            self.assertFalse(selector.selection_present())

            selector.focus_set()
            root.update()
            selector.set("守岸")
            selector.selection_range(0, "end")
            self.assertTrue(selector._is_open())
            window.rows.event_generate("<ButtonPress-1>", x=2, y=2)
            root.update()
            self.assertEqual(root.focus_get(), root)
            self.assertEqual(selector.get(), "自动匹配")
            self.assertFalse(selector.selection_present())
            self.assertFalse(selector._is_open())

    def test_missing_template_and_background_notice(self):
        with score_window() as window, patch.object(window, "start_update") as update:
            selector = window.selector
            old = selector.selected
            selector.set("查询不存在的角色")
            selector._show(selector.get())
            self.assertTrue(selector._is_open())
            self.assertEqual(window.tabs.select(), str(window.echo_tab))
            selector._confirm(None)
            self.assertEqual(window.tabs.select(), str(window.about))
            self.assertEqual(selector.get(), old)
            self.assertIn("查询不存在的角色", window.template_note.get())
            update.assert_not_called()
            window.update_button.invoke()
            update.assert_called_once_with("templates")
            window.checking.add("program")
            window.update_checks.put(("program", True))
            window.poll()
            self.assertEqual(window.root.title(), window.base_title)
            self.assertEqual(window.update_notice.winfo_manager(), "grid")
            window.checking.add("templates")
            window.update_checks.put(("templates", True))
            window.poll()
            self.assertEqual(window.update_notice.cget("text"), "程序和模板有更新")
            self.assertEqual(window.program_button.cget("text"), "●  更新软件")
            self.assertEqual(window.update_button.cget("text"), "●  更新角色评分模板")
            window.show_update_notice("program", False)
            self.assertEqual(window.update_notice.cget("text"), "评分模板有更新")
            window.show_update_notice("templates", False)
            self.assertFalse(window.update_notice.winfo_manager())
            self.assertEqual(window.update_status.get(), "无更新")
            window.root.update_idletasks()
            heading = window.program_button.master.grid_slaves(row=0)[0]
            title, status = heading.winfo_children()
            self.assertEqual(title.winfo_reqheight(), status.winfo_reqheight())
            self.assertEqual(title.winfo_y(), status.winfo_y())
            self.assertEqual(window.root.title(), window.base_title)

    def test_bottom_corners_scale_window_and_stat_table_together(self):
        from types import SimpleNamespace

        with score_window() as window:
            root, table, sizing = window.root, window.rows, window.window_scale
            root.deiconify()
            root.geometry("+250+0")
            root.update()
            self.assertEqual(root.resizable(), (0, 0))
            font = window.cells[0][0].cget("font")
            row_height = window.cells[-1][0].winfo_height()
            with patch.object(sizing, "work_areas", return_value=[(0, 0, 1920, 1800)]):
                press = SimpleNamespace(x_root=500, y_root=600)
                grow = SimpleNamespace(x_root=600, y_root=750)
                left_edge = root.winfo_x()
                with patch.object(sizing, "redraw", wraps=sizing.redraw) as redraw:
                    sizing.start(press, "right")
                    sizing.motion(grow)
                    root.update()
                    self.assertTrue(sizing.placeholder.winfo_ismapped())
                    self.assertFalse(window.tabs.winfo_ismapped())
                    self.assertGreater(root.winfo_width(), sizing.width)
                    self.assertEqual(window.cells[0][0].cget("font"), font)
                    redraw.assert_not_called()
                    sizing.finish(grow)
                    root.update()
                    self.assertFalse(sizing.placeholder.winfo_ismapped())
                    self.assertTrue(window.tabs.winfo_ismapped())
                    redraw.assert_called_once()
                self.assertEqual(root.winfo_x(), left_edge)
                self.assertGreater(root.winfo_width(), sizing.width)
                self.assertEqual(root.winfo_height(), round(sizing.height * sizing.factor))
                self.assertGreater(window.cells[-1][0].winfo_height(), row_height)
                self.assertNotEqual(window.cells[0][0].cget("font"), font)
                self.assertFalse(any(widget.winfo_manager() for widget in window.roll_widgets))
                right_edge = root.winfo_x() + root.winfo_width()
                sizing.start(press, "left")
                sizing.finish(SimpleNamespace(x_root=900, y_root=100))
                root.update()
                self.assertEqual(root.winfo_x() + root.winfo_width(), right_edge)
                self.assertEqual((root.winfo_width(), root.winfo_height()), (sizing.width, sizing.height))
                self.assertEqual(window.cells[-1][0].winfo_height(), row_height)

    def test_goals_keep_table_position_across_recognition(self):
        with score_window() as window:
            window.root.deiconify()
            positions = set()
            window.root.geometry("390x700")
            window.target = 50
            for count in (None, 0, 4, 5, None):
                rows = tuple(StatRow(name, value, "") for name, value in
                             (("暴击", 7.5), ("暴击伤害", 15), ("生命", 320), ("攻击", 40), ("防御", 50)))
                window.echo = None if count is None else Echo(1, (), rows[:count])
                window.render()
                window.root.update()
                panel = window.forecast_label.master
                self.assertEqual(window.forecast_label.cget("font"), window.advice_label.cget("font"))
                self.assertLessEqual(window.advice_label.winfo_y() + window.advice_label.winfo_height(),
                                     window.forecast_label.winfo_y())
                self.assertLessEqual(window.advice_label.winfo_reqwidth(), window.advice_label.winfo_width())
                self.assertLessEqual(window.forecast_label.winfo_x() + window.forecast_label.winfo_width(),
                                     window.goal_button.winfo_x())
                if count == 4:
                    self.assertIn("建议换胚子", window.advice.get())
                    self.assertIn("达标率 0.00%", window.forecast.get())
                for label in window.detail_titles:
                    card = label.master
                    detail = card.grid_slaves(row=1, column=1)[0]
                    score = card.grid_slaves(row=0, column=1)[0]
                    self.assertEqual(detail.winfo_x(), score.winfo_x())
                positions.add((panel.winfo_height(), window.rows.winfo_y()))
            self.assertEqual(len(positions), 1)

    def test_tab_hit_areas_stay_aligned_when_selected(self):
        with score_window() as window:
            tabs = window.tabs
            window.root.deiconify()
            positions = []
            for index in range(4):
                tabs.select(index)
                window.root.update()
                positions.append([tabs.tk.call(tabs, "identify", "tab", x, 15) for x in range(tabs.winfo_width())])
            self.assertTrue(all(row == positions[0] for row in positions))

    def test_tabs_keep_selection_during_pull_updates(self):
        from wuwa_score.convene import Pulls

        with score_window() as window:
            tabs = window.tabs
            self.assertEqual([tabs.tab(tab, "text") for tab in tabs.tabs()], ["声骸", "抽数", "设置", "关于"])
            window.root.deiconify()
            window.goal_button.invoke()
            self.assertEqual(tabs.select(), str(window.settings))
            window.pulls = Pulls(160, 320, 2, 3, 4)
            window.render()
            self.assertEqual(tabs.select(), str(window.settings))
            tabs.select(window.pull_tab)
            window.root.update()
            canvas = window.pull_panel

            def labels():
                return [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]

            self.assertIn("8 抽", labels())
            window.pulls = None
            window.render()
            self.assertNotIn("8 抽", labels())
            self.assertIn("等待识别唤取资源", labels())
            window.show_update_notice("program", True)
            window.update_notice.invoke()
            self.assertEqual(tabs.select(), str(window.about))

    def test_custom_weights_fit_settings_tab(self):
        with score_window() as window:
            window.root.deiconify()
            window.open_settings()
            window.strategy_input.set("自定义")
            window.show_strategy()
            window.root.update()
            self.assertTrue(window.weight_panel.winfo_ismapped())
            gpu = window.gpu_button
            self.assertTrue(gpu.winfo_ismapped())
            self.assertLessEqual(gpu.winfo_y() + gpu.winfo_reqheight(), gpu.master.winfo_height())

    def test_compact_dashboard_and_settings(self):
        self.path.parent.mkdir()
        self.path.write_text('{"overlay_mode":"极简"}', encoding="utf-8")
        with score_window() as window:
            self.assertEqual(window.tabs.select(), str(window.echo_tab))
            window.open_settings()
            window.echo = Echo(3, (StatRow("导电伤害加成", 6, ""), StatRow("攻击", 20, "")), (),
                               anchors=(StatAnchor(.13, .25), StatAnchor(.13, .29)))
            window.target_input.set("35")
            window.apply_goals()
            self.assertEqual(window.tabs.select(), str(window.echo_tab))
            self.assertIn("达标率", window.forecast.get())
            self.assertNotIn("期望", window.forecast.get())
            self.assertEqual(window.advice.get(), f"{window.score.current_score:.2f} 分 · 建议继续")
            self.assertEqual(window.forecast.get(), "≥ 35 分 · 达标率 2.38%")
            self.assertRegex(window.potential_probability.get(), r"^1/\d+[千万亿]?$")
            self.assertTrue(window.score.continue_tuning)
            self.assertNotIn("overlay_mode", json.loads(self.path.read_text(encoding="utf-8")))
            window.overlay._paint(1600, 900, window.echo, window.score, "模板")
            canvas = window.overlay.canvas
            lines = [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]
            self.assertIn(window.advice.get(), lines)
            self.assertEqual(window.double_crit.get(), "12.82% (5/39)")
            self.assertIn("双暴概率 12.82% (5/39)", lines)
            self.assertFalse(any("期望" in line or "门槛" in line for line in lines))
            window.target_input.set("40")
            window.apply_goals()
            self.assertRegex(window.forecast.get(), r"达标率 1/\d+$")

    def test_policy_ignores_stale_result_and_reuses_latest(self):
        main = (StatRow("导电伤害加成", 15.6, ""), StatRow("攻击", 52, ""))
        rows = (StatRow("生命%", 7.9, ""), StatRow("生命", 390, ""))
        with score_window() as window:
            window.echo = Echo(3, main, rows)
            window.target_input.set("35")
            window.apply_goals()
            self.assertEqual(window.strategy, "节省调谐器")
            self.assertIsNone(window.score.continue_tuning)
            first = window.policy_job
            for strategy in ("均衡", "珍惜胚子"):
                window.strategy_input.set(strategy)
                window.apply_goals()
                self.assertIs(window.policy_job, first)
            first[1].result(timeout=5)
            window.poll_policy()
            self.assertIsNone(window.score.continue_tuning)
            window.policy_job[1].result(timeout=5)
            window.poll_policy()
            self.assertTrue(window.score.continue_tuning)
            window.strategy_input.set("节省调谐器")
            window.apply_goals()
            self.assertIsNone(window.policy_job)
            self.assertFalse(window.score.continue_tuning)
            self.assertTrue(window.advice.get().endswith("建议换胚子"))
            window.echo = replace(window.echo, sub_rows=rows[:1])
            window.render()
            self.assertTrue(window.score.continue_tuning)
            self.assertIsNone(window.policy_job)

    def test_depth_saves_and_refines_only_the_current_echo(self):
        main = (StatRow("导电伤害加成", 15.6, ""), StatRow("攻击", 52, ""))
        rows = (StatRow("生命%", 7.9, ""), StatRow("生命", 390, ""))
        with score_window() as window:
            self.assertEqual(window.depth, "标准")
            window.echo = Echo(3, main, rows)
            window.target_input.set("35")
            window.depth_input.set("深入")
            window.apply_goals()
            window.policy_job[1].result(timeout=5)
            window.poll_policy()
            self.assertFalse(window.score.continue_tuning)
            self.assertIsNone(window.score.blank_threshold)
            cancel = window.policy_cancel
            window.echo = replace(window.echo, sub_rows=rows[:1])
            window.render()
            self.assertTrue(cancel.is_set())
            window.policy_job[1].result(timeout=5)
            window.poll_policy()
            window.policy_job[1].result(timeout=5)
            window.poll_policy()
            self.assertTrue(window.score.continue_tuning)
            self.assertLess(window.score.blank_threshold, 20)
            self.assertIsNone(window.policy_job)
        with score_window() as window:
            self.assertEqual(window.depth, "深入")
            self.assertEqual(window.depth_box.get(), "深入")

    def test_custom_resource_values_are_validated_and_restored(self):
        with score_window() as window, patch.object(app.messagebox, "showerror") as error:
            window.strategy_input.set("自定义")
            window.show_strategy()
            window.target_input.set("35")
            window.weight_inputs[1].set("0")
            window.apply_goals()
            error.assert_called_once()
            self.assertEqual(window.target, 40)
            window.weight_inputs[1].set("2.5")
            window.apply_goals()
        with score_window() as window:
            self.assertEqual(window.strategy, "自定义")
            self.assertEqual(window.custom_weights, (20, 2.5, 0))
            self.assertEqual(window.target, 35)

    def test_restart_blocks_during_update_and_recovers_from_launch_failure(self):
        with score_window() as window, patch.object(app, "launch_after_exit") as launch, \
                patch.object(app.messagebox, "showerror") as error:
            window.update_job = object()
            window.restart_button.invoke()
            launch.assert_not_called()
            window.update_job = None
            launch.side_effect = OSError("failed")
            window.restart_button.invoke()
            error.assert_called_once()
            self.assertFalse(window.restarting)
            self.assertTrue(window.restart_button.instate(["!disabled"]))
            launch.side_effect = None
            with patch.object(window.root, "destroy") as destroy:
                window.restart_button.invoke()
                window.restart_button.invoke()
                destroy.assert_called_once()
                self.assertTrue(window.restarting)
                self.assertEqual(launch.call_count, 2)

    def test_update_can_restart_now_or_later(self):
        from io import BytesIO
        from unittest.mock import Mock
        for now in (True, False):
            with score_window() as window, patch.object(window, "restart") as restart:
                process = Mock()
                process.poll.return_value = 0
                window.restart_button.state(["disabled"])
                window.update_job = process, BytesIO(b"PROGRAM_UPDATED"), "program", "更新软件"
                window.poll_update()
                self.assertTrue(window.restart_button.instate(["!disabled"]))
                dialog = window.root.grab_current()
                self.assertEqual(dialog.title(), "重启生效")
                buttons = dialog.winfo_children()[-1].winfo_children()
                self.assertEqual(str(buttons[0].cget("default")), "active")
                buttons[0 if now else 1].invoke()
                self.assertEqual(restart.called, now)
                self.assertIsNone(window.root.grab_current())

    def test_topmost_propagates_to_owned_dialogs(self):
        with score_window() as window:
            window.root.deiconify()
            window.topmost.set(True)
            window.toggle_topmost()
            window.root.update()
            for _ in range(2):
                window.open_settings()
                window.root.update()
                self.assertTrue(window.root.attributes("-topmost"))
                window.tabs.select(window.echo_tab)
            window.open_settings()
            window.open_analysis()
            window.root.update_idletasks()
            window.edit_grades()
            grades = window.root.grab_current()
            for enabled in (True, False, True):
                window.topmost.set(enabled)
                window.toggle_topmost()
                window.root.update_idletasks()
                for child in (window.root, window.analysis.window, grades):
                    self.assertEqual(bool(child.attributes("-topmost")), enabled)
            window.prompt_restart()
            dialog = window.root.grab_current()
            window.root.update_idletasks()
            self.assertTrue(dialog.attributes("-topmost"))
            dialog.winfo_children()[-1].winfo_children()[1].invoke()
            self.assertEqual(window.root.grab_current(), grades)

    def test_restore_switches_before_scanner_starts(self):
        with score_window() as window:
            for button in (window.overlay_button, window.topmost_button):
                self.assertEqual(button.winfo_toplevel(), window.root)
                self.assertTrue(button.instate(("selected",)))
                button.invoke()
            window.gpu_selected.set(True)
            window.select_gpu()
        with score_window() as window:
            self.assertFalse(window.root.attributes("-topmost"))
            self.assertFalse(window.overlay_enabled.get())
            self.assertFalse(window.topmost_button.instate(("selected",)))
            self.assertFalse(window.overlay_button.instate(("selected",)))
            self.assertTrue(window.prefer_gpu.is_set())

    def test_gpu_default_waits_for_model_and_respects_explicit_cpu(self):
        from wuwa_score.scanner import GpuStatus

        with score_window() as window:
            self.assertEqual(window.gpu_button.winfo_toplevel(), window.root)
            self.assertTrue(window.prefer_gpu.is_set())
            self.assertFalse(window.gpu_selected.get())
            self.assertTrue(window.gpu_button.instate(("disabled",)))
            self.assertIn("正在检测", window.gpu_status.get())
            window.updates.put(GpuStatus(True))
            window.poll()
            self.assertIn("正在加载", window.gpu_status.get())
            self.assertFalse(window.gpu_selected.get())
            window.update_gpu_status(GpuStatus(True, active=True))
            self.assertTrue(window.gpu_selected.get())
            self.assertEqual(window.gpu_status.get(), "OCR · GPU")
            window.gpu_button.invoke()
            self.assertFalse(window.prefer_gpu.is_set())

        with score_window() as window:
            self.assertFalse(window.prefer_gpu.is_set())
            window.update_gpu_status(GpuStatus(True))
            self.assertEqual(window.gpu_status.get(), "OCR · CPU")
            window.gpu_button.invoke()
            self.assertTrue(window.prefer_gpu.is_set())
            window.update_gpu_status(GpuStatus(False))
            self.assertTrue(window.gpu_button.instate(("disabled",)))
            self.assertFalse(window.gpu_selected.get())
            self.assertFalse(window.prefer_gpu.is_set())
            window.save_preferences()

        with score_window() as window:
            self.assertTrue(window.prefer_gpu.is_set())

    def test_automatic_template_shows_confirmed_match_and_falls_back_to_generic(self):
        echo = Echo(3, (), (StatRow("暴击", 10.5, "10.5%"),), anchors=(StatAnchor(.8, .35),))
        with score_window() as window:
            self.assertEqual(window.selector.get(), "自动匹配")
            self.assertEqual(window.selector.choices[0], "自动匹配")
            window.echo = echo
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配")
            self.assertEqual(window.overlay_template, default_template())
            self.assertEqual(window.active_template, default_template())

            match = replace(echo, context_role_id="1308")
            window.echo = replace(match, review="复核中")
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配")

            window.echo = match
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配 · 丽贝卡")
            window.overlay._paint(1600, 900, match, window.score, window.overlay_template)
            canvas = window.overlay.canvas
            labels = [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]
            self.assertIn("丽贝卡", labels)
            self.assertIn(" (自动匹配)", labels)

            window.echo = None
            window.render()
            window.echo = echo
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配")
            self.assertEqual(window.overlay_template, default_template())
            window.policy_job[1].result(timeout=5)
            window.poll_policy()
            self.assertEqual(calculate_echo_score(default_template(), 3, (), echo.sub_rows), window.score)

            window.selector.set("守岸人")
            window.selector._show("守岸人")
            window.echo = replace(echo, equipped_names=("露西",), context_role_id="1308")
            window.render()
            self.assertEqual(window.selector.get(), "守岸人")
            window.selector._cancel(None)
            self.assertEqual(window.selector.get(), "自动匹配 · 丽贝卡")
            self.assertFalse(self.path.exists())

    def test_optional_sonata_match_is_temporary_and_yields_to_role_context(self):
        from concurrent.futures import Future

        echo = Echo(3, (StatRow("导电伤害加成", 30, ""),), (), anchors=(StatAnchor(.8, .35),))
        with score_window() as window:
            window.echo = replace(echo, context_role_id="1308")
            window.render()
            window.echo = echo
            window.remember_echo(echo)
            window.render()
            self.assertEqual(window.active_template, default_template())

            future = Future()
            future.set_result(("熔光熊", "衔梦照世之心"))
            window.detail_job = future, echo, window.history[0]
            window.poll_details()
            self.assertEqual(window.selector.get(), "自动匹配 · 心")
            self.assertEqual(window.overlay_template, "心 (自动匹配)")
            self.assertEqual(window.score, calculate_echo_score("心", 3, echo.main_rows, ()))
            self.assertEqual(window.roll_key[0], "心")
            self.assertFalse(self.path.exists())

            enriched = window.echo
            window.echo = replace(enriched, context_role_id="1312")
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配 · 锁暝")
            window.echo = replace(enriched, context_role_id="1312", equipped_names=("丽贝卡",))
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配 · 锁暝")
            window.echo = enriched
            window.selector.choose("安娜")
            self.assertEqual(window.active_template, "安娜")

    def test_same_echo_keeps_set_template_through_tuning_and_upgrade(self):
        from wuwa_score.recognition import TextBox
        from wuwa_score.scanner import Update

        main = (StatRow("攻击%", 9.3, "9.3%"), StatRow("生命", 1185, "1185"))
        rows = (StatRow("防御%", 10, "10.0%"), StatRow("攻击", 40, "40"))
        detail = Echo(1, main, rows, anchors=(StatAnchor(.8, .23),),
                      echo_name="爆爆飞弹犬", set_name="血棘权欲之路")
        tuning = Echo(1, main, rows, anchors=(StatAnchor(.11, .25),),
                      title=TextBox("爆爆飞弾犬", .1, .13, .19, .04))
        with score_window() as window:
            def show(echo):
                window.updates.put(Update("识别", echo=echo))
                window.poll()

            window.target = 35
            show(detail)
            window.policy_job[1].result(timeout=5)
            window.poll_policy()
            self.assertEqual(window.active_template, "安娜")
            self.assertEqual(window.score.current_score, 9)
            self.assertFalse(window.score.continue_tuning)
            before = window.score
            window.updates.put(Update("切页", clear=True, analyzing=True))
            window.poll()
            show(replace(tuning, review="复核中"))
            show(tuning)
            self.assertEqual(window.score, before)
            self.assertEqual(window.overlay_template, "安娜 (自动匹配)")
            upgraded = replace(tuning, main_rows=(StatRow("攻击%", 12.2, ""), StatRow("生命", 1550, "")),
                               sub_rows=rows + (StatRow("暴击", 7.5, ""),))
            show(upgraded)
            self.assertEqual(window.active_template, "安娜")
            show(replace(upgraded, context_role_id="1308"))
            self.assertEqual(window.active_template, "丽贝卡")
            show(replace(upgraded, sub_rows=rows + (StatRow("暴击", 8.1, ""),)))
            self.assertEqual(window.active_template, default_template())

    def test_switching_inventory_keeps_template_until_current_set_is_known(self):
        from concurrent.futures import Future
        from wuwa_score.scanner import Update

        main = (StatRow("攻击%", 9.3, ""), StatRow("生命", 1185, ""))
        first = Echo(1, main, (StatRow("攻击", 40, ""),), anchors=(StatAnchor(.8, .23),),
                     set_name="血棘权欲之路")
        second = replace(first, set_name="", sub_rows=(StatRow("暴击", 7.5, ""),))
        with score_window() as window:
            def show(update):
                window.updates.put(update)
                window.poll()

            def start_details():
                job = Future()
                with patch.object(window.detail_pool, "submit", return_value=job):
                    window.roll_due = None
                    window.detail_due = -1
                    window.poll_details()
                return job

            show(Update("详情", echo=first))
            show(Update("切换", clear=True, analyzing=True))
            self.assertEqual(window.active_template, "安娜")
            show(Update("复核", echo=replace(second, review="复核中")))
            self.assertEqual(window.overlay_template, "安娜 (自动匹配)")
            show(Update("详情", echo=second, detail=object()))
            self.assertEqual(window.overlay_template, "安娜 (自动匹配)")
            self.assertEqual(window.echo.set_name, "")
            self.assertEqual(window.score.current_score, calculate_echo_score("安娜", 1, main, second.sub_rows).current_score)
            old = start_details()
            show(Update("详情", echo=replace(second, sub_rows=()), detail=object()))
            old.set_result(("熔光熊", "衔梦照世之心"))
            window.poll_details()
            self.assertEqual(window.active_template, "安娜")
            job = start_details()
            job.set_result(("熔光熊", "衔梦照世之心"))
            window.poll_details()
            self.assertEqual(window.active_template, "心")
            show(Update("详情", echo=second, detail=object()))
            self.assertEqual(window.active_template, "心")
            job = start_details()
            job.set_result(("", ""))
            window.poll_details()
            self.assertEqual(window.active_template, default_template())

    def test_late_set_ocr_only_enriches_matching_tuning_panel(self):
        from concurrent.futures import Future
        from wuwa_score.scanner import Update

        main = (StatRow("攻击%", 9.3, ""), StatRow("生命", 1185, ""))
        detail = Echo(1, main, (StatRow("攻击", 40, ""),), anchors=(StatAnchor(.8, .23),))
        with score_window() as window:
            for name in ("爆爆飞弹犬", "熔光熊"):
                future = Future()
                with patch.object(window.detail_pool, "submit", return_value=future):
                    window.updates.put(Update("详情", echo=detail, detail=object()))
                    window.poll()
                    window.updates.put(Update("切页", clear=True, analyzing=True))
                    window.poll()
                    window.detail_due = -1
                    window.roll_due = None
                    window.poll_details()
                    tuning = replace(detail, anchors=(StatAnchor(.1, .25),), echo_name=name)
                    window.updates.put(Update("强化", echo=tuning))
                    window.poll()
                    future.set_result(("爆爆飞弹犬", "血棘权欲之路"))
                    window.poll_details()
                    expected = "安娜" if name == "爆爆飞弹犬" else default_template()
                    self.assertEqual(window.active_template, expected)

    def test_analysis_tracks_current_template_and_pin_across_transitions(self):
        from types import SimpleNamespace
        with score_window() as window:
            window.open_analysis()
            view = window.analysis
            self.assertEqual(view.index, 3)
            view.tabs[3].invoke()
            self.assertIn("基准", view.note.get())
            view.tabs[2].invoke()
            self.assertIn("各角色模板", view.note.get())
            self.assertFalse(view.table.get_children())
            first = Echo(3, (), (StatRow("暴击", 7.5, "7.5%"),))
            window.echo = first
            window.render()
            top = view.table.get_children()[0]
            name = view.table.item(top, "values")[1]
            view.table.focus(top)
            view.choose(SimpleNamespace(keysym="Return"))
            self.assertEqual(window.manual_template, name)
            self.assertFalse(window.auto_match)
            self.assertEqual([tab["text"] for tab in view.tabs], ["档位出率", "最近浏览", "角色排行", "固定对比"])
            window.select_template("雷主（女漂）")
            rows = {view.table.item(row, "values")[1]: row for row in view.table.get_children()}
            self.assertIn("雷主", rows)
            view.table.focus(rows["雷主"])
            view.choose(SimpleNamespace(keysym="Return"))
            self.assertEqual(window.manual_template, "雷主（女漂）")
            window.toggle_pin()
            self.assertEqual(view.index, 1)
            window.echo = None
            window.render()
            self.assertIsNone(window.pinned_score)
            self.assertFalse(view.table.get_children())
            window.echo = Echo(4, (), ())
            window.select_template("露西")
            self.assertEqual(window.pinned_score, calculate_echo_score("露西", 3, (), first.sub_rows))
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
            view.switch(2)
            self.assertEqual(len(view.table.get_children()), 100)
            view.table.selection_set(view.table.get_children()[0])
            view.preview_history(None)
            self.assertIn("攻击 1", view.note.get())
            view.table.focus(view.table.get_children()[0])
            view.choose(SimpleNamespace(keysym="Return"))
            self.assertEqual(window.pinned, oldest)
            view.switch(2)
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
            window.analysis.tabs[2].invoke()
            preview = replace(echo, review="复核中")
            window.updates.put(Update("暂估", echo=preview, sequence=2))
            with patch.object(app, "calculate_echo_score", side_effect=AssertionError):
                window.poll()
            self.assertFalse(window.analysis.table.get_children())
            self.assertFalse(window.history)
            self.assertEqual(window.forecast.get(), "")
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

    def test_grade_dialog_survives_restart(self):
        with score_window() as window:
            window.edit_grades()
            dialog = window.root.grab_current()
            entry = dialog.grid_slaves(row=1, column=1)[0]
            entry.delete(0, "end")
            entry.insert(0, "46.5")
            dialog.grid_slaves(row=7, column=1)[0].invoke()
        with score_window() as window:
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
            window.overlay._paint(1600, 900, window.echo, window.score, "模板")
            canvas = window.overlay.canvas
            labels = [(canvas.itemcget(i, "text"), canvas.itemcget(i, "fill"))
                      for i in canvas.find_all() if canvas.type(i) == "text"]
            self.assertEqual(len(labels), 9)
            self.assertIn("· " + grade, labels[0][0])
            self.assertEqual(labels[0][1], color)
            self.assertIn(f"{window.score.current_score:.2f} 分 · {window.score.advice}", [text for text, _ in labels])
            window.echo = None
            window.render()
            self.assertEqual(window.grade.cget("text"), "")

    def test_loadout_keeps_details_when_clicking_slots_before_ocr_completes(self):
        from concurrent.futures import Future
        from wuwa_score.loadout import read_records
        from wuwa_score.scanner import Update

        main = (StatRow("攻击%", 18, "18%"), StatRow("生命", 2280, "2280"))
        echo = Echo(1, main, (StatRow("暴击", 7.5, "7.5%"),), anchors=(StatAnchor(.8, .23),),
                    context_role_id="1413")
        with score_window() as window:
            window.open_loadout()
            loadout = window.loadout
            jobs = [Future() for _ in range(5)]
            for job in jobs:
                job.set_running_or_notify_cancel()
            with patch.object(window.detail_pool, "submit", side_effect=jobs) as submit:
                for slot in (1, 2, 3, 3):
                    window.updates.put(Update("详情", echo=replace(echo, equipped_slot=slot),
                                              account="123456789", detail=object()))
                window.poll()
                self.assertEqual(submit.call_count, 4)
                self.assertIn("正在读取槽位 2、3、4", loadout.damage_panel.status.cget("text"))
                for i in (3, 2, 0, 1):
                    jobs[i].set_result((f"声骸{i}", "清邪荡煞之心"))
                    window.poll_details()
                self.assertEqual(loadout.selected, 3)
                self.assertEqual(window.echo.echo_name, "声骸3")
                records = read_records(loadout.path)["1413"]["slots"]
                self.assertEqual([item["name"] for item in records[1:4]], ["声骸0", "声骸1", "声骸3"])
                self.assertTrue(all(item["set"] == "清邪荡煞之心" for item in records[1:4]))
                window.updates.put(Update("详情", echo=replace(echo, equipped_slot=4),
                                          account="123456789", detail=object()))
                window.poll()
                loadout.set_account("987654321")
                jobs[4].set_result(("过期", "清邪荡煞之心"))
                window.poll_details()
                self.assertFalse(loadout.data.slots)
                self.assertFalse(loadout.path.exists())

    def test_loadout_overlay_waits_for_an_echo(self):
        from wuwa_score.capture import GameWindow

        game = GameWindow(1, (0, 0, 1600, 900))
        with (score_window() as window, patch.object(app, "foreground_game", return_value=game),
              patch.object(window.overlay, "show") as show, patch.object(window.overlay, "hide") as hide):
            window.open_loadout()
            window.loadout.set_account("123456789")
            window.loadout.select_role("1312")
            window.game = game
            window.refresh_overlay()
            show.assert_not_called()
            hide.assert_called()

            window.echo = Echo(3, (), ())
            window.refresh_overlay()
            show.assert_called_once_with(game, loadout=window.loadout.overlay_state(False))

            show.reset_mock()
            hide.reset_mock()
            window.echo = None
            window.analyzing = True
            window.refresh_overlay()
            show.assert_called_once_with(game, loadout=window.loadout.overlay_state(True))
            hide.assert_not_called()

            show.reset_mock()
            window.analyzing = False
            window.refresh_overlay()
            hide.assert_called_once()
            window.analyzing = True
            window.refresh_overlay()
            show.assert_not_called()

    def test_overlay_shows_only_action(self):
        from wuwa_score.capture import GameWindow
        game = GameWindow(1, (0, 0, 1600, 900))
        with score_window() as window, patch.object(app, "foreground_game", return_value=game):
            window.game = game
            window.target = 50
            window.echo = Echo(3, (), (), anchors=(StatAnchor(.8, .35),))
            window.render()
            overlay = window.overlay
            canvas = overlay.canvas

            def labels():
                return [canvas.itemcget(item, "text") for item in canvas.find_all() if canvas.type(item) == "text"]

            with patch.object(overlay.window, "deiconify"), patch("wuwa_score.overlay._user32.SetWindowPos"):
                window.refresh_overlay()
                self.assertEqual(labels()[1], "0.00 分 · 建议换胚子")
                self.assertNotIn("理论上限不足", labels())
                window.target = 0
                window.render()
                window.refresh_overlay()
                self.assertEqual(labels()[1], "0.00 分 · 建议保留")
                self.assertNotIn("已达标", labels())
    def test_overlay_shows_scored_advice_without_target_odds(self):
        echo = Echo(3, (), (), anchors=(StatAnchor(.13, .25),))
        score = replace(calculate_echo_score(default_template(), 3, (), (), target=35),
                        potential_score=45.47, potential_score_probability=.000001, target_probability=.0102)
        with score_window() as window:
            overlay = window.overlay
            for suffix in (" (指定)", " (自动)"):
                overlay._paint(1600, 900, echo, score, "安娜" + suffix,
                               roll_hint="下条最佳 暴击 · 中位值 +9.68 分")
                canvas = overlay.canvas
                lines = {canvas.itemcget(i, "text"): canvas.itemcget(i, "font")
                         for i in canvas.find_all() if canvas.type(i) == "text"}
                primary = overlay.text_font
                secondary = overlay.summary_font
                self.assertLess(abs(secondary.cget("size")), abs(primary.cget("size")))
                self.assertEqual(primary.cget("weight"), "bold")
                self.assertEqual(secondary.cget("weight"), "normal")
                self.assertEqual(list(lines.values())[1:-2], [str(primary), *[str(secondary)] * 3])
                self.assertEqual(list(lines)[1], f"{score.current_score:.2f} 分 · {score.advice.split(' · ')[0]}")
                self.assertFalse(any("达标率" in line for line in lines))
                self.assertIn("下条最佳 暴击 · 中位值 +9.68 分", lines)
                self.assertEqual(list(lines)[-3], "下条最佳 暴击 · 中位值 +9.68 分")
                self.assertEqual(lines["安娜评分"], str(primary))
                self.assertEqual(lines[suffix], str(secondary))

    def test_enhancement_summary_stays_between_stats_and_inventory(self):
        echo = Echo(3, (StatRow("导电伤害加成", 6, ""), StatRow("攻击", 20, "")), (),
                    anchors=(StatAnchor(.13, .25), StatAnchor(.13, .29)))
        result = calculate_echo_score(default_template(), 3, echo.main_rows, (), target=35)
        score = replace(result, potential_score=49.97, potential_score_probability=.000001)
        template = "雷主（男漂）"
        with score_window() as window:
            overlay = window.overlay
            canvas = overlay.canvas
            for w, h in ((640, 360), (1280, 720), (1600, 900), (1920, 1080), (3440, 1440), (3840, 2160)):
                for mode in ("分析", "暂估", "详细"):
                    with self.subTest(size=(w, h), mode=mode):
                        if mode == "分析":
                            overlay._paint(w, h, None, None, None, status="正在分析新声骸…")
                        elif mode == "暂估":
                            overlay._paint(w, h, replace(echo, review="复核中"), score, template)
                        else:
                            overlay._paint(w, h, echo, score, template,
                                           roll_hint="下条最佳 暴击 · 中位值 +10.52 分")
                        items = canvas.find_all()
                        box = [i for i in items if canvas.type(i) == "rectangle"][-1]
                        x1, _, x2, _ = canvas.coords(box)
                        self.assertGreaterEqual(x1, round(w * .35))
                        self.assertLessEqual(x2, round(w * .525))
                        texts = items[items.index(box)+1:]
                        previous_bottom = 0
                        for item in texts:
                            left, top, right, bottom = canvas.bbox(item)
                            self.assertGreaterEqual(left, x1)
                            self.assertLessEqual(right, x2)
                            self.assertGreaterEqual(top, previous_bottom)
                            previous_bottom = bottom
                        if mode == "详细":
                            self.assertIn("理论最高 49.97 分 · 概率 1/100万",
                                          [canvas.itemcget(i, "text") for i in texts])

    def test_template_stat_priorities_and_element(self):
        rows = tuple(StatRow(name, 10, "") for name in ("暴击", "暴击伤害", "攻击%", "生命%", "防御%"))
        for template, priority in (("散华", 2), ("卡提希娅", 3), ("渊武", 4)):
            main = (StatRow(rows[priority].stat_name, 18, ""), StatRow("生命", 2280, ""))
            result = calculate_echo_score(template, 1, main, rows)
            self.assertFalse(result.main_warning)
            self.assertEqual(result.row_styles[:4], ("main", "main", "core", "core"))
            self.assertEqual(result.row_styles[2 + priority], "core")
        self.assertEqual(calculate_echo_score("白芷", 1, (), rows).row_styles,
                         ("muted", "muted", "muted", "core", "muted"))
        main = (StatRow("衍射伤害加成", 30, ""), StatRow("攻击", 100, ""))
        self.assertFalse(calculate_echo_score("今汐", 3, main, ()).main_warning)
        self.assertIn("冷凝", calculate_echo_score("散华", 3, main, ()).main_warning)
        self.assertFalse(calculate_echo_score("通用", 3, main, ()).main_warning)

    def test_row_scores_go_from_gray_to_blue(self):
        from wuwa_score.overlay import score_ink

        for style in ("main", "invalid", "core", "useful"):
            colors = [score_ink(style, points, None, None)[0] for points in (0, 4, 8, 12, 16, 17)]
            self.assertEqual(colors[0], "#989898")
            self.assertEqual(colors[-1], "#58DEFF")
            channels = [bytes.fromhex(color[1:]) for color in colors]
            blueness = [blue - max(red, green) for red, green, blue in channels]
            self.assertTrue(all(a < b for a, b in zip(blueness, blueness[1:])))

    def test_invalid_main_replaces_advice_and_colors_window_and_overlay(self):
        from wuwa_score.overlay import TIER_COLORS, score_ink

        main = (StatRow("防御%", 22.8, ""), StatRow("生命", 2280, ""))
        rows = tuple(StatRow(name, value, "") for name, value in
                     (("暴击", 7.5), ("生命%", 7.9), ("攻击", 40), ("暴击伤害", 15), ("攻击%", 7.9)))
        anchors = tuple(StatAnchor(.8, .24 + i * .04) for i in range(7))
        with score_window("散华-主/副c") as window:
            for review, count in (("复核中", 3), ("", 3), ("", 5)):
                window.echo = Echo(1, main, rows[:count], anchors=anchors[:2+count], review=review)
                window.render()
                warning = "主词条疑似无效" if review else "主词条无效"
                self.assertIn(warning, window.advice.get())
                self.assertIsNone(window.roll_key)
                tags = window.score.row_styles
                self.assertEqual(window.cells[0][3].cget("text"), "0.00")
                self.assertEqual(window.cells[0][3].cget("fg"), "#989898")
                self.assertEqual(window.cells[2][2].cget("text"), "3档")
                self.assertEqual(window.cells[2][2].cget("fg"), TIER_COLORS[0])
                self.assertEqual(window.cells[2][3].cget("fg"),
                                 score_ink("core", window.score.row_scores[2], None, None)[0])
                self.assertIn("bold", window.cells[2][3].cget("font"))
                self.assertEqual(window.cells[3][3].cget("fg"),
                                 score_ink("muted", 0, None, None)[0])
                window.overlay._paint(1600, 900, window.echo, window.score, "模板",
                                      roll_hint="下条最佳 暴击", gain="" if review else "本次 +1 分")
                canvas = window.overlay.canvas
                lines = [(canvas.itemcget(i, "text"), canvas.itemcget(i, "fill"))
                         for i in canvas.find_all() if canvas.type(i) == "text"]
                self.assertTrue(any(warning in line for line, _ in lines))
                self.assertFalse(any("建议继续" in line or line.startswith("下条最佳 ") for line, _ in lines))
                if not review:
                    self.assertIn("本次 +1 分", dict(lines))
                for points, tag in zip(window.score.row_scores, tags):
                    self.assertIn((f"{points:.2f}", score_ink(tag, points, None, None)[0]), lines)
            window.manual_template = "渊武"
            window.render()
            self.assertNotIn("无效", window.advice.get())

    def test_tuning_gain_replaces_prediction_once_for_new_confirmed_rows(self):
        from wuwa_score.capture import GameWindow
        from wuwa_score.recognition import TextBox
        game = GameWindow(1, (0, 0, 1600, 900))
        title = TextBox("隐迹铁影", .11, .13, .18, .04)
        main = (StatRow("热熔伤害加成", 6, ""), StatRow("攻击", 20, ""))
        rows = (StatRow("暴击伤害", 12.6, ""), StatRow("共鸣效率", 10.8, ""))
        anchors = tuple(StatAnchor(.13, .253 + i * .04) for i in range(4))
        with score_window() as window, patch("wuwa_score.overlay.monotonic", return_value=0) as now:
            overlay = window.overlay
            def show(count, name=title, review="", template="安娜"):
                echo = Echo(3, main, rows[:count], anchors=anchors[:2+count], title=name, review=review)
                score = calculate_echo_score(template, 3, main, echo.sub_rows, target=35)
                overlay.show(game, echo, score, template, roll_hint="下条最佳 暴击")
                canvas = overlay.canvas
                return [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]
            with patch.object(overlay.window, "deiconify"), patch("wuwa_score.overlay._user32.SetWindowPos"):
                show(0)
                self.assertNotIn("本次 +6.75 分", show(1, review="复核中"))
                self.assertIn("本次 +6.75 分", show(1))
                self.assertIn("本次 +2.89 分", show(2))
                self.assertNotIn("下条最佳 暴击", show(2))
                now.return_value = 1.7
                self.assertIn("下条最佳 暴击", show(2))
                self.assertFalse(overlay.gain)
                show(0)
                show(2, name=replace(title, text="另一件"))
                self.assertFalse(overlay.gain)
                show(0)
                overlay.hide()
                show(2)
                self.assertFalse(overlay.gain)
                show(0)
                self.assertIn("本次 +9.64 分", show(2))

    def test_overlay_fades_only_on_confirmed_stable_scores(self):
        from wuwa_score.capture import GameWindow
        game = GameWindow(1, (0, 0, 1600, 900))
        echo = Echo(3, (), (), anchors=(StatAnchor(.8, .35),))
        with score_window() as window, patch("wuwa_score.overlay.monotonic", return_value=0) as now:
            overlay = window.overlay
            score = calculate_echo_score(default_template(), 3, (), ())
            with patch.object(overlay.window, "deiconify"), patch("wuwa_score.overlay._user32.SetWindowPos"):
                overlay.show(game, echo, score, "模板")
                now.return_value = 2.9
                overlay.show(game, echo, score, "模板", roll_hint="预测")
                self.assertEqual(overlay.opacity, 1)
                now.return_value = 3.25
                with patch.object(overlay, "_paint", side_effect=AssertionError):
                    overlay.show(game, echo, score, "模板", roll_hint="预测")
                self.assertAlmostEqual(overlay.opacity, .91)
                now.return_value = 4
                overlay.show(game, replace(echo, anchors=(StatAnchor(.81, .35),)), score, "模板")
                self.assertAlmostEqual(overlay.window.attributes("-alpha"), .82, delta=.005)
                overlay.show(game, replace(echo, cost=1), score, "模板")
                self.assertEqual(overlay.opacity, 1)
                now.return_value = 8
                overlay.show(game, replace(echo, cost=1), score, "模板")
                self.assertEqual(overlay.opacity, .82)
                overlay.show(game, status="分析中")
                self.assertEqual(overlay.opacity, 1)
                overlay.show(game, replace(echo, review="复核中"), score, "模板")
                self.assertIsNone(overlay.fade_start)
                overlay.hide()
                self.assertIsNone(overlay.fade_key)

    def test_advice_colors_follow_policy_and_actual_outcomes(self):
        from wuwa_score.overlay import advice_color, CONTINUE_COLOR, CAUTION_COLOR, STOP_COLOR
        with score_window() as window:
            window.echo = Echo(3, (), (), anchors=(StatAnchor(.8, .35),))
            window.render()
            score = replace(window.score, target=35, current_score=10, target_probability=.02)
            for keep, expected in ((False, STOP_COLOR), (None, CAUTION_COLOR), (True, CONTINUE_COLOR)):
                self.assertEqual(advice_color(replace(score, continue_tuning=keep)), expected)
            self.assertEqual(advice_color(replace(score, current_score=35)), CONTINUE_COLOR)
            self.assertEqual(advice_color(replace(score, target_probability=0)), STOP_COLOR)
            window.overlay._paint(1600, 900, window.echo, window.score, "模板")
            canvas = window.overlay.canvas
            colors = [canvas.itemcget(i, "fill") for i in canvas.find_all() if canvas.type(i) == "text"
                      and canvas.itemcget(i, "text") == window.advice.get()]
            self.assertEqual(colors, [window.advice_label.cget("fg")])

    def test_prediction_waits_for_stable_score_and_clears_on_switch(self):
        echo = Echo(3, (), (), anchors=(StatAnchor(.8, .35),))
        with score_window() as window, patch.object(app, "monotonic", return_value=1) as now:
            window.echo = echo
            window.render()
            window.poll()
            self.assertEqual(window.roll_hint, "")
            now.return_value = 1.2
            window.poll()
            hint = window.roll_hint
            window.echo = replace(echo, anchors=(StatAnchor(.81, .35),))
            window.render()
            self.assertEqual(window.roll_hint, hint)
            self.assertIsNone(window.roll_due)
            self.assertRegex(hint, r"^下条最佳 .+ · ")
            self.assertIn("中位值 +", hint)
            window.root.deiconify()
            window.root.update()
            title, median, gain = window.roll_title, window.roll_median, window.roll_gain
            name_cell, _, tier_cell, score_cell = window.cells[-1]
            self.assertEqual(window.roll_caption.cget("text"), "下条最佳")
            self.assertTrue(window.roll_name.cget("text"))
            self.assertNotEqual(title.cget("bg"), name_cell.cget("bg"))
            self.assertEqual(window.roll_name.cget("bg"), gain.cget("bg"))
            self.assertEqual(median.cget("text"), "中位值")
            self.assertRegex(gain.cget("text"), r"^\+\d+\.\d{2}$")
            self.assertEqual(median.winfo_width(), tier_cell.winfo_width())
            for prediction, stat in zip((title, median, gain), (name_cell, tier_cell, score_cell)):
                self.assertEqual(prediction.winfo_x(), stat.winfo_x())
                self.assertLessEqual(prediction.winfo_reqwidth(), prediction.winfo_width())
            self.assertGreaterEqual(window.details.winfo_y(), window.rows.winfo_y() + window.rows.winfo_height())
            window.overlay._paint(1600, 900, echo, window.score, "模板", roll_hint=hint)
            canvas = window.overlay.canvas
            lines = [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]
            self.assertTrue(any(line.startswith("下条最佳 ") and " · 中位值 +" in line for line in lines))
            self.assertEqual(sum("达标率" in line for line in lines), 0)
            window.echo = replace(echo, review="复核中")
            window.render()
            self.assertEqual(window.roll_hint, "")
            self.assertTrue(all(not widget.winfo_manager() for widget in window.roll_widgets))
            self.assertIsNone(window.roll_due)
            window.echo = echo
            window.render()
            window.echo = None
            window.render()
            now.return_value = 2
            window.poll()
            self.assertEqual(window.roll_hint, "")

    def test_five_confirmed_substats_replace_probabilities_with_results(self):
        rows = tuple(StatRow(n, v, "") for n, v in (
            ("暴击", 7.5), ("暴击伤害", 15), ("攻击%", 8.6), ("攻击", 40), ("防御", 50)))
        echo = Echo(3, (), rows, anchors=tuple(StatAnchor(.8, .3 + i * .04) for i in range(5)))
        with score_window() as window:
            window.echo = echo
            window.render()
            self.assertEqual(window.potential_title.cget("text"), "目标分")
            self.assertEqual(window.double_crit.get(), "已集齐")
            self.assertEqual(window.forecast.get(), "")
            canvas = window.overlay.canvas
            for points, result in ((41.23, "超出 6.23 分"), (35, "刚好达标"), (33.9, "还差 1.10 分")):
                score = replace(window.score, current_score=points, target=35)
                window.overlay._paint(1600, 900, echo, score, "模板")
                items = canvas.find_all()
                box = [i for i in items if canvas.type(i) == "rectangle"][-1]
                labels = [canvas.itemcget(i, "text") for i in items[items.index(box)+1:]]
                grade = app.score_grade(points)[0]
                self.assertEqual(labels[:2], [f"{points:.2f} 分 · {grade} · 双暴", f"目标 35 分 · {result}"])
                self.assertEqual(len(labels), 3)
                self.assertFalse(any("概率" in line or "理论最高" in line for line in labels))
            window.echo = replace(echo, review="复核中")
            window.render()
            self.assertIn("暂估", window.advice.get())
            window.echo = replace(echo, sub_rows=rows[:4])
            window.render()
            self.assertIn("达标率", window.forecast.get())
            self.assertEqual(window.potential_title.cget("text"), "理论最高")

    def test_summary_anchor_stays_fixed_from_details_through_enhancement(self):
        echo = Echo(3, (), (), anchors=(StatAnchor(.8, .3),))
        score = replace(calculate_echo_score(default_template(), 3, (), ()),
                        potential_score=6.88, potential_score_probability=1)
        with score_window() as window:
            overlay = window.overlay
            overlay._paint(1600, 900, echo, score, "安娜")
            lines = [i for i in overlay.canvas.find_all() if overlay.canvas.type(i) == "text"]
            merged = [i for i in lines if "理论最高" in overlay.canvas.itemcget(i, "text")]
            self.assertEqual(len(merged), 1)
            self.assertEqual(overlay.canvas.itemcget(merged[0], "text"), "理论最高 6.88 分 · 概率 100.00 %")
            self.assertEqual(overlay.canvas.coords(merged[0])[0], 704)
            tuning = replace(echo, anchors=(StatAnchor(.13, .25),))
            for panel, status in ((None, "正在分析新声骸…"), (replace(tuning, review="复核中"), None),
                                  (tuning, None)):
                overlay._paint(1600, 900, panel, score, "模板", status=status)
                self.assertEqual(overlay.canvas.coords(overlay.canvas.find_all()[-1])[0], 704)

    def test_goal_changes_recalculate_and_survive_restart(self):
        with score_window() as window:
            window.echo = Echo(3, (), ())
            window.target_input.set("39.25")
            window.apply_goals()
            self.assertEqual(window.score.target, 39.25)
            self.assertIn("39.25", window.forecast.get())
            window.echo = None
            window.render()
            self.assertFalse(window.advice.get())
        with score_window() as window:
            self.assertEqual(window.target, 39.25)
            window.target_input.set("nan")
            with patch.object(app.messagebox, "showerror") as error:
                window.apply_goals()
                error.assert_called_once()
            self.assertEqual(window.target, 39.25)

    def test_manual_template_and_automatic_choice_survive_restart(self):
        echo = Echo(3, (), (), equipped_names=("露西",))
        with score_window() as window:
            window.echo = echo
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配 · 露西")
            window.selector.choose("守岸人")
            self.assertEqual(window.selector.get(), "守岸人")
            self.assertEqual(window.overlay_template, "守岸人 (指定)")

        stored = json.loads(self.path.read_bytes())
        self.path.write_text(json.dumps({**stored, "template": "守岸人-通用"}), encoding="utf-8")
        with score_window() as window:
            self.assertEqual(window.selector.get(), "守岸人")
            window.echo = echo
            window.render()
            self.assertEqual(window.active_template, "守岸人")
            window.selector._move(1)
            self.assertEqual(window.selector.suggestions.get(0), "自动匹配")
            window.selector._highlight(0)
            window.selector._confirm(None)
            self.assertEqual(window.selector.get(), "自动匹配 · 露西")

        with score_window("丽贝卡-通用") as window:
            self.assertEqual(window.selector.get(), "丽贝卡")
            self.assertEqual(window.active_template, "丽贝卡")
            window.save_preferences()

        with score_window() as window:
            window.echo = Echo(3, (), (), set_name="未知套装")
            window.render()
            self.assertEqual(window.selector.get(), "自动匹配")
            self.assertEqual(window.active_template, default_template())

    def test_weight_reload_keeps_generic_fallback_available(self):
        with score_window() as window:
            window.echo = Echo(3, (), (), equipped_names=("露西",))
            window.render()
            window.echo = Echo(3, (), ())
            with (patch.object(app, "reload_templates", return_value=True),
                  patch.object(app, "template_names", return_value=[default_template()])):
                window.reload_updated_templates("更新角色评分模板")
            self.assertEqual(window.selector.get(), "自动匹配")
            self.assertEqual(window.active_template, default_template())

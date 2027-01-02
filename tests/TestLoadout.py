from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw

from wuwa_score.convene import PlayerIdReader
from wuwa_score.loadout import Loadout, LoadoutWindow, read_records
from wuwa_score.ocr import EchoReader
from wuwa_score.overlay import ScoreOverlay, loadout_grade, score_grade
from wuwa_score.preferences import DEFAULT_LIMITS
from wuwa_score.recognition import Echo, StatRow, TextBox
from wuwa_score.scoring import current_points


def sample(slot):
    return Echo((4, 3, 3, 1, 1)[slot], (StatRow("攻击", 20, "20"),),
                (StatRow("暴击", 8.1, "8.1%"),), context_role_id="1312", equipped_slot=slot)


class TestLoadout(unittest.TestCase):
    def test_uid_requires_consistent_digits_and_invalidates_on_change(self):
        model = Mock()
        reader = PlayerIdReader()
        image = Image.new("RGB", (1600, 900), "white")
        model.text_recognizer.return_value = [("123456789", .99), ("123456780", .99)]
        self.assertIsNone(reader.read(image, model))
        model.text_recognizer.return_value = [("123456789", .99)] * 2
        self.assertEqual(reader.read(image, model), "123456789")
        self.assertEqual(reader.read(image, model), "123456789")
        self.assertEqual(model.text_recognizer.call_count, 2)
        self.assertIsNone(reader.read(Image.new("RGB", image.size), model))
        model.text_recognizer.return_value = [("987654321", .99)] * 2
        self.assertEqual(reader.read(image, model), "987654321")

    def test_slot_must_be_selected_and_equipped(self):
        with patch("wuwa_score.ocr.DetailOcr"):
            reader = EchoReader()
        reader.fast_enabled = False
        reader._left_header = Mock(return_value={"替换声骸"})
        reader._read_panel = Mock(return_value=replace(sample(0), equipped_slot=None))
        image = Image.new("RGB", (1600, 900))
        ImageDraw.Draw(image).ellipse((57, 490, 127, 560), outline="#f5ea9c", width=3)
        for action, expected in (("替换", None), ("卸下", 3)):
            reader._read_boxes = Mock(return_value=[TextBox(action, .8, .91, .94, .012)])
            self.assertEqual(expected, reader.read(image, prefer_tuning=False).equipped_slot)

    def test_worn_slot_recovers_missed_switch_from_qiuyuan_to_anna(self):
        window = self.make_window()
        for slot in range(5):
            window.observe(replace(sample(slot), context_role_id="1411"))
        self.assertTrue(window.data.saved)
        with patch("wuwa_score.ocr.DetailOcr"):
            reader = EchoReader()
        reader.fast_enabled = False
        reader.resonator.active = True
        reader.resonator.slot_role = reader.resonator.role = "1411"
        reader.resonator.matches = 3
        reader._left_header = Mock(return_value={"COST", "12/12"})
        reader._read_panel = Mock(return_value=replace(sample(0), equipped_slot=None))
        image = Image.new("RGB", (1600, 900))
        ImageDraw.Draw(image).ellipse((46, 160, 138, 252), outline="#f5ea9c", width=3)
        for action, expected in (("替换", "仇远"), ("卸下", "安娜")):
            reader._read_boxes = Mock(return_value=[TextBox(t, .8, .91, .94, .012)
                                                    for t in ("安娜装配中", action)])
            echo = reader.read(image, prefer_tuning=False)
            window.observe(echo)
            self.assertEqual(echo.automatic_template, "仇远")
            self.assertEqual(echo.equipped_template, "安娜")
            self.assertEqual(window.data.template, expected)
        self.assertEqual(list(window.data.slots), [0])
        self.assertEqual(window.data.role, "1213")
        self.assertIn("1411", read_records(window.path))
        self.assertEqual(reader.resonator.confirmed, "1411")
        self.assertEqual(reader.resonator.slot_role, "1411")
        window.observe(replace(echo, echo_name="海维夏"), source=echo)
        self.assertEqual(window.data.slots[0]["name"], "海维夏")
        window.close()
        self.assertEqual(reader.read(image, prefer_tuning=False).automatic_template, "仇远")

    def test_collect_once_per_slot_and_one_role(self):
        data = Loadout()
        for slot in (2, 2, 1, 0):
            self.assertFalse(data.collect(sample(slot)))
        self.assertEqual(len(data.slots), 3)
        for changes in (dict(context_role_id="1511"), dict(review="复核中"), dict(equipped_slot=None),
                        dict(equipped_names=("露西",)), dict(cost=4)):
            self.assertTrue(data.collect(replace(sample(3), **changes)))
        for slot in (4, 3):
            self.assertFalse(data.collect(sample(slot)))
        self.assertEqual(data.total, round(sum(current_points("锁暝", sample(i)) for i in range(5)), 2))

    def test_xwuid_loadout_grades(self):
        for score, label in ((119.99, "C"), (120, "B"), (150, "A"), (175, "S"), (184.32, "S"),
                             (195, "SS"), (210, "SSS")):
            self.assertEqual(loadout_grade(score)[0], label)

    def make_window(self):
        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        owner = SimpleNamespace(root=root, limits=DEFAULT_LIMITS, auto_match=True, topmost=tk.BooleanVar(value=False),
                                rescan=Mock(), close_loadout=Mock())
        path = Path(self.enterContext(TemporaryDirectory())) / "loadouts.json"
        window = LoadoutWindow(owner, path)
        window.set_account("123456789")
        return window

    def test_auto_switch_during_collection_and_after_save(self):
        window = self.make_window()
        old = sample(0)
        window.observe(old)
        window.select_role("1312")
        self.assertEqual(list(window.data.slots), [0])
        for changes in (dict(review="复核中"), dict(equipped_slot=None), dict(equipped_names=("锁暝",))):
            window.observe(replace(old, context_role_id="1511", **changes))
            self.assertEqual(window.data.role, "1312")
        window.select_role("1511")
        self.assertEqual(window.data.slots, {})
        for slot in range(5):
            window.observe(replace(sample(slot), context_role_id="1511"))
        self.assertTrue(window.data.saved)
        window.select_role("1511")
        self.assertEqual(len(window.data.slots), 5)
        window.observe(sample(3))
        self.assertEqual(window.data.role, "1312")
        self.assertEqual(list(window.data.slots), [0, 3])
        window.observe(replace(old, echo_name="过期名称"), source=old)
        self.assertEqual(window.data.slots[0]["name"], "")
        self.assertIn("1511", read_records(window.path))
        window.owner.rescan.set.assert_not_called()

    def test_restore_and_update_only_one_slot_per_account(self):
        window = self.make_window()
        for i in range(5):
            window.observe(sample(i))
        original = read_records(window.path)["1312"]["slots"]
        window.close()
        window = LoadoutWindow(window.owner, window.legacy_path)
        window.set_account("123456789")
        window.select_role("1312")
        self.assertEqual(len(window.data.slots), 5)
        self.assertTrue(all(window.overlay_state(False)[1]))
        changed = replace(sample(2), sub_rows=(StatRow("暴击", 9.3, "9.3%"),))
        window.observe(changed)
        updated = read_records(window.path)["1312"]["slots"]
        self.assertEqual([i for i in range(5) if updated[i] != original[i]], [2])
        self.assertEqual(window.data.total, round(sum(s["points"] for s in updated), 2))
        path = window.path
        window.set_account(None)
        window.observe(sample(1))
        self.assertFalse(window.data.slots)
        window.set_account("987654321")
        window.select_role("1312")
        self.assertFalse(window.data.slots)
        window.observe(sample(1))
        window.observe(replace(changed, echo_name="过期名称"), source=changed)
        self.assertEqual(list(window.data.slots), [1])
        self.assertEqual(read_records(path)["1312"]["slots"], updated)
        window.set_account("123456789")
        window.select_role("1312")
        self.assertEqual(list(window.data.slots.values()), updated)

    def test_legacy_import_keeps_current_slots(self):
        window = self.make_window()
        legacy = Loadout()
        for i in range(5):
            legacy.collect(sample(i))
        legacy.save(window.legacy_path)
        window.observe(replace(sample(2), echo_name="当前声骸"))
        window.list_saved()
        window.history.current(1)
        with patch("wuwa_score.loadout.messagebox.askyesno", return_value=True):
            window.show_saved(None)
        self.assertEqual(window.data.slots[2]["name"], "当前声骸")
        self.assertEqual(len(window.data.slots), 5)
        self.assertTrue(window.live)

    def test_history_returns_to_live_on_new_role(self):
        window = self.make_window()
        for i in range(5):
            window.observe(sample(i))
        window.list_saved()
        window.history.current(0)
        window.show_saved(None)
        window.observe(replace(sample(2), context_role_id=None, equipped_names=("露西",)))
        self.assertTrue(window.live)
        self.assertEqual(window.data.role, "1511")
        self.assertEqual(list(window.data.slots), [2])

    def test_window_overlay_and_saved_record(self):
        window = self.make_window()
        owner, path = window.owner, window.path
        overlay = ScoreOverlay(owner.root)
        canvas = overlay.canvas

        def texts():
            return [canvas.itemcget(i, "text") for i in canvas.find_all() if canvas.type(i) == "text"]

        overlay._paint_loadout(1600, 900, *window.overlay_state(False))
        self.assertEqual([s for s in texts() if s.startswith("槽位")], [f"槽位{i}" for i in range(1, 6)])
        for slot in (4, 1, 3, 2, 0):
            echo = sample(slot)
            window.observe(echo)
            overlay._paint_loadout(1600, 900, *window.overlay_state(False))
            self.assertEqual([s for s in texts() if s.startswith("槽位")],
                             [f"槽位{i+1}" for i in range(5) if i not in window.data.slots])
            self.assertIn("攻击", texts())
            self.assertNotIn("攻击 20", texts())
            self.assertEqual(window.rows[slot][3].cget("text"), "攻击 20")
        self.assertEqual(len(read_records(path)["1312"]["slots"]), 5)
        labels = texts()
        self.assertIn("评级", labels)
        summary = ("总分", f"{window.data.total:.2f}", loadout_grade(window.data.total)[0])
        positions = [(canvas.itemcget(i, "text"), canvas.coords(i))
                     for i in canvas.find_all() if canvas.type(i) == "text"]
        for value, column in zip(summary, ("主词条", "评分", "评级")):
            header_x, header_y = next(coords for text, coords in positions if text == column)
            self.assertTrue(any(text == value and x == header_x and y < header_y
                                for text, (x, y) in positions))
        self.assertEqual(window.grade.cget("text"), loadout_grade(window.data.total)[0])
        for i, item in window.data.slots.items():
            grade = score_grade(item["points"], owner.limits)[0]
            self.assertEqual(window.rows[i][5].cget("text"), grade)
            self.assertIn(grade, labels)
        window.observe(replace(echo, echo_name="鸣钟之龟"), source=echo)
        self.assertEqual("鸣钟之龟", read_records(path)["1312"]["slots"][0]["name"])
        total = window.data.total
        window.start()
        window.list_saved()
        window.history.current(0)
        window.show_saved(None)
        self.assertEqual(total, window.data.total)
        self.assertFalse(window.live)
        window.close()

from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from wuwa_score.damage import Settings, calculate, catalog, prepare, resolve_echo_name, weapon_options
from wuwa_score.loadout import Loadout, LoadoutWindow, read_records
from wuwa_score.overlay import ScoreOverlay
from wuwa_score.preferences import DEFAULT_LIMITS
from wuwa_score.recognition import Echo, StatRow


def sample(role="1102"):
    data = Loadout(role=role, template="散华")
    for i, (name, cost, main, secondary) in enumerate([
        ("振铎乐师", 3, "冷凝伤害加成 30%", "攻击 100"),
        ("辉萤军势", 4, "暴击伤害 44%", "攻击 150"),
        ("刺玫菇", 3, "冷凝伤害加成 30%", "攻击 100"),
        ("咕咕河豚", 1, "攻击% 18%", "生命 2280"),
        ("遁地鼠", 1, "攻击% 18%", "生命 2280"),
    ]):
        data.slots[i] = dict(name=name, cost=cost, main=main, secondary=secondary, points=35,
                             set="凝夜白霜", stats=["暴击 7.5%", "暴击伤害 15.0%", "攻击% 8.6%", "共鸣解放 7.9%", "攻击 40"])
    return data


class TestDamage(unittest.TestCase):
    def test_reference(self):
        request, msg = prepare(sample())
        self.assertFalse(msg)
        self.assertEqual(request.weapon, "21020015")
        rows = calculate(request)
        self.assertEqual(len(rows), 6)
        self.assertEqual((rows[2].crit, rows[2].expected, rows[2].team), ("54,236", "42,923", False))
        self.assertEqual((rows[5].crit, rows[5].expected, rows[5].team), ("95,690", "82,620", True))
        self.assertEqual(calculate(replace(request, chain=6))[2].expected, "59,007")
        switched = (request.pieces[1], request.pieces[0], *request.pieces[2:])
        self.assertEqual(calculate(replace(request, pieces=switched))[2].expected, "44,972")

    def test_jingran_liberation_chain_threshold(self):
        request = prepare(sample("1212"))[0]
        for chain, expected in [(0, "56,600"), (2, "56,600"), (3, "65,203"), (6, "102,601")]:
            rows = {row.title: row.crit for row in calculate(replace(request, chain=chain))}
            self.assertEqual(rows["共鸣解放·万鬼同葬"], expected, chain)
            if chain in (2, 3):
                self.assertEqual(rows["共鸣技能·往生送"], "36,022")

    def test_qingxiao_mindlock_and_seals(self):
        request = prepare(sample("1413"))[0]
        rows = {row.title: row.crit for row in calculate(request)}
        self.assertEqual(rows["重击·弦剑(满心识)"], "54,761")
        self.assertFalse(any("巨阙灭迹" in title for title in rows))
        rows = {row.title: row.crit for row in calculate(replace(request, chain=3))}
        self.assertEqual(rows["重击·弦剑"], "68,760")
        self.assertEqual(rows["重击·弦剑(满心识)"], "93,737")
        self.assertEqual(rows["巨阙灭迹(满)[1]"], "22,230")
        self.assertEqual(rows["巨阙灭迹(满)[25]"], "42,749")

    def test_special_weapons(self):
        for role, name, first, fifth in (("1110", "栖霞饮露", "44,518", "48,050"),
                                         ("1213", "魇欲", "301,499", "358,249"),
                                         ("1312", "沉冥", "245,610", "352,204")):
            req, _ = prepare(sample(role))
            self.assertEqual(dict(weapon_options(role))[req.weapon], name)
            self.assertEqual(calculate(req)[-1].expected, first)
            self.assertEqual(calculate(replace(req, rank=5))[-1].expected, fifth)

    def test_coverage(self):
        for role, (_, kind) in catalog()["roles"].items():
            with self.subTest(role=role):
                req, _ = prepare(sample(role))
                self.assertTrue(all(catalog()["weapons"][k][1] == kind for k, _ in weapon_options(role)))
                self.assertTrue(calculate(req))
                self.assertTrue(calculate(replace(req, chain=6, rank=5)))

    def test_missing_and_invalid_archive_data(self):
        data = sample()
        data.slots[2]["set"] = "未知"
        data.slots[3]["secondary"] = ""
        self.assertIn("3、4", prepare(data)[1])
        self.assertEqual(Settings.restore(dict(chain=7, rank=0)), Settings())
        data = sample()
        data.damage = Settings("21050015")
        self.assertEqual(prepare(data)[0].weapon, "21020015")

    def test_locked_entries_and_healing(self):
        req = prepare(sample("1307"))[0]
        self.assertNotIn("三链", str(calculate(req)))
        self.assertIn("三链", str(calculate(replace(req, chain=3))))
        self.assertEqual(calculate(prepare(sample("1110"))[0])[0].crit, "—")

    def test_restore_without_rechecking(self):
        data = sample()
        record = dict(slots=list(data.slots.values()), template=data.template, saved="today")
        original = calculate(prepare(data)[0])
        for item in record["slots"]:
            del item["secondary"]
        del data.slots[1]["set"]
        data.slots[2]["name"] = ""
        restored = Loadout.restore(data.role, record)
        self.assertEqual(restored.slots[1]["set"], "凝夜白霜")
        self.assertEqual(calculate(prepare(restored)[0]), original)
        self.assertNotIn("set", data.slots[1])
        del data.slots[0]["set"]
        data.slots[3]["stats"].pop()
        partial = Loadout.restore(data.role, record)
        self.assertIn("待补录槽位 1、4", prepare(partial)[1])

    def test_bear_ocr_and_secondary_name_mismatch(self):
        data = sample("1410")
        data.slots[2].update(name="颶力熊", set="荣斗铸锋之冠")
        record = dict(slots=list(data.slots.values()), template=data.template, saved="today")
        restored = Loadout.restore(data.role, record)
        self.assertEqual(restored.slots[2]["name"], "飓力熊")
        request, message = prepare(restored)
        self.assertFalse(message)
        self.assertEqual(request.pieces[2][:2], (6000097, "飓力熊"))
        restored.slots[2]["name"] = "误识别"
        self.assertEqual(calculate(prepare(restored)[0]), calculate(request))
        restored.slots[0]["name"] = "误识别"
        self.assertIn("待补录槽位 1", prepare(restored)[1])

    def test_primary_ocr_requires_unique_match_with_set_and_cost(self):
        data = sample("1212")
        group = "冥途夜行之灯"
        data.slots[1].update(name="万囤牢·朽躯", set=group)
        data.slots[0], data.slots[1] = data.slots[1], data.slots[0]
        record = dict(slots=list(data.slots.values()), template=data.template, saved="today")
        restored = Loadout.restore(data.role, record)
        self.assertEqual(restored.slots[0]["name"], "万囮牢·朽躯")
        self.assertEqual(prepare(restored)[0].pieces[0][:2], (6000217, "万囮牢·朽躯"))
        self.assertEqual(prepare(data), prepare(restored))
        for cost, label in [(3, group), (4, ""), (4, "凝夜白霜")]:
            self.assertEqual(resolve_echo_name("万囤牢·朽躯", cost, label), "万囤牢·朽躯")
        self.assertEqual(resolve_echo_name("误变幼岩", 1, "彻空冥雷"), "误变幼岩")
        data.slots[0]["name"] = "万囤牢·朽驱"
        self.assertIn("不匹配", prepare(data)[1])

    def test_rescore_preserves_details(self):
        data = sample()
        rows = tuple(StatRow(name, float(value.rstrip("%")), value)
                     for name, value in (text.split() for text in data.slots[0]["stats"]))
        echo = Echo(3, (StatRow("冷凝伤害加成", 30, "30.0%"),), rows,
                    context_role_id=data.role, equipped_slot=0)
        data.slots[0]["points"] = 0
        self.assertFalse(data.collect(echo))
        self.assertEqual(data.slots[0]["name"], "振铎乐师")
        self.assertEqual(data.slots[0]["set"], "凝夜白霜")
        self.assertTrue(prepare(data)[0])

    def test_window(self):
        root = tk.Tk()
        root.attributes("-alpha", 0)
        root.update()
        self.addCleanup(root.destroy)
        path = Path(self.enterContext(TemporaryDirectory()))
        owner = SimpleNamespace(root=root, limits=DEFAULT_LIMITS, topmost=tk.BooleanVar(value=False),
                                close_loadout=Mock())
        data = sample()
        data.slots[0].pop("secondary")
        data.slots[0].pop("set")
        data.save(path / "123456789.json")
        window = LoadoutWindow(owner, path)
        self.addCleanup(window.close)
        window.window.attributes("-alpha", 0)
        panel = window.damage_panel
        window.set_account("123456789")
        window.select_role("1102")
        self.assertEqual(window.data.total, 175)
        self.assertIn("待补录槽位 1", panel.status.cget("text"))
        self.assertIsNone(panel.selected)
        echo = Echo(3, (StatRow("冷凝伤害加成", 30, "30%"), StatRow("攻击", 100, "100")),
                    (StatRow("暴击", 7.5, "7.5%"),), context_role_id="1102", equipped_slot=0,
                    echo_name="振铎乐师")
        window.observe(echo)
        window.observe(replace(echo, set_name="凝夜白霜"), source=echo)
        self.assertEqual(window.data.slots[0]["set"], "凝夜白霜")
        def wait():
            deadline = time.monotonic()+20
            while not panel.selected and time.monotonic() < deadline:
                root.update()
                time.sleep(.02)
            self.assertIsNotNone(panel.selected, panel.status.cget("text"))
        wait()
        self.assertIsNone(panel.timer)
        window.refresh()
        self.assertIsNone(panel.timer)
        panel.tree.selection_set(panel.tree.get_children()[-1])
        root.update()
        self.assertTrue(panel.selected.team)
        chosen = panel.selected.key
        overlay = ScoreOverlay(root)
        overlay._paint_loadout(1600, 900, *window.overlay_state(False))
        texts = [overlay.canvas.itemcget(i, "text") for i in overlay.canvas.find_all()
                 if overlay.canvas.type(i) == "text"]
        for row in panel.results.values():
            self.assertIn(row.title, texts)
            self.assertIn(row.crit, texts)
            self.assertIn(row.expected, texts)
        self.assertEqual(panel.tree.heading("crit", "text"), "暴击伤害")
        self.assertIn("暴击伤害", texts)
        positions = {overlay.canvas.itemcget(i, "text"): overlay.canvas.coords(i)[1]
                     for i in overlay.canvas.find_all() if overlay.canvas.type(i) == "text"}
        self.assertLess(positions[window.hint], positions["期望"])
        self.assertIn("单人", texts)
        self.assertIn("配队", texts)
        self.assertLess(overlay.canvas.bbox("all")[3], 900)
        panel.chain.current(2)
        panel.rank.current(3)
        panel.weapon.current(1)
        panel.chain.event_generate("<<ComboboxSelected>>")
        root.update()
        expected = Settings(panel.options[1][0], 4, 2, chosen)
        self.assertEqual(window.data.damage, expected)
        window.set_account("987654321")
        window.select_role("1102")
        self.assertIsNone(panel.selected)
        self.assertEqual(panel.rank.current(), 0)
        window.set_account("123456789")
        window.select_role("1102")
        self.assertEqual(window.data.damage, expected)
        wait()
        self.assertEqual(panel.selected.key, chosen)
        self.assertEqual(window.sets.cget("text"), "凝夜白霜 × 5")
        win = window.window
        width, height = win.minsize()
        win.geometry(f"{width + 30}x{height}")
        root.update()
        self.assertTrue(panel.scroll.winfo_manager())
        win.geometry(f"{width + 30}x{height + 6 * panel.row_height}")
        root.update()
        self.assertFalse(panel.scroll.winfo_manager())
        self.assertEqual(read_records(window.path)["1102"]["damage"]["rank"], 4)
        window.select_role("1213")
        self.assertIsNone(panel.selected)
        self.assertEqual(panel.weapon.get(), "魇欲")
        self.assertEqual(panel.chain.current(), 0)
        panel.chain.current(6)
        panel.chain.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertEqual(read_records(window.path)["1213"]["damage"]["chain"], 6)
        self.assertFalse(read_records(window.path)["1213"]["saved"])
        window.select_role("1102")
        self.assertEqual(window.data.damage, expected)

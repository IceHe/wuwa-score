"""Collect one confirmed equipped Echo per slot, using a single scoring template."""
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
import json
import logging
import tkinter as tk
from tempfile import TemporaryDirectory
from tkinter import messagebox, ttk

from .convene import _player_id
from .overlay import loadout_grade, score_grade
from .scoring import current_points, role_for_equipped_names, template_for_role_id
from .theme import ACCENT, BG, FONT, MUTED, PANEL, TEXT


def loadout_role(echo):
    # Only a highlighted slot with 卸下 can override a missed roster change.
    # Never write this override back to the shared single-Echo tracker.
    if echo.equipped_slot in range(5) and not echo.review:
        return role_for_equipped_names(echo.equipped_names) or echo.context_role_id
    return echo.context_role_id


@dataclass
class Loadout:
    role: str = ""
    template: str = ""
    slots: dict = field(default_factory=dict)
    saved: str = ""

    @property
    def total(self):
        return round(sum(item["points"] for item in self.slots.values()), 2)

    @property
    def missing(self):
        return "、".join(str(i + 1) for i in range(5) if i not in self.slots)

    def collect(self, echo, *, allow_stale=False):
        if echo.review:
            return "正在复核词条"
        slot = echo.equipped_slot
        if slot not in range(5) or not echo.main_rows:
            return "请点击左侧已装配的声骸"
        role = loadout_role(echo)
        if not role or not template_for_role_id(role):
            return "请返回共鸣者页确认角色"
        if self.role and role != self.role:
            return "角色不一致，未收录"
        template = self.template or template_for_role_id(role)
        points = current_points(template, echo)
        if points is None:
            return "当前模板无法评分"
        other_cost = sum(item["cost"] for i, item in self.slots.items() if i != slot)
        if not allow_stale and other_cost + echo.cost > 12:
            return "总 COST 超过 12，请检查槽位"
        self.role, self.template = role, template
        row = echo.main_rows[0]
        item = dict(cost=echo.cost, main=row.stat_name + " " + row.value_text,
                    points=points, stats=[f"{r.stat_name} {r.value_text}" for r in echo.sub_rows])
        previous = self.slots.get(slot, {})
        same = all(previous.get(key) == value for key, value in item.items())
        item["name"] = echo.echo_name or (previous.get("name", "") if same else "")
        self.slots[slot] = item
        return ""

    @classmethod
    def restore(cls, role, record):
        if not isinstance(record, dict) or not isinstance(record.get("slots"), list) or len(record["slots"]) != 5:
            raise ValueError("Invalid loadout slots")
        slots = {i: item for i, item in enumerate(record["slots"]) if item is not None}
        for item in slots.values():
            if (not isinstance(item, dict) or item.get("cost") not in (1, 3, 4)
                    or not isinstance(item.get("main"), str) or not isinstance(item.get("name"), str)
                    or not isinstance(item.get("points"), (int, float)) or not isinstance(item.get("stats"), list)):
                raise ValueError("Invalid saved Echo")
        return cls(role, record["template"], slots, record["saved"])

    def save(self, path):
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        records = read_records(path)
        records[self.role] = dict(template=self.template, saved=stamp, slots=[self.slots.get(i) for i in range(5)])
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as directory:
            temp = Path(directory) / path.name
            temp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
        self.saved = stamp


def read_records(path):
    if not path.exists():
        return {}
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, dict):
        raise ValueError("Invalid loadout archive")
    return records


class LoadoutWindow:
    def __init__(self, owner, path):
        self.owner, self.legacy_path = owner, path
        self.account = self.path = None
        self.window = win = tk.Toplevel(owner.root, bg=BG)
        win.title("角色声骸总分 · wuwa-score")
        win.transient(owner.root)
        win.attributes("-topmost", owner.topmost.get())
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _: self.close())
        win.resizable(False, False)
        body = tk.Frame(win, bg=BG, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        bar = tk.Frame(body, bg=BG)
        bar.pack(fill="x")
        self.title = tk.Label(bar, bg=BG, fg=TEXT, font=(FONT, 13, "bold"))
        self.title.pack(side="left")
        self.history = ttk.Combobox(bar, state="readonly", width=18, postcommand=self.list_saved)
        self.history.set("查看已保存角色")
        self.history.bind("<<ComboboxSelected>>", self.show_saved)
        self.history.pack(side="right")
        self.uid_label = tk.Label(bar, bg=BG, fg=MUTED, font=(FONT, 9))
        self.uid_label.pack(side="right", padx=10)
        summary = tk.Frame(body, bg=PANEL, padx=14, pady=12)
        summary.pack(fill="x", pady=(14, 8))
        self.points = tk.Label(summary, bg=PANEL, fg=ACCENT, font=(FONT, 17, "bold"))
        self.points.pack(side="left")
        self.grade = tk.Label(summary, bg=PANEL, font=(FONT, 16, "bold"))
        self.grade.pack(side="left", padx=8)
        self.progress = tk.Label(summary, bg=PANEL, fg=TEXT, justify="right", font=(FONT, 10))
        self.progress.pack(side="right")
        self.rows = []
        for i in range(6):
            bg = PANEL if i % 2 else BG
            line = tk.Frame(body, bg=bg, pady=7)
            line.pack(fill="x")
            cells = []
            for j, (label, width) in enumerate(zip(("槽位", "COST", "声骸", "主词条", "评分", "评级"), (5, 6, 17, 19, 8, 6))):
                cell = tk.Label(line, bg=bg, text=label, width=width, anchor=("w" if j in (2, 3) else "center"),
                                fg=MUTED, font=(FONT, 10))
                cell.pack(side="left", padx=4)
                cells.append(cell)
            if i:
                self.rows.append(cells)
        self.note = tk.Label(body, bg=BG, fg=MUTED, font=(FONT, 10), justify="left", anchor="w", height=2)
        self.note.pack(fill="x", pady=(12, 0))
        self.start()

    def set_account(self, account):
        if not account or not _player_id(account):
            account = None
        if account == self.account:
            return
        self.account = account
        self.path = self.legacy_path.parent / "loadouts" / f"{account}.json" if account else None
        self.history["values"] = ()
        self.keys = []
        self.records = {}
        self.start()

    def start(self, role=""):
        self.live = True
        self.history.set("查看已保存角色")
        self.history.state(["!disabled"] if self.account else ["disabled"])
        self.uid_label.config(text=f"UID {self.account}" if self.account else "等待 UID")
        self.last_echo = None
        self.selected = None
        self.dirty = False
        self.data = Loadout(role=role)
        self.hint = "请打开共鸣者的声骸页" if not role else "请点击左侧已装配的声骸"
        if not self.account:
            self.hint = "等待识别右下角特征码"
        elif role:
            try:
                record = read_records(self.path).get(role)
                if record:
                    self.data = Loadout.restore(role, record)
                    self.hint = "已载入存档 · 点击槽位更新"
            except (ValueError, OSError, KeyError, TypeError):
                self.hint = "读取记录失败"
        self.refresh()

    def select_role(self, role):
        if self.account and template_for_role_id(role) and (not self.live or role != self.data.role):
            self.start(role)

    def observe(self, echo, *, source=None):
        if not self.account:
            return
        if source is not None:
            if not self.live or source is not self.last_echo or not echo.echo_name:
                return
            item = self.data.slots[source.equipped_slot]
            if item["name"] == echo.echo_name:
                return
            item["name"] = echo.echo_name
        else:
            role = loadout_role(echo)
            if not role or not template_for_role_id(role):
                return
            if not self.live or role != self.data.role:
                if echo.review or echo.equipped_slot not in range(5) or not echo.main_rows:
                    if self.live and echo.context_role_id and not self.data.role:
                        self.select_role(role)
                    return
                self.select_role(role)
            slot = echo.equipped_slot
            previous = self.data.slots.get(slot)
            error = self.data.collect(echo, allow_stale=bool(self.data.saved))
            if error:
                self.hint = error
                self.refresh()
                return
            self.last_echo = echo
            self.selected = slot
            if previous == self.data.slots[slot] and self.data.saved and not self.dirty:
                self.hint = f"槽位{slot+1} 已核对"
                self.refresh()
                return
        self.dirty = True
        if sum(item["cost"] for item in self.data.slots.values()) > 12:
            self.hint = "COST 超限，请核对其他槽位"
        else:
            try:
                self.data.save(self.path)
                self.dirty = False
                self.hint = f"已更新槽位{self.selected+1}" if not self.data.missing else "还缺槽位 " + self.data.missing
            except (ValueError, OSError):
                logging.exception("Cannot save loadout")
                self.hint = "保存失败，请检查本地缓存文件"
        self.refresh()

    def list_saved(self):
        if not self.account:
            return
        try:
            self.records = read_records(self.path)
            self.keys = list(self.records)
            self.saved_count = len(self.keys)
            labels = [template_for_role_id(role) or role for role in self.keys]
            legacy = read_records(self.legacy_path)
            for role in legacy:
                saved = self.records.get(role)
                if (not saved or None in saved["slots"]) and template_for_role_id(role):
                    self.keys.append(role)
                    labels.append("导入旧档 · " + template_for_role_id(role))
            self.history["values"] = labels
            if not labels:
                self.history.set("暂无已保存角色")
        except (ValueError, OSError, KeyError, TypeError):
            self.history["values"] = ()
            self.history.set("读取记录失败")

    def show_saved(self, event):
        index = self.history.current()
        if not self.account or not 0 <= index < len(self.keys):
            return
        role = self.keys[index]
        if index >= self.saved_count:
            account = self.account
            if not messagebox.askyesno("导入旧档", f"旧档没有 UID。确认将{template_for_role_id(role)}的记录导入 UID {account}？",
                                       parent=self.window) or self.account != account:
                self.history.set("查看已保存角色")
                return
            try:
                imported = Loadout.restore(role, read_records(self.legacy_path)[role])
                current = read_records(self.path).get(role)
                if current:
                    if current["template"] != imported.template:
                        self.history.set("评分模板不同，无法合并")
                        return
                    imported.slots.update(Loadout.restore(role, current).slots)
                if sum(item["cost"] for item in imported.slots.values()) > 12:
                    self.history.set("合并后 COST 超限")
                    return
                imported.save(self.path)
            except (ValueError, OSError, KeyError, TypeError):
                self.history.set("导入失败")
                return
            self.start(role)
            return
        self.start(role)
        if not self.data.saved:
            return
        self.history.set(template_for_role_id(role) or role)
        self.live = False
        self.hint = "保存于 " + self.data.saved
        self.refresh()

    def refresh(self):
        data = self.data
        count = len(data.slots)
        name = template_for_role_id(data.role) or "等待角色"
        self.title.config(text=f"{name} · 整套声骸")
        self.points.config(text=f"{'总分' if count == 5 else '小计'}  {data.total:.2f}")
        grade, color = loadout_grade(data.total) if count == 5 else ("", MUTED)
        self.grade.config(text=grade, fg=color)
        cost = sum(s["cost"] for s in data.slots.values())
        self.progress.config(text=f"{count} / 5 件    COST {cost} / 12\n评分模板  {data.template or '等待识别'}")
        for i, cells in enumerate(self.rows):
            item = data.slots.get(i)
            values = (i+1, "—", "待识别", "—", "—", "—")
            if item:
                level, ink = score_grade(item["points"], self.owner.limits)
                values = (i+1, item["cost"], item["name"] or f"已收录 · {len(item['stats'])} 词条",
                          item["main"], f"{item['points']:.2f}", level)
            for j, (cell, value) in enumerate(zip(cells, values)):
                cell.config(text=value, fg=(ink if j == 5 else ACCENT if j == 4 else TEXT) if item else MUTED)
        note = self.hint or "还缺槽位 " + data.missing
        self.note.config(text=note + "\n按 UID 和角色自动保存。点击已装配声骸，仅更新当前槽位。")

    def overlay_state(self, analyzing):
        data = self.data
        rows = tuple((item["cost"], item["main"], item["points"]) if item else None
                     for item in (data.slots.get(i) for i in range(5)))
        name = template_for_role_id(data.role) or "整套识别"
        hint = self.hint or "还缺槽位 " + data.missing
        if analyzing and self.account and self.live:
            hint = "正在识别…"
        return name, rows, self.selected, hint, self.owner.limits

    def close(self):
        self.window.destroy()
        self.owner.close_loadout()

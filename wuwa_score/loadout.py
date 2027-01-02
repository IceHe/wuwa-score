"""Collect one confirmed equipped Echo per slot, using a single scoring template."""
from dataclasses import dataclass, field
from datetime import datetime
import json
import logging
import tkinter as tk
from tkinter import ttk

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

    def collect(self, echo, manual=None):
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
        template = self.template or manual or template_for_role_id(role)
        points = current_points(template, echo)
        if points is None:
            return "当前模板无法评分"
        if sum(item["cost"] for i, item in self.slots.items() if i != slot) + echo.cost > 12:
            return "总 COST 超过 12，请检查槽位"
        self.role, self.template = role, template
        row = echo.main_rows[0]
        self.slots[slot] = dict(cost=echo.cost, name=echo.echo_name, main=row.stat_name + " " + row.value_text,
                                points=points, stats=[f"{r.stat_name} {r.value_text}" for r in echo.sub_rows])
        return ""

    def save(self, path):
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        records = read_records(path)
        records[self.role] = dict(template=self.template, saved=stamp, slots=[self.slots[i] for i in range(5)])
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_suffix(".tmp")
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
        self.owner, self.path = owner, path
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
        self.owner.rescan.set()

    def start(self, role=""):
        self.data = Loadout(role=role)
        self.live = True
        self.history.set("查看已保存角色")
        self.last_echo = None
        self.selected = None
        self.hint = "进入共鸣者 → 声骸，逐个点击左侧五个槽位"
        if role:
            self.hint = "请逐个点击左侧已装配的声骸"
        self.refresh()

    def select_role(self, role):
        if template_for_role_id(role) and (not self.live or role != self.data.role):
            self.start(role)

    def observe(self, echo, *, source=None):
        # A delayed name belongs only to the slot we just accepted.
        if source is not None:
            if not self.live or source is not self.last_echo or not echo.echo_name:
                return
            self.data.slots[source.equipped_slot]["name"] = echo.echo_name
        else:
            manual = None if self.owner.auto_match else self.owner.manual_template
            role = loadout_role(echo)
            if not self.live or (role and role != self.data.role):
                # Fast transitions can skip the roster. Validate the first worn
                # Echo before discarding progress, including wearer and slot.
                candidate = Loadout()
                if candidate.collect(echo, manual):
                    return
                self.start(candidate.role)
                self.data = candidate
                self.hint = ""
            elif len(self.data.slots) == 5:
                return
            else:
                self.hint = self.data.collect(echo, manual)
            self.last_echo = None if self.hint else echo
            self.selected = None if self.hint else echo.equipped_slot
        if len(self.data.slots) == 5:
            try:
                self.data.save(self.path)
                self.hint = "整套已自动保存，可在右上角查看"
            except (ValueError, OSError):
                logging.exception("Cannot save loadout")
                self.hint = "保存失败，请检查本地缓存文件"
        self.refresh()

    def list_saved(self):
        try:
            self.records = read_records(self.path)
            self.keys = list(self.records)
            self.history["values"] = [template_for_role_id(role) or role for role in self.keys]
            if not self.keys:
                self.history.set("暂无已保存角色")
        except (ValueError, OSError):
            self.history.set("读取记录失败")

    def show_saved(self, event):
        role = self.keys[self.history.current()]
        record = self.records[role]
        self.live = False
        self.selected = None
        self.data = Loadout(role, record["template"], dict(enumerate(record["slots"])), record["saved"])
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
        self.note.config(text=note + "\n" + ("总分为五件当前评分之和，每个角色保留最近一套。"
                                             if count == 5 else "重复点击更新原槽位，候选声骸不计入。"))

    def overlay_state(self, analyzing):
        data = self.data
        rows = tuple((item["cost"], item["main"], item["points"]) if item else None
                     for item in (data.slots.get(i) for i in range(5)))
        name = template_for_role_id(data.role) or "整套识别"
        hint = self.hint or "还缺槽位 " + data.missing
        if len(data.slots) == 5:
            hint = "整套已保存" if data.saved else "保存失败"
        elif analyzing:
            hint = "正在识别…"
        return name, rows, self.selected, hint, self.owner.limits

    def close(self):
        self.owner.loadout = None
        self.window.destroy()
        self.owner.refresh_overlay()

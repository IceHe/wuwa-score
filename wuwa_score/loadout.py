"""Collect one confirmed equipped Echo per slot, using a single scoring template."""
from collections import Counter
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path
import json
import logging
import tkinter as tk
from tempfile import TemporaryDirectory
from tkinter import ttk

from .damage import Settings, resolve_echo_name, same_stats, restore_details
from .damage_panel import DamagePanel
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
    damage: Settings = field(default_factory=Settings)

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
        same = same_stats(previous, item)
        item["name"] = resolve_echo_name(echo.echo_name, echo.cost, echo.set_name or
                                         (previous.get("set") if same else None))
        if not item["name"] and same:
            item["name"] = previous["name"]
        same = same and previous["name"].replace("·", "") == item["name"].replace("·", "")
        item["set"] = echo.set_name or (previous.get("set", "") if same else "")
        item["secondary"] = previous.get("secondary", "") if same else ""
        if len(echo.main_rows) == 2:
            fixed = echo.main_rows[1]
            item["secondary"] = fixed.stat_name + " " + fixed.value_text
        restore_details(item)
        self.slots[slot] = item
        return ""

    @classmethod
    def restore(cls, role, record):
        if not isinstance(record, dict) or not isinstance(record.get("slots"), list) or len(record["slots"]) != 5:
            raise ValueError("Invalid loadout slots")
        slots = {i: item for i, item in enumerate(record["slots"]) if item is not None}
        for i, item in slots.items():
            if (not isinstance(item, dict) or item.get("cost") not in (1, 3, 4)
                    or not isinstance(item.get("main"), str) or not isinstance(item.get("name"), str)
                    or not isinstance(item.get("points"), (int, float)) or not isinstance(item.get("stats"), list)):
                raise ValueError("Invalid saved Echo")
            slots[i] = item.copy()
            restore_details(slots[i])
        return cls(role, record["template"], slots, record["saved"], Settings.restore(record.get("damage")))

    def save(self, path, *, settings_only=False):
        stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
        records = read_records(path)
        if settings_only:
            record = records.setdefault(self.role, dict(template=self.template, saved="", slots=[None]*5))
            if not isinstance(record, dict):
                raise ValueError("Invalid role record")
            record["damage"] = asdict(self.damage)
        else:
            records[self.role] = dict(template=self.template, saved=stamp, damage=asdict(self.damage),
                                      slots=[self.slots.get(i) for i in range(5)])
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as directory:
            temp = Path(directory) / path.name
            temp.write_text(json.dumps(records, ensure_ascii=False, indent=2), encoding="utf-8")
            temp.replace(path)
        if not settings_only:
            self.saved = stamp


def read_records(path):
    if not path.exists():
        return {}
    records = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(records, dict):
        raise ValueError("Invalid loadout archive")
    return records


class LoadoutWindow:
    def __init__(self, owner, archive_dir):
        self.owner, self.archive_dir = owner, archive_dir
        self.account = self.path = None
        self.detail_jobs = {}
        self.window = win = tk.Toplevel(owner.root, bg=BG)
        win.title("角色声骸总分 · wuwa-score")
        win.transient(owner.root)
        win.attributes("-topmost", owner.topmost.get())
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _: self.close())
        win.resizable(True, True)
        body = tk.Frame(win, bg=BG, padx=18, pady=16)
        body.pack(fill="both", expand=True)
        bar = tk.Frame(body, bg=BG)
        bar.pack(fill="x")
        self.title = tk.Label(bar, bg=BG, fg=TEXT, font=(FONT, 13, "bold"))
        self.title.pack(side="left")
        self.history = ttk.Combobox(bar, style="Score.TCombobox", state="readonly", width=18, postcommand=self.list_saved)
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
        self.sets = tk.Label(summary, bg=PANEL, fg=TEXT, font=(FONT, 10), width=1)
        self.sets.pack(side="left", expand=True, fill="x", padx=6)
        self.rows = []
        for i in range(6):
            bg = PANEL if i % 2 else BG
            line = tk.Frame(body, bg=bg, pady=7)
            line.pack(fill="x")
            cells = []
            for j, (label, width) in enumerate(zip(("槽位", "COST", "声骸", "主词条", "评分", "评级"), (5, 6, 17, 19, 8, 6))):
                cell = tk.Label(line, bg=bg, text=label, width=width, anchor=("w" if j in (2, 3) else "center"),
                                fg=MUTED, font=(FONT, 10))
                cell.pack(side="left", padx=4, expand=j in (2, 3), fill="x")
                cells.append(cell)
            if i:
                self.rows.append(cells)
        self.damage_panel = DamagePanel(self, body)
        self.note = tk.Label(body, bg=BG, fg=MUTED, font=(FONT, 10), justify="left", anchor="w", height=1)
        self.note.pack(fill="x", pady=(4, 0))
        self.start()
        win.update_idletasks()
        # Reserve the controls and at least three damage rows when resizing.
        win.minsize(win.winfo_reqwidth(), win.winfo_reqheight() - 4 * self.damage_panel.row_height)

    def set_account(self, account):
        if not account or not _player_id(account):
            account = None
        if account == self.account:
            return
        self.account = account
        self.path = self.archive_dir / f"{account}.json" if account else None
        self.history["values"] = ()
        self.keys = []
        self.start()

    def start(self, role=""):
        self.live = True
        self.history.set("查看已保存角色")
        self.history.state(["!disabled"] if self.account else ["disabled"])
        self.uid_label.config(text=f"UID {self.account}" if self.account else "等待 UID")
        self.cancel_details()
        self.sources = {}
        self.selected = None
        self.dirty = False
        self.data = Loadout(role=role, template=(template_for_role_id(role) or "") if role else "")
        self.hint = "请打开共鸣者的声骸页" if not role else "请点击左侧已装配的声骸"
        if not self.account:
            self.hint = "等待识别右下角特征码"
        elif role:
            try:
                record = read_records(self.path).get(role)
                if record:
                    self.data = Loadout.restore(role, record)
                    if self.data.slots:
                        self.hint = "已载入存档 · 保存于 " + self.data.saved
            except (ValueError, OSError, KeyError, TypeError):
                self.hint = "读取记录失败"
        self.refresh()

    def select_role(self, role):
        if self.account and template_for_role_id(role) and (not self.live or role != self.data.role):
            self.start(role)

    def cancel_details(self):
        for job in self.detail_jobs.values():
            job.cancel()
        self.detail_jobs.clear()

    def queue_details(self, echo, frame):
        # Unlike single-Echo previews every equipped slot needs its own result.
        from .details import read_details
        slot = echo.equipped_slot
        if self.sources.get(slot) is not echo:
            return None
        job = self.owner.detail_pool.submit(read_details, frame)
        self.detail_jobs[slot] = job
        self.damage_panel.refresh()
        return job

    def poll_details(self):
        for slot, job in list(self.detail_jobs.items()):
            if not job.done():
                continue
            del self.detail_jobs[slot]
            if job.cancelled() or job.exception():
                logging.warning("Cannot read details for equipped slot %s", slot + 1)
                self.damage_panel.refresh()
                continue
            name, group = job.result()
            source = self.sources[slot]
            self.update_details(source, name, group)
            self.damage_panel.refresh()

    def update_details(self, source, name, group):
        if not self.live or self.sources.get(source.equipped_slot) is not source:
            return
        item = self.data.slots[source.equipped_slot]
        name = resolve_echo_name(name, item["cost"], group or item.get("set")) or item["name"]
        group = group or (item.get("set", "") if name.replace("·", "") == item["name"].replace("·", "") else "")
        if (item["name"], item.get("set")) == (name, group):
            return
        item.update(name=name, set=group)
        restore_details(item)
        self.save_slot(source.equipped_slot)

    def observe(self, echo, *, source=None):
        if not self.account:
            return
        if source is not None:
            return self.update_details(source, echo.echo_name, echo.set_name)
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
        previous_job = self.detail_jobs.pop(slot, None)
        if previous_job:
            previous_job.cancel()
        self.sources[slot] = echo
        self.selected = slot
        if previous == self.data.slots[slot] and self.data.saved and not self.dirty:
            self.hint = f"槽位{slot+1} 词条已核对"
            self.refresh()
            return
        self.save_slot(slot)

    def save_slot(self, slot):
        self.dirty = True
        if sum(item["cost"] for item in self.data.slots.values()) > 12:
            self.hint = "COST 超限，请核对其他槽位"
        else:
            try:
                self.data.save(self.path)
                self.dirty = False
                self.hint = f"已更新槽位{slot+1}" if not self.data.missing else "还缺槽位 " + self.data.missing
            except (ValueError, OSError):
                logging.exception("Cannot save loadout")
                self.hint = "保存失败，请检查本地缓存文件"
        self.refresh()

    def save_settings(self):
        if not self.account or not self.data.role:
            return
        try:
            self.data.save(self.path, settings_only=True)
        except (ValueError, OSError):
            logging.exception("Cannot save damage settings")
            self.note.config(text="伤害设置保存失败，请检查本地缓存文件")

    def list_saved(self):
        if not self.account:
            return
        try:
            self.keys = [key for key, record in read_records(self.path).items() if isinstance(record, dict) and record.get("saved")]
            labels = [template_for_role_id(role) or role for role in self.keys]
            self.history["values"] = labels
            if not labels:
                self.history.set("暂无已保存角色")
        except (ValueError, OSError):
            self.keys = []
            self.history["values"] = ()
            self.history.set("读取记录失败")

    def show_saved(self, event):
        index = self.history.current()
        if not self.account or not 0 <= index < len(self.keys):
            return
        role = self.keys[index]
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
        sets = Counter(item["set"] for item in data.slots.values() if item.get("set"))
        self.sets.config(text="\n".join(f"{label} × {n}" for label, n in sets.most_common()))
        for i, cells in enumerate(self.rows):
            item = data.slots.get(i)
            values = (i+1, "—", "待识别", "—", "—", "—")
            if item:
                level, ink = score_grade(item["points"], self.owner.limits)
                values = (i+1, item["cost"], item["name"] or f"已收录 · {len(item['stats'])} 词条",
                          item["main"].replace("% ", " "), f"{item['points']:.2f}", level)
            for j, (cell, value) in enumerate(zip(cells, values)):
                cell.config(text=value, fg=(ink if j == 5 else ACCENT if j == 4 else TEXT) if item else MUTED)
        note = self.hint or "还缺槽位 " + data.missing
        self.note.config(text=note)
        self.damage_panel.refresh()

    def overlay_state(self, analyzing):
        data = self.data
        rows = tuple((item["cost"], item["main"], item["points"]) if item else None
                     for item in (data.slots.get(i) for i in range(5)))
        name = template_for_role_id(data.role) or "整套识别"
        hint = self.hint or "还缺槽位 " + data.missing
        if analyzing and self.account and self.live:
            hint = "正在识别…"
        damage = tuple((row, row == self.damage_panel.selected) for row in self.damage_panel.results.values())
        return name, rows, self.selected, hint, self.owner.limits, damage

    def close(self):
        self.cancel_details()
        self.window.destroy()
        self.owner.close_loadout()

"""Loadout damage controls. Only the current input may publish a result."""
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
import logging
import multiprocessing
import tkinter as tk
from tkinter import ttk

from .damage import Settings, calculate, prepare, weapon_options
from .theme import ACCENT, BG, FONT, MUTED, PANEL, TEXT


class DamagePanel:
    def __init__(self, owner, parent):
        self.owner = owner
        self.pool = self.timer = self.future = self.request = None
        self.options = ()
        self.results = {}
        self.selected = None
        self.identity = None
        toolbar = tk.Frame(parent, bg=PANEL, padx=10, pady=8)
        toolbar.pack(fill="x")
        tk.Label(toolbar, text="伤害计算", font=(FONT, 11, "bold"), bg=PANEL, fg=ACCENT).pack(side="left")
        boxes = []
        for title, width, values in (("共鸣链", 5, [f"{i} 链" for i in range(7)]),
                                     ("谐振", 5, [f"{i} 阶" for i in range(1, 6)]),
                                     ("武器", 18, ())):
            box = ttk.Combobox(toolbar, style="Score.TCombobox", state="disabled", values=values, width=width, font=(FONT, 10))
            box.pack(side="right", padx=(4, 0))
            box.bind("<<ComboboxSelected>>", self.change)
            tk.Label(toolbar, text=title, bg=PANEL, fg=TEXT, font=(FONT, 10)).pack(side="right", padx=(10, 0))
            boxes.append(box)
        self.chain, self.rank, self.weapon = boxes
        style = ttk.Style(parent)
        row_height = max(24, round(parent.winfo_fpixels("1p") * 18))
        self.row_height = row_height
        style.configure("Damage.Treeview", background=BG, fieldbackground=BG, foreground=TEXT,
                        rowheight=row_height, font=(FONT, 10), borderwidth=0)
        style.map("Damage.Treeview", background=[("selected", "#214447")], foreground=[("selected", ACCENT)])
        style.configure("Damage.Treeview.Heading", font=(FONT, 10, "bold"))
        table = tk.Frame(parent, bg=BG)
        table.pack(fill="both", expand=True, pady=(5, 0))
        self.tree = tree = ttk.Treeview(table, show="headings", columns=("group", "title", "crit", "expected"),
                                       height=7, style="Damage.Treeview", selectmode="browse")
        table.columnconfigure(0, weight=1)
        table.rowconfigure(0, weight=1)
        self.scroll = ttk.Scrollbar(table, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=self.scroll_range)
        tree.grid(row=0, column=0, sticky="nsew")
        for key, label, width in zip(tree["columns"], ("类型", "技能 / 配队", "暴击", "期望"), (3, 10, 5, 5)):
            tree.heading(key, text=label)
            tree.column(key, width=width * row_height, stretch=key == "title",
                        anchor="w" if key == "title" else "center")
        tree.tag_configure("team", foreground="#BDCAFF")
        tree.bind("<<TreeviewSelect>>", self.select)
        self.status = tk.Label(parent, bg=BG, fg=MUTED, font=(FONT, 9), anchor="w")
        self.status.pack(fill="x", pady=(4, 0))
        parent.bind("<Destroy>", self.close)

    def scroll_range(self, first, last):
        self.scroll.set(first, last)
        if float(first) <= 0 and float(last) >= 1:
            self.scroll.grid_remove()
        else:
            self.scroll.grid(row=0, column=1, sticky="ns")

    def close(self, event=None):
        if self.timer:
            self.owner.window.after_cancel(self.timer)
            self.timer = None
        if self.pool:
            self.pool.shutdown(wait=False, cancel_futures=True)
            self.pool = None

    def change(self, event):
        if not self.options:
            return
        data = self.owner.data
        data.damage = Settings(self.options[self.weapon.current()][0], self.rank.current()+1,
                               self.chain.current(), data.damage.selection)
        event.widget.selection_clear()
        self.owner.save_settings()
        self.refresh()

    def select(self, event):
        selection = self.tree.selection()
        result = self.results.get(selection[0]) if selection else None
        if result and self.selected != result:
            self.selected = result
            data = self.owner.data
            data.damage = replace(data.damage, selection=result.key)
            self.owner.save_settings()

    def refresh(self):
        data = self.owner.data
        identity = self.owner.account, data.role
        changed = identity != self.identity
        if changed:
            self.identity = identity
            try:
                self.options = weapon_options(data.role) if self.owner.account else ()
            except (OSError, ValueError):
                logging.exception("Cannot load damage catalog")
                self.options = ()
            self.weapon["values"] = [name for _, name in self.options]
            for box in (self.weapon, self.rank, self.chain):
                box.configure(state="readonly" if self.options else "disabled")
                box.set("")
            if self.options:
                pos = next((i for i, (k, _) in enumerate(self.options) if k == data.damage.weapon), 0)
                self.weapon.current(pos)
                self.chain.current(data.damage.chain)
                self.rank.current(data.damage.rank-1)
                for box in (self.weapon, self.rank, self.chain):
                    box.selection_clear()
        if self.options:
            request, message = prepare(data)
        else:
            request = None
            message = "当前角色暂无伤害数据" if data.role else "等待识别角色"
        if not request and self.owner.detail_jobs:
            slots = "、".join(str(i+1) for i in sorted(self.owner.detail_jobs))
            message = f"正在读取槽位 {slots} 的名称和套装 · 可继续切换声骸"
        if not changed and request is not None and request == self.request:
            return
        self.request = request
        self.selected = None
        self.results.clear()
        self.tree.delete(*self.tree.get_children())
        self.status.configure(text=message or "正在计算…")
        if request and not self.timer:
            self.timer = self.owner.window.after(80, self.poll)

    def poll(self):
        self.timer = None
        try:
            if self.future is not None:
                if not self.future.done():
                    self.timer = self.owner.window.after(45, self.poll)
                    return
                completed, self.future = self.future, None
                if self.pending == self.request:
                    self.display(completed.result())
                    return
            if self.request:
                if self.pool is None:
                    self.pool = ProcessPoolExecutor(max_workers=1, mp_context=multiprocessing.get_context("spawn"))
                self.pending = self.request
                self.future = self.pool.submit(calculate, self.pending)
                self.timer = self.owner.window.after(45, self.poll)
        except Exception:
            logging.exception("Damage calculation failed")
            self.close()
            self.status.configure(text="伤害计算不可用 · 请检查日志或重新打开整套识别")

    def display(self, rows):
        if not rows:
            self.status.configure(text="当前配置暂无可用条目")
            return
        # Tk follows the requested height until the user chooses a size.
        win = self.owner.window
        chrome = win.winfo_reqheight() - int(self.tree["height"]) * self.row_height
        available = min(win.maxsize()[1], win.winfo_screenheight() - 90) - chrome
        self.tree.configure(height=max(3, min(max(7, len(rows)), available // self.row_height)))
        rows = sorted(rows, key=lambda row: row.team)
        for row in rows:
            kind = "配队" if row.team else "治疗" if "治疗" in row.title else "单人"
            iid = self.tree.insert("", "end", values=(kind, row.title, row.crit, row.expected),
                                   tags=("team",) if row.team else ())
            self.results[iid] = row
        saved = self.owner.data.damage.selection
        default = next((row for row in rows if not row.team and "治疗" not in row.title), rows[0])
        self.selected = next((row for row in rows if row.key == saved), default)
        iid = next(key for key, row in self.results.items() if row == self.selected)
        self.tree.selection_set(iid)
        self.tree.see(iid)
        self.status.configure(text="选择一行显示在浮层  ·  角色与武器 90 级，技能 10 级  ·  敌人 90 级，抗性 10%")

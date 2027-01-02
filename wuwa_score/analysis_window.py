"""Optional live Echo analysis. Keep all player data in memory."""
import tkinter as tk
import webbrowser
from tkinter import ttk

from .overlay import TIER_COLORS, difference, score_grade
from .scoring import current_points, rank_templates, ranking_label, SUBSTAT_TIERS, tier_emphasis, tier_rates
from .theme import ACCENT, BG, FONT, MUTED, PANEL, TEXT


RATE_GROUPS = {
    "暴击 / 暴伤": ("暴击", "暴击伤害"),
    "攻击% / 生命%": ("攻击%", "生命%"),
    "伤害加成": ("普攻", "重击", "共鸣技能", "共鸣解放"),
}
RATE_TABS = tuple(dict.fromkeys(
    next((title for title, stats in RATE_GROUPS.items() if stat in stats), stat)
    for stat in SUBSTAT_TIERS
))


def comparison_rows(reference, baseline, echo, score):
    """Match main stats by slot and substats by name, regardless of roll order."""
    def entries(item, result):
        rows = {}
        for i, (row, points) in enumerate(zip(item.main_rows + item.sub_rows, result.row_scores)):
            main = i < len(item.main_rows)
            key = f"主词条 {i + 1}" if main else row.stat_name
            text = f"{row.stat_name} {row.value_text}" if main else row.value_text
            rows[key] = (text, points)
        return rows

    left, right = entries(reference, baseline), entries(echo, score)
    for key in dict.fromkeys((*left, *right)):
        old, before = left.get(key, ("—", 0))
        new, after = right.get(key, ("—", 0))
        yield key, old, new, difference(after, before)


class AnalysisWindow:
    def __init__(self, owner):
        self.owner = owner
        self.window = win = tk.Toplevel(owner.root, bg=BG)
        win.title("声骸分析 · wuwa-score")
        win.transient(owner.root)
        win.attributes("-topmost", owner.topmost.get())
        win.protocol("WM_DELETE_WINDOW", self.close)
        win.bind("<Escape>", lambda _: self.close())
        win.minsize(540, 420)
        self.title = tk.StringVar()
        self.summary = tk.StringVar()
        self.note = tk.StringVar()
        tk.Label(win, textvariable=self.title, bg=BG, fg=TEXT, font=(FONT, 11, "bold"),
                 anchor="w").pack(fill="x", padx=16, pady=(14, 9))
        bar = tk.Frame(win, bg=BG)
        bar.pack(fill="x", padx=16)
        self.rate_bar = tk.Frame(win, bg=BG)
        tk.Button(self.rate_bar, text="视频参考 · 鸣潮副词条概率详解 ↗", bg=BG, fg=ACCENT,
                  relief="flat", cursor="hand2", font=(FONT, 9, "underline"),
                  command=lambda: webbrowser.open_new_tab("https://b23.tv/wY1SAOX")).pack(side="right")
        self.tabs = []
        self.tab_order = ((3, "档位出率"), (2, "最近浏览"), (0, "角色排行"), (1, "固定对比"))
        for i, name in self.tab_order:
            button = tk.Button(bar, text=name, relief="flat", bd=0, padx=8, pady=5,
                               activebackground=ACCENT, activeforeground=BG, cursor="hand2",
                               font=(FONT, 9), command=lambda index=i: self.switch(index))
            button.pack(side="left", padx=(0, 4))
            self.tabs.append(button)
        self.pin = ttk.Button(bar, style="Score.TButton", command=owner.toggle_pin)
        self.pin.pack(side="right")
        self.clear = ttk.Button(bar, text="清空", style="Score.TButton", command=self.clear_history)
        self.summary_label = tk.Label(win, textvariable=self.summary, bg=BG, fg=ACCENT, font=(FONT, 10),
                 anchor="w")
        self.summary_label.pack(fill="x", padx=16, pady=10)
        frame = tk.Frame(win, bg=PANEL)
        frame.pack(fill="both", expand=True, padx=16)
        self.table_frame = frame
        self.rate_tabs = tk.Frame(frame, bg=BG)
        self.stat = RATE_TABS[0]
        for name in RATE_TABS:
            button = tk.Button(self.rate_tabs, text=name, bg=PANEL, fg=TEXT, relief="flat", bd=0,
                               activebackground=ACCENT, activeforeground=BG, cursor="hand2",
                               font=(FONT, 9), padx=8, pady=1, command=lambda stat=name: self.show_rates(stat))
            button.pack(fill="both", expand=True, padx=(0, 8), pady=(0, 1))
        self.table = tree = ttk.Treeview(frame, show="headings", height=10, selectmode="browse")
        style = ttk.Style(win)
        style.configure("Rates.Treeview", font=(FONT, 10), rowheight=36)
        style.configure("Rates.Treeview.Heading", font=(FONT, 10, "bold"))
        self.scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=self.update_scrollbar)
        tree.pack(side="left", fill="both", expand=True)
        tree.tag_configure("gain", foreground=ACCENT)
        tree.tag_configure("loss", foreground="#FF9393")
        tree.tag_configure("muted", foreground=MUTED)
        self.legend = tk.Frame(win, bg=BG)
        for level, label in zip(range(-2, 3), ("最低档", "偏低", "普通", "偏高", "最高档")):
            color = TIER_COLORS[level]
            tree.tag_configure(f"tier{level}", foreground=color)
            tk.Label(self.legend, text=f"● {label}", fg=color, bg=BG,
                     font=(FONT, 9, "bold")).pack(side="left", expand=True)
        tree.bind("<Double-1>", self.choose)
        tree.bind("<Return>", self.choose)
        tree.bind("<<TreeviewSelect>>", self.preview_history)
        tk.Label(win, textvariable=self.note, bg=BG, fg=MUTED, font=(FONT, 9),
                 justify="left", wraplength=520, anchor="w").pack(fill="x", padx=16, pady=12)
        # Measure the extra toolbar, legend and stat tabs before sizing the window.
        self.switch(0)
        rates_width = win.winfo_reqwidth()
        rates_height = win.winfo_reqheight()
        self.switch(3)
        win.update_idletasks()
        width = max(560, rates_width, win.winfo_reqwidth())
        height = min(max(rates_height, win.winfo_reqheight()), win.winfo_screenheight() - 90)
        win.geometry(f"{width}x{height}")

    def close(self):
        self.owner.analysis = None
        self.window.destroy()

    def update_scrollbar(self, first, last):
        self.scroll.set(first, last)
        visible = self.index != 3 or float(first) > 0 or float(last) < 1
        if visible and not self.scroll.winfo_manager():
            self.scroll.pack(side="right", fill="y", before=self.table)
        elif not visible and self.scroll.winfo_manager():
            self.scroll.pack_forget()

    def switch(self, index):
        self.index = index
        for (i, _), button in zip(self.tab_order, self.tabs):
            button.configure(bg=ACCENT if i == index else PANEL, fg=BG if i == index else TEXT)
        self.refresh()

    def choose(self, event):
        if self.index not in (0, 2) or (self.index == 0 and not self.owner.score):
            return
        if event.keysym == "Return":
            row = self.table.focus()
        else:
            row = self.table.identify_row(event.y)
        if row and self.index == 2:
            self.owner.pin_echo(self.owner.history[self.table.index(row)])
        elif row:
            name = self.table.item(row, "values")[1]
            self.owner.selector.choose(self.rank_choices[name])

    def columns(self, names, widths):
        self.table.configure(columns=names)
        for name, width in zip(names, widths):
            self.table.heading(name, text=name, anchor="center")
            self.table.column(name, width=width, anchor="center")

    def show_rates(self, name):
        self.stat = name
        for button in self.rate_tabs.winfo_children():
            selected = button["text"] == name
            button.configure(bg=ACCENT if selected else PANEL, fg=BG if selected else TEXT)
        name = RATE_GROUPS.get(name, (name,))[0]
        rates = tier_rates(name)
        self.title.set("副词条档位出率")

        if name == "暴击":
            self.columns(("档位", "暴击", "暴击伤害", "出率"), (110, 70, 95, 102))
            crit_damage = tier_rates("暴击伤害")
        else:
            self.columns(("档位", "数值", "出率"), (100, 180, 180))
        self.table.delete(*self.table.get_children())
        cumulative = 0.0
        for index, (value, chance) in enumerate(rates, 1):
            label = str(int(value)) if name in ("攻击", "防御", "生命") else f"{value:.1f}%"
            tier = f"{index}档"
            if cumulative < 0.5 <= cumulative + chance:
                tier += " · 中位值"
            cumulative += chance
            values = [tier, label]
            if name == "暴击":
                values.append(f"{crit_damage[index - 1][0]:.1f}%")
            values.append(f"{chance:.4%}")
            self.table.insert("", "end", values=values,
                              tags=(f"tier{tier_emphasis(name, index)}",))
        self.note.set("调谐与频整使用相同的档位分布。表中概率按已抽中的副词条计算。")

    def refresh(self):
        if self.index == 3:
            if not self.rate_bar.winfo_manager():
                self.summary_label.pack_forget()
                self.table_frame.pack_configure(fill="x")
                self.table.configure(style="Rates.Treeview", height=8)
                self.pin.pack_forget()
                self.clear.pack_forget()
                self.rate_bar.pack(before=self.table_frame, fill="x", padx=16, pady=(8, 8))
                self.legend.pack(after=self.table_frame, fill="x", padx=16, pady=(8, 0))
                self.rate_tabs.pack(side="left", fill="y", before=self.table)
                self.show_rates(self.stat)
                self.window.update_idletasks()
                chrome = self.window.winfo_reqheight() - self.table_frame.winfo_reqheight()
                self.window.minsize(540, min(self.window.winfo_screenheight() - 90,
                                             max(420, chrome + self.rate_tabs.winfo_reqheight())))
            return
        if self.rate_bar.winfo_manager():
            self.table_frame.pack_configure(fill="both")
            self.table.configure(style="Treeview", height=10)
            self.summary_label.pack(before=self.table_frame, fill="x", padx=16, pady=10)
        self.legend.pack_forget()
        self.rate_tabs.pack_forget()
        self.window.minsize(540, 420)
        self.rate_bar.pack_forget()
        self.pin.pack(side="right")
        app = self.owner
        self.table.delete(*self.table.get_children())
        help_text = ("按各角色模板给同一件声骸打分，分数越高越靠前。双击角色可固定评分模板。"
                     if self.index == 0 else "点击「固定当前」保存基准，再选另一件声骸，用同一模板比较两件的分数和词条。")
        self.pin.configure(text="取消固定" if app.pinned else "固定当前",
                           state="normal" if app.pinned or (app.score and not app.echo.review) else "disabled")
        if self.index == 2:
            self.clear.pack(side="right", padx=4)
            self.history()
            self.table.yview_moveto(0)
            return
        self.clear.pack_forget()
        if app.score and app.echo.review:
            self.title.set(f"暂估 {app.score.current_score:.2f} 分  ·  {app.echo.review}")
            self.summary.set("确认词条后显示分析结果")
            self.table.configure(columns=())
            self.note.set(help_text)
            return
        if app.score is None:
            self.title.set("等待识别声骸")
            self.summary.set("已保留固定声骸" if app.pinned else "打开声骸详情、强化或对比页面")
            self.table.configure(columns=())
            self.note.set(help_text)
            return
        details = " · ".join(filter(None, (app.echo.echo_name, app.echo.set_name)))
        prefix = f"{details}  ·  " if details else ""
        self.title.set(f"{app.echo.cost} COST  ·  {prefix}{app.score.current_score:.2f} 分  ·  {app.active_template}")
        (self.ranking, self.compare)[self.index]()
        self.table.yview_moveto(0)

    def preview_history(self, _event):
        if self.index != 2 or not self.table.selection():
            return
        item = self.owner.history[self.table.index(self.table.selection()[0])]
        main = "  ·  ".join(f"{row.stat_name} {row.value_text}" for row in item.main_rows)
        sub = "  ·  ".join(f"{row.stat_name} {row.value_text}" for row in item.sub_rows)
        self.note.set(f"{main}\n{sub or '未调谐'}")

    def clear_history(self):
        self.owner.history.clear()
        self.refresh()

    def history(self):
        app = self.owner
        self.title.set(f"最近浏览  ·  按 {app.active_template} 重算")
        self.columns(("COST", "声骸名称", "合鸣套装", "第一主词条", "当前分"), (48, 155, 125, 106, 66))
        self.summary.set(f"本次运行共 {len(app.history)} 条记录  ·  双击或按回车固定一件")
        self.note.set("单击查看数值。只保留最近 100 组不同的词条和数值。\n仅在内存中保留，清空列表不影响当前固定的声骸。")
        self.clear.configure(state="normal" if app.history else "disabled")
        for item in app.history:
            main = item.main_rows[0].stat_name if item.main_rows else "—"
            points = current_points(app.active_template, item)
            self.table.insert("", "end", values=(item.cost, item.echo_name or "—", item.set_name or "—", main,
                              f"{points:.2f}" if points is not None else "—"),
                              tags=("gain",) if item == app.pinned else ())

    def ranking(self):
        app = self.owner
        self.columns(("排名", "角色模板", "当前分", "评级"), (60, 240, 96, 84))
        ranked = rank_templates(app.echo)
        self.summary.set(f"共 {len(ranked)} 项  ·  漂泊者按属性合并")
        self.note.set("按各角色模板为当前声骸评分，从高到低排列。双击或按回车固定模板。\n仅按词条评分，未校验伤害元素、套装和配队。")
        self.rank_choices = {}
        threshold = app.score.blank_threshold
        if threshold is not None:
            detail = ("胚子权重为 0 时也值得继续。" if threshold < 0 else
                      f"当前胚子权重 {app.resource_weights[0]:g}，高于约 {threshold:.4g} 时建议继续，低于时建议换胚子。")
            self.note.set(self.note.get() + "\n" + detail)
        last = None
        for index, (name, points) in enumerate(ranked, 1):
            if last != points:
                rank = index
                last = points
            selected = name == ranking_label(app.active_template)
            self.rank_choices[name] = app.active_template if selected else name
            grade, _ = score_grade(points, app.limits)
            self.table.insert("", "end", values=(rank, name, f"{points:.2f}", grade),
                              tags=("gain",) if selected else ())

    def compare(self):
        app = self.owner
        self.columns(("项目", "固定", "当前", "分差"), (94, 166, 166, 72))
        if not app.pinned:
            self.summary.set("点击「固定当前」，再在游戏里浏览另一件声骸")
            self.note.set("用同一模板比较两件声骸的分数和词条。双栏时固定右侧声骸。固定仅在本次运行有效。")
            return
        old, new = app.pinned_score, app.score
        self.summary.set(f"固定 {app.pinned.cost} COST  →  当前 {app.echo.cost} COST    ·    当前减固定 {difference(new.current_score, old.current_score)} 分")
        self.note.set("两件均使用当前模板。主词条按满级计分，表内显示识别值。\n调谐后均分是开满五条后的平均预测分。不同 COST 的分差仅供参考。")

        def add(values):
            delta = float(values[-1])
            tag = "gain" if delta > 0 else "loss" if delta < 0 else "muted"
            self.table.insert("", "end", values=values, tags=(tag,))

        for label, attr in (("当前分", "current_score"), ("调谐后均分", "expected_score"), ("理论最高", "potential_score")):
            before, after = getattr(old, attr), getattr(new, attr)
            add((label, f"{before:.2f}", f"{after:.2f}", difference(after, before)))
        for row in comparison_rows(app.pinned, old, app.echo, new):
            add(row)

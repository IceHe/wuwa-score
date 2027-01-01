"""Optional live Echo analysis. Keep all player data in memory."""
import tkinter as tk
import webbrowser
from tkinter import ttk

from .overlay import TIER_COLORS, difference, score_grade
from .scoring import (current_points, double_crit_target_probability, format_probability, format_rare_probability,
                      next_rolls, rank_templates, SUBSTAT_TIERS, tier_emphasis, tier_rates)
from .theme import ACCENT, BG, FONT, MUTED, PANEL, TEXT


RATE_GROUPS = {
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
        for i, name in enumerate(("角色排行", "下一条调谐", "固定对比", "最近浏览", "档位出率")):
            button = tk.Button(bar, text=name, relief="flat", bd=0, padx=8, pady=5,
                               activebackground=ACCENT, activeforeground=BG, cursor="hand2",
                               font=(FONT, 9), command=lambda index=i: self.switch(index))
            button.pack(side="left", padx=(0, 4))
            self.tabs.append(button)
        self.pin = ttk.Button(bar, style="Score.TButton", command=owner.toggle_pin)
        self.pin.pack(side="right")
        self.clear = ttk.Button(bar, text="清空", style="Score.TButton", command=self.clear_history)
        tk.Label(win, textvariable=self.summary, bg=BG, fg=ACCENT, font=(FONT, 10),
                 anchor="w").pack(fill="x", padx=16, pady=10)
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
        scroll = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        scroll.pack(side="right", fill="y")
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
        self.switch(0)
        win.update_idletasks()
        width = max(560, win.winfo_reqwidth())
        height = min(win.winfo_reqheight(), win.winfo_screenheight() - 90)
        win.geometry(f"{width}x{height}")

    def close(self):
        self.owner.analysis = None
        self.window.destroy()

    def switch(self, index):
        self.index = index
        for i, button in enumerate(self.tabs):
            button.configure(bg=ACCENT if i == index else PANEL, fg=BG if i == index else TEXT)
        self.refresh()

    def choose(self, event):
        if self.index not in (0, 3) or (self.index == 0 and not self.owner.score):
            return
        if event.keysym == "Return":
            row = self.table.focus()
        else:
            row = self.table.identify_row(event.y)
        if row and self.index == 3:
            self.owner.pin_echo(self.owner.history[self.table.index(row)])
        elif row:
            name = self.table.item(row, "values")[1]
            self.owner.selector.choose(name)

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
        stats = RATE_GROUPS.get(name, (name,))
        name = stats[0]
        rates = tier_rates(name)
        self.title.set("副词条档位出率")
        self.summary.set(f"已抽中{'、'.join(stats)}时，各档位的出现概率")
        self.columns(("档位", "数值", "出率"), (100, 180, 180))
        self.table.delete(*self.table.get_children())
        for index, (value, chance) in enumerate(rates, 1):
            label = str(int(value)) if name in ("攻击", "防御", "生命") else f"{value:.1f}%"
            self.table.insert("", "end", values=(f"{index}档", label, f"{chance:.4%}"),
                              tags=(f"tier{tier_emphasis(name, index)}",))
        self.note.set("调谐与频整使用相同的档位分布。表中概率按已抽中的副词条计算。")

    def refresh(self):
        if self.index == 4:
            if not self.rate_bar.winfo_manager():
                self.pin.pack_forget()
                self.clear.pack_forget()
                self.rate_bar.pack(before=self.table_frame, fill="x", padx=16, pady=(0, 8))
                self.legend.pack(after=self.table_frame, fill="x", padx=16, pady=(8, 0))
                self.rate_tabs.pack(side="left", fill="y", before=self.table)
                self.show_rates(self.stat)
                self.window.update_idletasks()
                chrome = self.window.winfo_height() - self.table_frame.winfo_height()
                self.window.minsize(540, max(420, chrome + self.rate_tabs.winfo_reqheight()))
            return
        self.legend.pack_forget()
        self.rate_tabs.pack_forget()
        self.window.minsize(540, 420)
        self.rate_bar.pack_forget()
        self.pin.pack(side="right")
        app = self.owner
        self.table.delete(*self.table.get_children())
        self.pin.configure(text="取消固定" if app.pinned else "固定当前",
                           state="normal" if app.pinned or (app.score and not app.echo.review) else "disabled")
        if self.index == 3:
            self.clear.pack(side="right", padx=4)
            self.history()
            self.table.yview_moveto(0)
            return
        self.clear.pack_forget()
        if app.score and app.echo.review:
            self.title.set(f"暂估 {app.score.current_score:.2f} 分  ·  {app.echo.review}")
            self.summary.set("确认词条后显示分析结果")
            self.table.configure(columns=())
            self.note.set("")
            return
        if app.score is None:
            self.title.set("等待识别声骸")
            self.summary.set("已保留固定声骸" if app.pinned else "打开声骸详情、强化或对比页面")
            self.table.configure(columns=())
            self.note.set("")
            return
        details = " · ".join(filter(None, (app.echo.echo_name, app.echo.set_name)))
        prefix = f"{details}  ·  " if details else ""
        self.title.set(f"{app.echo.cost} COST  ·  {prefix}{app.score.current_score:.2f} 分  ·  {app.active_template}")
        (self.ranking, self.forecast, self.compare)[self.index]()
        self.table.yview_moveto(0)

    def preview_history(self, _event):
        if self.index != 3 or not self.table.selection():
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
        self.summary.set(f"共 {len(ranked)} 个角色编号  ·  同一编号取最高分模板")
        self.note.set("双击或按回车应用并固定模板。\n仅按词条评分，未校验伤害元素、套装和配队。")
        last = None
        for index, (name, points) in enumerate(ranked, 1):
            if last != points:
                rank = index
                last = points
            grade, _ = score_grade(points, app.limits)
            self.table.insert("", "end", values=(rank, name, f"{points:.2f}", grade),
                              tags=("gain",) if name == app.active_template else ())

    def forecast(self):
        app = self.owner
        self.columns(("下一条", "加分范围", "平均加分", "开满达标率"), (106, 148, 96, 130))
        rolls = next_rolls(app.active_template, app.echo, app.target)
        joint = double_crit_target_probability(app.active_template, app.echo, app.target)
        joint_text = f"双暴且 ≥ {app.target:g} 分  {format_probability(joint)}"
        if not rolls:
            self.summary.set(f"{app.score.advice}  ·  {joint_text}")
            self.note.set("五条副词条均已开启。")
            return
        positive = sum(r.positive_probability for r in rolls) / len(rolls)
        mean = sum(r.mean for r in rolls) / len(rolls)
        self.summary.set(f"剩 {5 - len(app.echo.sub_rows)} 条  ·  加分率 {positive:.2%}  ·  平均 +{mean:.2f}  ·  {joint_text}")
        threshold = app.score.blank_threshold
        if threshold is None:
            detail = f"每种词条出现概率为 {1 / len(rolls):.2%}。假设类型等概率且不重复。"
        elif threshold < 0:
            detail = "胚子权重为 0 时也值得继续。"
        else:
            detail = f"当前胚子权重 {app.resource_weights[0]:g}，高于约 {threshold:.4g} 时建议继续，低于时建议换胚子。"
        self.note.set(f"{detail}\n达标率指下一条出现该类型后，开满达到 {app.target:g} 分的概率，已按档位加权。")
        for r in rolls:
            self.table.insert("", "end", values=(r.name, f"{r.minimum:.2f} – {r.maximum:.2f}",
                              f"+{r.mean:.2f}", format_rare_probability(r.target_probability)),
                              tags=("muted",) if not r.maximum else ())

    def compare(self):
        app = self.owner
        self.columns(("项目", "固定", "当前", "分差"), (94, 166, 166, 72))
        if not app.pinned:
            self.summary.set("点击「固定当前」，再在游戏里浏览另一件声骸")
            self.note.set("双栏时固定右侧声骸。固定仅在本次运行有效。")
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

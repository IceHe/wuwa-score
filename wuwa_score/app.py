"""Live scoring window."""

import logging
import os
from pathlib import Path
import queue
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import subprocess
import sys
import tempfile
import threading
import ctypes
from time import monotonic
import tkinter as tk
from tkinter import font as tkfont
from tkinter import messagebox, ttk
import webbrowser

from . import tuning
from .analysis_window import AnalysisWindow
from .loadout import LoadoutWindow
from .timing import timings
from .theme import ACCENT, BG, FONT, MUTED, PANEL, TEXT
from .build_info import build_label
from .capture import enable_dpi_awareness, foreground_game
from .git_support import find_git
from .overlay import TIER_COLORS, STAT_COLORS, score_ink, CAUTION_COLOR, GRADES, ScoreOverlay, advice_color, difference, paint_pull_table, score_grade
from .paths import CACHE, FROZEN
from .preferences import (AUTO_TEMPLATE, DEFAULT_LIMITS, load_template_preferences, parse_target,
                          parse_limits, save_template_preferences)
from .recognition import Echo, same_tuning_echo
from .scanner import GpuStatus, scan_live
from .scoring import (
    calculate_echo_score, default_template, format_double_crit_probability, find_template_name, format_rare_probability,
    best_next_roll, preview_score, reload_templates, substat_tier, tier_emphasis, template_for_echo_set, template_names,
)
from .template_selector import TemplateSelector
from .window_scale import WindowScale

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE_PREFERENCES = CACHE / "score-preferences.json"
PROJECT_URL = "https://wuwa.icehe.life/wuwa-score"
AUTHOR_URL = "https://wuwa.icehe.life/wuwa-score"


MODIFIERS = {17: ("Ctrl", 2), 18: ("Alt", 1), 16: ("Shift", 4)}
KEY_NAMES = {key: chr(key) for key in range(48, 58)}
KEY_NAMES.update({key: chr(key) for key in range(65, 91)})
KEY_NAMES.update({111 + number: f"F{number}" for number in range(1, 25)})
KEY_NAMES.update({96 + number: f"Num{number}" for number in range(10)})
KEY_NAMES.update({32: "Space", 33: "PageUp", 34: "PageDown", 35: "End", 36: "Home", 45: "Insert"})
KEY_CODES = {name: key for key, name in KEY_NAMES.items()}


def shortcut_keys(choice):
    *prefix, name = choice.split(" + ")
    modifiers = tuple(key for key, (label, _) in MODIFIERS.items() if label in prefix)
    if name not in KEY_CODES or len(modifiers) != len(prefix):
        return ()
    return (*modifiers, KEY_CODES[name])


def work_areas(root):
    """Windows monitor work areas in virtual desktop coordinates, primary first."""
    if sys.platform == "win32":
        import ctypes
        from ctypes import wintypes

        class MonitorInfo(ctypes.Structure):
            _fields_ = [("size", wintypes.DWORD), ("monitor", wintypes.RECT),
                        ("work", wintypes.RECT), ("flags", wintypes.DWORD)]

        areas = []
        callback = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HANDLE, wintypes.HDC,
                                      ctypes.POINTER(wintypes.RECT), wintypes.LPARAM)

        @callback
        def collect(handle, dc, rect, data):
            info = MonitorInfo()
            info.size = ctypes.sizeof(info)
            if ctypes.windll.user32.GetMonitorInfoW(wintypes.HANDLE(handle), ctypes.byref(info)):
                work = info.work
                areas.insert(0 if info.flags & 1 else len(areas),
                             (work.left, work.top, work.right, work.bottom))
            return True

        if ctypes.windll.user32.EnumDisplayMonitors(None, None, collect, 0) and areas:
            return areas
    return [(0, 0, root.winfo_screenwidth(), root.winfo_screenheight())]


def startup_position(saved, width, height, areas):
    if saved is not None:
        x, y = saved
        for left, top, right, bottom in areas:
            if left <= x and top <= y and x + width <= right and y + height <= bottom:
                return saved
    left, top, right, bottom = areas[0]
    return left + max(0, (right - left - width) // 2), top + max(0, min(48, bottom - top - height))


def launch_after_exit():
    # Let the old process release OCR DLLs before start.cmd updates dependencies.
    if FROZEN:
        return subprocess.Popen([sys.executable], cwd=Path(sys.executable).parent)
    launcher = ROOT / "start.cmd"
    if not launcher.is_file():
        raise FileNotFoundError(f"找不到启动脚本 {launcher}")
    powershell = Path(os.environ["SystemRoot"]) / "System32/WindowsPowerShell/v1.0/powershell.exe"
    command = (f"Wait-Process -Id {os.getpid()} -ErrorAction SilentlyContinue; "
               r"& .\scripts\run.cmd; if ($LASTEXITCODE -ne 0) { "
               "Add-Type -AssemblyName System.Windows.Forms; "
               "[Windows.Forms.MessageBox]::Show('重新启动失败，请运行 start.cmd 查看错误。', 'wuwa-score') }")
    return subprocess.Popen([str(powershell), "-NoProfile", "-NonInteractive", "-Command", command],
                            cwd=ROOT, creationflags=subprocess.CREATE_NO_WINDOW)


class ScoreWindow:
    def __init__(self, root, template, updates):
        self.root = root
        root.iconbitmap(default=str(ROOT / "wuwa_score" / "wuwa-score.ico"))
        self.updates = updates
        self.last_sequence = 0
        self.quick_polls = 0
        self.echo = None
        self.analysis = None
        self.loadout = None
        self.loadout_panel = None
        self.history = []
        self.detail_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Echo details")
        self.detail_job = None
        self.detail_due = None
        self.detail_source = None
        self.last_confirmed = None
        self.last_confirmed_template = None
        self.detail_origin = None
        self.last_window = None
        self.transition_until = None
        self.pinned = self.pinned_score = None
        self.pending_left = None
        self.left_score = None
        self.pulls = None
        self.game = None
        self.score = None
        choices = template_names()
        switches = dict(topmost=True, overlay_enabled=True, prefer_gpu=True)
        (self.saved_template, self.saved_auto_match, self.target,
         self.limits) = load_template_preferences(TEMPLATE_PREFERENCES, switches)
        self.rescan_key = switches.get("rescan_key") or "F8"
        if self.rescan_key != "未绑定" and not shortcut_keys(self.rescan_key):
            self.rescan_key = "F8"
        self.depth = switches.get("depth", tuning.DEFAULT_DEPTH)
        self.strategy = switches.get("strategy", tuning.DEFAULT_STRATEGY)
        self.custom_weights = switches.get("custom_weights", tuning.DEFAULT_WEIGHTS)
        self.policy_pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="Tuning")
        self.policy_job = None
        self.policy_request = None
        self.policy_cancel = None
        self.policies = {}
        self.window_position = switches.get("window_position")
        self.position_timer = None
        self.saved_template = find_template_name(self.saved_template) or self.saved_template
        startup_template = find_template_name(template)
        self.auto_match = self.saved_auto_match and startup_template is None
        self.manual_template = startup_template or find_template_name(self.saved_template)
        self.role_matched_template = None
        self.set_matched_template = None
        self.active_template = default_template() if self.auto_match else self.manual_template or default_template()
        self.update_job = None
        self.program_updated = False
        self.restarting = False
        self.analyzing = False
        self.prefer_gpu = threading.Event()
        self.gpu_preference = switches["prefer_gpu"]
        self.gpu_selected = tk.BooleanVar(value=False)
        if self.gpu_preference:
            self.prefer_gpu.set()
        self.gpu_active = False

        self.base_title = "wuwa-score · 声骸评分"
        self.available_updates = set()
        self.startup_check = None
        self.checking = set()
        self.failed_checks = set()
        self.update_checks = queue.SimpleQueue()
        self.missing_query = ""
        root.title(self.base_title)
        root.configure(background=BG)
        # Start between the two game panels so the window does not cover
        # the stats it needs to capture on a typical single-display setup.
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", bordercolor=PANEL, lightcolor=PANEL, darkcolor=PANEL,
                        background=PANEL, foreground=TEXT, fieldbackground=PANEL,
                        rowheight=28, font=(FONT, 9), borderwidth=0)
        style.configure("Treeview.Heading", bordercolor=BG, lightcolor=BG, darkcolor=BG,
                        background=BG, foreground=MUTED,
                        font=(FONT, 9, "bold"))
        style.map("Treeview", background=[("selected", "#334B61")])
        for field in ("Score.TEntry", "Score.TCombobox"):
            style.configure(field, fieldbackground=PANEL, background=PANEL, foreground=TEXT,
                            insertcolor=TEXT, arrowcolor=ACCENT, bordercolor="#3B5066",
                            lightcolor=PANEL, darkcolor=PANEL, padding=4)
            style.map(field, fieldbackground=[("readonly", PANEL)], foreground=[("readonly", TEXT)],
                      bordercolor=[("focus", ACCENT)], background=[("active", "#273748")])
        style.configure("Score.TCombobox", arrowsize=22)
        style.configure("Score.TCheckbutton", background=BG, foreground=TEXT, font=(FONT, 9),
                        indicatorbackground=PANEL, indicatorforeground=ACCENT, indicatorbordercolor=MUTED)
        style.map("Score.TCheckbutton", background=[("active", BG)], indicatorbackground=[("active", PANEL)],
                  foreground=[("disabled", MUTED), ("active", TEXT)])
        style.configure("Score.TButton", bordercolor="#3B5066", lightcolor=PANEL, darkcolor=PANEL,
                        background=PANEL, foreground=TEXT,
                        font=(FONT, 9), padding=(8, 4))
        style.map("Score.TButton", background=[("active", "#273748")],
                  foreground=[("disabled", MUTED)])
        style.configure("Score.Link.TButton", background=BG, foreground=ACCENT,
                        font=(FONT, 9, "underline"), borderwidth=0, padding=(3, 1))
        style.map("Score.Link.TButton", background=[("active", BG)],
                  foreground=[("active", TEXT)])

        style.configure("Panel.Score.Link.TButton", background=PANEL)
        style.map("Panel.Score.Link.TButton", background=[("active", PANEL)])

        style.configure("Score.TNotebook", background=BG, tabmargins=0,
                        bordercolor=BG, lightcolor=BG, darkcolor=BG)
        tab = "Score.TNotebook.Tab"
        # Replace clam's dotted focus rectangle with a focus tint.
        label = ("Notebook.label", {"sticky": ""})
        padding = ("Notebook.padding", {"sticky": "nsew", "children": [label]})
        # clam draws the selected tab two pixels into the client area.
        style.layout(tab, [("Notebook.fill", {"sticky": "nsew", "children": [padding]})])
        style.configure(tab, background=PANEL, foreground=MUTED, bordercolor=BG, darkcolor=BG,
                        font=(FONT, 10, "bold"), width=6, anchor="center")
        # Override clam's smaller, asymmetric padding for selected tabs.
        colors = [("selected", "focus", "#96F1E2"), ("selected", ACCENT), ("active", "#273748"), ("!selected", PANEL)]
        style.map(tab, padding=[("selected", (19, 7)), ("!selected", (19, 7))],
                  background=colors, foreground=[("selected", BG), ("active", TEXT)],
                  expand=[("selected", (0, 0, 0, 0))])
        self.tabs = ttk.Notebook(root, style="Score.TNotebook")
        self.tabs.grid(row=0, column=0, sticky="nsew", padx=14, pady=(10, 0))
        self.tabs.enable_traversal()
        self.window_scale = None

        def fit_tabs(event=None):
            if self.window_scale and self.window_scale.resizing:
                return
            # Centre the strip over the notebook client, including its two-pixel border.
            factor = self.window_scale.factor if self.window_scale else 1
            inset = max(2, round(2 * factor))
            vertical = round(7 * factor)
            label_width = tkfont.Font(root=root, font=style.lookup(tab, "font")).measure("0" * 6)
            count = len(self.tabs.tabs())
            width, extra = divmod(self.tabs.winfo_width() - 2 * inset, count)
            left, odd = divmod(max(0, width - label_width), 2)
            style.configure("Score.TNotebook", tabmargins=(inset + extra // 2, 0, inset + extra - extra // 2, 0))
            style.map(tab, padding=[("selected", (left, vertical, left + odd, vertical)),
                                    ("!selected", (left, vertical, left + odd, vertical))])

        self.tabs.bind("<Configure>", fit_tabs)

        def page(title):
            frame = tk.Frame(self.tabs, bg=BG, pady=8)
            self.tabs.add(frame, text=title)
            return frame

        content = self.echo_tab = page("声骸")
        self.pull_tab = page("抽数")
        self.settings = page("设置")
        self.about = page("关于")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(4, weight=1)

        controls = tk.Frame(content, background=BG)
        controls.grid(row=0, column=0, sticky="ew", pady=(0, 8))
        controls.columnconfigure(1, weight=1)
        tk.Label(controls, text="评分模板", bg=BG, fg=TEXT, font=(FONT, 9)).grid(
            row=0, column=0, padx=(0, 6)
        )
        self.selector = TemplateSelector(
            controls, (AUTO_TEMPLATE, *choices), self.template_selection, self.select_template,
            on_missing=self.missing_template, font=(FONT, 9), style="Score.TCombobox",
        )
        self.selector.grid(row=0, column=1, sticky="ew")
        self.topmost = tk.BooleanVar(value=switches["topmost"])
        root.attributes("-topmost", self.topmost.get())
        self.overlay_enabled = tk.BooleanVar(value=switches["overlay_enabled"])

        scores = tk.Frame(content, background=BG)
        scores.grid(row=2, column=0, sticky="ew", pady=(0, 4))
        scores.columnconfigure((0, 1), weight=1, uniform="scores")
        self.double_crit = tk.StringVar(value="—")
        self.potential_probability = tk.StringVar(value="—")
        self.current, self.current_label, self.grade, _, double_crit_title = self.score_card(
            scores, 0, "当前评分", ACCENT, "双暴概率", self.double_crit,
        )
        self.potential, _, _, self.potential_title, probability_title = self.score_card(
            scores, 1, "理论最高", TEXT, "达成概率", self.potential_probability,
        )
        self.detail_titles = (double_crit_title, probability_title)

        goals = tk.Frame(scores, bg=PANEL, padx=10, pady=10)
        goals.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        goals.columnconfigure(0, weight=1)
        self.forecast = tk.StringVar(value=f"目标 {self.target:g} 分")
        self.advice = tk.StringVar()
        goal_font = (FONT, 12, "bold")
        self.advice_label = tk.Label(goals, textvariable=self.advice, bg=PANEL, fg=ACCENT, anchor="w",
                                     font=goal_font)
        self.advice_label.grid(row=0, column=0, columnspan=2, sticky="ew")
        self.forecast_label = tk.Label(goals, textvariable=self.forecast, bg=PANEL, fg=TEXT,
                                       font=goal_font)
        self.forecast_label.grid(row=1, column=0, sticky="w")
        self.goal_button = ttk.Button(goals, text="调整目标", style="Score.TButton", width=8,
                                      command=self.open_settings)
        self.goal_button.grid(row=1, column=1, sticky="e")
        self.roll_key = None
        self.roll_due = None
        self.roll_hint = ""
        self.cost = tk.StringVar(value="词条")
        self.rows = tk.Frame(content, bg=PANEL)
        self.rows.columnconfigure(0, weight=1)
        for column, (title, width) in enumerate(zip((self.cost, "数值", "档位", "得分"), (156, 62, 45, 76))):
            self.rows.columnconfigure(column, minsize=width)
            anchor = "w" if column == 0 else "center"
            heading = dict(textvariable=title) if column == 0 else dict(text=title)
            tk.Label(self.rows, **heading, anchor=anchor, bg=BG, fg=MUTED,
                     font=(FONT, 9, "bold"), padx=5, pady=4).grid(row=0, column=column, sticky="ew")
        tk.Frame(self.rows, bg="#42576C", height=1).grid(row=3, column=0, columnspan=4, sticky="ew",
                                                       padx=5, pady=2)
        self.cells = []
        for index in range(7):
            row_number = index + 1 if index < 2 else index + 2
            self.rows.rowconfigure(row_number, minsize=28)
            cells = []
            for column in range(4):
                cell = tk.Label(self.rows, bg=PANEL, anchor="w" if column == 0 else "center",
                                font=(FONT, 9), padx=5, bd=0)
                cell.grid(row=row_number, column=column, sticky="nsew")
                cells.append(cell)
            self.cells.append(cells)
        # The seventh slot is free whenever another roll is possible.
        prediction_bg = "#24283C"
        prediction_fg = "#C6CCFF"
        divider = tk.Frame(self.rows, bg="#424B68", height=1)
        divider.grid(row=8, column=0, columnspan=4, sticky="new")
        self.roll_title = tk.Frame(self.rows, bg=prediction_bg)
        self.roll_title.grid(row=8, column=0, sticky="nsew", pady=(1, 0))
        self.roll_caption = tk.Label(self.roll_title, bg=prediction_bg, fg=MUTED, font=(FONT, 8), padx=0, bd=0)
        self.roll_caption.pack(side="left", padx=(6, 5))
        self.roll_name = tk.Label(self.roll_title, bg=prediction_bg, fg=prediction_fg,
                                  font=(FONT, 9, "bold"), padx=0, bd=0)
        self.roll_name.pack(side="left")
        value_blank = tk.Frame(self.rows, bg=prediction_bg)
        value_blank.grid(row=8, column=1, sticky="nsew", pady=(1, 0))
        self.roll_median = tk.Label(self.rows, bg=prediction_bg, fg=MUTED, font=(FONT, 9), padx=4, bd=0)
        self.roll_median.grid(row=8, column=2, sticky="nsew", pady=(1, 0))
        self.roll_gain = tk.Label(self.rows, bg=prediction_bg, fg=prediction_fg, font=(FONT, 9, "bold"), padx=4, bd=0)
        self.roll_gain.grid(row=8, column=3, sticky="nsew", pady=(1, 0))
        self.roll_widgets = (divider, self.roll_title, value_blank, self.roll_median, self.roll_gain)
        self.show_next_roll()
        self.rows.grid(row=3, column=0, sticky="new")

        self.details = tk.Frame(content, bg=BG)
        self.details.grid(row=4, column=0, sticky="new", pady=(2, 0))
        self.details.columnconfigure((0, 1), weight=1, uniform="details")
        self.echo_name = tk.StringVar()
        self.set_name = tk.StringVar()
        for column, (label, value) in enumerate((("声骸种类", self.echo_name), ("声骸套装", self.set_name))):
            field = tk.Frame(self.details, bg=BG)
            field.grid(row=0, column=column, sticky="ew")
            tk.Label(field, text=label, bg=BG, fg=MUTED, font=(FONT, 9), padx=5).pack(side="left")
            tk.Label(field, textvariable=value, bg=BG, fg=TEXT, font=(FONT, 9), anchor="w",
                     width=1).pack(side="left", fill="x", expand=True)
        self.pull_panel = tk.Canvas(self.pull_tab, background=BG, width=1, height=1, highlightthickness=0)
        self.pull_panel.pack(fill="both", expand=True)
        self.pull_panel.bind("<Configure>", self.draw_pulls)
        self.pull_panel.bind("<Map>", self.draw_pulls)
        tk.Label(self.pull_tab, text="月相和星声合计每 160 点折算 1 抽。\n限定角色券和武器券分别使用，常驻池共用常驻券。",
                 bg=PANEL, fg=MUTED, justify="left", font=(FONT, 9), pady=10).pack(fill="x")
        self.rescan = threading.Event()
        self.loadout_active = threading.Event()
        self.scan_wait = None
        self.key_down = False
        self.retry_until = 0
        tools = tk.Frame(content, bg=BG)
        tools.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        tools.columnconfigure((0, 1), weight=1, uniform="tools")
        ttk.Button(tools, text="声骸分析", style="Score.TButton", command=self.open_analysis).grid(
            row=0, column=0, sticky="ew", padx=(0, 4))
        ttk.Button(tools, text="整套识别", style="Score.TButton", command=self.open_loadout).grid(
            row=0, column=1, sticky="ew", padx=(4, 0))

        footer = tk.Frame(root, bg=PANEL, padx=8, pady=3)
        footer.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))
        footer.columnconfigure(0, weight=1)
        self.status = tk.StringVar(value="等待鸣潮切换到前台")
        tk.Label(footer, textvariable=self.status, bg=PANEL, fg=MUTED, font=(FONT, 9),
                 width=1, anchor="w").grid(row=0, column=0, sticky="ew")
        self.update_notice = ttk.Button(footer, text="有新版本", style="Panel.Score.Link.TButton",
                                        cursor="hand2", command=self.open_about)
        self.update_notice.grid(row=0, column=1, padx=(6, 0))
        self.update_notice.grid_remove()
        self.installed_version = build_label(ROOT)
        self.version = tk.StringVar(value=self.installed_version)
        self.gpu_status = tk.StringVar(value="正在检测 GPU…")
        tk.Label(
            footer, textvariable=self.gpu_status, bg=PANEL, fg=MUTED, font=(FONT, 9),
        ).grid(row=0, column=2, padx=(8, 0))
        self.create_settings()
        self.create_about()

        root.update_idletasks()
        width = max(390, root.winfo_reqwidth())
        areas = work_areas(root)
        border = max(0, root.winfo_rootx() - root.winfo_x())
        title = max(0, root.winfo_rooty() - root.winfo_y())
        height = min(root.winfo_reqheight(), root.winfo_screenheight() - 90)
        root.minsize(width, height)
        x, y = startup_position(self.window_position, width + 2 * border, height + title + border, areas)
        # Tk interprets a bare minus as a distance from the right or bottom edge.
        root.geometry(f"{width}x{height}+{x}+{y}")
        def redraw_scaled():
            from PIL import Image, ImageTk

            factor = self.window_scale.factor
            size = tuple(max(1, round(n * factor)) for n in self.logo_source.size)
            self.about_logo = ImageTk.PhotoImage(self.logo_source.resize(size, Image.Resampling.LANCZOS), master=root)
            self.about_logo_label.configure(image=self.about_logo)
            fit_tabs()
            self.draw_pulls()
            self.render()

        # Capture grid padding for rows that are normally hidden.
        hidden = (*self.roll_widgets, self.update_notice, self.weight_panel, self.template_message)
        hidden = [widget for widget in hidden if not widget.winfo_manager()]
        for widget in hidden:
            widget.grid()
        self.window_scale = WindowScale(root, style, width, height, work_areas, redraw_scaled, (self.tabs, footer))
        for widget in hidden:
            widget.grid_remove()
        self.bind_entry_focus(root)
        root.bind("<Configure>", self.track_position, add="+")
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.overlay = ScoreOverlay(root)
        root.after(60, self.poll)

    def start_checks(self):
        if FROZEN:
            return
        if self.startup_check is not None:
            self.root.after_cancel(self.startup_check)
            self.startup_check = None
        if self.update_job is not None or self.program_updated:
            return
        for target, check in (("program", self.check_version), ("templates", self.check_templates)):
            if target in self.checking:
                continue
            self.checking.add(target)
            self.failed_checks.discard(target)
            self.update_status.set("检查中…")
            threading.Thread(target=check, name=f"{target} check", daemon=True).start()

    def on_tab_changed(self, event):
        if self.tabs.select() == str(self.about):
            self.start_checks()

    def check_templates(self):
        try:
            from .git_support import git_environment
            from .scoring import active_template_path
            git = find_git()
            if git is None:
                from scripts.update_program import bundled_templates_available
                available = bundled_templates_available(active_template_path())
                self.update_checks.put(("templates", available))
                return
            output = subprocess.check_output(
                [sys.executable, "-m", "scripts.update_xwuid_echo_templates",
                 "--check-installed", str(active_template_path())],
                cwd=ROOT, env=git_environment(git), stdin=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, timeout=30, creationflags=subprocess.CREATE_NO_WINDOW)
            if output.strip() not in (b"AVAILABLE", b"CURRENT"):
                raise ValueError("无法识别评分模板检查结果")
            self.update_checks.put(("templates", output.strip() == b"AVAILABLE"))
        except Exception:
            self.update_checks.put(("templates", None))
            logging.debug("Background template check failed", exc_info=True)

    def check_version(self):
        try:
            from scripts.update_program import available_update
            self.update_checks.put(("program", bool(available_update(ROOT, self.installed_version))))
        except Exception:
            self.update_checks.put(("program", None))
            logging.debug("Background version check failed", exc_info=True)

    def show_update_notice(self, target, available):
        if available is None:
            self.failed_checks.add(target)
            self.refresh_check_status()
            return
        self.failed_checks.discard(target)
        if available:
            self.available_updates.add(target)
        else:
            self.available_updates.discard(target)
        for key, button, label in (("program", self.program_button, "更新软件"),
                                   ("templates", self.update_button, "更新角色评分模板")):
            marked = key in self.available_updates
            button.configure(text=f"●  {label}" if marked else label,
                             style="Available.Score.TButton" if marked else "Score.TButton")
        if self.available_updates:
            self.update_notice.configure(text=self.notice_text())
            self.update_notice.grid()
        else:
            self.update_notice.grid_remove()
        self.refresh_check_status()

    def refresh_check_status(self):
        if self.update_job is not None or self.program_updated:
            return
        if self.checking:
            status = "检查中…"
        elif self.failed_checks:
            status = "检查失败"
            if len(self.failed_checks) == 1:
                status = ("软件" if "program" in self.failed_checks else "模板") + status
        else:
            status = "" if self.available_updates else "无更新"
        self.update_status.set(status)

    def notice_text(self):
        if len(self.available_updates) == 2:
            return "程序和模板有更新"
        if "templates" in self.available_updates:
            return "评分模板有更新"
        return "有新版本" if self.available_updates else ""

    def missing_template(self, query):
        self.missing_query = query
        self.template_message.grid()
        self.template_note.set(f"未找到「{query[:14]}」。可更新角色评分模板后重试。")
        self.open_about()
        self.update_button.focus_set()

    def open_about(self):
        self.tabs.select(self.about)

    def open_settings(self):
        self.tabs.select(self.settings)
        self.target_entry.focus_set()
        self.target_entry.selection_range(0, "end")

    @staticmethod
    def section(parent, title, status=None, *, heading_columns=2, status_side="right"):
        frame = tk.Frame(parent, bg=PANEL, padx=10, pady=5)
        frame.pack(fill="x", pady=(0, 4))
        frame.columnconfigure((0, 1), weight=1, uniform="fields")
        heading = tk.Frame(frame, bg=PANEL)
        heading.grid(row=0, column=0, columnspan=heading_columns, sticky="ew")
        tk.Label(heading, text=title, bg=PANEL, fg=ACCENT, font=(FONT, 10, "bold")).pack(side="left")
        if status is not None:
            tk.Label(heading, textvariable=status, bg=PANEL, fg=MUTED,
                     font=(FONT, 10 if status_side == "left" else 9)).pack(side=status_side, padx=(8, 0))
        return frame

    def create_settings(self):
        style = ttk.Style(self.root)
        style.configure("Apply.Score.TButton", background=ACCENT, foreground=BG, bordercolor=ACCENT,
                        lightcolor=ACCENT, darkcolor=ACCENT, font=(FONT, 9, "bold"))
        style.map("Apply.Score.TButton", background=[("pressed", "#5ABDAF"), ("active", "#96F1E2")])

        def pair(left, right, row, gap=8):
            left.grid(row=row, column=0, sticky="ew", padx=(0, 5), pady=(gap, 0))
            right.grid(row=row, column=1, sticky="ew", padx=(5, 0), pady=(gap, 0))

        goals = self.section(self.settings, "声骸评分", heading_columns=1)
        self.target_input = tk.StringVar(value=f"{self.target:g}")
        tk.Label(goals, text="目标分（0–50）", bg=PANEL, fg=TEXT, font=(FONT, 9)).grid(
            row=1, column=0, sticky="w", pady=(8, 4))
        self.target_entry = ttk.Entry(goals, style="Score.TEntry", textvariable=self.target_input, width=16)
        pair(self.target_entry,
             ttk.Button(goals, text="应用设置", style="Apply.Score.TButton", command=self.apply_goals), 2, gap=0)
        self.target_entry.bind("<Return>", self.apply_goals)
        ttk.Button(goals, text="声骸评分等级", style="Score.TButton", command=self.edit_grades).grid(
            row=0, column=1, sticky="e")

        advice = self.section(self.settings, "调谐建议")
        self.strategy_input = tk.StringVar(value=self.strategy)
        self.strategy_box = ttk.Combobox(advice, style="Score.TCombobox", state="readonly", width=12,
                                         values=(*tuning.PRESETS, "自定义"), textvariable=self.strategy_input)
        pair(tk.Label(advice, text="调谐策略", bg=PANEL, fg=TEXT, font=(FONT, 9), anchor="w"),
             self.strategy_box, 1)
        self.strategy_box.bind("<<ComboboxSelected>>", self.show_strategy)
        self.strategy_note = tk.StringVar()
        tk.Label(advice, textvariable=self.strategy_note, bg=PANEL, fg=MUTED, font=(FONT, 9),
                 wraplength=300, justify="left").grid(row=2, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.weight_panel = tk.Frame(advice, bg=PANEL)
        self.weight_panel.grid(row=3, column=0, columnspan=2, sticky="ew")
        self.weight_inputs = []
        for column, (label, value) in enumerate(zip(("胚子", "调谐器", "特级密音筒"), self.custom_weights)):
            self.weight_panel.columnconfigure(column, weight=1)
            tk.Label(self.weight_panel, text=label, bg=PANEL, fg=TEXT, font=(FONT, 9)).grid(
                row=0, column=column, sticky="w")
            field = tk.StringVar(value=f"{value:g}")
            entry = ttk.Entry(self.weight_panel, style="Score.TEntry", textvariable=field, width=8)
            entry.grid(row=1, column=column, sticky="ew", padx=(0, 4))
            entry.bind("<Return>", self.apply_goals)
            self.weight_inputs.append(field)
        self.show_strategy()
        self.depth_input = tk.StringVar(value=self.depth)
        self.depth_box = ttk.Combobox(advice, style="Score.TCombobox", state="readonly", width=12,
                                      values=tuple(tuning.DEPTHS), textvariable=self.depth_input)
        pair(tk.Label(advice, text="推理强度", bg=PANEL, fg=TEXT, font=(FONT, 9), anchor="w"),
             self.depth_box, 4)
        self.depth_box.bind("<<ComboboxSelected>>", self.show_depth)
        self.depth_note = tk.StringVar()
        tk.Label(advice, textvariable=self.depth_note, bg=PANEL, fg=MUTED, font=(FONT, 9),
                 wraplength=300, justify="left").grid(row=5, column=0, columnspan=2, sticky="w", pady=(6, 0))
        self.show_depth()

        style.configure("Panel.Score.TCheckbutton", background=PANEL)
        style.map("Panel.Score.TCheckbutton", background=[("active", PANEL)])
        display = self.section(self.settings, "界面显示")
        self.overlay_button = ttk.Checkbutton(
            display, style="Panel.Score.TCheckbutton", text="游戏浮层", variable=self.overlay_enabled,
            command=self.toggle_overlay,
        )
        self.topmost_button = ttk.Checkbutton(
            display, style="Panel.Score.TCheckbutton", text="窗口置顶", variable=self.topmost,
            command=self.toggle_topmost,
        )
        pair(self.overlay_button, self.topmost_button, 1)
        recognition = self.section(self.settings, "文字识别", self.gpu_status)
        self.gpu_button = ttk.Checkbutton(
            recognition, style="Panel.Score.TCheckbutton", text="优先使用 GPU",
            variable=self.gpu_selected, command=self.select_gpu, state="disabled",
        )
        self.gpu_button.grid(row=1, column=0, columnspan=2, sticky="w", pady=(8, 0))

        self.log_window = None
        ttk.Button(recognition, text="查看实时日志", style="Score.TButton", command=self.open_log).grid(
            row=1, column=1, sticky="e", pady=(8, 0))
        self.gpu_button.grid_configure(columnspan=1)
        self.shortcut_box = ttk.Entry(recognition, style="Score.TEntry", state="readonly",
                                      width=19, cursor="hand2", takefocus=True)
        self.shortcut_text = tk.StringVar(value=self.rescan_key)
        self.shortcut_box.configure(textvariable=self.shortcut_text)
        pair(tk.Label(recognition, text="重新识别快捷键", anchor="w", bg=PANEL, fg=TEXT, font=(FONT, 9)),
             self.shortcut_box, 2)
        self.shortcut_box.bind("<Button-1>", self.begin_shortcut)
        self.shortcut_box.bind("<FocusIn>", self.begin_shortcut)
        self.shortcut_box.bind("<FocusOut>", lambda _: self.shortcut_text.set(self.rescan_key))
        self.shortcut_box.bind("<KeyPress>", self.change_shortcut)

    def open_log(self):
        from .live_log import LogWindow
        if self.log_window is None or not self.log_window.window.winfo_exists():
            self.log_window = LogWindow(self)
        self.log_window.window.deiconify()
        self.log_window.window.lift()
        self.log_window.body.see("end")

    def begin_shortcut(self, event):
        self.shortcut_box.focus_set()
        self.shortcut_text.set("按键录入 · 退格清除")
        return "break"

    def change_shortcut(self, event):
        key = event.keycode
        if key == 27:
            self.root.focus_set()
            return "break"
        if key == 9:
            return
        if key == 8:
            choice = "未绑定"
        elif key in KEY_NAMES:
            user = ctypes.windll.user32
            held = [vk for vk in MODIFIERS if user.GetAsyncKeyState(vk) & 0x8000]
            choice = " + ".join([MODIFIERS[vk][0] for vk in held] + [KEY_NAMES[key]])
            modifiers = sum(MODIFIERS[vk][1] for vk in held)
            if not user.RegisterHotKey(None, 0x5753, modifiers, key):
                self.root.focus_set()
                messagebox.showwarning("重新识别", "系统无法注册该快捷键，请换一个组合。", parent=self.root)
                return "break"
            user.UnregisterHotKey(None, 0x5753)
        else:
            return "break"
        logging.getLogger(__name__).info("重新识别快捷键已设置为 %s", choice)
        self.rescan_key = choice
        self.shortcut_text.set(choice)
        self.root.focus_set()
        self.save_preferences()
        return "break"

    def watch_shortcut(self):
        self.check_rescan()
        self.root.after(16, self.watch_shortcut)

    def check_rescan(self):
        keys = shortcut_keys(self.rescan_key)
        pressed = ctypes.windll.user32.GetAsyncKeyState
        key = keys[-1] if keys else 119
        down = bool(pressed(key) & 0x8000)
        triggered = down and not self.key_down
        self.key_down = down
        if not triggered:
            return
        log = logging.getLogger(__name__)
        if not keys:
            log.info("检测到 F8，重新识别快捷键未绑定，请在设置中录入")
        elif not foreground_game():
            log.info("检测到 %s，鸣潮未在前台或窗口未识别", KEY_NAMES[key])
        elif self.pulls is not None:
            log.info("当前为唤取页面，跳过重新识别")
        elif any(bool(pressed(vk) & 0x8000) != (vk in keys) for vk in (16, 17, 18, 91, 92)):
            log.info("修饰键不匹配，当前绑定为 %s", self.rescan_key)
        else:
            log.info("检测到 %s，已请求重新识别", self.rescan_key)
            self.rescan.set()
            self.scan_wait = monotonic()
            self.retry_until = self.scan_wait + .6

    def create_about(self):
        from PIL import Image, ImageTk

        self.logo_source = Image.open(ROOT / "wuwa_score" / "about-logo.png").convert("RGBA")
        self.about_logo = ImageTk.PhotoImage(self.logo_source, master=self.about)
        self.about_logo_label = tk.Label(self.about, image=self.about_logo, bg=BG, bd=0)
        self.about_logo_label.pack(pady=(18, 8))
        tk.Label(self.about, text="wuwa-score", bg=BG, fg=TEXT, font=(FONT, 18, "bold")).pack()
        tk.Label(self.about, textvariable=self.version, bg=BG, fg=MUTED, font=(FONT, 9)).pack(pady=(0, 18))
        self.update_status = tk.StringVar()
        ttk.Style(self.root).configure("Available.Score.TButton", foreground=ACCENT, bordercolor=ACCENT)
        actions = self.section(self.about, "版本更新", self.update_status, status_side="left")
        actions.configure(padx=12, pady=12)
        self.program_button = ttk.Button(actions, text="更新软件", style="Score.TButton",
                                         command=lambda: self.start_update("program"))
        self.update_button = ttk.Button(actions, text="更新角色评分模板", style="Score.TButton",
                                        command=lambda: self.start_update("templates"))
        self.program_button.grid(row=1, column=0, sticky="ew", padx=(0, 5), pady=(8, 0))
        self.update_button.grid(row=1, column=1, sticky="ew", padx=(5, 0), pady=(8, 0))
        if FROZEN:
            self.update_button.grid_remove()
            self.program_button.grid_configure(columnspan=2, padx=0)
            self.program_button.configure(text="下载新版安装包（含评分模板）")
        self.tabs.bind("<<NotebookTabChanged>>", self.on_tab_changed, add="+")
        self.restart_button = ttk.Button(actions, text="重启", style="Score.TButton", command=self.restart)
        self.restart_button.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(8, 0))
        self.template_note = tk.StringVar()
        self.template_message = tk.Label(actions, textvariable=self.template_note, anchor="w", bg=PANEL, fg=ACCENT,
                 font=(FONT, 9), wraplength=300)
        self.template_message.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(6, 0))
        self.template_message.grid_remove()
        credits = tk.Frame(self.about, background=BG)
        credits.pack(fill="x", padx=8, pady=(8, 0))
        for side, label, text, url in (
            ("left", "作者", "IceHe何瀚清", AUTHOR_URL),
            ("right", "工具主页", "鸣潮数据实验室", PROJECT_URL),
        ):
            group = tk.Frame(credits, bg=BG)
            group.pack(side=side)
            tk.Label(group, text=label, bg=BG, fg=MUTED, font=(FONT, 9)).pack(
                side="left", padx=(0, 4), pady=3)
            ttk.Button(group, text=text, style="Score.Link.TButton", cursor="hand2",
                       command=lambda link=url: webbrowser.open_new_tab(link)).pack(side="left")

    @staticmethod
    def score_card(parent, column, label, color, detail_label, detail_value):
        card = tk.Frame(parent, background=PANEL, padx=10, pady=10)
        card.grid(row=0, column=column, sticky="ew", padx=(0, 4) if column == 0 else (4, 0))
        card.columnconfigure(1, weight=1)
        title = tk.Label(card, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9))
        title.grid(row=0, column=0, sticky="w")
        value = tk.StringVar(value="—")
        number = tk.Label(card, textvariable=value, bg=PANEL, fg=color, font=(FONT, 17, "bold"))
        number.grid(row=0, column=1, sticky="w", padx=(4, 0))
        grade = tk.Label(card, bg=PANEL, font=(FONT, 10, "bold"))
        grade.grid(row=0, column=2, sticky="e")
        detail_title = tk.Label(card, text=detail_label, bg=PANEL, fg=MUTED, font=(FONT, 9))
        detail_title.grid(row=1, column=0, sticky="w", pady=(3, 0))
        detail = tk.Label(card, textvariable=detail_value, bg=PANEL, fg=TEXT, font=(FONT, 9, "bold"))
        detail.grid(row=1, column=1, columnspan=2, sticky="w", padx=(4, 0), pady=(3, 0))
        return value, number, grade, title, detail_title

    @staticmethod
    def bind_entry_focus(window):
        def clear_selection(event):
            if event.widget.winfo_class() == "TEntry":
                event.widget.selection_clear()

        def release_entry(event):
            focused = window.focus_get()
            if focused and focused.winfo_class() == "TEntry" and event.widget is not focused:
                window.focus_set()

        window.bind("<FocusOut>", clear_selection, add="+")
        window.bind("<Button-1>", release_entry, add="+")

    def edit_grades(self):
        dialog = tk.Toplevel(self.root, bg=BG, padx=16, pady=12)
        self.bind_entry_focus(dialog)
        dialog.title("等级设置")
        dialog.transient(self.root)
        dialog.attributes("-topmost", self.topmost.get())
        dialog.resizable(False, False)
        tk.Label(dialog, text="各等级最低分（0–50）", bg=BG, fg=TEXT).grid(columnspan=2)
        inputs = []
        for row, (grade, color) in enumerate(GRADES, 1):
            tk.Label(dialog, text=grade, bg=BG, fg=color, font=(FONT, 11, "bold")).grid(row=row, column=0)
            if grade == "C":
                tk.Label(dialog, text="低于 B 级", bg=BG, fg=MUTED).grid(row=row, column=1)
                break
            value = tk.StringVar(value=f"{self.limits[row - 1]:g}")
            inputs.append(value)
            ttk.Entry(dialog, textvariable=value, width=10).grid(row=row, column=1, pady=3)

        def reset():
            for variable, limit in zip(inputs, DEFAULT_LIMITS):
                variable.set(str(limit))

        def apply():
            try:
                self.limits = parse_limits([variable.get() for variable in inputs])
            except ValueError:
                messagebox.showerror("输入无效", "请按 SSS 到 B 依次递减，最低分须大于 0 且不超过 50。", parent=dialog)
                return
            self.apply_template_preferences()
            if self.loadout:
                self.loadout.refresh()
            dialog.destroy()

        ttk.Button(dialog, text="恢复默认", command=reset).grid(row=7, column=0, pady=(10, 0))
        ttk.Button(dialog, text="应用", command=apply).grid(row=7, column=1, pady=(10, 0))
        dialog.bind("<Escape>", lambda _: dialog.destroy())
        dialog.grab_set()

    def select_template(self, name):
        if self.loadout is not None:
            self.selector.display_active(self.template_selection)
            return
        self.auto_match = self.saved_auto_match = name == AUTO_TEMPLATE
        self.last_confirmed_template = None
        self.missing_query = ""
        self.template_message.grid_remove()
        if not self.auto_match:
            self.manual_template = self.saved_template = name
        self.apply_template_preferences()

    def show_depth(self, event=None):
        self.depth_note.set(tuning.DEPTHS[self.depth_input.get()])
        self.depth_box.selection_clear()

    def show_strategy(self, event=None):
        preset = tuning.PRESETS.get(self.strategy_input.get())
        if preset:
            self.strategy_note.set(preset[1])
            self.weight_panel.grid_remove()
        else:
            self.strategy_note.set("资源越紧缺，权重填得越高。填 0 忽略消耗。")
            self.weight_panel.grid()
        self.strategy_box.selection_clear()

    def apply_goals(self, event=None):
        try:
            target = parse_target(self.target_input.get())
        except ValueError:
            messagebox.showerror("输入无效", "目标分范围为 0–50。",
                                 parent=self.root)
            return
        strategy = self.strategy_input.get()
        if strategy == "自定义":
            try:
                self.custom_weights = tuning.validate_weights([field.get() for field in self.weight_inputs])
            except ValueError:
                messagebox.showerror("输入无效", "权重范围为 0–1000000，调谐器和密音筒不能同时为 0。",
                                     parent=self.root)
                return
        self.depth = self.depth_input.get()
        self.strategy = strategy
        self.target = target
        self.target_input.set(f"{self.target:g}")
        self.apply_template_preferences()
        self.tabs.select(self.echo_tab)

    def toggle_topmost(self):
        def apply(window):
            window.attributes("-topmost", self.topmost.get())
            for child in window.winfo_children():
                # Only owned dialogs follow this switch. The game overlay is independent.
                if isinstance(child, tk.Toplevel) and child.transient():
                    apply(child)
                    if child.winfo_viewable():
                        child.lift(window)

        apply(self.root)
        self.save_preferences()

    def toggle_overlay(self):
        self.refresh_overlay()
        self.save_preferences()

    def apply_template_preferences(self):
        self.save_preferences()
        self.render()

    def track_position(self, event):
        if event.widget is not self.root or self.root.state() != "normal":
            return
        if self.position_timer is not None:
            self.root.after_cancel(self.position_timer)
        self.position_timer = self.root.after(400, self.remember_position)

    def remember_position(self):
        self.position_timer = None
        if self.root.state() == "normal":
            position = self.root.winfo_x(), self.root.winfo_y()
            if position != self.window_position:
                self.window_position = position
                self.save_preferences()

    def close(self):
        if self.position_timer is not None:
            self.root.after_cancel(self.position_timer)
        self.remember_position()
        if self.policy_cancel:
            self.policy_cancel.set()
        self.policy_pool.shutdown(wait=False, cancel_futures=True)
        self.root.destroy()

    def save_preferences(self):
        try:
            save_template_preferences(TEMPLATE_PREFERENCES, self.saved_template, self.saved_auto_match,
                                      self.target, self.limits,
                                      topmost=self.topmost.get(), overlay_enabled=self.overlay_enabled.get(),
                                      strategy=self.strategy, custom_weights=self.custom_weights, depth=self.depth,
                                      prefer_gpu=self.gpu_preference, rescan_key=self.rescan_key,
                                      window_position=self.window_position)
        except OSError:
            logging.exception("Could not save scoring template preferences")

    def select_gpu(self):
        self.gpu_preference = self.gpu_selected.get()
        self.save_preferences()
        if self.gpu_preference:
            self.gpu_status.set("OCR · GPU" if self.gpu_active else "正在加载 GPU…")
            self.prefer_gpu.set()
        else:
            self.gpu_status.set("OCR · CPU")
            self.prefer_gpu.clear()

    def update_gpu_status(self, status):
        self.gpu_active = status.active
        self.gpu_selected.set(status.active and self.gpu_preference)
        if status.available:
            if self.gpu_preference and not status.active:
                self.prefer_gpu.set()
                self.gpu_button.state(["disabled"])
                self.gpu_status.set("正在加载 GPU…")
            else:
                self.gpu_button.state(["!disabled"])
                self.gpu_status.set("OCR · GPU" if status.active else "OCR · CPU")
        else:
            self.prefer_gpu.clear()
            self.gpu_button.state(["disabled"])
            self.gpu_status.set("GPU 不可用 · 使用 CPU")

    def dialog_parent(self):
        return self.root.grab_current() or self.root

    def prompt_restart(self):
        parent = self.dialog_parent()
        previous = self.root.grab_current()
        dialog = tk.Toplevel(parent, bg=BG, padx=18, pady=16)
        dialog.title("重启生效")
        dialog.transient(parent)
        dialog.attributes("-topmost", self.topmost.get())
        dialog.resizable(False, False)
        tk.Label(dialog, text="程序已更新，重启后生效", bg=BG, fg=TEXT,
                 font=(FONT, 11, "bold")).pack(anchor="w")
        tk.Label(dialog, text="也可以稍后点击主窗口的「重启」。", bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(anchor="w", pady=(6, 14))

        def dismiss():
            dialog.destroy()
            if previous and previous.winfo_exists():
                previous.grab_set()

        def restart_now():
            dismiss()
            self.restart()

        buttons = tk.Frame(dialog, bg=BG)
        buttons.pack(fill="x")
        primary = ttk.Button(buttons, text="立即重启", style="Apply.Score.TButton",
                             default="active", command=restart_now)
        primary.pack(side="right")
        later = ttk.Button(buttons, text="稍后重启", style="Score.TButton", command=dismiss)
        later.pack(side="right", padx=(0, 8))
        dialog.protocol("WM_DELETE_WINDOW", dismiss)
        dialog.bind("<Escape>", lambda _: dismiss())
        dialog.bind("<Return>", lambda _: later.invoke() if dialog.focus_get() == later else primary.invoke())
        dialog.update_idletasks()
        x = parent.winfo_rootx() + (parent.winfo_width() - dialog.winfo_reqwidth()) // 2
        y = parent.winfo_rooty() + (parent.winfo_height() - dialog.winfo_reqheight()) // 2
        dialog.geometry(f"+{x}+{y}")
        dialog.lift()
        dialog.grab_set()
        primary.focus_set()

    def restart(self):
        if self.update_job is not None or self.restart_button.instate(["disabled"]):
            return
        self.restart_button.state(["disabled"])
        try:
            launch_after_exit()
        except OSError as error:
            self.restart_button.state(["!disabled"])
            messagebox.showerror("重启失败", str(error), parent=self.dialog_parent())
            return
        self.restarting = True
        self.close()

    def start_update(self, target):
        if FROZEN:
            webbrowser.open("https://github.com/IceHe/wuwa-score/releases/latest")
            return
        if self.update_job is not None or self.program_updated:
            return
        title = "更新软件" if target == "program" else "更新角色评分模板"
        install_git = (target == "templates" or (ROOT / ".git").exists()) and find_git() is None
        if install_git:
            approved = messagebox.askyesno(
                title,
                "更新需要 Git。是否下载并安装便携版 Git？\n\n"
                "Git 会安装在本项目目录内，下载约 40 MB，通常无需管理员权限。安装完成后会继续更新。",
                parent=self.dialog_parent(),
            )
            if not approved:
                self.update_status.set("已取消更新")
                return

        output = None
        try:
            output = tempfile.TemporaryFile()
            command = [sys.executable, "-m", "scripts.update_program", target]
            if install_git:
                command.append("--install-git")
            process = subprocess.Popen(
                command, cwd=ROOT, stdin=subprocess.DEVNULL,
                stdout=output, stderr=subprocess.STDOUT,
                creationflags=subprocess.CREATE_NO_WINDOW,
            )
        except OSError as error:
            if output is not None:
                output.close()
            self.show_update_error(title, str(error))
            return

        self.checking.discard(target)
        self.failed_checks.discard(target)
        self.update_job = process, output, target, title
        self.restart_button.state(["disabled"])
        self.program_button.state(["disabled"])
        self.update_button.state(["disabled"])
        self.update_status.set("正在安装 Git 并更新…" if install_git else "正在检查更新…")

    def poll_update(self):
        if self.update_job is None:
            return
        process, output, target, title = self.update_job
        code = process.poll()
        if code is None:
            return

        self.update_job = None
        self.restart_button.state(["!disabled"])
        with output:
            output.seek(0)
            details = output.read().decode("utf-8", errors="replace").strip()
        if code == 0 and target == "program":
            self.show_update_notice("program", False)
        self.program_updated = code == 0 and target == "program" and details.endswith("PROGRAM_UPDATED")
        if self.program_updated:
            self.update_status.set("已更新 · 请重启")
            self.prompt_restart()
            return
        self.program_button.state(["!disabled"])
        self.update_button.state(["!disabled"])
        if code != 0:
            self.show_update_error(title, details[-1400:] or f"更新脚本退出，错误码 {code}")
        elif target == "program":
            self.version.set(build_label(ROOT))
            self.refresh_check_status()
        else:
            self.reload_updated_templates(title)

    def reload_updated_templates(self, title):
        try:
            changed = reload_templates()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.show_update_error(title, f"无法加载角色评分模板。当前评分继续使用原有模板。\n\n{error}")
            return

        self.show_update_notice("templates", False)
        self.roll_key = None
        choices = template_names()
        if self.manual_template not in choices:
            self.manual_template = find_template_name(self.manual_template) or find_template_name(self.saved_template)
        self.selector.replace_choices((AUTO_TEMPLATE, *choices), self.template_selection)
        if self.missing_query:
            matches = [name for name in choices if self.missing_query.casefold() in name.casefold()]
            self.template_note.set(f"已找到 {len(matches)} 套匹配模板，请返回主窗口选择。" if matches else
                                   "仍未匹配，请检查角色名或等待上游收录。")
            self.missing_query = ""
        self.render()
        count = len(choices)
        if changed:
            self.update_status.set(f"已生效 · {count} 套")

    def show_update_error(self, title, details):
        self.update_status.set("更新失败")
        messagebox.showerror(title, details, parent=self.dialog_parent())

    def poll(self):
        while not self.update_checks.empty():
            target, available = self.update_checks.get_nowait()
            if target in self.checking:
                self.checking.remove(target)
                self.show_update_notice(target, available)
        events = []
        for _ in range(64):
            try:
                update = self.updates.get_nowait()
            except queue.Empty:
                break
            if not isinstance(update, GpuStatus) and update.sequence:
                if update.sequence <= self.last_sequence:
                    continue
                self.last_sequence = update.sequence
            # Coalesce pending paints but preserve explicit clears, pulls and device events.
            if (not self.loadout and events and getattr(events[-1], "echo", None) and
                    (getattr(update, "echo", None) or (getattr(update, "clear", False) and not update.keep_left))):
                events[-1] = update
            else:
                events.append(update)
        painted = None
        for update in events:
            if isinstance(update, GpuStatus):
                self.update_gpu_status(update)
                continue
            timings.end("ui_queue", update.queued)
            painted = update
            if self.loadout and (update.selected_role or update.echo):
                self.loadout.set_account(update.account)
                if update.selected_role:
                    self.loadout.select_role(update.selected_role)
            self.status.set(update.status)
            if update.left_only:
                self.pending_left = update.left_only
            elif update.keep_left and self.game == update.game and self.left_score is not None:
                self.pending_left = self.echo.comparison_left
            elif not update.keep_left:
                self.pending_left = None
            self.game = update.game
            self.analyzing = update.analyzing
            if update.echo is not None or update.clear:
                self.track_transition(update)
                if update.echo is not None and self.echo is None:
                    self.tabs.select(self.echo_tab)
                self.echo = self.match_tuning_context(update.echo)
                self.echo_name.set(self.echo.echo_name if self.echo else "")
                self.set_name.set(self.echo.set_name if self.echo else "")
                if update.pulls is not None and self.pulls is None:
                    self.tabs.select(self.pull_tab)
                self.pulls = update.pulls
                if self.echo and not self.echo.review:
                    self.remember_echo(self.echo)
                    self.last_confirmed = self.echo
                    self.transition_until = None
                    if update.detail is not None:
                        self.detail_origin = self.echo
                        self.detail_source = (update.detail, self.echo, self.history[0])
                        self.detail_due = monotonic() + .35
                self.render()
                if self.loadout and self.echo:
                    self.loadout.observe(self.echo)
                    if update.detail is not None and not self.echo.review:
                        # Start immediately. The loadout retains this job even after
                        # a newer preview takes over the single-Echo display.
                        job = self.loadout.queue_details(self.echo, update.detail)
                        if job is not None:
                            self.detail_job = (job, self.echo, self.history[0])
                            self.detail_source = self.detail_due = None
        self.poll_policy()
        self.poll_update()
        if self.restarting:
            return
        # Expensive conditional distributions can wait until the first score is visible.
        if self.roll_due is not None and monotonic() >= self.roll_due and not self.analyzing:
            self.roll_due = None
            self.show_next_roll(best_next_roll(self.active_template, self.echo, self.score.target))
        self.refresh_overlay()
        self.poll_details()
        if painted and painted.echo and painted.started is not None and self.overlay.drawn is not None:
            key = "preview" if (painted.echo.review or (painted.echo.comparison_left
                                 and painted.echo.comparison_left.review)) else "confirmed"
            self.root.after_idle(timings.end, "observed_to_ui_" + key, painted.started)
        if events:
            # Drain clear/score pairs promptly during consecutive selections.
            self.quick_polls = 75 if self.game and (self.analyzing or self.echo) else 10
        elif self.quick_polls:
            self.quick_polls -= 1
        self.root.after(16 if self.quick_polls else 60, self.poll)

    @property
    def effective_auto_match(self):
        return self.loadout is not None or self.auto_match

    @property
    def template_selection(self):
        if self.loadout is not None:
            return "自动匹配 · 角色声骸总分"
        if not self.effective_auto_match:
            return self.active_template
        if self.set_matched_template:
            return f"{AUTO_TEMPLATE} · {self.set_matched_template}"
        if self.role_matched_template:
            return f"{AUTO_TEMPLATE} · {self.role_matched_template}"
        return AUTO_TEMPLATE

    @property
    def overlay_template(self):
        if self.effective_auto_match:
            matched = self.set_matched_template or self.role_matched_template
            return f"{matched} (自动匹配)" if matched else self.active_template
        return self.active_template + " (指定)"

    def refresh_overlay(self):
        visible = self.overlay_enabled.get() and self.game is not None and foreground_game() == self.game
        # A slot switch clears the single Echo while OCR runs, but leaves the
        # equipped set on screen. Never open the overlay from a scan alone.
        if not visible or self.pulls is not None or not self.loadout:
            self.loadout_panel = None
        if not visible or not self.analyzing:
            self.scan_wait = None
        elif self.scan_wait is None:
            self.scan_wait = monotonic()
        if not visible:
            self.overlay.hide()
        elif self.pulls is not None:
            self.overlay.show(self.game, pulls=self.pulls)
        elif self.loadout:
            panel = (self.game, self.loadout.account, self.loadout.data.role)
            if self.echo is not None:
                self.loadout_panel = panel
            elif not self.analyzing or panel != self.loadout_panel:
                self.loadout_panel = None
                self.overlay.hide()
                return
            self.overlay.show(self.game, loadout=self.loadout.overlay_state(self.analyzing))
        elif self.analyzing and monotonic() < self.retry_until:
            self.overlay.show(self.game, status="正在重新识别…")
        elif self.analyzing and monotonic() - self.scan_wait >= 3:
            hint = (f"按 {self.rescan_key} 重新识别" if shortcut_keys(self.rescan_key)
                    else "可在设置中绑定重新识别快捷键")
            self.overlay.show(self.game, status=hint)
        elif self.analyzing and self.pending_left:
            left = self.pending_left
            # A missing candidate has no right-side geometry. Only the left badge is painted.
            self.overlay.show(self.game, left, None, self.overlay_template,
                              limits=self.limits,
                              left_score=preview_score(self.active_template, left))
        elif self.analyzing:
            self.overlay.show(self.game, status=self.status.get())
        elif self.score is not None:
            self.overlay.show(self.game, self.echo, self.score, self.overlay_template,
                              limits=self.limits, left_score=self.left_score,
                              pinned_score=self.pinned_score, roll_hint=self.roll_hint)
        else:
            self.overlay.hide()

    def draw_pulls(self, event=None):
        self.pull_panel.delete("all")
        if self.window_scale and self.window_scale.resizing:
            return
        width = self.pull_panel.winfo_width()
        factor = self.window_scale.factor if self.window_scale else 1
        if self.pulls is not None and width >= 300:
            paint_pull_table(self.pull_panel, 1, 1, width - 2, self.pulls, scale=factor)
        elif self.pulls is None:
            center = self.pull_panel.winfo_height() // 2
            self.pull_panel.create_text(width // 2, center - 32, text="等待识别唤取资源",
                                        fill=ACCENT, font=(FONT, 12, "bold"))
            self.pull_panel.create_text(width // 2, center + 16, text="在鸣潮中打开「唤取」，依次查看\n限定角色池、限定武器池和任意常驻池。",
                                        justify="center", fill=MUTED, font=self.window_scale.font((FONT, 9)) if self.window_scale else (FONT, 9))

    @staticmethod
    def stat_snapshot(echo):
        return Echo(echo.cost, echo.main_rows, echo.sub_rows, echo_name=echo.echo_name, set_name=echo.set_name)

    def track_transition(self, update):
        # The scanner clears the visible score while changing panels. Keep only
        # the last confirmed item across a short gap in the same game window.
        now = monotonic()
        if self.transition_until is None and (update.clear or (update.echo and update.echo.review)):
            self.transition_until = now + 3
        changed_window = update.game and self.last_window is not None and update.game.hwnd != self.last_window
        expired = self.transition_until is not None and now > self.transition_until
        if update.pulls is not None or update.left_only or changed_window or expired:
            self.last_confirmed = None
            self.last_confirmed_template = None
            self.detail_origin = self.detail_source = self.detail_due = None
        if update.game:
            self.last_window = update.game.hwnd

    def match_tuning_context(self, echo):
        if not echo or echo.review:
            return echo
        previous = self.last_confirmed
        if not previous or not same_tuning_echo(previous, echo):
            self.detail_origin = self.detail_source = self.detail_due = None
            return echo
        # Only inherit the prior role in enhancement. A new explicit role wins.
        if echo.anchors[0].left < .5 and not echo.automatic_template:
            echo = replace(echo, equipped_names=previous.equipped_names,
                           context_role_id=previous.context_role_id)
        return replace(echo, echo_name=echo.echo_name or previous.echo_name,
                       set_name=echo.set_name or previous.set_name)

    def poll_details(self):
        if self.loadout:
            self.loadout.poll_details()
        if self.detail_job:
            job, source, entry = self.detail_job
            if not job.done():
                return
            self.detail_job = None
            relevant = source is self.echo or source is self.detail_origin
            if source is self.detail_origin:
                self.detail_origin = None
            if job.cancelled():
                return
            if job.exception():
                logging.warning("Optional Echo details unavailable: %s", job.exception())
                name, group = "", ""
            else:
                name, group = job.result()
            if relevant and (name or group):
                current = self.echo if source is self.echo else self.last_confirmed
                enriched = replace(source, echo_name=name or source.echo_name, set_name=group or source.set_name)
                if source is not current:
                    if not current or not same_tuning_echo(enriched, current):
                        if self.effective_auto_match and self.echo:
                            self.render()
                            self.refresh_overlay()
                        return
                    enriched = replace(current, echo_name=name or current.echo_name,
                                       set_name=group or current.set_name)
                    entry = self.history[0] if self.history else None
                self.last_confirmed = enriched
                if self.history and self.history[0] is entry:
                    snapshot = self.stat_snapshot(enriched)
                    if snapshot in self.history[1:]:
                        self.history.remove(snapshot)
                    self.history[0] = snapshot
                if current is self.echo:
                    self.echo = enriched
                    self.echo_name.set(enriched.echo_name)
                    self.set_name.set(enriched.set_name)
                    if self.effective_auto_match and not enriched.automatic_template:
                        self.render()
                        self.refresh_overlay()
                    elif self.analysis:
                        self.analysis.refresh()
            elif relevant and self.echo and self.effective_auto_match:
                self.render()
                self.refresh_overlay()
        if self.detail_due and monotonic() >= self.detail_due and self.roll_due is None:
            from .details import read_details
            self.detail_due = None
            frame, source, entry = self.detail_source
            self.detail_source = None
            self.detail_job = (self.detail_pool.submit(read_details, frame), source, entry)

    def remember_echo(self, echo):
        # Store only the displayed stats, never frame data, equipment or account context.
        entry = self.stat_snapshot(echo)
        if entry in self.history:
            self.history.remove(entry)
        self.history.insert(0, entry)
        del self.history[100:]

    def open_loadout(self):
        if self.loadout is None:
            self.loadout = LoadoutWindow(self, TEMPLATE_PREFERENCES.parent / "loadouts")
            self.loadout_active.set()
            self.rescan.set()
            self.selector.state(["disabled"])
            self.render()
            self.refresh_overlay()
        else:
            self.loadout.window.deiconify()
            self.loadout.window.lift()

    def close_loadout(self):
        self.loadout_active.clear()
        self.loadout = None
        self.loadout_panel = None
        self.selector.state(["!disabled"])
        self.render()
        self.refresh_overlay()

    def open_analysis(self):
        if self.analysis is None:
            self.analysis = AnalysisWindow(self)
        else:
            self.analysis.window.deiconify()
            self.analysis.window.lift()

    def toggle_pin(self):
        self.pin_echo(None if self.pinned else self.echo)

    def pin_echo(self, echo):
        if echo and echo.review:
            return
        self.pinned = self.stat_snapshot(echo) if echo else None
        self.render()
        if self.pinned and self.analysis:
            self.analysis.switch(1)

    def render(self):
        self.left_score = self.pinned_score = None
        self.role_matched_template = self.set_matched_template = None
        if self.echo is None:
            if self.effective_auto_match:
                self.set_matched_template = self.last_confirmed_template
                self.active_template = self.last_confirmed_template or default_template()
            else:
                self.active_template = self.manual_template or default_template()
        self.policy_request = None
        self._render_current()
        if self.policy_cancel and self.policy_job[0] != self.policy_request:
            self.policy_cancel.set()
        self.selector.display_active(self.template_selection)
        if self.analysis:
            self.analysis.refresh()

    def request_policy(self, *key):
        if key in self.policies:
            return self.policies[key]
        # Coalesce rapid OCR changes. Only the latest request waits behind an active solve.
        self.policy_request = key
        if self.policy_job is None:
            function, *args = key
            kwargs = {}
            if function is tuning.blank_threshold:
                self.policy_cancel = threading.Event()
                kwargs["cancelled"] = self.policy_cancel
            self.policy_job = key, self.policy_pool.submit(function, *args, **kwargs)
        return None

    def poll_policy(self):
        if self.policy_job is None:
            return
        key, future = self.policy_job
        if not future.done():
            return
        self.policy_job = None
        cancelled = self.policy_cancel and self.policy_cancel.is_set()
        self.policy_cancel = None
        if not cancelled:
            try:
                result = future.result()
            except Exception:
                logging.exception("Failed to calculate tuning policy")
                result = {} if key[0] is tuning.solve else None
            if len(self.policies) >= 16:
                self.policies.pop(next(iter(self.policies)))
            self.policies[key] = result
        if self.policy_request == key:
            self.render()
        elif self.policy_request:
            self.request_policy(*self.policy_request)

    @property
    def resource_weights(self):
        preset = tuning.PRESETS.get(self.strategy)
        return preset[0] if preset else self.custom_weights

    def score_panel(self, template, echo, *, preview=False):
        if echo.review or preview:
            return preview_score(template, echo)
        return calculate_echo_score(template, echo.cost, echo.main_rows, echo.sub_rows,
                                    target=self.target, weights=self.resource_weights, depth=self.depth,
                                    solver=self.request_policy if echo is self.echo else None)

    def schedule_prediction(self, key=None):
        if key != self.roll_key:
            self.roll_key = key
            self.roll_due = monotonic() + .15 if key else None
            self.show_next_roll()

    def show_next_roll(self, roll=None):
        self.roll_hint = ""
        if roll is None:
            for widget in self.roll_widgets:
                widget.grid_remove()
            return

        caption, name, gain = "下一条无可加分词条", "", ""
        self.roll_hint = caption
        if roll.maximum:
            caption, name = "下条最佳", roll.name
            gain = f"+{roll.median:.2f}"
            self.roll_hint = f"{caption} {name} · 中位值 {gain} 分"
        self.roll_caption.configure(text=caption)
        self.roll_name.configure(text=name)
        self.roll_median.configure(text="中位值" if gain else "")
        self.roll_gain.configure(text=gain)
        for widget in self.roll_widgets:
            widget.grid()

    def _render_current(self):
        if self.pulls is not None or not self.echo or self.echo.review or len(self.echo.sub_rows) >= 5:
            self.schedule_prediction()
        if self.tabs.select() == str(self.pull_tab):
            self.draw_pulls()
        for cells in self.cells:
            for cell in cells:
                cell.configure(text="")
        done = self.echo is not None and not self.echo.review and len(self.echo.sub_rows) == 5
        self.potential_title.configure(text="目标分" if done else "理论最高")
        self.detail_titles[0].configure(text="双暴" if done else "双暴概率")
        self.detail_titles[1].configure(text="目标分差" if done else "达成概率")
        if self.echo is None:
            self.score = None
            self.current.set("—")
            self.grade.configure(text="")
            self.current_label.configure(fg=ACCENT)
            self.potential.set("—")
            self.double_crit.set("—")
            self.potential_probability.set("—")
            self.forecast.set(f"目标 {self.target:g} 分")
            self.advice.set("")
            self.cost.set("词条")
            return

        echo = self.echo
        if self.effective_auto_match:
            matched = echo.automatic_template
            if not echo.review:
                self.role_matched_template = matched
                if not matched:
                    self.set_matched_template = template_for_echo_set(echo)
            # A detail frame arrives before its asynchronous set OCR. Reuse only
            # the template, never the previous item's stats, role or set name.
            if not echo.review and echo is self.last_confirmed:
                if matched or self.set_matched_template or self.detail_origin is None:
                    self.last_confirmed_template = matched or self.set_matched_template
            if not matched and (echo.review or self.detail_origin is not None):
                self.set_matched_template = self.set_matched_template or self.last_confirmed_template
            template = matched or self.set_matched_template or default_template()
        else:
            template = self.manual_template or default_template()
        self.active_template = template
        if self.pinned:
            self.pinned_score = self.score_panel(template, self.pinned, preview=bool(echo.review))
        score = self.score_panel(template, echo)
        left = echo.comparison_left
        self.left_score = self.score_panel(template, left, preview=True) if left else None
        self.advice_label.configure(fg=CAUTION_COLOR if echo.review else advice_color(score))
        if echo.review:
            for variable in (self.potential, self.double_crit, self.potential_probability):
                variable.set("—")
            self.forecast.set("")
            self.advice.set(f"主词条疑似无效 · {echo.review}" if score.main_warning else "暂估 · " + echo.review)
        elif done:
            self.forecast.set("")
            self.advice.set(score.advice)
            self.potential.set(f"{score.target:g}")
            self.double_crit.set("已集齐" if score.double_crit_probability == 1 else "未集齐")
            self.potential_probability.set(difference(score.current_score, score.target))
        else:
            self.schedule_prediction(None if score.main_warning else
                                     (template, echo.cost, echo.main_rows, echo.sub_rows, self.target))
            if score.main_warning:
                self.forecast.set("")
                self.advice.set(score.advice)
            else:
                probability = format_rare_probability(score.target_probability)
                self.forecast.set(f"≥ {score.target:g} 分 · 达标率 {probability}")
                self.advice.set(f"{score.current_score:.2f} 分 · {score.advice}")
            self.potential.set(f"{score.potential_score:.2f}")
            self.double_crit.set(format_double_crit_probability(echo.sub_rows))
            self.potential_probability.set(format_rare_probability(score.potential_score_probability))
        self.score = score
        grade, color = score_grade(score.current_score, self.limits)
        self.grade.configure(text=grade, fg=color)
        self.current_label.configure(fg=color)
        self.current.set(f"{score.current_score:.2f}")
        self.cost.set(f"{echo.cost} COST")
        for index, (row, points) in enumerate(zip(echo.main_rows + echo.sub_rows, score.row_scores)):
            main = index < len(echo.main_rows)
            style = score.row_styles[index]
            color = STAT_COLORS[style]
            name, value, tier, points_label = self.cells[index]
            name.configure(text=row.stat_name, fg=color)
            value.configure(text=row.value_text, fg=color)
            if main:
                tier.configure(text="主词条", fg=color)
            elif roll := substat_tier(row.stat_name, row.value):
                rank = roll[0]
                ink = TIER_COLORS[tier_emphasis(row.stat_name, rank)]
                tier.configure(text=f"{rank}档", fg=color if style == "muted" else ink)
            ink, face = score_ink(style, points, (FONT, 9, "bold"), (FONT, 9))
            points_label.configure(text=f"{points:.2f}", fg=ink, font=self.window_scale.font(face) if self.window_scale else face)


def run(template):
    import ctypes

    enable_dpi_awareness()
    ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("IceHe.WuwaScore")
    root = tk.Tk()
    updates = queue.SimpleQueue()
    stop = threading.Event()
    from .live_log import install_log
    install_log()
    window = ScoreWindow(root, template, updates)
    logging.getLogger(__name__).info("重新识别快捷键为 %s，仅鸣潮前台生效", window.rescan_key)
    window.watch_shortcut()
    worker = threading.Thread(target=scan_live, args=(updates, stop),
                              kwargs={"prefer_gpu": window.prefer_gpu, "rescan": window.rescan,
                                      "loadout_active": window.loadout_active}, name="Echo OCR")
    worker.start()
    window.startup_check = root.after(1500, window.start_checks)
    try:
        ready = os.environ.pop("WUWA_SCORE_WINDOW_READY", None)
        if ready:
            root.update_idletasks()
            if not root.winfo_viewable():
                root.wait_visibility()
            root.update_idletasks()
            Path(ready).touch()
        root.mainloop()
    finally:
        stop.set()
        worker.join()
        timings.save()
        if window.update_job is not None:
            _, output, _, _ = window.update_job
            output.close()

"""Live scoring window and background OCR loop."""

from dataclasses import dataclass
import logging
from pathlib import Path
import queue
import subprocess
import sys
import tempfile
import threading
import tkinter as tk
from tkinter import messagebox, ttk
import webbrowser

from .build_info import build_label
from .capture import GameWindow, capture_game, enable_dpi_awareness, foreground_game
from .convene import ConveneReader, Pulls
from .git_support import find_git
from .overlay import ScoreOverlay, paint_pull_table
from .preferences import parse_goals, load_template_preferences, save_template_preferences
from .recognition import Echo
from .scoring import (
    calculate_echo_score, default_template, format_probability, format_template_label,
    reload_templates, substat_tier_label, template_names,
)
from .template_selector import TemplateSelector

ROOT = Path(__file__).resolve().parents[1]
PULL_BALANCES = ROOT / "cache" / "convene-balances.json"
TEMPLATE_PREFERENCES = ROOT / "cache" / "score-preferences.json"
PROJECT_URL = "https://github.com/IceHe/wuwa-score"
AUTHOR_URL = "https://space.bilibili.com/13378662"
ANALYZING_ECHO = "正在分析新声骸…"
PARTIAL_ECHO = "部分词条暂未识别"
WATCH_INTERVAL = 0.15
SEARCH_INTERVAL = 0.5
OCCLUSION_GRACE_FRAMES = 5


@dataclass(frozen=True)
class Update:
    status: str
    echo: Echo | None = None
    clear: bool = False
    game: GameWindow | None = None
    analyzing: bool = False
    pulls: Pulls | None = None


@dataclass(frozen=True)
class GpuStatus:
    available: bool
    active: bool = False


def _echo_values(echo):
    return (echo.cost, echo.equipped_names, echo.context_role_id,
            tuple((row.stat_name, row.value) for row in echo.main_rows + echo.sub_rows))


def _missing_rows(candidate, reference):
    if len(candidate.sub_rows) >= len(reference.sub_rows):
        return False
    # A shorter detail panel moves the skill heading upward. A row that
    # disappeared inside the same span is usually a missed OCR line.
    return (candidate.stat_end is None or reference.stat_end is None
            or reference.stat_end - candidate.stat_end < 0.02)


def scan_live(updates, stop, capture=capture_game, *, prefer_gpu=None):
    reader = None
    cpu_model = None
    gpu_model = None
    gpu_active = False
    previous = None
    scored = None
    scored_signature = None
    pending = None
    missed = 0
    prefer_tuning = False
    retry_transition = False
    last_game = None
    convene = ConveneReader(PULL_BALANCES)

    def publish(update):
        nonlocal previous
        if update != previous:
            updates.put(update)
            previous = update

    def take_frame():
        try:
            frame = capture()
        except OSError:
            publish(Update("暂时无法截取画面，正在重试"))
            return None
        if frame is None:
            publish(Update("等待鸣潮切到前台"))
        return frame

    def start_switch(game):
        nonlocal scored, pending, missed, retry_transition
        scored = pending = None
        missed = 0
        retry_transition = True
        publish(Update(ANALYZING_ECHO, clear=True, game=game, analyzing=True))

    if prefer_gpu is not None:
        try:
            from .ocr import load_gpu_model
            gpu_model = load_gpu_model()
        except (ImportError, OSError):
            logging.exception("Could not probe DirectML OCR")
        updates.put(GpuStatus(gpu_model is not None))

    while not stop.is_set():
        requested = gpu_model is not None and prefer_gpu.is_set()
        if requested != gpu_active:
            gpu_active = requested
            if reader is not None:
                reader.use_model(gpu_model if gpu_active else cpu_model)
            updates.put(GpuStatus(True, active=gpu_active))
        frame = take_frame()
        if frame is None:
            retry_transition = False
            pending = None
            stop.wait(SEARCH_INTERVAL)
            continue
        image, game = frame
        try:
            if reader is None:
                publish(Update("正在加载 OCR 模型…"))
                from .ocr import EchoReader, echo_identity_changed, echo_panel_changed, echo_panel_signature
                reader = EchoReader()
                cpu_model = reader.model
                if gpu_active:
                    reader.use_model(gpu_model)
                # Load takes longer than one scan. Discard the pre-load frame.
                continue
            if last_game is not None and last_game.hwnd != game.hwnd:
                convene.reset()
                reader.reset_resonator()
                reader.equipped_names = ()
            last_game = game
            pulls = convene.read(image, reader.model)
            if pulls is not None:
                scored = pending = None
                missed = 0
                retry_transition = prefer_tuning = False
                reader.reset_resonator()
                reader.equipped_names = ()
                publish(Update("唤取 · 抽数统计", clear=True, game=game, pulls=pulls))
                stop.wait(WATCH_INTERVAL)
                continue
            if scored is not None:
                if game != scored.game:
                    start_switch(game)
                else:
                    observed = echo_panel_signature(image, scored.echo)
                    if echo_identity_changed(scored_signature, observed):
                        start_switch(game)
                    elif pending is None and not missed and not echo_panel_changed(scored_signature, observed):
                        publish(scored)
                        stop.wait(WATCH_INTERVAL)
                        continue
            equipped_names = reader.equipped_names
            reference = scored.echo if scored is not None else None
            echo = reader.read(image, prefer_tuning=prefer_tuning, reference=reference)
            signature = echo_panel_signature(image, echo) if echo is not None else None
        except Exception:
            if gpu_active and reader is not None:
                logging.exception("DirectML OCR failed, switching to OpenVINO CPU")
                gpu_active = False
                gpu_model = None
                reader.use_model(cpu_model)
                updates.put(GpuStatus(False))
                continue
            logging.exception("Echo OCR failed")
            publish(Update("OCR 运行失败，错误详情见终端", clear=True))
            return

        if reader.roster_seen is True:
            scored = pending = None
            missed = 0
            retry_transition = prefer_tuning = False
            publish(Update("请打开声骸详情、强化或唤取页面", clear=True))
            stop.wait(WATCH_INTERVAL)
            continue
        if echo is not None and scored is not None:
            tuning = echo.anchors[0].left < 0.5
            if tuning != prefer_tuning:
                start_switch(game)
        if echo is None or (scored is not None and _missing_rows(echo, scored.echo)):
            pending = None
            if scored is not None:
                missed += 1
                if missed < OCCLUSION_GRACE_FRAMES:
                    reader.equipped_names = equipped_names
                    stop.wait(WATCH_INTERVAL)
                    continue
                scored = None
            if retry_transition:
                # Keep the equipped character across a brief transition into tuning.
                reader.equipped_names = equipped_names
                retry_transition = False
                stop.wait(WATCH_INTERVAL)
                continue
            publish(Update("请打开声骸详情、强化或唤取页面", clear=True))
            stop.wait(SEARCH_INTERVAL)
            continue

        # Check the newest pixels before publishing. OCR can finish after the
        # user has already moved to another Echo or closed the game panel.
        latest = take_frame()
        if latest is None or latest[1] != game:
            reader.equipped_names = equipped_names
            reader.reset_resonator()
            continue
        latest_signature = echo_panel_signature(latest[0], echo)
        if echo_identity_changed(signature, latest_signature):
            reader.equipped_names = equipped_names
            reader.reset_resonator()
            start_switch(game)
            continue
        pixels_changed = echo_panel_changed(signature, latest_signature)
        values = _echo_values(echo)
        if scored is not None and values == _echo_values(scored.echo):
            # Geometry and pixels may jitter while the stat values stay equal.
            # Keep the displayed result and compare from the frame OCR used
            # when a newer frame might already show different values.
            if any(abs(old.left - new.left) > 0.012 or abs(old.center_y - new.center_y) > 0.012
                   for old, new in zip(scored.echo.anchors, echo.anchors)):
                scored = Update("已识别当前声骸", echo, game=game)
            scored_signature = echo_panel_signature(image if pixels_changed else latest[0], scored.echo)
            pending = None
            missed = 0
            publish(scored)
            stop.wait(WATCH_INTERVAL)
            continue
        if scored is not None or pixels_changed:
            if pending is None or pending[0] != values or echo_identity_changed(pending[1], signature):
                pending = values, signature
                reader.equipped_names = equipped_names
                if scored is not None:
                    missed += 1
                    if missed >= OCCLUSION_GRACE_FRAMES:
                        publish(Update(PARTIAL_ECHO, clear=True, game=game, analyzing=True))
                stop.wait(WATCH_INTERVAL)
                continue
        scored = Update("已识别当前声骸", echo, game=game)
        scored_signature = signature if pixels_changed else latest_signature
        prefer_tuning = echo.anchors[0].left < 0.5
        pending = None
        missed = 0
        retry_transition = False
        publish(scored)
        stop.wait(WATCH_INTERVAL)


BG = "#101721"
PANEL = "#1A2634"
TEXT = "#F0F5FA"
MUTED = "#9EAFBE"
ACCENT = "#7CE5D4"
FONT = "Microsoft YaHei UI"


class ScoreWindow:
    def __init__(self, root, template, updates):
        self.root = root
        self.updates = updates
        self.echo = None
        self.pulls = None
        self.game = None
        self.score = None
        choices = template_names()
        self.saved_template, automatic, self.target, self.threshold = load_template_preferences(TEMPLATE_PREFERENCES)
        manual_template = template or self.saved_template
        self.manual_template = manual_template if manual_template in choices else None
        self.last_matched_template = None
        self.applied_template_label = self.manual_template or default_template()
        self.update_job = None
        self.program_updated = False
        self.analyzing = False
        self.prefer_gpu = threading.Event()

        root.title("wuwa-score · 声骸评分与抽数统计")
        root.configure(background=BG)
        # Start between the two game panels so the window does not cover
        # the stats it needs to capture on a typical single-display setup.
        offset = max(0, (root.winfo_screenwidth() - 390) // 2)
        root.minsize(375, 642)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        style = ttk.Style()
        style.theme_use("clam")
        style.configure("Treeview", background=PANEL, foreground=TEXT, fieldbackground=PANEL,
                        rowheight=25, font=(FONT, 9), borderwidth=0)
        style.configure("Treeview.Heading", background=BG, foreground=MUTED,
                        font=(FONT, 9, "bold"))
        style.map("Treeview", background=[("selected", "#334B61")])
        style.configure("Score.TCheckbutton", background=BG, foreground=TEXT, font=(FONT, 9))
        style.map("Score.TCheckbutton", background=[("active", BG)],
                  foreground=[("disabled", MUTED), ("active", TEXT)])
        style.configure("Score.TButton", background=PANEL, foreground=TEXT,
                        font=(FONT, 9), padding=(8, 4))
        style.map("Score.TButton", background=[("active", "#273748")],
                  foreground=[("disabled", MUTED)])
        style.configure("Score.Link.TButton", background=BG, foreground=ACCENT,
                        font=(FONT, 9, "underline"), borderwidth=0, padding=(3, 1))
        style.map("Score.Link.TButton", background=[("active", BG)],
                  foreground=[("active", TEXT)])

        content = tk.Frame(root, background=BG, padx=14, pady=12)
        content.grid(sticky="nsew")
        content.columnconfigure(0, weight=1)
        content.rowconfigure(3, weight=1)

        controls = tk.Frame(content, background=BG)
        controls.grid(row=0, column=0, sticky="ew", pady=(0, 10))
        controls.columnconfigure(1, weight=1)
        tk.Label(controls, text="评分模板", bg=BG, fg=TEXT, font=(FONT, 9)).grid(
            row=0, column=0, padx=(0, 6)
        )
        self.selector = TemplateSelector(
            controls, choices, self.applied_template_label, self.select_template, font=(FONT, 9)
        )
        self.selector.grid(row=0, column=1, sticky="ew")
        self.auto_match = tk.BooleanVar(value=automatic)
        ttk.Checkbutton(
            controls, style="Score.TCheckbutton", text="自动", variable=self.auto_match,
            command=self.apply_template_preferences,
        ).grid(row=0, column=2, padx=(8, 0))
        self.topmost = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            controls, style="Score.TCheckbutton", text="置顶", variable=self.topmost,
            command=lambda: root.attributes("-topmost", self.topmost.get()),
        ).grid(row=0, column=3, padx=(8, 0))

        self.status = tk.StringVar(value="等待鸣潮切到前台")
        tk.Label(content, textvariable=self.status, bg=BG, fg=MUTED, font=(FONT, 9),
                 anchor="w").grid(row=1, column=0, sticky="ew", pady=(0, 8))

        scores = tk.Frame(content, background=BG)
        scores.grid(row=2, column=0, sticky="ew", pady=(0, 10))
        scores.columnconfigure((0, 1), weight=1, uniform="scores")
        self.current = self.score_card(scores, 0, "当前评分", ACCENT)
        self.potential = self.score_card(scores, 1, "理论最高", TEXT)
        probability = tk.Frame(scores, background=PANEL, padx=12, pady=3)
        probability.grid(row=1, column=0, columnspan=2, sticky="ew", pady=(4, 0))
        probability.columnconfigure(0, weight=1)
        self.double_crit = tk.StringVar(value="—")
        self.potential_probability = tk.StringVar(value="—")
        for row, (label, value) in enumerate((
            ("双暴概率", self.double_crit),
            ("理论最高分概率", self.potential_probability),
        )):
            tk.Label(probability, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9)).grid(
                row=row, column=0, sticky="w"
            )
            tk.Label(probability, textvariable=value, bg=PANEL, fg=TEXT, font=(FONT, 11, "bold")).grid(
                row=row, column=1, sticky="e"
            )

        goals = tk.Frame(scores, bg=PANEL, padx=8, pady=4)
        goals.grid(row=2, column=0, columnspan=2, sticky="ew")
        self.target_input = tk.StringVar(value=f"{self.target:g}")
        self.threshold_input = tk.StringVar(value=f"{self.threshold:g}")
        for label, variable in (("目标分", self.target_input), ("继续门槛 %", self.threshold_input)):
            tk.Label(goals, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(side="left")
            entry = ttk.Entry(goals, textvariable=variable, width=6)
            entry.pack(side="left", padx=4)
            entry.bind("<Return>", self.apply_goals)
        ttk.Button(goals, text="应用", width=5, command=self.apply_goals).pack(side="right")
        self.forecast = tk.StringVar(value="—")
        self.advice = tk.StringVar()
        for row, variable, color in ((3, self.forecast, TEXT), (4, self.advice, ACCENT)):
            tk.Label(scores, textvariable=variable, bg=PANEL, fg=color, font=(FONT, 10, "bold")).grid(
                row=row, column=0, columnspan=2, sticky="ew")

        columns = ("stat", "value", "tier", "score")
        self.rows = ttk.Treeview(content, columns=columns, show="headings", height=7,
                                 selectmode="none")
        for column, label, width in zip(columns, ("词条", "数值", "档位", "得分"),
                                        (156, 62, 45, 62)):
            self.rows.heading(column, text=label, anchor="w" if column == "stat" else "center")
            self.rows.column(column, width=width, minwidth=width, stretch=column == "stat",
                             anchor="w" if column == "stat" else "center")
        self.rows.tag_configure("main", foreground=ACCENT)
        self.rows.grid(row=3, column=0, sticky="nsew")
        self.pull_panel = tk.Canvas(content, background=BG, width=1, height=1,
                                    highlightthickness=0)
        self.pull_panel.bind("<Configure>", self.draw_pulls)
        footer = tk.Frame(content, background=BG)
        footer.grid(row=4, column=0, sticky="ew", pady=(5, 0))
        footer.columnconfigure(0, weight=1)
        self.cost = tk.StringVar()
        tk.Label(footer, textvariable=self.cost, bg=BG, fg=MUTED, font=(FONT, 9),
                 anchor="w").grid(row=0, column=0, sticky="ew")
        self.overlay_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            footer, style="Score.TCheckbutton", text="游戏浮层", variable=self.overlay_enabled,
            command=self.refresh_overlay,
        ).grid(row=0, column=1, padx=(8, 0))

        actions = tk.Frame(content, background=BG)
        actions.grid(row=5, column=0, sticky="ew", pady=(8, 0))
        self.program_button = ttk.Button(actions, text="更新程序", style="Score.TButton",
                                         command=lambda: self.start_update("program"))
        self.program_button.pack(side="left", padx=(0, 6))
        self.update_button = ttk.Button(actions, text="更新角色权重", style="Score.TButton",
                                        command=lambda: self.start_update("templates"))
        self.update_button.pack(side="left")
        self.update_status = tk.StringVar()
        tk.Label(actions, textvariable=self.update_status, bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(side="left", padx=(8, 0))

        gpu_controls = tk.Frame(content, background=BG)
        gpu_controls.grid(row=6, column=0, sticky="ew", pady=(5, 0))
        self.gpu_selected = tk.BooleanVar(value=False)
        self.gpu_status = tk.StringVar(value="正在检测 GPU…")
        self.gpu_button = ttk.Checkbutton(
            gpu_controls, style="Score.TCheckbutton", text="优先使用 GPU",
            variable=self.gpu_selected, command=self.select_gpu,
        )
        self.gpu_button.state(["disabled"])
        self.gpu_button.pack(side="left")
        tk.Label(gpu_controls, textvariable=self.gpu_status, bg=BG, fg=MUTED,
                 font=(FONT, 9)).pack(side="right")

        credits = tk.Frame(content, background=BG)
        credits.grid(row=7, column=0, sticky="ew", pady=(6, 0))
        tk.Label(credits, text="作者", bg=BG, fg=MUTED, font=(FONT, 9)).pack(side="left")
        ttk.Button(
            credits, text="IceHe何瀚清", style="Score.Link.TButton", cursor="hand2",
            command=lambda: webbrowser.open_new_tab(AUTHOR_URL),
        ).pack(side="left", padx=(3, 0))
        ttk.Button(
            credits, text="GitHub ↗", style="Score.Link.TButton", cursor="hand2",
            command=lambda: webbrowser.open_new_tab(PROJECT_URL),
        ).pack(side="right")

        tk.Label(content, text=build_label(ROOT), bg=BG, fg=MUTED,
                 font=(FONT, 9), anchor="w").grid(row=8, column=0, sticky="ew", pady=(2, 0))

        root.update_idletasks()
        height = min(max(642, root.winfo_reqheight()), root.winfo_screenheight() - 90)
        root.geometry(f"{max(390, root.winfo_reqwidth())}x{height}+{offset}+48")
        self.overlay = ScoreOverlay(root)
        root.after(60, self.poll)

    @staticmethod
    def score_card(parent, column, label, color):
        card = tk.Frame(parent, background=PANEL, padx=12, pady=5)
        card.grid(row=0, column=column, sticky="ew", padx=(0, 4) if column == 0 else (4, 0))
        tk.Label(card, text=label, bg=PANEL, fg=MUTED, font=(FONT, 9)).pack(anchor="w")
        value = tk.StringVar(value="—")
        tk.Label(card, textvariable=value, bg=PANEL, fg=color, font=(FONT, 23, "bold")).pack(
            anchor="w"
        )
        return value

    def select_template(self, name):
        self.manual_template = self.saved_template = name
        self.apply_template_preferences()

    def apply_goals(self, event=None):
        try:
            self.target, self.threshold = parse_goals(self.target_input.get(), self.threshold_input.get())
        except ValueError:
            messagebox.showerror("输入无效", "目标分范围为 0–50，继续门槛范围为 0–100%。")
            return
        self.target_input.set(f"{self.target:g}")
        self.threshold_input.set(f"{self.threshold:g}")
        self.apply_template_preferences()

    def apply_template_preferences(self):
        try:
            save_template_preferences(TEMPLATE_PREFERENCES, self.saved_template, self.auto_match.get(),
                                      self.target, self.threshold)
        except OSError:
            logging.exception("Could not save scoring template preferences")
        self.render()

    def select_gpu(self):
        if self.gpu_selected.get():
            self.prefer_gpu.set()
        else:
            self.prefer_gpu.clear()

    def update_gpu_status(self, status):
        if status.available:
            self.gpu_button.state(["!disabled"])
            self.gpu_status.set("OCR · GPU" if status.active else "OCR · CPU")
        else:
            self.prefer_gpu.clear()
            self.gpu_selected.set(False)
            self.gpu_button.state(["disabled"])
            self.gpu_status.set("GPU 不可用 · 使用 CPU")

    def start_update(self, target):
        if self.update_job is not None or self.program_updated:
            return
        title = "更新程序" if target == "program" else "更新角色权重"
        install_git = find_git() is None
        if install_git:
            approved = messagebox.askyesno(
                title,
                "更新需要 Git。是否下载并安装便携版 Git？\n\n"
                "Git 会安装在本项目目录内，下载约 40 MB，通常无需管理员权限。安装完成后会继续更新。",
                parent=self.root,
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

        self.update_job = process, output, target, title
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
        with output:
            output.seek(0)
            details = output.read().decode("utf-8", errors="replace").strip()
        self.program_updated = code == 0 and target == "program" and details.endswith("PROGRAM_UPDATED")
        if self.program_updated:
            self.update_status.set("已更新 · 请重启")
            messagebox.showinfo(title, "程序已更新。关闭窗口后，双击 start.cmd 重新启动即可生效。",
                                parent=self.root)
            return
        self.program_button.state(["!disabled"])
        self.update_button.state(["!disabled"])
        if code != 0:
            self.show_update_error(title, details[-1400:] or f"更新脚本退出，错误码 {code}")
        elif target == "program":
            self.update_status.set("程序已是最新")
        else:
            self.reload_updated_templates(title)

    def reload_updated_templates(self, title):
        try:
            changed = reload_templates()
        except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
            self.show_update_error(title, f"无法加载权重文件。当前评分继续使用已加载的权重。\n\n{error}")
            return

        choices = template_names()
        if self.manual_template not in choices:
            self.manual_template = self.saved_template if self.saved_template in choices else None
        if self.last_matched_template not in choices:
            self.last_matched_template = None
        self.selector.replace_choices(choices, self.manual_template or default_template())
        self.render()
        count = len(choices)
        self.update_status.set(f"已生效 · {count} 套" if changed else f"已是最新 · {count} 套")

    def show_update_error(self, title, details):
        self.update_status.set("更新失败")
        messagebox.showerror(title, details, parent=self.root)

    def poll(self):
        for _ in range(10):
            try:
                update = self.updates.get_nowait()
            except queue.Empty:
                break
            if isinstance(update, GpuStatus):
                self.update_gpu_status(update)
                continue
            self.status.set(update.status)
            self.game = update.game
            self.analyzing = update.analyzing
            if update.echo is not None or update.clear:
                self.echo = update.echo
                self.pulls = update.pulls
                self.render()
        self.poll_update()
        self.refresh_overlay()
        self.root.after(60, self.poll)

    def refresh_overlay(self):
        if not self.overlay_enabled.get() or self.game is None or foreground_game() != self.game:
            self.overlay.hide()
        elif self.pulls is not None:
            self.overlay.show(self.game, pulls=self.pulls)
        elif self.analyzing:
            self.overlay.show(self.game, status=self.status.get())
        elif self.score is not None:
            self.overlay.show(self.game, self.echo, self.score, self.applied_template_label)
        else:
            self.overlay.hide()

    def draw_pulls(self, event=None):
        self.pull_panel.delete("all")
        width = event.width if event else self.pull_panel.winfo_width()
        if self.pulls is not None and width >= 300:
            paint_pull_table(self.pull_panel, 1, 1, width - 2, self.pulls)

    def render(self):
        if self.pulls is not None:
            self.score = None
            self.cost.set("")
            self.pull_panel.grid(row=2, column=0, rowspan=2, sticky="nsew")
            tk.Misc.tkraise(self.pull_panel)
            self.draw_pulls()
            return
        self.pull_panel.grid_remove()
        self.rows.delete(*self.rows.get_children())
        if self.echo is None:
            self.score = None
            self.current.set("—")
            self.potential.set("—")
            self.double_crit.set("—")
            self.potential_probability.set("—")
            self.forecast.set("—")
            self.advice.set("")
            self.cost.set("")
            return

        echo = self.echo
        automatic = self.auto_match.get()
        matched = echo.automatic_template if automatic else None
        if matched is not None:
            self.last_matched_template = matched
        automatic_template = self.last_matched_template if automatic else None
        template = automatic_template or self.manual_template or default_template()
        self.applied_template_label = format_template_label(
            template, automatic=automatic_template is not None,
            user_specified=self.manual_template is not None or not automatic,
        )
        score = calculate_echo_score(template, echo.cost, echo.main_rows, echo.sub_rows,
                                     target=self.target, threshold=self.threshold)
        self.forecast.set(f"≥ {score.target:g} 分  {format_probability(score.target_probability)}"
                          f"    ·    期望 {score.expected_score:.2f}")
        self.advice.set(score.advice)
        self.score = score
        self.current.set(f"{score.current_score:.2f}")
        self.potential.set(f"{score.potential_score:.2f}")
        self.double_crit.set(f"{score.double_crit_probability:.2%}")
        self.potential_probability.set(format_probability(score.potential_score_probability))
        self.cost.set(f"{echo.cost} COST   ·   {self.applied_template_label}")
        for index, (row, points) in enumerate(zip(echo.main_rows + echo.sub_rows, score.row_scores)):
            main = index < len(echo.main_rows)
            tier = "主词条" if main else substat_tier_label(row.stat_name, row.value)
            self.rows.insert("", "end", values=(row.stat_name, row.value_text, tier, f"{points:.2f}"),
                             tags=("main",) if main else ())


def run(template):
    enable_dpi_awareness()
    root = tk.Tk()
    updates = queue.SimpleQueue()
    stop = threading.Event()
    window = ScoreWindow(root, template, updates)
    worker = threading.Thread(target=scan_live, args=(updates, stop),
                              kwargs={"prefer_gpu": window.prefer_gpu}, name="Echo OCR")
    worker.start()
    try:
        root.mainloop()
    finally:
        stop.set()
        worker.join()
        if window.update_job is not None:
            _, output, _, _ = window.update_job
            output.close()

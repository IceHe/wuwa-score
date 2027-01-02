"""Draw Echo scores and pull balances in a transparent, click-through Windows window."""

import ctypes
from ctypes import wintypes
import tkinter as tk
from tkinter import font
from time import monotonic

from .convene import PULL_COST
from .preferences import DEFAULT_LIMITS
from .scoring import format_double_crit_probability, format_rare_probability, substat_tier, tier_emphasis


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_user32.GetAncestor.restype = wintypes.HWND
_user32.GetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongPtrW.restype = ctypes.c_ssize_t
_user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
_user32.SetWindowLongPtrW.restype = ctypes.c_ssize_t
_user32.SetWindowPos.argtypes = [
    wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, ctypes.c_int, wintypes.UINT,
]
_user32.SetWindowPos.restype = wintypes.BOOL

GA_ROOT = 2
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000
HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040

TRANSPARENT = "#010203"
BACKGROUND = "#121C28"
WHITE = "#F0F5FA"
MAIN_COLOR = "#7CE5D4"
TIER_COLOR = "#A8D7FF"
HIGH_TIER_COLOR = "#FFD187"
CONTINUE_COLOR = "#65ED96"
CAUTION_COLOR = "#FFD187"
STOP_COLOR = "#FF8282"
POTENTIAL_COLOR = "#B4C3D4"
TEMPLATE_COLOR = "#98ACBF"
TIER_COLORS = {
    -2: "#75D99A",
    -1: "#72BDFF",
    0: "#D1A4FF",
    1: "#FFA046",
    2: "#FF777D",
}
STAT_COLORS = {
    "main": MAIN_COLOR, "invalid": STOP_COLOR, "muted": "#8996A7",
    "useful": "#98EABB", "core": "#FFDA72",
}
ROW_SCORE_LOW = (152, 152, 152)
ROW_SCORE_HIGH = (88, 222, 255)
ROW_SCORE_COLOR_MAX = 17.0


def score_ink(style, points, bold, regular):
    intensity = min(max(points, 0) / ROW_SCORE_COLOR_MAX, 1)
    color = "#" + "".join(f"{round(low + (high - low) * intensity):02X}"
                          for low, high in zip(ROW_SCORE_LOW, ROW_SCORE_HIGH))
    return color, bold if points > 0 and style in ("main", "invalid", "core") else regular


GAIN_SECONDS = 1.6
FONT = "Microsoft YaHei UI"


GRADES = (
    ("SSS", "#FFDC65"), ("SS", "#FFA55E"), ("S", "#D3A2FF"),
    ("A", "#79BFFF"), ("B", "#78DEA1"), ("C", "#B2BDCB"),
)


def difference(current, reference):
    delta = round(current - reference, 2)
    return f"{delta:+.2f}" if delta else "0.00"


def advice_color(score):
    if score.main_warning:
        return STOP_COLOR
    if score.current_score >= score.target:
        return CONTINUE_COLOR
    if not score.target_probability:
        return STOP_COLOR
    if score.continue_tuning is None or score.close_call:
        return CAUTION_COLOR
    return CONTINUE_COLOR if score.continue_tuning else STOP_COLOR


def final_summary(score):
    delta = round(score.current_score - score.target, 2)
    result = f"超出 {delta:.2f} 分" if delta > 0 else (
        f"还差 {-delta:.2f} 分" if delta < 0 else "刚好达标")
    return f"目标 {score.target:g} 分 · {result}"


def score_grade(points, limits=DEFAULT_LIMITS):
    for minimum, grade in zip(limits, GRADES):
        if points >= minimum:
            return grade
    return GRADES[-1]


def loadout_grade(total):
    # XW-UID calc.json total_grade, scaled to five 50-point Echoes.
    return score_grade(total, (210, 195, 175, 150, 120))


def paint_pull_table(canvas, left, top, width, pulls, *, compact=False, scale=1):
    """Draw the same table in the tool window and the game overlay."""
    surface = "#172331"
    border = "#314255"
    muted = "#A5B8CB"
    label_font = (FONT, -round((12 if compact else 13) * scale))
    value_font = (FONT, -round((13 if compact else 15) * scale), "bold")
    total_size = round((19 if compact else 26) * scale)
    inset = round((10 if compact else 15) * scale)
    summary_height = round((48 if compact else 62) * scale)
    row_height = round((21 if compact else 34) * scale)
    right = left + width
    middle = left + width // 2
    header_y = top + summary_height
    bottom = header_y + 5 * row_height

    def number(value):
        return "—" if value is None else f"{value:,}"

    canvas.create_rectangle(left, top, right, bottom, fill=BACKGROUND, outline=border)
    canvas.create_rectangle(left + 1, top + 1, right, header_y, fill=surface, width=0)
    canvas.create_line(middle, top + 8, middle, header_y - 8, fill=border)
    label_y, value_y = (11, 34) if compact else (14, 43)
    measured_font = font.Font(root=canvas, family=FONT, size=-total_size, weight="bold")
    available = width // 2 - 2 * inset
    limited_cached = pulls.cached - {"standard"}
    for x, label, value, color in (
        (left + inset, ("限定合计" if pulls.limited_complete else "已知限定") + ("·含缓存" if limited_cached else ""),
         pulls.limited_total, MAIN_COLOR),
        (middle + inset, "常驻共用·缓存" if "standard" in pulls.cached else "常驻共用", pulls.standard, WHITE),
    ):
        text = "—" if value is None else f"{number(value)} 抽"
        size = min(total_size, total_size * available // measured_font.measure(text))
        canvas.create_text(x, top + round(label_y * scale), text=label, anchor="w", fill=muted, font=label_font)
        canvas.create_text(x, top + round(value_y * scale), text=text, anchor="w", fill=color,
                           font=(FONT, -size, "bold"))

    columns = (left + inset, left + width * .57, left + width * .835, right - inset)
    rows = [("资源", "余额", "可用抽数", "余量")]
    for name, key, currency in (
        ("月相", "lunite", True),
        ("星声", "astrite", True),
        ("限定角色券", "character", False),
        ("限定武器券", "weapon", False),
    ):
        balance = getattr(pulls, key)
        if key in pulls.cached:
            name += "·缓存"
        count, remainder = (divmod(balance, PULL_COST) if balance is not None and currency
                            else (balance, None))
        rows.append((name, number(balance), number(count), number(remainder)))
    for index, row in enumerate(rows):
        y = header_y + index * row_height
        if index == 0:
            canvas.create_rectangle(left + 1, y, right, y + row_height, fill="#223145", width=0)
        elif index % 2 == 0:
            canvas.create_rectangle(left + 1, y, right, y + row_height, fill=surface, width=0)
        for column, (x, text) in enumerate(zip(columns, row)):
            emphasized = index > 0 and column == 2
            canvas.create_text(x, y + row_height / 2, text=text,
                               anchor="w" if column == 0 else "e",
                               fill=WHITE if emphasized else muted,
                               font=value_font if emphasized else label_font)


class ScoreOverlay:
    def __init__(self, root):
        self.window = tk.Toplevel(root, background=TRANSPARENT)
        self.window.withdraw()
        self.window.overrideredirect(True)
        self.window.attributes("-transparentcolor", TRANSPARENT)
        self.window.geometry("1x1+0+0")
        self.canvas = tk.Canvas(self.window, width=1, height=1, background=TRANSPARENT,
                                highlightthickness=0, borderwidth=0)
        self.canvas.pack(fill="both", expand=True)

        # Tk's widget handle is inside its native top-level wrapper.
        self.window.update_idletasks()
        self.hwnd = _user32.GetAncestor(self.window.winfo_id(), GA_ROOT)
        styles = _user32.GetWindowLongPtrW(self.hwnd, GWL_EXSTYLE)
        styles &= ~WS_EX_APPWINDOW
        styles |= WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
        _user32.SetWindowLongPtrW(self.hwnd, GWL_EXSTYLE, styles)
        self.drawn = None
        self.positioned = None
        self.text_font = None
        self.fade_key = None
        self.fade_start = None
        self.opacity = 1.0
        self.tuning_base = None
        self.gain = ""
        self.gain_until = 0.0

    def _upgrade_feedback(self, game, echo, score, template):
        if (not echo or not score or not echo.anchors or echo.anchors[0].left >= .5
                or not echo.title or not echo.title.text or echo.comparison_left or echo.comparison_pending):
            self.tuning_base = None
            self.gain = ""
            return ""
        identity = (game, template, echo.title.text, echo.cost, tuple(row.stat_name for row in echo.main_rows))
        rows = tuple((row.stat_name, row.value) for row in echo.sub_rows)
        if self.tuning_base and self.tuning_base[0] != identity:
            self.tuning_base = None
        if echo.review:
            self.gain = ""
            return ""
        if self.tuning_base != (identity, rows):
            self.gain = ""
            if self.tuning_base:
                old = self.tuning_base[1]
                if len(rows) > len(old) and rows[:len(old)] == old:
                    # Count only newly unlocked rows, even for a multi-level upgrade.
                    points = sum(score.row_scores[len(echo.main_rows) + len(old):])
                    self.gain = f"本次 +{points:.2f} 分"
                    self.gain_until = monotonic() + GAIN_SECONDS
            self.tuning_base = identity, rows
        if self.gain and monotonic() >= self.gain_until:
            self.gain = ""
        return self.gain

    def _set_opacity(self, value):
        if self.opacity != value:
            self.window.attributes("-alpha", value)
            self.opacity = value

    def _advance_fade(self):
        if self.fade_start is None:
            return
        elapsed = monotonic() - self.fade_start
        if elapsed > 0:
            # Reuse the UI polling clock, without repainting the canvas.
            self._set_opacity(round(1 - .18 * min(elapsed / .5, 1), 2))
            if elapsed >= .5:
                self.fade_start = None

    def _track_score(self, echo, score, context):
        key = None
        if echo and score and not echo.review and not echo.comparison_pending:
            left = echo.comparison_left
            if not left or not left.review:
                # Ignore OCR coordinate jitter and the delayed next-roll hint.
                key = (echo.cost, echo.main_rows, echo.sub_rows, score, context,
                       (left.cost, left.main_rows, left.sub_rows) if left else None)
        if self.fade_key != key:
            self.fade_key = key
            self.fade_start = monotonic() + 3 if key else None
            self._set_opacity(1.0)
        else:
            self._advance_fade()

    def show(self, game, echo=None, score=None, template=None, *, status=None, pulls=None,
             limits=DEFAULT_LIMITS, left_score=None, pinned_score=None, roll_hint="", loadout=None):
        gain = self._upgrade_feedback(game, echo, score, template)
        state = (game, echo, score, template, status, pulls, limits, left_score, pinned_score,
                 gain or roll_hint, loadout)
        if self.drawn == state:
            self._advance_fade()
            return
        if loadout is None and status is None and pulls is None and (echo is None or not echo.anchors):
            self.hide()
            return

        self._track_score(echo, score if status is None and pulls is None else None,
                          (game, template, limits, left_score, pinned_score))
        left, top, right, bottom = game.bounds
        width, height = right - left, bottom - top
        if loadout is not None:
            self._paint_loadout(width, height, *loadout)
        elif pulls is not None:
            self.canvas.delete("all")
            table_width = 300
            paint_pull_table(self.canvas, (width - table_width) // 2, round(height * .095),
                             table_width, pulls, compact=True)
        else:
            self._paint(width, height, echo, score, template, status=status, limits=limits,
                        left_score=left_score, pinned_score=pinned_score, roll_hint=roll_hint, gain=gain)
        if self.drawn is None:
            self.window.deiconify()
        # SetWindowPos accepts absolute positions on displays with negative
        # coordinates and leaves the game as the foreground window.
        geometry = (left, top, width, height)
        if self.positioned == geometry or _user32.SetWindowPos(
                self.hwnd, HWND_TOPMOST, left, top, width, height,
                SWP_NOACTIVATE | SWP_SHOWWINDOW):
            self.positioned = geometry
            self.drawn = state
        else:
            self.window.withdraw()
            self.drawn = None
            self._track_score(None, None, None)

    def _paint_loadout(self, width, height, name, rows, selected, hint, limits, damage=None):
        canvas = self.canvas
        canvas.delete("all")
        size = max(11, min(26, round(height * .018)))
        title = (FONT, -size, "bold")
        body = (FONT, -round(size * .88))
        x, y = round(width * .44), round(height * .095)
        filled = [row for row in rows if row]
        total = round(sum(row[2] for row in filled), 2)
        edge = size * 9
        left, right = x-edge, x+edge
        columns = (2, 7, 12.4, 16.25)
        panel = canvas.create_rectangle(left, y, right, y, fill=BACKGROUND, width=0)
        canvas.create_text(left+size*.7, y+size, text=name, anchor="w", fill=WHITE, font=title)
        if len(filled) == 5:
            grade, color = loadout_grade(total)
            for offset, value in zip(columns[1:], ("总分", f"{total:.2f}", grade)):
                canvas.create_text(left+size*offset, y+size, text=value, fill=color, font=title)
        else:
            summary = f"{len(filled)}/5  小计 {total:.2f}"
            canvas.create_text(right-size*.7, y+size, text=summary, anchor="e", fill=MAIN_COLOR, font=title)
        for offset, label in zip(columns, ("COST", "主词条", "评分", "评级")):
            canvas.create_text(left+size*offset, y+size*2.75, text=label, fill=POTENTIAL_COLOR, font=body)
        for i, row in enumerate(rows):
            cy = y+size*(4.35+i*1.65)
            active = i == selected and len(filled) < 5
            if active or i % 2 == 0:
                canvas.create_rectangle(left, cy-.8*size, right, cy+.8*size,
                                        fill="#214447" if active else "#1D3042", width=0)
            if row:
                cost, main, points = row
                level, ink = score_grade(points, limits)
                cells = (cost, main.partition(" ")[0], f"{points:.2f}", level)
            else:
                cells = ("—", f"槽位{i+1}", "—", "—")
                ink = POTENTIAL_COLOR
            for j, (offset, value) in enumerate(zip(columns, cells)):
                canvas.create_text(left+size*offset, cy, text=value, fill=ink if j == 3 or not row else WHITE,
                                   font=title if row and j >= 2 else body)
        note_y = y+size*12.15
        note = canvas.create_text(x, note_y, anchor="n", text=hint, width=edge*2-size,
                                  justify="center", fill=STOP_COLOR if hint == "保存失败" else MAIN_COLOR, font=body)
        bottom = canvas.bbox(note)[3]+size//2
        canvas.coords(panel, left, y, right, bottom)
        if damage:
            # Keep the slot table stationary when results arrive or titles change.
            normal = font.Font(root=canvas, font=body)
            bold = font.Font(root=canvas, font=title)
            longest = max(normal.measure(row.title) for row, _ in damage)
            number = max(normal.measure("暴击伤害"),
                         max(bold.measure(value) for row, _ in damage for value in (row.crit, row.expected)))
            right = left + min(width*.42, max(size*26, longest+2*number+size*6.5))
            table = canvas.create_rectangle(left, bottom, right, bottom, fill=BACKGROUND, width=0)
            canvas.create_line(left+size*.7, bottom, right-size*.7, bottom, fill="#34495D")
            note_y = bottom+size*.95
            label_x, value_x = left+size*3.45, right-size*.7
            crit_x = value_x-number-size
            canvas.create_text(crit_x, note_y, text="暴击伤害", anchor="e", fill=POTENTIAL_COLOR, font=body)
            canvas.create_text(left+size*.7, note_y, text="类型", anchor="w", fill=POTENTIAL_COLOR, font=body)
            canvas.create_text(label_x, note_y, text="技能 / 配队", anchor="w", fill=POTENTIAL_COLOR, font=body)
            canvas.create_text(value_x, note_y, text="期望", anchor="e", fill=POTENTIAL_COLOR, font=body)
            note_y += size*.8
            for i, (row, active) in enumerate(damage):
                label = canvas.create_text(label_x, note_y, text=row.title, anchor="w", fill=WHITE,
                                           font=body, width=max(size*3, crit_x-label_x-number-size*.8))
                box = canvas.bbox(label)
                line = max(size*1.65, box[3]-box[1]+size*.35)
                cy = note_y + line/2
                canvas.coords(label, label_x, cy)
                if active or i % 2 == 0:
                    stripe = canvas.create_rectangle(left, note_y, right, note_y+line,
                                                     fill="#214447" if active else "#1D3042", width=0)
                    canvas.tag_lower(stripe, label)
                canvas.create_text(left+size*.7, cy, text=row.kind, anchor="w", fill=POTENTIAL_COLOR, font=body)
                canvas.create_text(crit_x, cy, text=row.crit, anchor="e", fill=WHITE, font=title)
                canvas.create_text(value_x, cy, text=row.expected, anchor="e", fill=MAIN_COLOR, font=title)
                note_y += line
            canvas.coords(table, left, bottom, right, note_y+size*.35)

    def hide(self):
        self.tuning_base = None
        self.gain = ""
        self._track_score(None, None, None)
        if self.drawn is not None:
            self.window.withdraw()
            self.drawn = None

    def _paint(self, width, height, echo, score, template, *, status=None, limits=DEFAULT_LIMITS,
               left_score=None, pinned_score=None, roll_hint="", gain=""):
        self.canvas.delete("all")
        size = max(12, min(24, round(height * 0.019)))
        self.text_font = font.Font(root=self.canvas, family=FONT, size=-size, weight="bold")
        padding = max(4, round(size * 0.33))
        line_height = self.text_font.metrics("linespace")
        # A transition notice may be drawn before the first stat anchors arrive.
        beside_list = status is not None or bool(echo.anchors and echo.anchors[0].left < .5)
        if status is not None:
            summary = [(line, MAIN_COLOR if index == 0 else WHITE, index == 0)
                       for index, line in enumerate(status.splitlines())]
            self._paint_summary(width, height, summary, padding, beside_list)
            return
        if left_score is not None and (echo.comparison_left is not None or score is None):
            self._paint_comparison(width, height, echo, score, left_score, template, limits)
            return
        grade, grade_color = score_grade(score.current_score, limits)
        current = f"{score.current_score:.2f} 分 · {grade}"
        review = echo.review if isinstance(echo.review, str) else ""
        pinned = []
        if pinned_score is not None:
            delta = difference(score.current_score, pinned_score.current_score)
            color = "#65ED96" if delta.startswith("+") else "#FF7272" if delta.startswith("-") else WHITE
            pinned.append((f"较固定 {delta} 分", color, False))
        warning = []
        if score.main_warning:
            warning = [("主词条疑似无效", CAUTION_COLOR, True) if review else
                       (score.main_warning, STOP_COLOR, True)]
        if echo.comparison_pending is True:
            self._paint_summary(width, height, [*warning, (current, grade_color, True), ("左侧暂未识别", WHITE, False)],
                                padding, beside_list)
            return
        done = not review and len(echo.sub_rows) == 5
        summary = list(warning)
        if not review and not warning:
            if done:
                crit = "双暴" if score.double_crit_probability == 1 else "无双暴"
                summary.append((f"{current} · {crit}", grade_color, True))
                summary.append((final_summary(score), advice_color(score), True))
            else:
                summary.append((f"{score.current_score:.2f} 分 · {score.advice}", advice_color(score), True))
            if not done:
                double_crit = format_double_crit_probability(echo.sub_rows)
                summary.append((f"双暴概率 {double_crit}", HIGH_TIER_COLOR, False))
                probability = format_rare_probability(score.potential_score_probability).replace("%", " %")
                summary.append((f"理论最高 {score.potential_score:.2f} 分 · 概率 {probability}",
                                POTENTIAL_COLOR, False))
        summary.extend(pinned)
        if gain and not review:
            summary.append((gain, HIGH_TIER_COLOR, True))
        elif roll_hint and not (review or warning or done):
            summary.append((roll_hint, TIER_COLOR, False))
        badge_half = (line_height + 2) // 2
        self.regular_score = font.Font(root=self.canvas, family=FONT, size=-size, weight="normal")
        score_width = max(self.text_font.measure("00.00"), self.regular_score.measure("00.00"))
        tier_width = self.text_font.measure("8档")
        badge_width = score_width + tier_width + padding * 3
        stat_left = round(min(anchor.left for anchor in echo.anchors) * width)
        if stat_left > width / 2:
            # COST starts left of the stat labels. Keep our own badges out
            # of the detail crop even when the desktop capture includes them.
            stat_left = min(stat_left, width - round(.223 * min(width, height * 16 / 9)))
        badge_right = max(badge_width + 2, stat_left - padding)

        current_width = self.text_font.measure(current) + padding * 2
        current_left = max(2, badge_right - current_width)
        current_right = current_left + current_width
        first_row_y = round(echo.anchors[0].center_y * height)
        current_y = first_row_y - badge_half * 2 - padding
        self.canvas.create_rectangle(current_left, current_y - badge_half,
                                     current_right, current_y + badge_half,
                                     fill=BACKGROUND, width=0)
        self.canvas.create_text(current_right - padding, current_y, text=current,
                                anchor="e", fill=grade_color, font=self.text_font)

        rows = echo.main_rows + echo.sub_rows
        for index, (row, anchor, points) in enumerate(zip(rows, echo.anchors, score.row_scores)):
            y = round(anchor.center_y * height)
            main = index < len(echo.main_rows)
            tier = None if main else substat_tier(row.stat_name, row.value)
            row_width = badge_width if tier else score_width + padding * 2
            self.canvas.create_rectangle(badge_right - row_width, y - badge_half,
                                         badge_right, y + badge_half, fill=BACKGROUND, width=0)
            ink, face = score_ink(score.row_styles[index], points, self.text_font, self.regular_score)
            self.canvas.create_text(badge_right - padding, y, text=f"{points:.2f}",
                                    anchor="e", fill=ink, font=face)
            if tier:
                rank = tier[0]
                color = TIER_COLORS[tier_emphasis(row.stat_name, rank)]
                if score.row_styles[index] == "muted":
                    color = STAT_COLORS["muted"]
                self.canvas.create_text(badge_right - badge_width + padding, y, text=f"{rank}档",
                                        anchor="w", fill=color, font=self.text_font)

        if review:
            self._paint_summary(width, height, [*warning, (f"暂估 · {review}", HIGH_TIER_COLOR, not warning), *pinned],
                                padding, beside_list)
            return
        if template.endswith(" (自动匹配)"):
            summary.append((template, TEMPLATE_COLOR, False))
        else:
            name, marker = (template.rsplit(" ", 1) if template.endswith((" (指定)", " (自动)")) else (template, ""))
            summary.append((f"{name}评分 {marker}".rstrip(), TEMPLATE_COLOR, False))
        self._paint_summary(width, height, summary, padding, beside_list)

    def _paint_comparison(self, width, height, echo, score, left_score, template, limits):
        layout = min(width, height * 16 / 9)
        # The two panels meet at the split used by EchoReader. Keep all
        # annotations outside the game's stat rows, including the value column.
        left_edge = round(width - layout * .415)
        right_edge = max(round(width - layout * .032),
                         max(round((a.value_right or 0) * width) for a in echo.anchors) + 2)
        margin = max(2, round(layout * .002))
        header_y = round(height * .12)
        canvas = self.canvas

        def badge(x, y, text, color, face, pad, background=BACKGROUND):
            half_w = face.measure(text) // 2 + pad
            half_h = face.metrics("linespace") // 2 + 1
            canvas.create_rectangle(x - half_w, y - half_h, x + half_w, y + half_h,
                                    fill=background, width=0)
            canvas.create_text(x, y, text=text, fill=color, font=face)

        caption = template
        center = (left_edge + right_edge) // 2
        if score is None:
            badge(center, header_y, caption, MAIN_COLOR, self.text_font, 6)
        else:
            delta = round(score.current_score - left_score.current_score, 2)
            label = difference(score.current_score, left_score.current_score)
            if echo.review or echo.comparison_left.review:
                label = "暂估 " + label
            color = "#65ED96" if delta > 0 else "#FF7272" if delta < 0 else "#FFFFFF"
            name_width = self.text_font.measure(caption)
            diff_width = self.text_font.measure(label)
            badge(center - diff_width // 2 - 6, header_y, caption, MAIN_COLOR, self.text_font, 6)
            badge(center + name_width // 2 + 6, header_y, label, color, self.text_font, 6)
        panels = ((echo.comparison_left or echo, left_score, left_edge, -1), (echo, score, right_edge, 1))
        if score is None:
            panels = panels[:1]
        for item, result, edge, direction in panels:
            grade, color = score_grade(result.current_score, limits)
            total = f"{result.current_score:.2f} 分 · {grade}"
            x = edge + direction * (round(layout * .017) - self.text_font.measure(total) // 2)
            badge(x, header_y, total, color, self.text_font, 5)
            if item.review or result.main_warning:
                notice = item.review or "主词条无效"
                if item.review and result.main_warning:
                    notice = "主词条疑似无效"
                badge(x, header_y - self.text_font.metrics("linespace") - 5,
                      notice, HIGH_TIER_COLOR if item.review else STOP_COLOR, self.text_font, 4)
        # Use equal widths on both sides. Reserve space for rank chips when there are substats.
        available = width - right_edge - margin
        has_substats = any(item.sub_rows for item, *_ in panels)
        points = [f"{v:.2f}" for _, result, _, _ in panels for v in result.row_scores]
        for size in range(min(24, max(8, round(layout * .01))), 5, -1):
            face = font.Font(root=canvas, family=FONT, size=-size, weight="bold")
            rank_face = font.Font(root=canvas, family=FONT, size=-round(size * .8), weight="bold")
            rank_width = rank_face.measure("8") + 5 if has_substats else 0
            self.regular_score = font.Font(root=canvas, family=FONT, size=-size, weight="normal")
            column = max(f.measure(text) for text in points for f in (face, self.regular_score)) + 4
            if column + rank_width <= available:
                break

        for item, result, edge, direction in panels:
            x = edge + direction * (column // 2)
            rows = item.main_rows + item.sub_rows
            for index, (row, anchor, value) in enumerate(zip(rows, item.anchors, result.row_scores)):
                y = round(anchor.center_y * height)
                main = index < len(item.main_rows)
                style = result.row_styles[index]
                ink, score_face = score_ink(style, value, face, self.regular_score)
                badge(x, y, f"{value:.2f}", ink, score_face, 2)
                if not main and (tier := substat_tier(row.stat_name, row.value)):
                    rank = tier[0]
                    color = TIER_COLORS[tier_emphasis(row.stat_name, rank)]
                    if style == "muted":
                        color = STAT_COLORS["muted"]
                    rank_x = edge + direction * (column + rank_width // 2)
                    badge(rank_x, y, str(rank), BACKGROUND, rank_face, 2, color)

    def _paint_summary(self, width, height, summary, padding, beside_list):
        # Keep one anchor across inventory, analysis and enhancement transitions.
        center = round(width * .44)
        inset = padding * 2
        if beside_list:
            # At 1600x900 the stats end at x=558 and materials begin at x=853.
            # Keep both edges clear even as the probability or template changes.
            inset = padding
            available = 2 * (round(width * .525) - center) - 2 * inset
        else:
            available = 2 * (center - inset)

        # Give every line one of two roles. Wrap long text within the space
        # beside the stats instead of assigning a separate font size to it.
        size = abs(self.text_font.cget("size"))
        self.summary_font = font.Font(root=self.canvas, family=FONT, size=-round(size * .85), weight="normal")
        top = round(height * .095)
        background = self.canvas.create_rectangle(center, top, center, top, fill=BACKGROUND, width=0)
        y = top + padding
        half_width = 0
        for text, color, important in summary:
            if color == TEMPLATE_COLOR:
                name, _, marker = text.partition(" (")
                suffix = f" ({marker}" if marker else ""
                name_width = self.text_font.measure(name)
                total = name_width + self.summary_font.measure(suffix)
                if total <= available - 4:
                    x = center - total // 2
                    mid = y + self.text_font.metrics("linespace") // 2
                    self.canvas.create_text(x if suffix else center, mid, text=name,
                                            anchor="w" if suffix else "center", fill=MAIN_COLOR, font=self.text_font)
                    if suffix:
                        self.canvas.create_text(x + name_width, mid, text=suffix, anchor="w",
                                                fill=TEMPLATE_COLOR, font=self.summary_font)
                    half_width = max(half_width, (total + 1) // 2 + 2)
                    y += self.text_font.metrics("linespace") + 1
                    continue
                color = MAIN_COLOR
            face = self.text_font if important else self.summary_font
            item = self.canvas.create_text(center, y, text=text, anchor="n", fill=color, font=face,
                                           justify="center", width=max(1, available - 4))
            left, _, right, bottom = self.canvas.bbox(item)
            half_width = max(half_width, center - left, right - center)
            y = bottom + 1
        self.canvas.coords(background, center - half_width - inset, top,
                           center + half_width + inset, y + padding)

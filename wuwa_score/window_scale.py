"""Proportional resizing for the main Tk window."""

import tkinter as tk
from tkinter import font as tkfont

from .theme import BG, MUTED


class WindowScale:
    def __init__(self, root, style, width, height, work_areas, redraw, content):
        self.root = root
        self.width, self.height = width, height
        self.work_areas = work_areas
        self.redraw = redraw
        self.content = content
        self.factor = 1
        self.metrics = []
        self.drag = None
        self.applied_width = width
        self.pending = None
        self.points_to_pixels = float(root.tk.call("tk", "scaling"))
        self.capture(root)
        for name in ("Score.TEntry", "Score.TCombobox", "Score.TCheckbutton", "Score.TButton",
                     "Score.Link.TButton", "Apply.Score.TButton", "Score.TNotebook.Tab"):
            options = {}
            for key in ("font", "padding", "arrowsize"):
                value = style.configure(name, key)
                if value:
                    options[key] = value
            if options:
                self.metrics.append((lambda name=name, **kw: style.configure(name, **kw), options))
        root.resizable(False, False)
        self.placeholder = tk.Label(root, text="正在调整窗口大小…", bg=BG, fg=MUTED)
        for side in ("left", "right"):
            grip = tk.Canvas(root, width=12, height=12, bg=BG, highlightthickness=0,
                             cursor="bottom_left_corner" if side == "left" else "bottom_right_corner")
            for offset in (3, 7, 11):
                x = 0 if side == "left" else 12
                direction = 1 if side == "left" else -1
                grip.create_line(x, 12-offset, x+direction*offset, 12, fill=MUTED)
            x = int(side == "right")
            grip.place(relx=x, rely=1, anchor="se" if x else "sw")
            grip.bind("<ButtonPress-1>", lambda event, side=side: self.start(event, side))
            grip.bind("<B1-Motion>", self.motion)
            grip.bind("<ButtonRelease-1>", self.finish)
        root.bind("<Configure>", self.configure, add="+")

    def font(self, spec):
        family, size, *attributes = self.root.tk.splitlist(spec)
        if self.factor == 1:
            return spec
        size = int(size)
        pixels = size * self.points_to_pixels if size > 0 else -size
        return (family, -max(1, round(pixels * self.factor)), *attributes)

    def capture(self, widget):
        options = {}
        for key in ("font", "padx", "pady", "padding", "wraplength"):
            if key in widget.keys():
                value = widget.cget(key)
                if key == "font":
                    if len(self.root.tk.splitlist(value)) >= 2:
                        options[key] = value
                    else:
                        face = tkfont.Font(root=self.root, font=value).actual()
                        options[key] = (face["family"], face["size"], face["weight"], face["slant"])
                elif value:
                    options[key] = value
        if widget.winfo_class() == "Frame" and int(widget.cget("height")):
            options["height"] = widget.cget("height")
        if options:
            self.metrics.append((widget.configure, options))
        manager = widget.winfo_manager()
        if manager in ("pack", "grid"):
            info = getattr(widget, f"{manager}_info")()

            def configure_layout(widget=widget, manager=manager, **options):
                hidden = not widget.winfo_manager()
                getattr(widget, f"{manager}_configure")(**options)
                if hidden:
                    widget.grid_remove()

            self.metrics.append((configure_layout, {key: info[key] for key in ("padx", "pady", "ipadx", "ipady")}))
        columns, rows = widget.grid_size()
        for method, count in ((widget.columnconfigure, columns), (widget.rowconfigure, rows)):
            for index in range(count):
                options = {key: method(index, key) for key in ("minsize", "pad") if method(index, key)}
                if options:
                    self.metrics.append((lambda method=method, index=index, **kw: method(index, **kw), options))
        for child in widget.winfo_children():
            if child.winfo_toplevel() is self.root:
                self.capture(child)

    @property
    def resizing(self):
        return bool(self.placeholder.winfo_manager())

    def configure(self, event):
        if event.widget is self.root and not self.resizing and event.width != self.applied_width:
            self.schedule_apply()

    def schedule_apply(self):
        if self.pending is None:
            self.pending = self.root.after_idle(self.apply)

    def apply(self):
        self.pending = None
        if self.drag is not None:
            return
        if self.resizing:
            self.placeholder.place_forget()
            for widget in self.content:
                widget.grid()
        self.applied_width = self.root.winfo_width()
        self.factor = self.applied_width / self.width
        for configure, options in self.metrics:
            scaled = {}
            for key, value in options.items():
                if key == "font":
                    scaled[key] = self.font(value)
                else:
                    parts = (value,) if isinstance(value, (int, float)) else self.root.tk.splitlist(value)
                    scaled[key] = tuple(round(self.root.winfo_fpixels(str(part)) * self.factor) for part in parts)
                    if len(parts) == 1:
                        scaled[key] = scaled[key][0]
            configure(**scaled)
        self.redraw()

    def frame_overhead(self):
        root = self.root
        if root.tk.call("tk", "windowingsystem") == "win32":
            import ctypes
            from ctypes import wintypes

            handle = int(root.wm_frame(), 16)
            rect = wintypes.RECT()
            if ctypes.windll.user32.GetWindowRect(wintypes.HWND(handle), ctypes.byref(rect)):
                return (max(0, rect.right - rect.left - root.winfo_width()),
                        max(0, rect.bottom - rect.top - root.winfo_height()))
        return 0, 0

    def start(self, event, side):
        root = self.root
        x, y, width = root.winfo_x(), root.winfo_y(), root.winfo_width()
        frame_width, frame_height = self.frame_overhead()

        edge = x + width + frame_width if side == "left" else x
        areas = self.work_areas(root)
        left, _, right, bottom = next(
            (area for area in areas if area[0] <= x + width // 2 < area[2] and area[1] <= y < area[3]),
            areas[0])
        horizontal = (edge - left if side == "left" else right - edge) - frame_width
        vertical = (bottom - y - frame_height) * self.width // self.height
        limit = max(self.width, min(horizontal, vertical))
        self.drag = side, event.x_root, event.y_root, width, edge, y, limit, frame_width
        for widget in self.content:
            widget.grid_remove()
        self.placeholder.place(relx=.5, rely=.5, anchor="center")
        return "break"

    def motion(self, event):
        if self.drag is None:
            return
        side, mouse_x, mouse_y, width, edge, y, limit, frame = self.drag
        direction = -1 if side == "left" else 1
        ratio = self.height / self.width
        delta = (direction * (event.x_root - mouse_x) + ratio * (event.y_root - mouse_y)) / (1 + ratio**2)
        width = min(limit, max(self.width, width + round(delta)))
        height = round(width * ratio)
        x = edge - width - frame if side == "left" else edge
        self.root.geometry(f"{width}x{height}+{x}+{y}")
        return "break"

    def finish(self, event):
        if self.drag is not None:
            self.motion(event)
            self.drag = None
            self.schedule_apply()
        return "break"

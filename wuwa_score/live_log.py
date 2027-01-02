"""Bounded session log shared by the scanner and Tk."""
from collections import deque
import logging
import tkinter as tk
from tkinter import ttk

from .theme import BG, PANEL, TEXT, FONT


class SessionLog(logging.Handler):
    def __init__(self):
        super().__init__(logging.INFO)
        self.records = deque(maxlen=1000)
        self.sequence = 0
        self.setFormatter(logging.Formatter("%(asctime)s  %(levelname)s  %(message)s", "%H:%M:%S"))

    def emit(self, record):
        self.sequence += 1
        self.records.append((self.sequence, self.format(record)))

    def since(self, cursor):
        self.acquire()
        try:
            return self.sequence, [line for number, line in self.records if number > cursor]
        finally:
            self.release()


history = SessionLog()


def install_log():
    logging.getLogger("wuwa_score").setLevel(logging.INFO)
    logging.getLogger().addHandler(history)


class LogWindow:
    def __init__(self, owner):
        self.window = win = tk.Toplevel(owner.root, bg=BG)
        win.title("实时日志 · wuwa-score")
        win.transient(owner.root)
        win.attributes("-topmost", owner.topmost.get())
        win.geometry("620x360")
        win.minsize(380, 200)
        win.bind("<Escape>", lambda _: win.destroy())
        scroll = ttk.Scrollbar(win)
        scroll.pack(side="right", fill="y")
        self.body = tk.Text(win, bg=PANEL, fg=TEXT, font=(FONT, 10), wrap="word", padx=10, pady=8,
                            relief="flat", state="disabled", yscrollcommand=scroll.set)
        self.body.pack(fill="both", expand=True)
        scroll.configure(command=self.body.yview)
        self.cursor = 0
        self.refresh()

    def refresh(self):
        cursor, lines = history.since(self.cursor)
        if lines:
            follow = not self.cursor or self.body.yview()[1] >= .999
            self.body.configure(state="normal")
            self.body.insert("end", "\n".join(lines) + "\n")
            count = int(self.body.index("end-1c").split(".")[0])
            if count > 1001:
                self.body.delete("1.0", f"{count - 1000}.0")
            self.body.configure(state="disabled")
            if follow:
                self.body.see("end")
            self.cursor = cursor
        self.window.after(250, self.refresh)

"""Editable template selection with suggestions that leave focus in the entry."""

import tkinter as tk
from tkinter import ttk


class TemplateSelector(ttk.Combobox):
    def __init__(self, parent, choices, selected, on_select, on_missing=None, **kwargs):
        self.query = tk.StringVar(master=parent, value=selected)
        super().__init__(parent, values=choices, textvariable=self.query, **kwargs)
        self.choices = tuple(choices)
        self.selected = selected
        self.on_select = on_select
        self.on_missing = on_missing
        self._setting_selection = False

        window = self.winfo_toplevel()
        self.popup = tk.Frame(window, bg="#3D566B", padx=1, pady=1)
        self.popup.columnconfigure(0, weight=1)
        self.suggestions = tk.Listbox(
            self.popup, bg="#1A2634", fg="#F0F5FA", selectbackground="#334B61",
            selectforeground="#F0F5FA", font=self.cget("font"), activestyle="none",
            highlightthickness=0, borderwidth=0, exportselection=False, takefocus=False,
        )
        self.suggestions.grid(row=0, column=0, sticky="nsew")
        self.scrollbar = ttk.Scrollbar(self.popup, orient="vertical", command=self.suggestions.yview)
        self.suggestions.configure(yscrollcommand=self.scrollbar.set)

        self.missing = ttk.Button(self.popup, style="Score.TButton", text="无匹配 · 打开模板更新",
                                  command=self._update_missing, takefocus=False)
        self.missing.bind("<ButtonPress-1>", self._update_missing)
        self.query.trace_add("write", self._on_edit)
        self.bind("<ButtonPress-1>", self._on_entry_click)
        self.bind("<Down>", lambda _event: self._move(1))
        self.bind("<Up>", lambda _event: self._move(-1))
        self.bind("<Return>", self._confirm)
        self.bind("<Escape>", self._cancel)
        self.bind("<FocusIn>", self._on_focus)
        self.bind("<FocusOut>", self._cancel)
        self.bind("<<ComboboxSelected>>", self._confirm)
        self.suggestions.bind("<ButtonPress-1>", self._on_result_click)
        window.bind("<ButtonPress-1>", self._on_window_click, add="+")

    def display_active(self, name):
        if self.selected == name:
            return
        if self._is_open() or (self.focus_get() == self and self.get() != self.selected):
            self.selected = name
            return
        self._set_selection(name)

    def replace_choices(self, choices, selected):
        self.choices = tuple(choices)
        self._set_selection(selected)

    def _set_selection(self, name):
        self._hide()
        self.selected = name
        self._setting_selection = True
        try:
            self.set(name)
        finally:
            self._setting_selection = False
        self.configure(values=self.choices)

    def _on_edit(self, *_):
        if not self._setting_selection and self.focus_get() == self:
            self._show(self.query.get())

    def _on_focus(self, _event):
        if self.get() == self.selected:
            self.selection_range(0, "end")

    def _show(self, text):
        query = text.strip().casefold()
        matches = [name for name in self.choices if query in name.casefold()]
        self.configure(values=matches)
        self.suggestions.delete(0, "end")
        if not matches:
            if not self.on_missing:
                self._hide()
                return
            self.suggestions.grid_remove()
            self.scrollbar.grid_remove()
            self.missing.grid(row=0, column=0, sticky="ew")
            self.popup.place(in_=self, rely=1, relwidth=1)
            self.popup.lift()
            return

        self.missing.grid_remove()
        self.suggestions.grid()
        self.suggestions.insert("end", *matches)
        self.suggestions.configure(height=min(8, len(matches)))
        if len(matches) > 8:
            self.scrollbar.grid(row=0, column=1, sticky="ns")
        else:
            self.scrollbar.grid_remove()
        selected = self.query.get().strip()
        index = matches.index(selected) if selected in matches else 0
        self._highlight(index)
        self.popup.place(in_=self, rely=1, relwidth=1)
        self.popup.lift()

    def _hide(self, _event=None):
        self.popup.place_forget()

    def _is_open(self):
        return self.popup.winfo_manager() == "place"

    def _on_entry_click(self, event):
        if not self.identify(event.x, event.y).endswith("downarrow"):
            return None
        self.focus_set()
        if self._is_open():
            self._hide()
        else:
            self._show("" if self.get() == self.selected else self.get())
        return "break"

    def _on_window_click(self, event):
        if event.widget in (self, self.missing, self.popup, self.suggestions, self.scrollbar):
            return
        if self.focus_get() == self:
            self.winfo_toplevel().focus_set()
        else:
            self._hide()

    def _highlight(self, index):
        self.suggestions.selection_clear(0, "end")
        self.suggestions.selection_set(index)
        self.suggestions.see(index)

    def _move(self, direction):
        if not self._is_open():
            self._show("" if self.get() == self.selected else self.get())
        elif self.suggestions.size():
            selection = self.suggestions.curselection()
            current = selection[0] if selection else 0
            index = max(0, min(self.suggestions.size() - 1, current + direction))
            self._highlight(index)
        return "break"

    def _update_missing(self, _event=None):
        query = self.get().strip()
        self._set_selection(self.selected)
        if query and self.on_missing:
            self.on_missing(query)
        return "break"

    def _confirm(self, _event):
        if self._is_open() and not self.suggestions.size():
            return self._update_missing()
        selection = self.suggestions.curselection() if self._is_open() else ()
        entered = self.get().strip()
        if selection:
            self.choose(self.suggestions.get(selection[0]))
        elif entered in self.choices:
            self.choose(entered)
        else:
            self._set_selection(self.selected)
        return "break"

    def _cancel(self, _event):
        self._set_selection(self.selected)
        self.selection_clear()
        return "break"

    def _on_result_click(self, event):
        index = self.suggestions.nearest(event.y)
        self.choose(self.suggestions.get(index))
        return "break"

    def choose(self, name):
        self._set_selection(name)
        self.on_select(name)

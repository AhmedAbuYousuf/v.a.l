"""V.A.L's main window: a sidebar of modules on the left, the chosen page on the right."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from val.config import Settings
from val.ui.downloader_page import DownloaderPage
from val.ui.settings_window import SettingsWindow, apply_styles

# (label, factory). New modules get one line here.
PAGES: list[tuple[str, Callable]] = [
    ("Downloader", lambda parent, s: DownloaderPage(parent, s)),
    ("Settings", lambda parent, s: SettingsWindow(parent, s)),
]


class MainWindow:
    def __init__(self):
        self.root = tk.Tk()
        self.root.title("V.A.L")
        self.root.geometry("1100x880")
        self.root.minsize(900, 700)
        apply_styles(self.root)
        self.settings = Settings()

        side = ttk.Frame(self.root, padding=(10, 16), style="Side.TFrame")
        side.pack(side="left", fill="y")
        ttk.Label(side, text="V.A.L", style="Brand.TLabel").pack(anchor="w", pady=(0, 16))
        self.content = ttk.Frame(self.root)
        self.content.pack(side="left", fill="both", expand=True)

        self.pages: dict[str, ttk.Frame] = {}
        self.buttons: dict[str, ttk.Button] = {}
        for label, _ in PAGES:
            b = ttk.Button(side, text=label, width=16, style="Nav.TButton", command=lambda l=label: self.show(l))
            b.pack(anchor="w", pady=2)
            self.buttons[label] = b
        self.current: str | None = None
        self.show(self.settings.get("last_page") or PAGES[0][0])

    def show(self, label: str) -> None:
        factories = dict(PAGES)
        if label not in factories:
            label = PAGES[0][0]
        if self.current:
            self.pages[self.current].pack_forget()
            self.buttons[self.current].configure(style="Nav.TButton")
        if label not in self.pages:
            self.pages[label] = factories[label](self.content, self.settings)
        page = self.pages[label]
        page.pack(fill="both", expand=True)
        if hasattr(page, "on_show"):
            page.on_show()
        self.buttons[label].configure(style="NavActive.TButton")
        self.current = label
        self.settings.set("last_page", label)

    def run(self) -> None:
        self.root.mainloop()

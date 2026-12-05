"""V.A.L's Settings window. Other modules can add their own tabs here later."""
from __future__ import annotations

import tkinter as tk
from tkinter import font as tkfont, ttk

from val.config import Settings, app_home
from val.ui.updates_section import UpdatesSection


def apply_styles(root: tk.Misc) -> None:
    style = ttk.Style(root)
    if "vista" in style.theme_names():
        style.theme_use("vista")
    elif "clam" in style.theme_names():
        style.theme_use("clam")
    family = tkfont.nametofont("TkDefaultFont").actual()["family"]
    style.configure("Title.TLabel", font=(family, 14, "bold"))
    style.configure("Head.TLabel", font=(family, 9, "bold"), foreground="#555555")
    style.configure("Name.TLabel", font=(family, 10, "bold"))
    style.configure("Muted.TLabel", foreground="#6b6b6b")
    style.configure("Brand.TLabel", font=(family, 18, "bold"))
    style.configure("Accent.TButton", font=(family, 10, "bold"), padding=(16, 4))
    style.configure("Nav.TButton", anchor="w", padding=(10, 6))
    style.configure("NavActive.TButton", anchor="w", padding=(10, 6), font=(family, 10, "bold"))


class SettingsWindow(ttk.Frame):
    def __init__(self, master, settings: Settings):
        super().__init__(master)
        nb = ttk.Notebook(self)
        nb.pack(fill="both", expand=True)

        general = ttk.Frame(nb, padding=16)
        ttk.Label(general, text="General", style="Title.TLabel").pack(anchor="w")
        ttk.Label(general, text=f"Data folder: {app_home()}", style="Muted.TLabel").pack(anchor="w", pady=(6, 0))
        nb.add(general, text="General")

        nb.add(UpdatesSection(nb, settings), text="Tools & updates")
        nb.select(1)


def open_settings(master: tk.Misc | None = None) -> tk.Toplevel | tk.Tk:
    win = tk.Toplevel(master) if master else tk.Tk()
    win.title("V.A.L — Settings")
    win.geometry("900x760")
    win.minsize(760, 600)
    apply_styles(win)
    SettingsWindow(win, Settings()).pack(fill="both", expand=True)
    return win

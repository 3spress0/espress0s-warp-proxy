"""Tk view for saved and running apps. Never changes the routing mode."""
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from app_profiles import ProfileStore, validate

BG = "#101615"
TEXT = "#e7f3ed"


class AppManager:
    def __init__(self, root, *, config_path, launch, stop):
        self.root, self.launch, self.stop = root, launch, stop
        self.store = ProfileStore(Path(config_path).parent / "app-profiles.json")
        self.profiles, self.active = {}, []
        self.win = None

    def open(self):
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            return
        self.win = win = tk.Toplevel(self.root)
        win.title("EWP Application Manager")
        win.configure(bg=BG)
        win.geometry("670x550")
        win.minsize(540, 430)

        body = ttk.Frame(win, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="My apps", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(body, text="Saved apps launch using EWP's current routing mode.").pack(anchor="w")
        self.saved_tree = self._tree(body, (("Name", 150), ("Command", 370)), 5)
        self.saved_tree.bind("<Double-1>", self._double_launch)
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(6, 14))
        for caption, callback in (("Add", self._edit), ("Edit", self._edit_selected),
                                  ("Delete", self._delete), ("Launch", self._launch)):
            ttk.Button(buttons, text=caption, command=callback).pack(side="left", padx=(0, 6))

        ttk.Label(body, text="Active apps", font=("Segoe UI", 13, "bold")).pack(anchor="w")
        ttk.Label(body, text="Launch mode is shown, not proof of traffic routing.").pack(anchor="w")
        self.token_to_id = {}
        self.active_tree = self._tree(body, (("App", 200), ("PID", 68), ("Launch mode", 125),
                                             ("Duration", 80)), 4)
        ttk.Button(body, text="Stop selected app", command=self._stop).pack(anchor="w", pady=(6, 0))

        self.saved_ok = True
        try:
            self.profiles = self.store.load()
        except (OSError, ValueError) as error:
            self.profiles, self.saved_ok = {}, False
            messagebox.showwarning("Saved apps unavailable", str(error), parent=win)
        self._refresh_saved()
        self._refresh_active()

    def hide(self):
        """Hide this window unless a dialog is holding a Tk grab."""
        if self.win is not None and self.win.winfo_exists():
            if self.win.grab_current() is not None:
                return False
            self.win.withdraw()
        return True

    def _tree(self, parent, columns, height):
        row = ttk.Frame(parent)
        row.pack(fill="both", expand=True, pady=(5, 0))
        tree = ttk.Treeview(row, columns=tuple(k for k, _ in columns), show="headings",
                            selectmode="browse", height=height)
        scroll = ttk.Scrollbar(row, orient="vertical", command=tree.yview)
        tree.configure(yscrollcommand=scroll.set)
        for index, (key, width) in enumerate(columns):
            tree.heading(key, text=key)
            tree.column(key, width=width, minwidth=55, stretch=index in (0, 1))
        scroll.pack(side="right", fill="y")
        tree.pack(side="left", fill="both", expand=True)
        return tree

    def _refresh_saved(self, select=None):
        self.saved_tree.delete(*self.saved_tree.get_children())
        for index, (name, command) in enumerate(sorted(self.profiles.items(), key=lambda row: row[0].casefold())):
            item = self.saved_tree.insert("", "end", iid=str(index), values=(name, command))
            if name == select:
                self.saved_tree.selection_set(item)

    def _selected_name(self):
        selection = self.saved_tree.selection()
        return str(self.saved_tree.set(selection[0], "Name")) if selection else None

    def _change_profiles(self, revised, select=None):
        if not self.saved_ok:
            messagebox.showerror("Saved apps unavailable",
                                 "Fix the profiles file and reopen Application Manager first.",
                                 parent=self.win)
            return False
        try:
            self.store.save(revised)
        except (ValueError, OSError) as error:
            messagebox.showerror("Could not save apps", str(error), parent=self.win)
            return False
        self.profiles = revised
        self._refresh_saved(select)
        return True

    def _edit_selected(self):
        name = self._selected_name()
        if name is not None:
            self._edit(name)

    def _edit(self, old=None):
        dialog = tk.Toplevel(self.win)
        dialog.title("Edit saved app" if old else "Add saved app")
        dialog.transient(self.win)
        body = ttk.Frame(dialog, padding=14)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text="Name").pack(anchor="w")
        name = ttk.Entry(body, width=52)
        name.pack(fill="x", pady=(3, 10))
        ttk.Label(body, text="Launch command (executable and optional arguments)").pack(anchor="w")
        command = ttk.Entry(body, width=59)
        command.pack(fill="x", pady=(3, 6))
        if old is not None:
            name.insert(0, old)
            command.insert(0, self.profiles[old])

        def browse():
            path = filedialog.askopenfilename(parent=dialog, filetypes=[
                ("Programs", "*.exe *.bat *.cmd"), ("All files", "*")])
            if path:
                command.delete(0, "end")
                command.insert(0, '"' + str(Path(path)) + '"')
                if not name.get().strip():
                    name.insert(0, Path(path).stem)

        def save(_event=None):
            try:
                label, cmd = validate(name.get(), command.get())
                revised = {key: value for key, value in self.profiles.items() if key != old}
                if label.casefold() in {key.casefold() for key in revised}:
                    raise ValueError("A saved app with that name already exists.")
                revised[label] = cmd
            except ValueError as error:
                messagebox.showwarning("Check app details", str(error), parent=dialog)
                return
            if self._change_profiles(revised, label):
                dialog.destroy()

        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(8, 0))
        ttk.Button(buttons, text="Browse", command=browse).pack(side="left")
        ttk.Button(buttons, text="Save", command=save).pack(side="right")
        ttk.Button(buttons, text="Cancel", command=dialog.destroy).pack(side="right", padx=6)
        dialog.bind("<Return>", save)
        dialog.bind("<Escape>", lambda _event: dialog.destroy())
        dialog.grab_set()
        name.focus_set()

    def _delete(self):
        name = self._selected_name()
        if name is not None and messagebox.askyesno("Delete saved app",
                f"Remove {name} from My apps? This will not stop running processes.", parent=self.win):
            self._change_profiles({key: value for key, value in self.profiles.items() if key != name})

    def _launch(self):
        name = self._selected_name()
        if name in self.profiles:
            self.launch(self.profiles[name])

    def _double_launch(self, event):
        item = self.saved_tree.identify_row(event.y)
        if item and self.saved_tree.identify_region(event.x, event.y) == "cell":
            self.saved_tree.selection_set(item)
            self._launch()

    def update_active(self, rows):
        self.active = list(rows)
        if self.win is not None and self.win.winfo_exists():
            self._refresh_active()

    def _refresh_active(self):
        tree = self.active_tree
        token_to_id = getattr(self, "token_to_id", {})
        current = set()
        for token, name, pid, mode, seconds in self.active:
            h, remainder = divmod(max(0, int(seconds)), 3600)
            m, s = divmod(remainder, 60)
            duration = f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"
            item = token_to_id.get(token)
            values = (name, pid, mode, duration)
            if item is not None and tree.exists(item):
                tree.item(item, values=values)
            else:
                item = tree.insert("", "end", values=values)
            token_to_id[token] = item
            current.add(token)
        for token in set(token_to_id) - current:
            item = token_to_id.pop(token)
            if tree.exists(item):
                tree.delete(item)
        self.token_to_id = token_to_id

    def _stop(self):
        selection = self.active_tree.selection()
        if not selection:
            return
        item = selection[0]
        for token, name, pid, _mode, _seconds in self.active:
            if self.token_to_id[token] == item and messagebox.askyesno(
                    "Stop app", f"Force-close {name} (PID {pid}) and its child processes? Unsaved work may be lost.",
                    icon="warning", parent=self.win):
                self.stop(token)
                return

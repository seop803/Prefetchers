"""PrefetchLab GUI (Windows, tkinter only). Start full/partial runs in WSL and monitor them.

Runs are started as a detached WSL process that writes a log file, so closing this window
does NOT stop simulations; reopening it reattaches (status comes from `lab.py status --json`).
"""

import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
import tkinter as tk
from pathlib import PureWindowsPath
from tkinter import messagebox, ttk

# ---- configuration -------------------------------------------------------------
WSL_DISTRO = "Ubuntu"
REPO = "/home/ankoon/project/ChampSim"
POLL_S = 5
# --------------------------------------------------------------------------------

NO_WINDOW = 0x08000000                 # CREATE_NO_WINDOW
DETACHED = 0x00000008 | 0x00000200     # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
UNC_REPO = PureWindowsPath(rf"\\wsl.localhost\{WSL_DISTRO}") / REPO.strip("/").replace("/", "\\")

# ---- look ----------------------------------------------------------------------
FONT = "Segoe UI"
BG, CARD, BORDER = "#F3F5F9", "#FFFFFF", "#E2E6ED"
TEXT, MUTED, FAINT = "#1C2230", "#6B7383", "#A3AAB8"
ACCENT, ACCENT_HOVER, ACCENT_SOFT, ACCENT_OFF = "#3D6FE0", "#2F5CC4", "#E9F0FE", "#AFC3EE"
DANGER, DANGER_SOFT = "#CC3D3D", "#FCEEEE"
SEG_BG = "#E9ECF2"
LOG_BG, LOG_FG = "#161A22", "#C8D0DB"
STATUS = {  # status: (background, foreground)
    "DONE": ("#DFF3E6", "#1D7A45"), "RUNNING": ("#DDE8FC", "#2453B3"),
    "FAILED": ("#FBE2E2", "#B12828"), "INTERRUPTED": ("#FDEED6", "#93580A"),
    "PENDING": ("#F0F2F6", "#7A8291"), None: ("#FAFBFC", "#C2C7D0"),
}

RESULTS = {  # exit code of `lab.py weekend`: (pill text, STATUS colour key)
    0: ("COMPLETE", "DONE"), 1: ("FAILED JOBS", "FAILED"), 2: ("ABORTED: CONFIG", "FAILED"),
    3: ("NOT STARTED: RUNNER ACTIVE", "FAILED"), 4: ("INCOMPLETE", "INTERRUPTED"),
    5: ("VALIDATION / POST-PROCESSING FAILED", "FAILED"), 6: ("PUBLISH FAILED", "FAILED"),
}
EXIT_RE = re.compile(r"^\[exit\] code (\d+)$")


def font(size=10, weight="normal"):
    return (FONT, size, weight)


# ---- helpers -------------------------------------------------------------------
def wsl(*args, timeout=60) -> tuple[int, str]:
    cmd = ["wsl.exe", "-d", WSL_DISTRO, "--cd", REPO, "--exec", *args]
    try:
        r = subprocess.run(cmd, capture_output=True, timeout=timeout, creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired) as e:
        return 1, str(e)
    return r.returncode, (r.stdout + r.stderr).decode("utf-8", errors="replace")


def last_json(out: str):
    for line in reversed(out.strip().splitlines()):
        if line.startswith("{"):
            try:
                return json.loads(line)
            except ValueError:
                return None
    return None


def sh_quote(s: str) -> str:
    return "'" + s.replace("'", "'\\''") + "'"


def run_script(args, log: str) -> str:
    """Background command: exits with the weekend exit code (not that of archive-log) and
    records it in the log, so a reopened GUI can read it too."""
    return ("mkdir -p .prefetchlab/logs; python3 -u lab.py weekend " + " ".join(sh_quote(a) for a in args)
            + f" > {log} 2>&1; rc=$?; echo '[exit] code '$rc >> {log}; "
            f"python3 lab.py archive-log --file {log} >> {log} 2>&1; exit $rc")


def keep_awake(pid: int) -> bool:
    """Block idle sleep until process `pid` exits. Separate process: it outlives this window."""
    try:
        subprocess.Popen([sys.executable, str(UNC_REPO / "tools" / "keep_awake.pyw"), "--pid", str(pid)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         creationflags=DETACHED | NO_WINDOW)
        return True
    except OSError:
        return False


def line_tag(line: str):
    """Log colour: result lines by their state, other lines by error keywords."""
    if m := EXIT_RE.match(line):
        return "good" if m.group(1) == "0" else "bad"
    if line.startswith("=== ") and " | done " in line:
        return "good" if ": COMPLETE |" in line else "bad"
    if any(k in line for k in ("FAILED", "INCOMPLETE", "error", "ERROR", "[!!]", "ABORTED", "[post]", "blocked")):
        return "bad"
    return "good" if "COMPLETE" in line or line.startswith("=== ") else None


def to_windows_path(p: str) -> str:
    if p.startswith("/mnt/") and len(p) > 6 and p[6] == "/":
        return f"{p[5].upper()}:\\" + p[7:].replace("/", "\\")
    return str(PureWindowsPath(rf"\\wsl.localhost\{WSL_DISTRO}") / p.strip("/").replace("/", "\\"))


def parse_count(text: str) -> int:
    """Same rules as lab.py parse_count: 200000000, 200_000_000, 200M, 1.5B, 500K."""
    t = text.strip().upper().replace("_", "").replace(",", "")
    units = {"K": 10**3, "M": 10**6, "B": 10**9, "G": 10**9}
    mult = units.get(t[-1:], 1)
    num = t[:-1] if t[-1:] in units else t
    v = float(num) * mult
    if v < 0 or v != int(v):
        raise ValueError(text)
    return int(v)


def fmt_count(n: int) -> str:
    for unit, mult in (("B", 10**9), ("M", 10**6), ("K", 10**3)):
        if n and n % mult == 0:
            return f"{n // mult}{unit}"
    return str(n)


def fmt_s(s):
    if s is None:
        return "–"
    s = int(s)
    h, r = divmod(s, 3600)
    return f"{h}h {r // 60:02d}m" if h else f"{r // 60}m {r % 60:02d}s"


# ---- widgets -------------------------------------------------------------------
class Button(tk.Label):
    KINDS = {  # bg, fg, hover-bg, border
        "primary": (ACCENT, "#FFFFFF", ACCENT_HOVER, ACCENT),
        "secondary": (CARD, TEXT, "#F1F4F9", BORDER),
        "danger": (CARD, DANGER, DANGER_SOFT, "#EBC4C4"),
    }

    def __init__(self, parent, text, command, kind="secondary", size=10):
        self.kind, self.command, self.enabled = kind, command, True
        bg, fg, _, border = self.KINDS[kind]
        super().__init__(parent, text=text, bg=bg, fg=fg, cursor="hand2", padx=14, pady=7,
                         font=font(size, "bold" if kind == "primary" else "normal"),
                         highlightthickness=1, highlightbackground=border, highlightcolor=border)
        self.bind("<Enter>", lambda e: self.enabled and self.configure(bg=self.KINDS[kind][2]))
        self.bind("<Leave>", lambda e: self._paint())
        self.bind("<Button-1>", lambda e: self.enabled and self.command())

    def _paint(self):
        bg, fg, _, border = self.KINDS[self.kind]
        if not self.enabled:
            if self.kind == "primary":
                bg, border, fg = ACCENT_OFF, ACCENT_OFF, "#FFFFFF"
            else:
                fg = FAINT
        self.configure(bg=bg, fg=fg, highlightbackground=border, highlightcolor=border,
                       cursor="hand2" if self.enabled else "arrow")

    def set_enabled(self, on: bool):
        if on != self.enabled:
            self.enabled = on
            self._paint()


class Chip(tk.Label):
    def __init__(self, parent, text, selected=False, locked=False, on_change=None):
        super().__init__(parent, text=text, font=font(9), padx=4, pady=4, highlightthickness=1)
        self.selected, self.locked, self.enabled, self.on_change = selected, locked, True, on_change
        self.bind("<Button-1>", self._toggle)
        self.paint()

    def _toggle(self, _e):
        if self.locked or not self.enabled:
            return
        self.selected = not self.selected
        self.paint()
        if self.on_change:
            self.on_change()

    def paint(self):
        if self.locked:
            bg, fg, bd = "#F1F3F7", MUTED, BORDER
        elif self.selected:
            bg, fg, bd = ACCENT_SOFT, ACCENT, ACCENT
        else:
            bg, fg, bd = CARD, TEXT, BORDER
        self.configure(bg=bg, fg=fg, highlightbackground=bd, highlightcolor=bd,
                       cursor="hand2" if self.enabled and not self.locked else "arrow")


class Segmented(tk.Frame):
    def __init__(self, parent, options, value, command):
        super().__init__(parent, bg=SEG_BG, padx=3, pady=3)
        self.value, self.command, self.items = value, command, {}
        for i, (val, label) in enumerate(options):
            lb = tk.Label(self, text=label, font=font(9, "bold"), padx=12, pady=6, cursor="hand2")
            lb.grid(row=0, column=i, sticky="nsew")
            self.columnconfigure(i, weight=1, uniform="seg")
            lb.bind("<Button-1>", lambda e, v=val: self.set(v, notify=True))
            self.items[val] = lb
        self.set(value)

    def set(self, value, notify=False):
        self.value = value
        for v, lb in self.items.items():
            on = v == value
            lb.configure(bg=CARD if on else SEG_BG, fg=TEXT if on else MUTED)
        if notify:
            self.command(value)


def card(parent, title=None, **pack):
    """White bordered panel; returns (header, body). Header is None without title."""
    outer = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
    outer.pack(**pack)
    head = None
    if title:
        head = tk.Frame(outer, bg=CARD)
        head.pack(fill="x", padx=16, pady=(12, 2))
        tk.Label(head, text=title, bg=CARD, fg=TEXT, font=font(11, "bold")).pack(side="left")
    body = tk.Frame(outer, bg=CARD)
    body.pack(fill="both", expand=True, padx=16, pady=(6 if title else 12, 14))
    return head, body


def section(parent, text, top=9):
    tk.Label(parent, text=text.upper(), bg=CARD, fg=MUTED, font=font(8, "bold")).pack(anchor="w", pady=(top, 4))


def entry(parent, textvariable):
    return tk.Entry(parent, textvariable=textvariable, font=font(10), relief="flat", bg=CARD, fg=TEXT,
                    insertbackground=TEXT, highlightthickness=1, highlightbackground=BORDER,
                    highlightcolor=ACCENT, width=8)


def field_grid(parent, specs):
    """Labelled entries in a 2-column grid; returns hint labels (one per spec)."""
    grid = tk.Frame(parent, bg=CARD)
    grid.pack(fill="x")
    hints = []
    for i, (label, var) in enumerate(specs):
        col = tk.Frame(grid, bg=CARD)
        col.grid(row=0, column=i, sticky="ew", padx=(0, 8) if i < len(specs) - 1 else 0)
        tk.Label(col, text=label, bg=CARD, fg=TEXT, font=font(9)).pack(anchor="w")
        entry(col, var).pack(fill="x", ipady=4, pady=(2, 0))
        hint = tk.Label(col, text="", bg=CARD, fg=FAINT, font=font(8))
        hint.pack(anchor="w")
        hints.append(hint)
    for i in range(len(specs)):
        grid.columnconfigure(i, weight=1, uniform="g")
    return hints


def field_pair(parent, specs):
    """Two labelled entries side by side; returns the hint labels."""
    row = tk.Frame(parent, bg=CARD)
    row.pack(fill="x")
    hints = []
    for i, (label, var) in enumerate(specs):
        col = tk.Frame(row, bg=CARD)
        col.grid(row=0, column=i, sticky="ew", padx=(0, 10) if i == 0 else 0)
        row.columnconfigure(i, weight=1, uniform="pair")
        tk.Label(col, text=label, bg=CARD, fg=TEXT, font=font(9)).pack(anchor="w")
        entry(col, var).pack(fill="x", ipady=5, pady=(2, 1))
        hint = tk.Label(col, text="", bg=CARD, fg=FAINT, font=font(8))
        hint.pack(anchor="w")
        hints.append(hint)
    return hints


# ---- application ---------------------------------------------------------------
class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title("PrefetchLab")
        self.configure(bg=BG)
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        w, h = min(1360, sw - 60), min(920, sh - 90)
        self.geometry(f"{w}x{h}+{(sw - w) // 2}+{max(0, (sh - h) // 2 - 20)}")
        self.minsize(min(1100, w), min(680, h))
        self.plan = None
        self.exp_id = None
        self.status = None
        self.pf_chips, self.wl_chips = {}, {}
        self.cells = {}
        self.log_path, self.log_pos = None, 0
        self.proc = None              # background run started by this window
        self.result = None            # (experiment, exit code) of the last finished run
        self.polling = False
        self.stale_note = None
        self.ui_q = queue.Queue()
        self._style()
        self._build()
        self._load_plans()
        self.after(150, self._drain)
        self.after(800, self._poll_loop)
        self.after(1000, self._tail_log)

    def _style(self):
        st = ttk.Style(self)
        st.theme_use("clam")
        st.configure("Lab.TCombobox", fieldbackground=CARD, background=CARD, foreground=TEXT,
                     bordercolor=BORDER, lightcolor=CARD, darkcolor=CARD, arrowcolor=MUTED, padding=6,
                     arrowsize=14)
        st.map("Lab.TCombobox", fieldbackground=[("readonly", CARD)], bordercolor=[("focus", ACCENT)],
               selectbackground=[("readonly", CARD)], selectforeground=[("readonly", TEXT)],
               background=[("active", CARD), ("readonly", CARD)])
        self.option_add("*TCombobox*Listbox.font", font(10))
        self.option_add("*TCombobox*Listbox.selectBackground", ACCENT)
        self.option_add("*TCombobox*Listbox.selectForeground", "#FFFFFF")
        st.configure("Lab.Horizontal.TProgressbar", troughcolor="#E4E8EF", background=ACCENT,
                     bordercolor="#E4E8EF", lightcolor=ACCENT, darkcolor=ACCENT, thickness=8)
        st.configure("Lab.Vertical.TScrollbar", troughcolor=LOG_BG, background="#2B313D",
                     bordercolor=LOG_BG, arrowcolor="#5B6372", lightcolor="#2B313D", darkcolor="#2B313D")

    # ------------------------------------------------------------------ layout
    def _build(self):
        header = tk.Frame(self, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
        header.pack(fill="x")
        tk.Label(header, text="PrefetchLab", bg=CARD, fg=TEXT, font=font(16, "bold")).pack(
            side="left", padx=(22, 8), pady=12)
        tk.Label(header, text="ChampSim experiment runner", bg=CARD, fg=MUTED, font=font(10)).pack(
            side="left", pady=(6, 0))
        self.pill = tk.Label(header, text="", font=font(9, "bold"), padx=12, pady=4)
        self.pill.pack(side="left", padx=16)
        Button(header, "Open report", self._open_report).pack(side="right", padx=(8, 22))
        Button(header, "Results folder", self._open_folder).pack(side="right")

        body = tk.Frame(self, bg=BG)
        body.pack(fill="both", expand=True, padx=18, pady=14)
        left = tk.Frame(body, bg=BG, width=450)
        left.pack(side="left", fill="y")
        left.pack_propagate(False)
        right = tk.Frame(body, bg=BG)
        right.pack(side="left", fill="both", expand=True, padx=(18, 0))
        self._build_left(left)
        self._build_right(right)
        self._set_controls(False)

    def _build_left(self, parent):
        _, c = card(parent, None, fill="both", expand=True)
        self._build_actions(c)
        section(c, "Plan", top=2)
        self.plan_cb = ttk.Combobox(c, state="readonly", style="Lab.TCombobox", font=font(10))
        self.plan_cb.pack(fill="x")
        self.plan_cb.bind("<<ComboboxSelected>>", lambda e: self._select_plan())
        self.plan_meta = tk.Label(c, text="", bg=CARD, fg=MUTED, font=font(9), justify="left", anchor="w")
        self.plan_meta.pack(fill="x", pady=(6, 0))

        section(c, "Mode")
        self.mode = Segmented(c, [("full", "Full run"), ("partial", "Partial run")], "full", self._mode_changed)
        self.mode.pack(fill="x")

        # partial-run selection lives in a slot so it can be shown/hidden in place
        self.sel_slot = tk.Frame(c, bg=CARD)
        self.sel_slot.pack(fill="x")
        self.sel_frame = tk.Frame(self.sel_slot, bg=CARD)
        section(self.sel_frame, "Prefetchers")
        self.pf_box = tk.Frame(self.sel_frame, bg=CARD)
        self.pf_box.pack(fill="x")
        section(self.sel_frame, "Workloads")
        self.wl_box = tk.Frame(self.sel_frame, bg=CARD)
        self.wl_box.pack(fill="x")

        section(c, "Settings  ·  blank = plan default")
        self.warmup, self.sim = tk.StringVar(), tk.StringVar()
        self.workers, self.budget = tk.StringVar(value="2"), tk.StringVar(value="36h")
        self.warm_hint, self.sim_hint, h1, h2 = field_grid(c, (
            ("Warmup", self.warmup), ("Simulation", self.sim),
            ("Workers", self.workers), ("Budget", self.budget)))
        h1.configure(text="in parallel")
        h2.configure(text="e.g. 36h, 90m")
        for v in (self.warmup, self.sim):
            v.trace_add("write", lambda *a: self._update_preview())


    def _build_actions(self, c):
        bottom = tk.Frame(c, bg=CARD)
        bottom.pack(side="bottom", fill="x")
        self.preview = tk.Label(bottom, text="", bg=CARD, fg=MUTED, font=font(9), justify="left", anchor="w",
                                wraplength=400)
        self.preview.pack(fill="x", pady=(0, 10))
        self.start_btn = Button(bottom, "Start run", self._start, kind="primary", size=11)
        self.start_btn.pack(fill="x")
        stops = tk.Frame(bottom, bg=CARD)
        stops.pack(fill="x", pady=(8, 0))
        stops.columnconfigure(0, weight=1, uniform="s")
        stops.columnconfigure(1, weight=1, uniform="s")
        self.drain_btn = Button(stops, "Stop after current", lambda: self._stop(False))
        self.drain_btn.grid(row=0, column=0, sticky="ew", padx=(0, 4))
        self.kill_btn = Button(stops, "Stop now", lambda: self._stop(True), kind="danger")
        self.kill_btn.grid(row=0, column=1, sticky="ew", padx=(4, 0))

    def _build_right(self, parent):
        top = tk.Frame(parent, bg=BG)
        top.pack(fill="x")
        tk.Label(top, text="Monitoring", bg=BG, fg=MUTED, font=font(9, "bold")).pack(side="left")
        self.exp_cb = ttk.Combobox(top, state="readonly", style="Lab.TCombobox", width=24, font=font(10))
        self.exp_cb.pack(side="left", padx=(10, 0))
        self.exp_cb.bind("<<ComboboxSelected>>", lambda e: self._monitor(self.exp_cb.get()))
        self.reset_btn = Button(top, "Reset experiment", lambda: self._clear(True), kind="danger", size=9)
        self.reset_btn.pack(side="right")
        self.clean_btn = Button(top, "Clean up unfinished", lambda: self._clear(False), size=9)
        self.clean_btn.pack(side="right", padx=(0, 8))

        tiles = tk.Frame(parent, bg=BG)
        tiles.pack(fill="x", pady=(14, 0))
        self.tiles = {}
        for i, (key, cap) in enumerate((("progress", "Progress"), ("done", "Done"), ("running", "Running"),
                                        ("failed", "Failed / stopped"), ("eta", "Time left (est.)"))):
            t = tk.Frame(tiles, bg=CARD, highlightthickness=1, highlightbackground=BORDER)
            t.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 12, 0))
            tiles.columnconfigure(i, weight=1, uniform="tile")
            v = tk.Label(t, text="–", bg=CARD, fg=TEXT, font=font(15, "bold"))
            v.pack(anchor="w", padx=14, pady=(10, 0))
            tk.Label(t, text=cap, bg=CARD, fg=MUTED, font=font(8)).pack(anchor="w", padx=14, pady=(0, 10))
            self.tiles[key] = v
        self.progress = ttk.Progressbar(parent, style="Lab.Horizontal.TProgressbar", maximum=1, value=0)
        self.progress.pack(fill="x", pady=(14, 0))

        head, self.grid_frame = card(parent, "Jobs", fill="x", pady=(14, 0))
        legend = tk.Frame(head, bg=CARD)
        legend.pack(side="right")
        for st in ("PENDING", "RUNNING", "DONE", "FAILED", "INTERRUPTED"):
            tk.Label(legend, text="●", bg=CARD, fg=STATUS[st][1], font=font(10)).pack(side="left", padx=(12, 3))
            tk.Label(legend, text=st.lower(), bg=CARD, fg=MUTED, font=font(9)).pack(side="left")

        head, logc = card(parent, "Log", fill="both", expand=True, pady=(14, 0))
        self.log_name = tk.Label(head, text="", bg=CARD, fg=FAINT, font=font(9))
        self.log_name.pack(side="right")
        wrap = tk.Frame(logc, bg=LOG_BG)
        wrap.pack(fill="both", expand=True)
        self.log = tk.Text(wrap, wrap="word", font=("Consolas", 9), bg=LOG_BG, fg=LOG_FG, relief="flat",
                           padx=12, pady=10, insertbackground=LOG_FG, state="disabled", borderwidth=0,
                           highlightthickness=0, height=8)
        sb = ttk.Scrollbar(wrap, command=self.log.yview, style="Lab.Vertical.TScrollbar")
        self.log.configure(yscrollcommand=sb.set)
        self.log.tag_configure("gui", foreground="#82A8F5")
        self.log.tag_configure("bad", foreground="#F08A8A")
        self.log.tag_configure("good", foreground="#7FD39B")
        sb.pack(side="right", fill="y")
        self.log.pack(side="left", fill="both", expand=True)

    # ------------------------------------------------------------------ plans
    def _load_plans(self):
        try:
            names = sorted(p.name for p in os.scandir(UNC_REPO / "experiments")
                           if p.name.endswith(".yaml") and not p.name.startswith("."))
        except OSError as e:
            messagebox.showerror("PrefetchLab", f"Cannot read {UNC_REPO}\\experiments:\n{e}")
            names = []
        self.plan_cb["values"] = names
        if names:
            self.plan_cb.set("smoke.yaml" if "smoke.yaml" in names else names[0])
            self._select_plan()

    def _bg(self, kind, *cmd, timeout=60):
        threading.Thread(target=lambda: self.ui_q.put((kind, *wsl(*cmd, timeout=timeout))), daemon=True).start()

    def _select_plan(self):
        self._log(f"loading plan {self.plan_cb.get()} …", "gui")
        self._bg("plan", "python3", "lab.py", "plan", "--plan", f"experiments/{self.plan_cb.get()}", "--json")

    def _apply_plan(self, rc, out):
        plan = last_json(out)
        if not plan:
            self._log(f"plan error: {out.strip()}", "bad")
            return
        self.plan = plan
        self.warmup.set("")
        self.sim.set("")
        self.workers.set(str(plan.get("workers") or 2))
        self.budget.set(f"{plan['budget_hours']:g}h" if plan.get("budget_hours") else "36h")
        meta = (f"{plan['base_id']}  ·  {len(plan['prefetchers'])} prefetchers × "
                f"{len(plan['workloads'])} workloads")
        if plan.get("missing_traces"):
            meta += f"\nmissing traces: {', '.join(plan['missing_traces'])}"
        self.plan_meta.configure(text=meta, fg=DANGER if plan.get("missing_traces") else MUTED)
        self.warm_hint.configure(text=f"default {fmt_count(plan['default_warmup'])}")
        self.sim_hint.configure(text=f"default {fmt_count(plan['default_simulation'])}")
        self._build_chips()
        self._build_grid()
        self.mode.set("full")
        self._mode_changed("full")
        self.exp_cb["values"] = [plan["base_id"]]
        self._monitor(plan["base_id"])
        self._bg("exps", "python3", "lab.py", "status", "--json", timeout=30)

    def _apply_exps(self, rc, out):
        data = last_json(out)
        if not data or not self.plan:
            return
        base = self.plan["base_id"]
        mine = [e for e in data.get("experiments", []) if e["id"] == base or e["id"].startswith(base + "-w")]
        self.exp_cb["values"] = [base] + sorted(e["id"] for e in mine if e["id"] != base)
        running = [e["id"] for e in mine if e["running"]]
        if running and self.exp_id not in running:
            self._monitor(running[0])
            self._log(f"attached to running experiment {running[0]}", "gui")

    def _build_chips(self):
        for box in (self.pf_box, self.wl_box):
            for w in box.winfo_children():
                w.destroy()
        self.pf_chips, self.wl_chips = {}, {}
        for i, p in enumerate(self.plan["prefetchers"]):
            ch = Chip(self.pf_box, "no (baseline)" if p == "no" else p, selected=p == "no", locked=p == "no",
                      on_change=self._update_preview)
            ch.grid(row=i // 3, column=i % 3, sticky="ew", padx=(0, 6), pady=2)
            self.pf_chips[p] = ch
        for j in range(3):
            self.pf_box.columnconfigure(j, weight=1, uniform="pf")
        for i, w in enumerate(self.plan["workloads"]):
            ch = Chip(self.wl_box, w.split("-")[0], on_change=self._update_preview)
            ch.grid(row=i // 3, column=i % 3, sticky="ew", padx=(0, 6), pady=2)
            self.wl_chips[w] = ch
        for j in range(3):
            self.wl_box.columnconfigure(j, weight=1, uniform="wl")

    def _mode_changed(self, mode):
        if mode == "partial":
            self.sel_frame.pack(fill="x")
        else:
            self.sel_frame.pack_forget()
            self.sel_slot.configure(height=1)
        self._update_preview()

    def _selection(self):
        pfs = [p for p, c in self.pf_chips.items() if c.selected and p != "no"]
        wls = [w for w, c in self.wl_chips.items() if c.selected]
        return pfs, wls

    def _lengths(self):
        """(warmup, simulation, experiment id); ValueError with a user message if invalid."""
        p = self.plan
        try:
            w = parse_count(self.warmup.get()) if self.warmup.get().strip() else p["default_warmup"]
        except ValueError:
            raise ValueError("Warmup: use e.g. 10M, 500K or 10000000") from None
        try:
            s = parse_count(self.sim.get()) if self.sim.get().strip() else p["default_simulation"]
        except ValueError:
            raise ValueError("Simulation: use e.g. 50M, 1B or 50000000") from None
        if s <= 0:
            raise ValueError("Simulation must be > 0")
        if (w, s) == (p["default_warmup"], p["default_simulation"]):
            return w, s, p["base_id"]
        return w, s, f"{p['base_id']}-w{fmt_count(w)}-s{fmt_count(s)}"

    def _update_preview(self):
        if not self.plan:
            return
        try:
            w, s, exp = self._lengths()
        except ValueError as e:
            self.preview.configure(text=str(e), fg=DANGER)
            return
        npf, nwl = len(self.plan["prefetchers"]), len(self.plan["workloads"])
        if self.mode.value == "partial":
            pfs, wls = self._selection()
            if not pfs and not wls:
                self.preview.configure(text="Pick prefetchers and/or workloads\n(an empty group means all).",
                                       fg=MUTED)
                return
            npf = len(pfs) + 1 if pfs else npf
            nwl = len(wls) if wls else nwl
        custom = exp != self.plan["base_id"]
        self.preview.configure(
            text=f"{npf * nwl} jobs  →  {exp}" + ("\ncustom length, kept separate from default results" if custom else ""),
            fg=ACCENT if custom else MUTED)

    def _build_grid(self):
        for w in self.grid_frame.winfo_children():
            w.destroy()
        self.cells = {}
        g = self.grid_frame
        for j, p in enumerate(self.plan["prefetchers"]):
            tk.Label(g, text=p, bg=CARD, fg=MUTED, font=font(9, "bold")).grid(row=0, column=j + 1, pady=(0, 4))
            g.columnconfigure(j + 1, weight=1, uniform="cell")
        for i, w in enumerate(self.plan["workloads"]):
            tk.Label(g, text=w, bg=CARD, fg=TEXT, font=font(9), anchor="w").grid(
                row=i + 1, column=0, sticky="w", padx=(0, 14))
            for j, p in enumerate(self.plan["prefetchers"]):
                c = tk.Label(g, text="·", bg=STATUS[None][0], fg=STATUS[None][1], font=font(9), pady=7)
                c.grid(row=i + 1, column=j + 1, sticky="ew", padx=2, pady=2)
                self.cells[(p, w)] = c

    # ------------------------------------------------------------------ actions
    def _running(self):
        return bool(self.status and self.status.get("runner"))

    def _set_controls(self, running: bool):
        self.start_btn.set_enabled(not running and self.plan is not None)
        self.drain_btn.set_enabled(running)
        self.kill_btn.set_enabled(running)
        known = bool(self.status and self.status.get("known"))
        self.clean_btn.set_enabled(known and not running)
        self.reset_btn.set_enabled(known and not running)
        if running:
            self.pill.configure(text="●  RUNNING", bg=STATUS["RUNNING"][0], fg=STATUS["RUNNING"][1])
        elif self.result and self.result[0] == self.exp_id:
            text, key = RESULTS.get(self.result[1], (f"FAILED (exit {self.result[1]})", "FAILED"))
            self.pill.configure(text=f"●  {text}", bg=STATUS[key][0], fg=STATUS[key][1])
        else:
            self.pill.configure(text="●  IDLE", bg="#EEF0F4", fg=MUTED)

    def _run_finished(self, exp, rc):
        if self.result == (exp, rc):
            return
        self.result = (exp, rc)
        self._log(f"{exp} finished: {RESULTS.get(rc, ('FAILED',))[0]} (exit code {rc})", "gui" if rc == 0 else "bad")
        self._poll()

    def _monitor(self, exp_id):
        self.exp_id = exp_id
        self.exp_cb.set(exp_id)
        self.status = None
        self.log_path, self.log_pos = None, 0
        self._poll()

    def _start(self):
        if not self.plan or self._running():
            return
        try:
            w, s, exp = self._lengths()
        except ValueError as e:
            messagebox.showwarning("PrefetchLab", str(e))
            return
        try:
            workers = int(self.workers.get())
            if workers < 1:
                raise ValueError
        except ValueError:
            messagebox.showwarning("PrefetchLab", "Workers must be a positive integer.")
            return
        args = ["--plan", f"experiments/{self.plan_cb.get()}", "--workers", str(workers),
                "--budget", self.budget.get().strip() or "36h"]
        if exp != self.plan["base_id"]:
            args += ["--warmup", str(w), "--simulation", str(s)]
        desc = "Full run"
        if self.mode.value == "partial":
            pfs, wls = self._selection()
            if not pfs and not wls:
                messagebox.showwarning("PrefetchLab", "Select at least one prefetcher or workload.")
                return
            if pfs:
                args += ["--prefetchers", ",".join(pfs)]
            if wls:
                args += ["--workloads", ",".join(wls)]
            desc = f"Partial run\nprefetchers: {', '.join(pfs) or 'all'} (+ no)\nworkloads: {', '.join(wls) or 'all'}"
        if not messagebox.askokcancel(
                "Start run", f"{exp}\n\n{desc}\nwarmup {w:,}  ·  simulation {s:,}\n"
                f"workers {workers}  ·  budget {self.budget.get()}\n\n"
                "The run continues even if this window is closed."):
            return
        log = f".prefetchlab/logs/weekend-{time.strftime('%Y%m%d-%H%M%S')}.log"
        try:
            proc = subprocess.Popen(["wsl.exe", "-d", WSL_DISTRO, "--cd", REPO, "--exec", "bash", "-lc",
                                     run_script(args, log)],
                                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    creationflags=DETACHED | NO_WINDOW)
        except OSError as e:
            messagebox.showerror("PrefetchLab", f"Failed to start WSL:\n{e}")
            return
        awake = keep_awake(proc.pid)
        self.proc, self.result = (exp, proc), None
        if exp not in self.exp_cb["values"]:
            self.exp_cb["values"] = list(self.exp_cb["values"]) + [exp]
        self._monitor(exp)
        self.log_path, self.log_pos = UNC_REPO / log.replace("/", "\\"), 0
        self.log_name.configure(text=log.rsplit("/", 1)[-1])
        self._clear_log()
        self._log(f"started {exp}: {desc.splitlines()[0]}", "gui")
        self._log("idle sleep is blocked while this run is active (keep the PC plugged in)" if awake
                  else "WARNING: could not block idle sleep; Windows may suspend this run", "gui")
        self.after(3000, self._poll)

    def _stop(self, now: bool):
        if not self._running():
            return
        q = ("Stop now?\n\nRunning simulations are terminated and restart from the beginning next time."
             if now else "Stop after the running jobs finish?\n\nNo new jobs will be started.")
        if messagebox.askyesno("Stop run", q, icon="warning"):
            self._bg("cmd", "python3", "lab.py", "stop", "--experiment", self.exp_id, *(["--now"] if now else []))

    def _clear(self, everything: bool):
        if not self.exp_id or self._running():
            return
        if everything:
            q = (f"Reset {self.exp_id}?\n\nAll jobs, including finished ones, are removed from the queue and "
                 "their raw simulator outputs are deleted. The next run starts from zero.\n\n"
                 "Collected results, reports and exports are kept.")
        else:
            q = (f"Clean up {self.exp_id}?\n\nInterrupted / failed jobs go back to pending, their partial "
                 "outputs are deleted and leftover simulator processes are stopped.\n"
                 "Finished jobs are kept.")
        if messagebox.askyesno("Reset experiment" if everything else "Clean up", q, icon="warning"):
            self._bg("cmd", "python3", "lab.py", "clear", "--experiment", self.exp_id,
                     *(["--all-jobs"] if everything else []), timeout=120)

    def _results_dir(self):
        if not self.plan or not self.plan.get("export_dir") or not self.exp_id:
            return None
        return os.path.join(to_windows_path(self.plan["export_dir"]), self.exp_id)

    def _open_folder(self):
        d = self._results_dir()
        if d and os.path.isdir(d):
            os.startfile(d)
        else:
            messagebox.showinfo("PrefetchLab", f"No exported results yet:\n{d}")

    def _open_report(self):
        d = self._results_dir()
        f = os.path.join(d, "report.html") if d else None
        if f and os.path.isfile(f):
            os.startfile(f)
        else:
            messagebox.showinfo("PrefetchLab", "No report yet (it is generated when a run ends).")

    # ------------------------------------------------------------------ monitoring
    def _poll_loop(self):
        self._poll()
        self.after(POLL_S * 1000, self._poll_loop)

    def _poll(self):
        if not self.exp_id or self.polling:
            return
        self.polling = True
        exp = self.exp_id

        def work():
            rc, out = wsl("python3", "lab.py", "status", "--experiment", exp, "--json", timeout=30)
            self.ui_q.put(("status", rc, out))
        threading.Thread(target=work, daemon=True).start()

    def _apply_status(self, rc, out):
        self.polling = False
        st = last_json(out)
        if not st or st.get("experiment") != self.exp_id:
            return
        self.status = st
        running = self._running()
        self._set_controls(running)
        if not st.get("known"):
            for v in self.tiles.values():
                v.configure(text="–", fg=TEXT)
            self.tiles["progress"].configure(text="0%")
            self.progress.configure(maximum=1, value=0)
            for c in self.cells.values():
                c.configure(text="·", bg=STATUS[None][0], fg=STATUS[None][1])
            return
        c, now = dict(st["counts"]), st["now"]
        stale = 0 if running else c["RUNNING"]
        if stale:   # left RUNNING by a runner that died: not actually running
            c["INTERRUPTED"] += stale
            c["RUNNING"] = 0
            if self.stale_note != self.exp_id:
                self.stale_note = self.exp_id
                self._log(f"{stale} job(s) were left 'running' by a stopped runner; "
                          "use 'Clean up unfinished' (or just start again).", "bad")
        total = sum(c.values()) or 1
        self.tiles["progress"].configure(text=f"{100 * c['DONE'] // total}%")
        self.tiles["done"].configure(text=f"{c['DONE']} / {total}")
        self.tiles["running"].configure(text=str(c["RUNNING"]), fg=STATUS["RUNNING"][1] if c["RUNNING"] else TEXT)
        self.tiles["failed"].configure(text=f"{c['FAILED']} / {c['INTERRUPTED']}",
                                       fg=STATUS["FAILED"][1] if c["FAILED"] + c["INTERRUPTED"] else TEXT)
        self.tiles["eta"].configure(text=fmt_s(st.get("eta_s")) if c["DONE"] < total else "done")
        self.progress.configure(maximum=total, value=c["DONE"])
        seen = set()
        for j in st["jobs"]:
            cell = self.cells.get((j["prefetcher"], j["workload"]))
            if not cell:
                continue
            seen.add((j["prefetcher"], j["workload"]))
            s = j["status"]
            if s == "RUNNING" and not running:
                s, txt = "INTERRUPTED", "stale"
            elif s == "RUNNING" and j.get("started_at"):
                txt = f"▶ {fmt_s(now - j['started_at'])}"
            elif s == "DONE":
                txt = f"✓ {fmt_s(j.get('duration'))}"
            elif s == "FAILED":
                txt = f"✕ failed ×{j['attempts']}"
            else:
                txt = s.lower()
            cell.configure(text=txt, bg=STATUS[s][0], fg=STATUS[s][1])
        for key, cell in self.cells.items():
            if key not in seen:
                cell.configure(text="·", bg=STATUS[None][0], fg=STATUS[None][1])
        if running and self.log_path is None:
            self._attach_latest_log()

    def _attach_latest_log(self):
        d = UNC_REPO / ".prefetchlab" / "logs"
        try:
            logs = sorted(e.name for e in os.scandir(d) if e.name.startswith("weekend-"))
        except OSError:
            return
        if logs:
            self.log_path, self.log_pos = d / logs[-1], 0
            self.result = None
            self.log_name.configure(text=logs[-1])
            self._clear_log()

    def _tail_log(self):
        if self.log_path:
            try:
                with open(self.log_path, "rb") as f:
                    f.seek(self.log_pos)
                    data = f.read(1 << 20)
                data = data[:data.rfind(b"\n") + 1] or data  # keep a half-written last line for later
                self.log_pos += len(data)
                for line in data.decode("utf-8", errors="replace").splitlines():
                    self._log(line, line_tag(line), prefix=False)
                    if m := EXIT_RE.match(line):
                        self._run_finished(self.exp_id, int(m.group(1)))
            except OSError:
                pass
        if self.proc and self.proc[1].poll() is not None:  # also covers WSL dying before the log line
            (exp, proc), self.proc = self.proc, None
            self._run_finished(exp, proc.returncode)
        self.after(1500, self._tail_log)

    # ------------------------------------------------------------------ plumbing
    def _drain(self):
        try:
            while True:
                kind, rc, out = self.ui_q.get_nowait()
                if kind == "plan":
                    self._apply_plan(rc, out)
                elif kind == "status":
                    self._apply_status(rc, out)
                elif kind == "exps":
                    self._apply_exps(rc, out)
                else:
                    for line in out.strip().splitlines():
                        self._log(line, "gui" if rc == 0 else "bad")
                    self.after(1200, self._poll)
        except queue.Empty:
            pass
        self.after(150, self._drain)

    def _clear_log(self):
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")

    def _log(self, text, tag=None, prefix=True):
        self.log.configure(state="normal")
        self.log.insert("end", (f"[gui] {text}" if prefix else text) + "\n", tag or ())
        if int(self.log.index("end-1c").split(".")[0]) > 5000:
            self.log.delete("1.0", "1000.0")
        self.log.see("end")
        self.log.configure(state="disabled")


if __name__ == "__main__":
    try:  # crisp rendering on scaled (HiDPI) displays
        import ctypes
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except (AttributeError, OSError):
        pass
    App().mainloop()

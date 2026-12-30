# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Interfaccia grafica customtkinter."""
from __future__ import annotations

import os
import sys
from pathlib import Path
import queue

import threading
import time
import unicodedata
import tkinter as tk
from tkinter import filedialog, ttk

import customtkinter as ctk
from PIL import Image

from .config import RESOURCE_LEVELS, AppConfig, portable
from .db import Database
from . import __version__, dpi, ocr, portable_drive, preview, shellmenu, theme, tools
from .i18n import LANGUAGES, language, set_language, tr
from .textnorm import fold
from . import daemon_ui, frameless
from . import dialogs
from . import dialogs as messagebox   # avvisi e domande nel tema, senza barra di Windows
from .dialogs import apply_frameless, hide_until_ready, window_buttons
from .indexer import Indexer
from .regexlib import RegexEditor, validate as regex_error
from . import backup, dbwork, dupes_ui, export, hotkey, manual, quick, regexworker, saved_ui, searches
from . import lang as lang_mod
from . import terms, textstream, welcome, wordworker

class Worker:
    """Esegue un job in background e passa log/progresso alla GUI tramite coda."""

    def __init__(self, app: "App"):
        self.app = app
        self.thread: threading.Thread | None = None
        self.stop = threading.Event()

    @property
    def busy(self) -> bool:
        return self.thread is not None and self.thread.is_alive()

    def start(self, target, on_log, on_progress, on_done):
        self.stop.clear()

        def log(msg):
            self.app.events.put((on_log, (msg,)))

        def progress(i, n):
            self.app.events.put((on_progress, (i, n)))

        def run():
            try:
                result = target(log, progress, self.stop)
                self.app.events.put((on_done, (result, None)))
            except Exception as exc:  # noqa: BLE001
                self.app.events.put((on_done, (None, exc)))

        self.thread = threading.Thread(target=run, daemon=True)
        self.thread.start()


# ======================================================================
class LogBox(ctk.CTkTextbox):
    def __init__(self, master, **kw):
        super().__init__(master, font=ctk.CTkFont(family=theme.mono_font(), size=13), **kw)
        self.configure(state="disabled")

    def write(self, msg: str):
        self.configure(state="normal")
        self.insert("end", msg + "\n")
        if int(self.index("end-1c").split(".")[0]) > 5000:
            self.delete("1.0", "1000.0")
        self.see("end")
        self.configure(state="disabled")


def _sort_value(v: str):
    """Chiave di ordinamento: numeri come numeri (anche 1.234), il resto senza maiuscole/accenti."""
    t = str(v).strip()
    num = t.replace(".", "").replace(",", ".") if t.count(",") <= 1 else t
    try:
        return (0, float(num), "")
    except ValueError:
        return (1, 0.0, fold(t)) if t else (2, 0.0, "")


def sort_tree(tree: ttk.Treeview, col: str | None = None) -> None:
    """Ordina la tabella per la colonna: un clic A-Z, un altro clic Z-A. Senza col riapplica l'ordine attuale."""
    if col is not None:
        tree._sort = (col, not tree._sort[1]) if tree._sort and tree._sort[0] == col else (col, False)
    if not tree._sort:
        return
    if col is not None and getattr(tree, "_resort", None):
        tree._resort()                # elenco ancora in riempimento: lo riordina la sua pagina
        return
    col, rev = tree._sort
    if col == "level" and getattr(tree, "_level_col", False):   # importanza come immagine nella colonna #0
        items = [(str(getattr(tree, "_levels", {}).get(i, 0) or ""), i) for i in tree.get_children("")]
    else:
        items = [(tree.set(i, col), i) for i in tree.get_children("")]
    tree.set_children("", *sorted_items(items, rev))      # tutte insieme: spostarle una a una è lentissimo
    sort_arrows(tree)


def sorted_items(items: list[tuple], rev: bool) -> list:
    """(valore, elemento) -> elementi in ordine; le celle vuote sempre in fondo."""
    empty = [i for v, i in items if not str(v).strip()]
    full = sorted(((v, i) for v, i in items if str(v).strip()), key=lambda x: _sort_value(x[0]), reverse=rev)
    return [i for _v, i in full] + empty


def sort_arrows(tree: ttk.Treeview) -> None:
    """Freccia nell'intestazione della colonna ordinata."""
    col, rev = tree._sort
    for key, title in tree._titles.items():
        arrow = (" ▼" if rev else " ▲") if key == col else ""
        tree.heading("#0" if key == "level" and tree._level_col else key, text=tr(title) + arrow)


def make_tree(master, columns: list[tuple[str, str, int]]) -> ttk.Treeview:
    """Tabella ordinabile. Una colonna "level" (importanza) diventa la colonna #0 con i pallini colorati
    come immagine: si impostano con set_level(tree, iid, livello)."""
    frame = ctk.CTkFrame(master, fg_color="transparent")
    level_col = bool(columns) and columns[0][0] == "level"
    data = columns[1:] if level_col else columns
    tree = ttk.Treeview(frame, columns=[c[0] for c in data], show="tree headings" if level_col else "headings",
                        selectmode="browse")
    tree._sort = None
    tree._level_col = level_col
    tree._levels = {}
    tree._titles = {key: title for key, title, _w in columns}
    import tkinter.font as tkfont

    head_font = tkfont.Font(family=theme.mono_font(), size=9, weight="bold")

    def col_width(title: str, width: int) -> int:
        # Treeview widths are physical pixels: scale the logical width like the rest of the UI, and never
        # make a column narrower than its (translated) heading plus the sort arrow
        return max(theme.px(tree, width), head_font.measure(tr(title) + " ▼") + theme.px(tree, 20))

    if level_col:
        _k, title, width = columns[0]
        tree.heading("#0", text=tr(title), anchor="w", command=lambda: sort_tree(tree, "level"))
        tree.column("#0", width=col_width(title, width), minwidth=theme.px(tree, 34), anchor="w", stretch=False)
    else:
        tree.column("#0", width=0, stretch=False)
    for key, title, width in data:
        tree.heading(key, text=tr(title), command=lambda c=key: sort_tree(tree, c))
        tree.column(key, width=col_width(title, width), minwidth=theme.px(tree, 34), anchor="w", stretch=False)
    for lvl, color in theme.LEVEL_COLORS.items():      # righe colorate secondo l'importanza
        tree.tag_configure(f"lvl{lvl}", background=theme.tint(color))
    sb = ttk.Scrollbar(frame, orient="vertical", command=tree.yview)
    sx = ttk.Scrollbar(frame, orient="horizontal", command=tree.xview)
    tree.configure(yscrollcommand=sb.set, xscrollcommand=sx.set)
    frame.grid_rowconfigure(0, weight=1)
    frame.grid_columnconfigure(0, weight=1)
    tree.grid(row=0, column=0, sticky="nsew")
    sb.grid(row=0, column=1, sticky="ns")
    sx.grid(row=1, column=0, sticky="ew")
    tree.container = frame
    return tree


def set_level(tree: ttk.Treeview, iid: str, level: int) -> None:
    """Pallini colorati dell'importanza nella colonna #0 di una tabella di make_tree."""
    tree._levels[iid] = int(level or 0)
    tree.item(iid, image=theme.level_image(level, tree))


def attach_tree_tooltip(tree: ttk.Treeview, text_for=None):
    """Tooltip sulle celle. text_for(iid, colonna) può dare un testo da mostrare sempre (es. il percorso
    completo su Nome e Cartella); per le altre celle il tooltip compare solo se il testo è troncato."""
    import tkinter.font as tkfont

    font = tkfont.Font(family=theme.ui_font(), size=10)
    state = {"tip": None, "key": None}

    def hide(_e=None):
        if state["tip"] is not None:
            state["tip"].destroy()
        state["tip"] = state["key"] = None

    def motion(e):
        row, col = tree.identify_row(e.y), tree.identify_column(e.x)
        if not row or not col or tree.identify_region(e.x, e.y) not in ("cell", "tree"):
            return hide()
        if col == "#0":
            key_col, text, width = "#0", str(tree.item(row, "text")), tree.column("#0", "width")
        else:
            ci = int(col[1:]) - 1
            values = tree.item(row, "values")
            if ci >= len(values):
                return hide()
            key_col, text = tree["columns"][ci], str(values[ci])
            width = tree.column(key_col, "width")
        custom = text_for(row, key_col) if text_for else None
        if custom:
            text = custom
        elif not text.strip() or font.measure(text) + 12 <= width:
            return hide()  # il testo è intero
        key = (row, key_col)
        if key == state["key"] and state["tip"] is not None:
            state["tip"].geometry(f"+{e.x_root + 14}+{e.y_root + 18}")
            return
        hide()
        tip = tk.Toplevel(tree)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=text, bg=theme.PANEL_3, fg=theme.TEXT, relief="solid", bd=1, padx=6, pady=3,
                 font=(theme.ui_font(), theme.font_px(tree, 10)), wraplength=theme.px(tree, 700), justify="left").pack()
        tip.geometry(f"+{e.x_root + 14}+{e.y_root + 18}")
        state["tip"], state["key"] = tip, key

    tree.bind("<Motion>", motion, add="+")
    tree.bind("<Leave>", hide, add="+")
    tree.bind("<ButtonPress>", hide, add="+")


def attach_tooltip(widget, text: str):
    """Tooltip with a fixed text on a CTk widget (e.g. the full path of a shortened folder)."""
    state = {"tip": None}

    def hide(_e=None):
        if state["tip"] is not None:
            state["tip"].destroy()
            state["tip"] = None

    def show(e):
        hide()
        tip = state["tip"] = tk.Toplevel(widget)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=text, bg=theme.PANEL_3, fg=theme.TEXT, relief="solid", bd=1, padx=6, pady=3,
                 font=(theme.ui_font(), theme.font_px(widget, 10)), wraplength=theme.px(widget, 700), justify="left").pack()
        tip.geometry(f"+{e.x_root + 14}+{e.y_root + 18}")

    widget.bind("<Enter>", show, add="+")
    widget.bind("<Leave>", hide, add="+")
    widget.bind("<Button-1>", hide, add="+")


def detach_button(master, command, detached: bool):
    """Small button that moves a pane to its own window, or back."""
    b = ctk.CTkButton(master, text="⧉", width=30, height=26, fg_color="transparent", hover_color=theme.HOVER,
                      text_color=theme.TEXT_DIM, command=command)
    attach_tooltip(b, tr("Riaggancia") if detached else tr("Stacca in una finestra"))
    return b


class PaneWindow(ctk.CTkToplevel):
    """A pane of the search page in a window of its own. Closing it puts the pane back in the page."""

    SIZE, MIN = {"form": (560, 520), "results": (1100, 560)}, (420, 260)        # logical; other panes: 820 x 620

    _opening = True

    def focus_get(self):
        # while it is made, CustomTkinter asks who has the focus and gives it back 10 ms later: that brought the
        # main window in front of this one (and the widget may be in the pane that is made again)
        return None if self._opening else super().focus_get()

    def __init__(self, page: "SearchPage", which: str, title: str, state: dict, focus: bool = False):
        """focus: the user has just detached it, it takes the keyboard too."""
        super().__init__(page.app)
        self._opening = False
        self.page, self.which, self._take_focus = page, which, focus
        hidden = page.app.state() == "withdrawn"
        self.withdraw()
        dialogs.decorate(self, title, on_close=lambda: page.attach(which))
        self.body = ctk.CTkFrame(self, fg_color=theme.BG, corner_radius=0)
        self.body.pack(fill="both", expand=True, padx=8, pady=8)
        if {"x", "y", "w", "h"} <= set(state):
            self._restore(state)
        else:
            theme.place_window(self, *self.SIZE.get(which, (820, 620)), master=page.app, min_size=self.MIN)
        self._save_job = None
        self._zoomed = bool(state.get("zoomed"))
        if not hidden:
            self.deiconify()
        self.after(60, self._settle, 100)
        theme.on_scale(self, self._rescaled)
        page.app.bind_zoom(self)

    def _rescaled(self):
        """On a screen with another zoom (or its zoom has changed): the pane is made again at that size."""
        if self.page.windows.get(self.which) is self:
            self.page.remake(self.which)

    def _restore(self, st: dict):
        """Where it was, inside the work area of the nearest monitor (the second one may be gone)."""
        w, h, x, y = (int(st[k]) for k in ("w", "h", "x", "y"))
        dpi.follow_at(self, x, y, w, h)
        s = theme.window_scaling(self) or 1.0
        area = frameless.work_area_at(x, y, w * s, h * s) or theme._work_area(self)
        ax, ay, aw, ah = area
        w, h = int(min(w, aw / s)), int(min(h, ah / s))
        x, y = max(ax, min(x, int(ax + aw - w * s))), max(ay, min(y, int(ay + ah - h * s)))
        self._wanted_min = self.MIN
        self.minsize(min(self.MIN[0], w), min(self.MIN[1], h))
        self._spec = f"{w}x{h}+{x}+{y}"
        self.geometry(self._spec)
        theme.keep_on_screen(self)

    def leave_room(self, pane):
        """Never smaller than what the pane needs (search form: a longer language, no part of it cut off)."""
        self.update_idletasks()
        s = theme.window_scaling(self) or 1.0
        _ax, _ay, aw, ah = theme._work_area(self)
        self._wanted_min = tuple(int(min(max(low, need / s + 1), area / s)) for low, need, area in (
            (self.MIN[0], pane.winfo_reqwidth() + self.winfo_reqwidth() - self.body.winfo_reqwidth(), aw),
            (self.MIN[1], pane.winfo_reqheight() + self.winfo_reqheight() - self.body.winfo_reqheight(), ah)))
        self.minsize(*self._wanted_min)

    _spec = ""

    def _settle(self, tries: int):
        """Once Windows' title bar is gone (its height would be added to the window): exact size, and from
        here on moves and resizes are remembered."""
        if frameless.IS_WINDOWS and not getattr(self, "_frameless_done", False) and tries > 0:
            self.after(60, self._settle, tries - 1)
            return
        if self._spec:
            self.geometry(self._spec)
        if self.state() == "normal":
            self.lift()                 # in front of the main window and of the other panes
            if self._take_focus:
                self.page.focus_pane(self.which)
        if self._zoomed:
            self.after(200, lambda: self.state() != "withdrawn" and self.state("zoomed"))
        self.after(600, lambda: tk.Misc.bind(self, "<Configure>", self._moved, add="+"))

    def place(self) -> dict:
        """Size (logical) and position (desktop pixels) to save; unchanged ones while maximized or hidden."""
        old = dict(self.page.app.cfg.search_panes.get(self.which) or {})
        state = self.state()
        if state == "normal" and self.winfo_width() > 50:
            s = theme.window_scaling(self) or 1.0
            size, *pos = tk.Wm.geometry(self).replace("+-", "+~").replace("+", " ").split()
            w, h = (int(v) for v in size.split("x"))
            if len(pos) == 2:
                old.update(w=round(w / s), h=round(h / s), x=int(pos[0].replace("~", "-")),
                           y=int(pos[1].replace("~", "-")))
        if state in ("normal", "zoomed"):
            old["zoomed"] = state == "zoomed"
        return old

    def _moved(self, e):
        if e.widget is self:
            if self._save_job is not None:
                self.after_cancel(self._save_job)
            self._save_job = self.after(1000, self._save)

    def _save(self):
        self._save_job = None
        self.page.remember_panes()

    def show_again(self):
        self.deiconify()
        self.after(30, apply_frameless, self)


def style_treeview():
    """Tabelle ttk con lo stile di PCSnex."""
    theme.style_tables(tk._default_root)


def reveal(path):
    """Apre Esplora risorse sulla cartella del file, con il file selezionato."""
    try:
        if sys.platform == "win32":
            import subprocess

            subprocess.Popen(["explorer", "/select,", os.path.normpath(str(path))],
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        else:
            open_file(os.path.dirname(str(path)))
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror(tr("Errore"), tr("Impossibile aprire il file:\n{exc}", exc=exc))


_last_reveal = {"path": None, "at": 0.0}


def reveal_once(path):
    """reveal() for a click on the Folder column: both clicks of a double-click arrive here,
    so the same file within a second opens a single Explorer window."""
    import time as _t

    now = _t.monotonic()
    if _last_reveal["path"] == path and now - _last_reveal["at"] < 1.0:
        return
    _last_reveal.update(path=path, at=now)
    reveal(path)


def open_file(path):
    try:
        os.startfile(path)  # type: ignore[attr-defined]
    except Exception as exc:  # noqa: BLE001
        messagebox.showerror(tr("Errore"), tr("Impossibile aprire il file:\n{exc}", exc=exc))


# ======================================================================
class OcrModelPicker(ctk.CTkFrame):
    """Modello OCR (alfabeto) condiviso tra Importa, Elaborazione e Impostazioni. La scelta viene salvata
    in config.json e ritrovata alla riapertura; la prima volta è il modello latino multilingue."""

    def __init__(self, master, app: "App", var: tk.StringVar | None = None):
        super().__init__(master, fg_color="transparent")
        self.var = var or app.ocr_var
        ctk.CTkLabel(self, text=tr("Modello OCR:")).pack(side="left", padx=(0, 8))
        self.by_name = {tr(ocr.AUTO_NAME): ocr.AUTO, **{tr(m.name): k for k, m in ocr.MODELS.items()}}
        self.menu = ctk.CTkOptionMenu(self, values=list(self.by_name), width=460,
                                      command=lambda name: self.var.set(self.by_name[name]))
        self.menu.pack(side="left")
        self._trace = self.var.trace_add("write", lambda *_: self.update_label())
        self.update_label()

    def destroy(self):
        # la variabile sopravvive alla ricostruzione dell'interfaccia (cambio lingua): niente richiami orfani
        try:
            self.var.trace_remove("write", self._trace)
        except tk.TclError:
            pass
        super().destroy()

    def update_label(self):
        self.menu.set(tr(ocr.model_name(self.var.get())))


# ======================================================================
def make_snippet(text: str, groups: list[list], width: int = 220) -> str:
    text = unicodedata.normalize("NFC", text)
    first = first_hit(text, groups)
    if first is None:
        return text[:width]
    start = max(0, first - width // 3)
    return ("…" if start else "") + text[start:start + width] + "…"


def text_blocks(text: str, size: int = 100_000):
    """(posizione, pezzo) del testo, tagliato tra una parola e l'altra: una regex su un testo lunghissimo tiene
    fermo tutto il programma, finestra compresa, finché non ha finito; a pezzi no."""
    pos = 0
    while pos < len(text):
        end = pos + size
        if end < len(text):
            cut = max(text.rfind("\n", pos, end), text.rfind(" ", pos, end))
            end = cut + 1 if cut > pos else end
        yield pos, text[pos:end]
        pos = end


def first_hit(text: str, groups: list[list]) -> int | None:
    """Posizione della prima occorrenza: ci si ferma al primo pezzo di testo che ne contiene una."""
    pats = [p for terms in groups for p in preview.term_patterns(terms)]
    if not pats:
        return None
    for pos, block in text_blocks(text):
        spans = preview.find_spans(block, pats)
        if spans:
            return pos + min(a for a, _b in spans)
    return None


SHOW_LIMIT = 300_000     # caratteri mostrati nel riquadro del testo (fogli e CSV enormi: milioni)


def text_window(content: str, groups: list[list], first: int | None = None, limit: int = SHOW_LIMIT) -> str:
    """Testo lunghissimo (es. un CSV o un foglio da 50.000 righe): se ne mostra una parte, a partire dalla prima
    occorrenza. Tutto intero terrebbe ferma la finestra per molti secondi (colorare e disegnare)."""
    if len(content) <= limit:
        return content
    if first is None:
        first = first_hit(content, groups) or 0
    start = max(0, min(first, len(content) - 1) - 2000)
    nl = content.rfind("\n", 0, start)
    if nl >= 0 and start - nl < 5000:
        start = nl + 1              # si parte dall'inizio di una riga
    return content[start:start + limit]


def _prepare_row(r: dict, groups: list) -> None:
    """Lavoro sul testo di un risultato, fatto nel thread della ricerca: nella finestra la terrebbe ferma.
    I testi enormi non restano in memoria (500 risultati da 1 MB): si rileggono quando servono (row_text)."""
    text = r["content"]
    r["row_snippet"] = make_snippet(text, groups, 160)
    if r["source"] == "text" and len(text) > SHOW_LIMIT:
        r["first"] = first_hit(text, groups)
        r["long_snippet"] = make_snippet(text, groups, 300)
        r["content"] = None


def row_text(db, r: dict) -> str:
    """Testo di un risultato della ricerca, riletto dal database se è enorme (vedi _prepare_row)."""
    if r["content"] is not None:
        return r["content"]
    pages = db.get_document_text(r["sha256"], r["page_no"])
    return pages[0]["content"] if pages else ""


def count_hits(text: str, pats: list, stop_at: int) -> int:
    """Occorrenze dei pattern nel testo (come preview.find_spans), fermandosi a stop_at: per sapere se sono
    "troppe" non serve trovarle tutte (un foglio pieno di codici fiscali ne ha migliaia)."""
    n = 0
    for _pos, block in text_blocks(text):
        folded = None
        for p in pats:
            if isinstance(p, preview.RawRegex):
                found = (m for m in p.rx.finditer(block) if m.end() > m.start())
            else:
                if folded is None:
                    folded = preview.fold(block)
                found = p.finditer(folded)
            for _m in found:
                n += 1
                if n >= stop_at:
                    return n
    return n


class PreviewPanel(ctk.CTkFrame):
    """Anteprima del documento originale: termini evidenziati con il colore della riga di ricerca,
    zoom con la rotellina (centrato sul puntatore) e spostamento trascinando con il tasto sinistro."""

    MIN_ZOOM, MAX_ZOOM = 0.2, 8.0
    MANY_HITS = 100     # oltre queste occorrenze nel documento l'anteprima non si carica da sola

    def __init__(self, master, app: "App", notes: "AnnotationBar | None" = None, on_detach=None,
                 detached: bool = False):
        """notes: importance and notes kept outside the panel (default: a block inside it).
        on_detach: button that moves the panel to its own window, or back (detached)."""
        super().__init__(master, corner_radius=8)
        self.app = app
        self.kind: str | None = None       # pdf | image | text
        self._office_wait = False          # Office is still making the PDF (the text may be shown meanwhile)
        self.path = None
        self.page = 0
        self.count = 0
        self.zoom = 1.0                    # 1.0 = adatta alla larghezza
        self.groups: list[list[str]] = []
        self.token = 0                     # scarta le conversioni arrivate in ritardo
        self.original = None
        self.title = ""
        self._photo = None
        self._img_box = (0, 0, 1, 1)       # x, y, larghezza, altezza dell'immagine sul canvas
        self._resize_job = None
        self._wheel_job = None
        self._anchor = None
        self._drawing = False              # una pagina è in preparazione nell'altro thread
        self._draw_reset = False           # ... e va mostrata dall'inizio
        self._focus_next = None            # ... e poi va portata in vista questa occorrenza
        self.box_page = None               # pagina dei riquadri OCR quando si mostra un'immagine incollata
        self._temp_files: list[Path] = []  # anteprime temporanee di questo pannello (cancellate dopo)
        self._pending = None               # (riga, gruppi) del documento con troppe occorrenze, non caricato

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=8, pady=(8, 4))
        if on_detach is not None:
            detach_button(bar, on_detach, detached).pack(side="right", padx=(6, 0))
        self.btn_prev = ctk.CTkButton(bar, text="◀", width=34, command=lambda: self.goto(self.page - 1))
        self.btn_prev.pack(side="left")
        self.lbl_page = ctk.CTkLabel(bar, text="", width=100)
        self.lbl_page.pack(side="left", padx=4)
        self.btn_next = ctk.CTkButton(bar, text="▶", width=34, command=lambda: self.goto(self.page + 1))
        self.btn_next.pack(side="left")
        ctk.CTkButton(bar, text="−", width=34, command=lambda: self.zoom_at(1 / 1.25)).pack(side="left", padx=(14, 2))
        ctk.CTkButton(bar, text=tr("Adatta"), width=64, command=self.fit).pack(side="left", padx=2)
        ctk.CTkButton(bar, text="+", width=34, command=lambda: self.zoom_at(1.25)).pack(side="left", padx=2)
        self.lbl_zoom = ctk.CTkLabel(bar, text="", width=50)
        self.lbl_zoom.pack(side="left", padx=4)
        self.info = InfoText(self)
        self.info.configure(text=tr("Seleziona un risultato per vedere l'anteprima. "
                                 "Rotellina: scorre.  +/−: zoom.  Tasto sinistro + trascina: sposta."))
        self.info.pack(fill="x", padx=10)

        occ_bar = ctk.CTkFrame(self, fg_color="transparent")
        occ_bar.pack(fill="x", padx=8, pady=(4, 0))
        # packed first: when the panel is narrow the occurrence label shrinks, not this button
        ctk.CTkButton(occ_bar, text=tr("Apri originale"), width=110, command=self.open_original).pack(side="right")
        # ◀ Occorrenze ▶ and then the count: its width changes at every step, the arrows must stay put
        self.btn_occ_prev = ctk.CTkButton(occ_bar, text="◀", width=34, command=lambda: self.step_occ(-1))
        self.btn_occ_prev.pack(side="left")
        ctk.CTkLabel(occ_bar, text=tr("Occorrenze")).pack(side="left", padx=6)
        self.lbl_occ = ctk.CTkLabel(occ_bar, text="", width=20, anchor="w")
        self._occ_text = ""
        tk.Misc.bind(occ_bar, "<Configure>", lambda e: self._fit_occ(e.width), add="+")
        self.btn_occ_next = ctk.CTkButton(occ_bar, text="▶", width=34, command=lambda: self.step_occ(1))
        self.btn_occ_next.pack(side="left")
        self.lbl_occ.pack(side="left", padx=6)                 # last: it never pushes a button out
        if notes is None:
            self.notes = AnnotationBar(self, app)
            self.notes.pack(fill="x", padx=8, pady=(6, 0))
        else:
            self.notes = notes
            self._one_row = None

            def flow(e):
                one = e.width / (theme.scaling(self) or 1.0) >= 800
                if one == self._one_row:
                    return
                self._one_row = one
                if one:
                    occ_bar.pack(in_=bar, side="left", fill="x", expand=True, padx=(10, 0), pady=0)
                else:
                    occ_bar.pack(in_=self, side="top", fill="x", expand=False, padx=8, pady=(4, 0), after=self.info)

            tk.Misc.bind(self, "<Configure>", flow, add="+")
            tk.Misc.bind(self, "<Configure>", lambda e: self.info._fit(), add="+")
        self.occ: list[tuple[int, int, tuple]] = []   # (pagina 0-based, gruppo, riquadro 0..1)
        self.occ_i = -1
        self.on_occurrence = None                     # callback(pagina 1-based, indice nella pagina)
        self.on_step = None                           # callback(±1) -> (i, n): moves in the extracted text
        self.raw_n = 0                                # occurrences in the extracted text beside the preview
        self._use_raw = False                         # nothing to browse here: the arrows move in that text
        self._text_occ: list[tuple[int, int, int]] = []   # text preview: (page, piece, how many)
        self._text_n, self._text_i, self._text_done = 0, -1, True
        self._occ_state()

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=8, pady=8)
        body.grid_rowconfigure(0, weight=1)
        body.grid_columnconfigure(0, weight=1)
        self.canvas = tk.Canvas(body, bg=theme.INPUT, highlightthickness=0, cursor="fleur",
                                yscrollincrement=40, xscrollincrement=40)
        ys = ttk.Scrollbar(body, orient="vertical", command=self.canvas.yview)
        xs = ttk.Scrollbar(body, orient="horizontal", command=self.canvas.xview)
        self.canvas.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.canvas.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        self.text = ctk.CTkTextbox(body, wrap="word")
        # documento con troppe occorrenze: al posto dell'anteprima un avviso e il file originale a un clic
        self.many = ctk.CTkFrame(body, fg_color="transparent")
        self.lbl_many = ctk.CTkLabel(self.many, text="", justify="center", wraplength=380)
        self.lbl_many.pack(pady=(4, 6), padx=8, fill="x")
        theme.autowrap(self.lbl_many, 620)
        mbtns = ctk.CTkFrame(self.many, fg_color="transparent")
        mbtns.pack()
        ctk.CTkButton(mbtns, text=tr("Apri file originale"), command=self.open_original).pack(side="left", padx=4)
        ctk.CTkButton(mbtns, text=tr("Mostra comunque l'anteprima"), fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER, command=self._show_anyway).pack(side="left", padx=4)
        self.canvas.bind("<Configure>", self._on_resize)
        self.canvas.bind("<MouseWheel>", self._on_wheel)
        self.canvas.bind("<ButtonPress-1>", lambda e=None: e and self.canvas.scan_mark(e.x, e.y))
        self.canvas.bind("<B1-Motion>", lambda e=None: e and self.canvas.scan_dragto(e.x, e.y, gain=1))
        self._update_nav()

    def destroy(self):
        self.token += 1          # loads and counts still running in the background must not touch this panel
        super().destroy()

    def adopt(self, old: "PreviewPanel", row: dict | None):
        """Takes over what another panel is showing (pane moved to another window): same document, page,
        zoom and occurrence, without loading it again."""
        self._temp_files, old._temp_files = old._temp_files, []
        self.raw_n = old.raw_n
        if old.kind is None or old._office_wait:     # nothing shown, or still loading
            if row is not None:
                self.show(row, old.groups)
            return
        for k in ("path", "page", "count", "zoom", "groups", "original", "title", "box_page", "occ", "occ_i",
                  "_pending", "sha256", "doc_type", "_text_page", "_given_text", "_use_raw"):
            if hasattr(old, k):
                setattr(self, k, getattr(old, k))
        self._set_kind(old.kind)
        self.info.configure(text=old.info.cget("text"))
        self._highlight_name()
        self._occ_state(old._occ_text)
        if self.kind == "text":
            self._show_text(old._text_i)
        elif not self.occ:
            self._collect_occurrences(self.token, self.kind, self.path)     # were still being looked for
        elif 0 <= self.occ_i < len(self.occ):
            # the page is drawn when the canvas gets its size (see _on_resize): then bring it into view
            self.after(500, lambda t=self.token: t == self.token and self.focus_occ(self.occ_i))

    # ------------------------------------------------------------ carica
    def show(self, row: dict, groups: list[list[str]]):
        """Con una ricerca prima si contano le occorrenze del documento (in background, fermandosi a
        MANY_HITS + 1): se sono di più l'anteprima non si carica da sola, si avvisa e si propone l'originale.
        Es. un foglio Excel pieno di codici fiscali cercati con una regex: migliaia di evidenziazioni
        rallentavano molto l'anteprima."""
        if (not groups or row.get("source") in ("archive", "db")
                or preview.preview_source(self.app.cfg, Path(row["path"]), row["doc_type"], row["sha256"])[0] == "text"):
            # nessun termine da evidenziare, oppure un testo: si carica a pezzi, le occorrenze non pesano
            self._show_now(row, groups)
            return
        self.token += 1
        token = self.token
        self._pending = (row, groups)
        self.groups = groups
        self._no_occ()
        self.original = Path(row["path"])
        self.title = row["original_name"]
        self.notes.load(row.get("id"))
        self._drop_temp(row)
        self._set_kind(None)
        self.info.configure(text=self._title_text())
        self._highlight_name()
        self._occ_state(tr("Conteggio delle occorrenze..."))
        limit = self.MANY_HITS
        if row.get("matches") is not None and (row.get("score") or 0) > limit:
            self._many_hits(token)          # regex: le occorrenze della pagina/foglio sono già contate
            return
        pats = [p for terms in groups for p in preview.term_patterns(terms)]
        sha, db = row["sha256"], self.app.db

        def work():
            n = 0
            try:
                for p in db.get_document_text(sha):
                    if token != self.token:
                        return          # nel frattempo è stato scelto un altro risultato
                    n += count_hits(p["content"], pats, limit + 1 - n)
                    if n > limit:
                        break
            except Exception:  # noqa: BLE001
                pass            # conteggio non riuscito: si mostra l'anteprima come sempre
            finally:
                db.close()
            self.app.events.put((self._counted, (token, n > limit)))

        threading.Thread(target=work, daemon=True).start()

    def _counted(self, token, many: bool):
        if token != self.token:
            return
        if many:
            self._many_hits(token)
        else:
            self._show_now(*self._pending, load_notes=False)

    def _many_hits(self, token):
        if token != self.token:
            return
        self._set_kind(None)
        self.canvas.grid_remove()
        self.lbl_many.configure(text=tr("Questo documento contiene più di {n} occorrenze: per non rallentare il "
                                        "programma l'anteprima non viene caricata automaticamente.",
                                        n=self.MANY_HITS))
        self.many.grid(row=0, column=0, sticky="nsew")
        self._use_raw = True
        self._occ_state(tr("Più di {n} occorrenze", n=self.MANY_HITS))

    def _show_anyway(self):
        if self._pending:
            self._show_now(*self._pending, load_notes=False)

    def _drop_temp(self, row: dict):
        """Cancella i file temporanei del documento mostrato prima (PDF convertito, immagine estratta)."""
        tag = f"p{id(self) % 100000}_"
        keep_prefix = f"{tag}{row['sha256'][:16]}"
        old = [p for p in self._temp_files if not p.name.startswith(keep_prefix)]
        preview.delete_temp(old)
        self._temp_files = [p for p in self._temp_files if p not in old]

    def _show_now(self, row: dict, groups: list[list[str]], load_notes: bool = True):
        self.token += 1
        token = self.token
        self._office_wait = False
        self.groups = groups
        self.zoom = 1.0
        self._no_occ()
        self._occ_state(tr("Ricerca delle occorrenze..."))
        self.original = Path(row["path"])
        self.title = row["original_name"]
        if load_notes:      # già caricate da show(): ricaricarle cancellerebbe una nota che si sta scrivendo
            self.notes.load(row.get("id"))
        # i file temporanei del documento mostrato prima (PDF convertito, immagine estratta) si cancellano
        tag = f"p{id(self) % 100000}_"
        self._drop_temp(row)
        self.sha256 = row["sha256"]
        kind, path = preview.preview_source(self.app.cfg, self.original, row["doc_type"], row["sha256"], tag)
        if kind == "office":
            self._temp_files.append(path)
        # pagina del risultato (diapositiva, oppure foglio: viene convertito in pagina al caricamento)
        page = (row["page_no"] or 1) - 1
        self._text_page = row.get("page_no")
        self.doc_type = row["doc_type"]
        # testo trovato in un'immagine incollata nel documento: si mostra quell'immagine, con le parole
        # evidenziate dai riquadri OCR salvati per quella "pagina"
        self.box_page = None
        self._given_text = None
        meta_hit = row.get("source") == "meta"
        if meta_hit and kind == "text":
            sha = row["sha256"]
            self._set_kind(None)

            def ready(res):
                if token != self.token:
                    return
                has_text, meta = res
                if has_text:
                    self._open_source(token, row, kind, path, page, meta_hit, tag)
                else:
                    self._given_text = meta or row["content"]
                    self._loaded(token, "text", self.original, 0, None)

            self.app.work.read(f"meta{id(self)}", lambda db: (bool(db.get_document_text(sha, cap=0)), db.meta_text(sha)),
                               ready, owner=self)
            return
        if row.get("source") in ("archive", "db"):
            # risultato da una tabella dedicata senza un'anteprima del documento: si mostra quel testo
            # (file nell'archivio, tabella del database, metadati di un file senza testo)
            self._given_text = row["content"]
            self._loaded(token, "text", self.original, 0, None)
            return
        self._open_source(token, row, kind, path, page, meta_hit, tag)

    def _open_source(self, token, row, kind, path, page, meta_hit, tag):
        if meta_hit:
            # trovato nei metadati: l'anteprima mostra il documento dalla prima pagina; i metadati sono nel testo
            page = 0
        embedded = None if meta_hit else preview.embedded_image(self.original, row["doc_type"], row.get("label"),
                                                                row["sha256"], tag)
        if embedded is not None:
            self._temp_files.append(embedded)
            self.box_page = row["page_no"]
            self._loaded(token, "image", embedded, 0, None)
            return
        if kind == "sheet":
            self._set_kind(None)
            self.info.configure(text=tr("Lettura del foglio..."))
            src, doc_type = path, row["doc_type"]

            def read_sheet():
                try:
                    preview.load_sheets(src, doc_type)  # lettura lenta fuori dalla GUI, poi resta in cache
                    self.app.events.put((self._loaded, (token, "sheet", src, page, None)))
                except Exception as exc:  # noqa: BLE001
                    self.app.events.put((self._loaded, (token, "text", src, 0, exc)))

            threading.Thread(target=read_sheet, daemon=True).start()
            return
        if kind == "office" and not path.is_file():
            self._set_kind(None)
            self.info.configure(text=tr("Preparazione dell'anteprima con Office..."))
            self._office_wait = True
            doc_type, src = row["doc_type"], self.original

            def work():
                try:
                    out = preview.convert_to_pdf(src, doc_type, path, lambda: path in self._temp_files)
                    if token != self.token:
                        # another document is shown now: the PDF is no longer needed (unless this one was chosen again)
                        if path not in self._temp_files:
                            preview.delete_temp([out])
                        return
                    self.app.events.put((self._loaded, (token, "pdf", out, page, None)))
                except Exception as exc:  # noqa: BLE001
                    self.app.events.put((self._loaded, (token, "text", src, 0, exc)))

            threading.Thread(target=work, daemon=True).start()
            # Office can take a minute (Word lays pages out for the default printer, and waits for it when it
            # does not answer): meanwhile the extracted text is shown, never an empty pane
            self.after(1500, self._text_meanwhile, token, src)
            self.after(40000, self._office_late, token)
            return
        self._loaded(token, "pdf" if kind == "office" else kind, path, page, None)

    def _text_meanwhile(self, token, src):
        if token != self.token or not self._office_wait:
            return
        self._loaded(token, "text", src, 0, None)
        self._office_wait = True            # the PDF takes its place when it is ready
        self.info.configure(text=self._title_text() + "\n" + tr("Preparazione dell'anteprima con Office..."))
        self._highlight_name()

    def _office_late(self, token):
        if token == self.token and self._office_wait:
            self.info.configure(text=tr("Anteprima grafica non disponibile ({exc}). Testo estratto:",
                                        exc=tr("Office non ha risposto entro 40 secondi")))

    def _loaded(self, token, kind, path, page, exc):
        if token != self.token:
            return
        self._office_wait = False
        self.path = path
        self.page = page
        try:
            if kind == "pdf":
                self.count = preview.pdf_page_count(path)
            elif kind == "image":
                self.count = preview.image_frame_count(path)
            elif kind == "sheet":
                self.count = len(preview.sheet_pages(path, self.doc_type))
                self.page = page = preview.sheet_first_page(path, self.doc_type, page)
            else:
                self.count = 1
        except Exception as e:  # noqa: BLE001
            kind, exc = "text", e
        self._set_kind(kind)
        if exc:
            self.info.configure(text=tr("Anteprima grafica non disponibile ({exc}). Testo estratto:", exc=exc))
        else:
            self.info.configure(text=self._title_text())
            self._highlight_name()
        if kind == "text":
            self._occ_state("")
            self._show_text()
        else:
            self.render(reset_view=True)
            self._collect_occurrences(token, kind, path)

    def _highlight_name(self):
        """Colora nel nome originale le parti che corrispondono alla ricerca (colore della riga)."""
        if not self.groups:
            return
        text = self.info.cget("text")
        label = tr("Nome file:") + " "
        start = text.find(label)
        start = start + len(label) if start >= 0 else 0
        name = text[start:].split("\n")[0]
        # nei nomi file "_" separa le parole (stessa regola di "Cerca nel nome del file")
        spaced = name.replace("_", " ")
        for gi, terms in enumerate(self.groups):
            for a, b in preview.find_hits(spaced, terms):
                self.info.mark(start + a, start + b, preview.color(gi), f"hit{gi}")

    def _title_text(self) -> str:
        """Nome del file e, sotto, la cartella dove si trova."""
        if not self.original:
            return shorten(self.title)
        return f"{tr('Nome file:')} {shorten(self.title, 90)}\n{shorten(str(self.original.parent), 110)}"

    def clear(self):
        """Svuota l'anteprima (es. dopo aver eliminato il documento mostrato)."""
        self.token += 1
        self._no_occ()
        self.path = self.original = None
        self.notes.load(None)
        preview.delete_temp(self._temp_files)
        self._temp_files = []
        self._set_kind(None)
        self.info.configure(text="")
        self._occ_state("")

    def _set_kind(self, kind):
        self.kind = kind
        self._close_stream()
        self._drop_render()
        self.many.grid_remove()
        if kind == "text":
            self.canvas.grid_remove()
            self.text.grid(row=0, column=0, sticky="nsew")
        else:
            self.text.grid_remove()
            self.canvas.grid(row=0, column=0, sticky="nsew")
            self.canvas.delete("all")
        self._update_nav()

    def _show_text(self, at: int = -1):
        """Testo a pezzi (vedi textstream): subito il punto del risultato, il resto mentre si scorre.
        at: occurrence to go back to (pane moved to another window)."""
        self._close_stream()
        given, sha, db = getattr(self, "_given_text", None), self.sha256, self.app.db

        def fetch(page_no, step):
            if given is not None:
                return (1, given) if step == 0 else None
            try:
                return db.text_page(sha, page_no, step)
            finally:
                db.close()                # solo la connessione del thread che legge

        self.stream = textstream.TextStream(self.text, fetch, self.app.call_in_gui, getattr(self, "_text_page", 1) or 1,
                                            self.groups, first_hit, tr("(nessun testo)"))
        self._text_occ, self._text_n, self._text_i, self._text_done = [], 0, -1, True
        if not self.groups:
            return
        self._text_done = False
        self._occ_state(tr("Ricerca delle occorrenze..."))
        stream, groups, events = self.stream, self.groups, self.app.events

        def pages():
            if given is not None:
                yield 1, given
                return
            got = db.text_page(sha, 0, 0)
            while got is not None:
                yield got
                got = db.text_page(sha, got[0], 1)

        def report(found, done):
            events.put((self._text_ready, (stream, found, done, at)))

        def work():
            while stream.first is None and not stream.closed:
                time.sleep(0.02)            # first the text, then the count: they would slow each other down
            try:
                textstream.scan(pages(), groups, lambda: stream.closed, report)
            except Exception:  # noqa: BLE001  database closed or file removed meanwhile: what was found stays
                report(None, True)
            finally:
                db.close()

        threading.Thread(target=work, daemon=True, name="text-scan").start()

    def _text_ready(self, stream, found, done: bool, at: int):
        """Occurrences of the text preview counted so far (found=None: the count stopped, keep those)."""
        if stream is not self.stream or stream.closed or self._text_done:
            return
        if stream.first is None:            # counted before the text got into the box
            self.after(50, self._text_ready, stream, found, done, at)
            return
        if found is not None:
            self._text_occ, self._text_n = found, sum(n for _p, _i, n in found)
        self._text_done = done
        if self._text_i < 0:
            if at >= 0:
                if at < self._text_n:
                    self._focus_text(at)
            else:
                # the first one of the piece shown, or after it: only marked, the text does not move
                i = 0
                for page, piece, n in self._text_occ:
                    if (page, piece) >= stream.first:
                        self._focus_text(i, scroll=False)
                        break
                    i += n
        if self._text_i < 0 and done and self._text_n:
            self._focus_text(0, scroll=False)
        self._text_state()

    def _text_state(self):
        if self._text_i >= 0:
            more = "" if self._text_done else "+"
            self._occ_state(f"{self._text_i + 1} / {self._text_n}{more}")
        elif self._text_done:
            self._use_raw = True
            self._occ_state(tr("Nessuna occorrenza visibile"))

    def _focus_text(self, i: int, scroll: bool = True):
        """Text preview: goes to occurrence i of the document; the extracted text beside follows it."""
        self._text_i, left, page_k, last = i, i, 0, None
        for page, piece, n in self._text_occ:
            if page != last:
                page_k, last = 0, page
            if left < n:
                break
            left -= n
            page_k += n
        else:
            return
        self.stream.goto(page, piece, left, scroll)
        self._text_state()
        if self.on_occurrence:
            raw_page = page if self._given_text is None else (self._text_page or 1)
            self.on_occurrence(raw_page, page_k + left)

    def _close_stream(self):
        stream, self.stream = getattr(self, "stream", None), None
        if stream is not None:
            stream.close()

    # ------------------------------------------------------------ render
    def render(self, reset_view: bool = False):
        if self.kind not in ("pdf", "image", "sheet") or not self.path:
            return
        width = max(50, int((self.canvas.winfo_width() - 20) * self.zoom))
        kind, path, page, groups, doc_type, sha = (self.kind, self.path, self.page, self.groups, self.doc_type,
                                                   self.sha256)
        # riquadri OCR salvati per questa pagina (solo pagine scansionate e immagini)
        box_no = (self.box_page or page + 1) if kind != "sheet" and (path == self.original or self.box_page) else None

        def draw(db):
            if kind == "sheet":
                return preview.render_sheet(path, doc_type, page, width, groups), 0
            boxes = db.get_ocr_boxes(sha, box_no) if box_no else []
            if kind == "pdf":
                return preview.render_pdf_page(path, page, width, groups, boxes)
            return preview.render_image(path, page, width, groups, boxes)

        # pagina letta e disegnata in un altro thread: _rendered la mette nella finestra
        if self.app.work is not None and self.app.work.read(f"page{id(self)}", draw, self._rendered, owner=self,
                                                            error=self._render_failed):
            self._drawing = True
            self._draw_reset = self._draw_reset or reset_view

    def _drop_render(self):
        """La pagina in preparazione non serve più (altro documento)."""
        if self._drawing:
            self.app.work.cancel(f"page{id(self)}")
        self._drawing = self._draw_reset = False
        self._focus_next = None

    def _render_failed(self, exc):
        self._drawing = self._draw_reset = False
        self.info.configure(text=tr("Errore anteprima: {exc}", exc=exc))
        self._focus_waiting()

    def _focus_waiting(self):
        i, self._focus_next = self._focus_next, None
        if i is not None and i < len(self.occ):
            self.focus_occ(i)

    def _rendered(self, res):
        img, n = res
        reset_view, self._drawing, self._draw_reset = self._draw_reset, False, False
        extra = "  " + tr("({n} evid.)", n=n) if n else ""
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        from PIL import ImageTk

        self._photo = ImageTk.PhotoImage(img)
        self.canvas.delete("all")
        x = max(10, (cw - img.width) // 2)
        y = 10 if img.height + 20 > ch else (ch - img.height) // 2
        self.canvas.create_image(x, y, image=self._photo, anchor="nw")
        sw, sh = max(cw, img.width + 20), max(ch, img.height + 20)
        self.canvas.configure(scrollregion=(0, 0, sw, sh))
        self._img_box = (x, y, img.width, img.height)
        if reset_view:
            self.canvas.xview_moveto(0)
            self.canvas.yview_moveto(0)
        elif self._anchor:
            # mantiene sotto il puntatore lo stesso punto del documento
            fx, fy, px, py = self._anchor
            nx, ny = x + fx * img.width, y + fy * img.height
            self.canvas.xview_moveto(max(0.0, (nx - px) / sw))
            self.canvas.yview_moveto(max(0.0, (ny - py) / sh))
        self._anchor = None
        self.lbl_zoom.configure(text=f"{int(self.zoom * 100)}%")
        self._update_nav(extra)
        self._draw_current()
        self._focus_waiting()

    # -------------------------------------------------------- occorrenze
    def _collect_occurrences(self, token, kind, path):
        """Trova in background tutte le occorrenze del documento (tutte le pagine/fogli)."""
        groups, sha, count, doc_type = self.groups, self.sha256, self.count, self.doc_type
        use_ocr = path == self.original
        box_page = getattr(self, "box_page", None)
        db = self.app.db

        def work():
            occ = []
            try:
                if kind == "pdf":
                    import pymupdf

                    with pymupdf.open(path) as doc:
                        for i, page in enumerate(doc):
                            boxes = db.get_ocr_boxes(sha, i + 1) if use_ocr else []
                            marks = preview.pdf_page_marks(page, groups, boxes)
                            occ += [(i, gi, b) for gi, b in preview.reading_order(marks)]
                elif kind == "image":
                    for i in range(count):
                        marks = preview.ocr_marks(db.get_ocr_boxes(sha, box_page or i + 1), groups)
                        occ += [(i, gi, b) for gi, b in preview.reading_order(marks)]
                elif kind == "sheet":
                    for i in range(count):
                        if token != self.token:
                            break     # nel frattempo è stato scelto un altro risultato: lavoro inutile
                        time.sleep(0.003)   # fogli con centinaia di pagine: si lascia respirare la finestra
                        if not preview.sheet_page_has_hits(path, doc_type, i, groups):
                            continue  # si disegnano solo le pagine del foglio con risultati
                        marks = preview.sheet_marks(path, doc_type, i, groups)
                        occ += [(i, gi, b) for gi, b in preview.reading_order(marks)]
            except Exception:  # noqa: BLE001
                pass
            finally:
                db.close()
            self.app.events.put((self._occ_ready, (token, occ)))

        threading.Thread(target=work, daemon=True).start()

    def _occ_ready(self, token, occ):
        if token != self.token:
            return
        self.occ = occ
        if not occ:
            self.occ_i = -1
            self._use_raw = bool(self.groups)       # e.g. a phrase split over two lines of the PDF
            self._occ_state(tr("Nessuna occorrenza visibile") if self.groups else "")
            return
        # si parte dalla prima occorrenza della pagina del risultato scelto (o della successiva)
        first = next((i for i, o in enumerate(occ) if o[0] >= self.page), 0)
        self.focus_occ(first)

    def _no_occ(self):
        """Another document: nothing found yet."""
        self.occ, self.occ_i = [], -1
        self._text_occ, self._text_n, self._text_i, self._text_done = [], 0, -1, True
        self._use_raw = False

    def step_occ(self, delta):
        if self.kind == "text" and self._text_n:
            self._focus_text((self._text_i + delta) % self._text_n)
        elif self.occ:
            self.focus_occ((self.occ_i + delta) % len(self.occ))
        elif self._use_raw and self.raw_n and self.on_step:
            i, n = self.on_step(delta)
            self._occ_state(f"{i + 1} / {n}   ({tr('Testo estratto')})")

    def raw_ready(self, n: int):
        """The extracted text beside the preview has changed: n occurrences in it."""
        self.raw_n = n
        self._occ_state()

    def focus_occ(self, i):
        """Porta in vista l'occorrenza i: cambia pagina se serve e la centra."""
        self.occ_i = i
        page, gi, (x0, y0, x1, y1) = self.occ[i]
        if page != self.page:
            self.page = page
            self.render(reset_view=True)
        if self._drawing:
            self._focus_next = i            # la pagina sta arrivando: ci si va appena è disegnata
            return
        x, y, w, h = self._img_box
        cw, ch = self.canvas.winfo_width(), self.canvas.winfo_height()
        region = self.canvas.cget("scrollregion").split()
        sw, sh = (float(region[2]), float(region[3])) if len(region) == 4 else (cw, ch)
        cx, cy = x + (x0 + x1) / 2 * w, y + (y0 + y1) / 2 * h
        self.canvas.xview_moveto(max(0.0, (cx - cw / 2) / sw))
        self.canvas.yview_moveto(max(0.0, (cy - ch / 2) / sh))
        self._draw_current()
        if self.kind == "sheet":
            # il testo raw è per foglio intero, le pagine dell'anteprima sono blocchi di righe
            sp = preview.sheet_pages(self.path, self.doc_type)
            sheet = sp[page][0]
            same = [o for o in self.occ if sp[o[0]][0] == sheet]
            raw_page = sheet + 1
            where = preview.sheet_page_label(self.path, self.doc_type, page)
        else:
            same = [o for o in self.occ if o[0] == page]
            # immagine incollata nel documento (testo letto con l'OCR): il suo testo è la "pagina" box_page,
            # non la diapositiva 1; altrimenti il riquadro del testo saltava al testo della diapositiva
            raw_page = self.box_page or page + 1
            where = tr("pag. {n}", n=page + 1)
        if self.kind == "pdf" and not self.box_page and self.doc_type in preview.WORD_TYPES:
            same, raw_page = self.occ, 1    # the text of a Word document is one page, its PDF has many
        self._occ_state(f"{i + 1} / {len(self.occ)}   ({where})")
        if self.on_occurrence:
            self.on_occurrence(raw_page, same.index(self.occ[i]))

    def _draw_current(self):
        self.canvas.delete("cur")
        if not (0 <= self.occ_i < len(self.occ)):
            return
        page, gi, (x0, y0, x1, y1) = self.occ[self.occ_i]
        if page != self.page:
            return
        x, y, w, h = self._img_box
        m = theme.px(self.canvas, 5)               # canvas units are physical pixels
        round_rect(self.canvas, x + x0 * w - m, y + y0 * h - m, x + x1 * w + m, y + y1 * h + m,
                   theme.px(self.canvas, 8), outline="#e8195a", width=theme.px(self.canvas, 3), fill="", tags="cur")

    def _fit_occ(self, width: int):
        """Occurrence text in the room left by the buttons: without the page (shown above) or shortened."""
        s = theme.scaling(self) or 1.0
        free = width - sum(w.winfo_reqwidth() for w in self.lbl_occ.master.winfo_children() if w is not self.lbl_occ)
        free = free / s - 36                           # gaps; logical pixels, like the font
        text, font = self._occ_text, self.lbl_occ.cget("font")
        if width > 1 and font.measure(text) > free:
            text = text.split("   (")[0]
            while len(text) > 3 and font.measure(text) > free:
                text = text[:-2].rstrip() + "…"
        if text != self.lbl_occ.cget("text"):
            self.lbl_occ.configure(text=text)

    def _occ_state(self, text=None):
        if text is not None:
            self._occ_text = text
            self._fit_occ(self.lbl_occ.master.winfo_width())
        n = self._text_n if self.kind == "text" else len(self.occ)
        state = "normal" if n > 1 or (self._use_raw and self.raw_n and self.on_step) else "disabled"
        self.btn_occ_prev.configure(state=state)
        self.btn_occ_next.configure(state=state)

    def _on_resize(self, _e):
        if self._resize_job:
            self.after_cancel(self._resize_job)
        self._resize_job = self.after(150, self.render)

    def _on_wheel(self, e):
        """Rotellina: scorre il documento (Maiusc + rotellina: in orizzontale). Lo zoom è sui pulsanti."""
        if self.kind not in ("pdf", "image", "sheet"):
            return
        step = -3 if e.delta > 0 else 3
        if e.state & 0x0001:  # Maiusc
            self.canvas.xview_scroll(step, "units")
        else:
            self.canvas.yview_scroll(step, "units")

    def zoom_at(self, factor, px=None, py=None):
        if self.kind not in ("pdf", "image", "sheet"):
            return
        if px is None:
            px, py = self.canvas.winfo_width() // 2, self.canvas.winfo_height() // 2
        new = max(self.MIN_ZOOM, min(self.MAX_ZOOM, self.zoom * factor))
        if new == self.zoom:
            return
        if self._anchor is None:
            x, y, w, h = self._img_box
            cx, cy = self.canvas.canvasx(px), self.canvas.canvasy(py)
            self._anchor = ((cx - x) / w, (cy - y) / h, px, py)
        self.zoom = new
        if self._drawing:
            self.app.work.cancel(f"page{id(self)}")     # tra poco si ridisegna con lo zoom nuovo
        self.lbl_zoom.configure(text=f"{int(self.zoom * 100)}%")
        # con la rotellina arrivano molti eventi: si renderizza una volta sola alla fine
        if self._wheel_job:
            self.after_cancel(self._wheel_job)
        self._wheel_job = self.after(60, self.render)

    def fit(self):
        self.zoom = 1.0
        self.render(reset_view=True)

    def goto(self, page):
        if self.kind in ("pdf", "image", "sheet") and 0 <= page < self.count:
            self.page = page
            self.render(reset_view=True)

    def _update_nav(self, extra=""):
        nav = self.kind in ("pdf", "image", "sheet") and self.count > 0
        self.lbl_page.configure(text=tr("Pagina {n}/{count}", n=self.page + 1, count=self.count) + extra if nav else "")
        self.btn_prev.configure(state="normal" if nav and self.page > 0 else "disabled")
        self.btn_next.configure(state="normal" if nav and self.page < self.count - 1 else "disabled")

    def open_original(self):
        if self.original:
            open_file(self.original)


class AnnotationBar(ctk.CTkFrame):
    """Importanza (5 colori) e nota del file mostrato nell'anteprima. Si salvano subito nel db e
    restano legate al file anche se viene spostato, rinominato o modificato."""

    def __init__(self, master, app, inline: bool = False):
        super().__init__(master, fg_color=theme.PANEL_2, corner_radius=4)
        self.app = app
        self.path_id = None
        self.level = 0
        self.loading = False               # nota in arrivo dal database: il riquadro vuoto non va salvato
        self._lane = f"note{id(self)}"
        row = ctk.CTkFrame(self, fg_color="transparent")
        row.pack(**({"side": "left", "padx": 8, "pady": 4} if inline else {"fill": "x", "padx": 8, "pady": (6, 2)}))
        theme.caption(row, tr("Importanza"), app.fonts).pack(side="left", padx=(0, 8))
        self.buttons = {}
        for lvl, color in theme.LEVEL_COLORS.items():
            b = ctk.CTkButton(row, text="", width=26, height=22, corner_radius=11, fg_color=color,
                              hover_color=color, border_width=0, text_color="#000000",
                              command=lambda v=lvl: self.set_level(v))
            b.pack(side="left", padx=2)
            self.buttons[lvl] = b
        ctk.CTkButton(row, text=tr("Nessuna"), height=22, width=70 if inline else 140, fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER,
                      font=app.fonts.small, command=lambda: self.set_level(0)).pack(side="left", padx=(6, 0))
        self.saved = ctk.CTkLabel(row, text="", text_color=theme.TEXT_DIM, font=app.fonts.small)
        self.saved.pack(side="right")
        nrow = ctk.CTkFrame(self, fg_color="transparent")
        nrow.pack(**({"side": "left", "fill": "x", "expand": True, "padx": (0, 8), "pady": 4} if inline
                     else {"fill": "x", "padx": 8, "pady": (2, 6)}))
        self.note = ctk.CTkTextbox(nrow, height=30 if inline else 46, width=100 if inline else 200, wrap="word", border_width=1,
                                   border_color=theme.BORDER)
        self.note.bind("<FocusOut>", lambda e=None: self.save_note())
        self.note.bind("<Control-s>", lambda e=None: (self.save_note(), "break")[1])
        nbtns = ctk.CTkFrame(nrow, fg_color="transparent")
        nbtns.pack(side="right", padx=(6, 0))
        self.note.pack(side="left", fill="x", expand=True)      # after the buttons: it gives way to them
        wbtn = {"width": 100} if inline else {}
        ctk.CTkButton(nbtns, text=tr("Salva nota"), height=22, command=self.save_note, **wbtn).pack(
            **({"side": "left"} if inline else {"fill": "x"}))
        ctk.CTkButton(nbtns, text=tr("Cancella nota"), height=22, command=self.clear_note, **wbtn,
                      **theme.DANGER_STYLE).pack(
            **({"side": "left", "padx": (6, 0)} if inline else {"fill": "x", "pady": (2, 0)}))
        self.load(None)

    def load(self, path_id):
        self.path_id = path_id
        self.level, self._level_set = 0, False
        self.note.configure(state="normal")
        self.note.delete("1.0", "end")
        self.note.configure(state="disabled")
        self._paint()
        self.saved.configure(text="")
        self.loading = bool(path_id and self.app.work)
        if self.app.work:
            self.app.work.cancel(self._lane)
        if self.loading:
            self.app.work.read(self._lane, lambda db: db.annotation(path_id), self._loaded, owner=self)

    def _loaded(self, res):
        level, note = res
        self.loading = False
        if not self._level_set:            # colore già scelto mentre si leggeva: vale quello
            self.level = level
        self.note.configure(state="normal")
        self.note.insert("1.0", note)
        self._paint()

    def _paint(self):
        for lvl, b in self.buttons.items():
            on = lvl == self.level
            b.configure(text="✓" if on else "", border_width=2 if on else 0, border_color=theme.TEXT)

    def set_level(self, level: int):
        if not self.path_id:
            return
        self.level, self._level_set = level, True
        self._paint()
        self._write(lambda db, pid: db.set_annotation(pid, level=level), tr(theme.LEVEL_NAMES.get(level, "Nessuna")))

    def _write(self, fn, message: str):
        """Salva nel thread delle scritture; se fn ritorna False non c'era niente da salvare."""
        pid = self.path_id

        def done(changed):
            if changed is False:
                return
            if self.winfo_exists() and self.path_id == pid:
                self.saved.configure(text=message)
            self.app.annotations_changed(pid)

        self.app.work.write(lambda db: fn(db, pid), done)

    def clear_note(self):
        """Cancella la nota del file (dopo conferma, se c'è una nota salvata)."""
        if not self.path_id:
            return
        pid = self.path_id
        self.app.work.read(self._lane + "c", lambda db: db.annotation(pid)[1],
                           lambda saved: self.path_id == pid and not self.loading and self._clear_note(saved), owner=self)

    def _clear_note(self, saved: str):
        if saved and not messagebox.askyesno(tr("Cancella nota"), tr("Cancellare la nota di questo documento?"),
                                             icon="warning"):
            return
        self.note.delete("1.0", "end")
        if saved:
            self._write(lambda db, pid: db.set_annotation(pid, note=""), tr("Nota cancellata"))

    def save_note(self):
        if not self.path_id or self.loading or not self.app.work:
            return
        text = self.note.get("1.0", "end").strip()

        def save(db, pid):
            if text == db.annotation(pid)[1]:
                return False
            db.set_annotation(pid, note=text)

        self._write(save, tr("Nota salvata"))


def round_rect(canvas, x0, y0, x1, y1, r, **kw):
    """Rettangolo con angoli arrotondati sul canvas (poligono smussato)."""
    r = max(1, min(r, (x1 - x0) / 2, (y1 - y0) / 2))
    pts = [x0 + r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y1 - r, x1, y1, x1 - r, y1, x0 + r, y1,
           x0, y1, x0, y1 - r, x0, y0 + r, x0, y0]
    return canvas.create_polygon(pts, smooth=True, **kw)


class InfoText(tk.Text):
    """Riga informativa sopra l'anteprima (nome archiviato e nome originale). È un Text in sola
    lettura invece di un'etichetta, così si possono colorare le parti del nome trovate."""

    def __init__(self, master):
        super().__init__(master, height=2, wrap="word", bd=0, highlightthickness=0, bg=theme.PANEL,
                         fg=theme.TEXT_SOFT, font=(theme.ui_font(), theme.font_px(master, 10)), cursor="arrow", padx=2, pady=2, takefocus=0)
        self._text = ""
        self.bind("<Key>", lambda e: "break")
        self.bind("<Configure>", lambda e: self._fit())

    def _fit(self):
        """Height = lines after wrapping (at most 3), so a narrow panel does not cut the text."""
        if self.winfo_width() <= 1:
            return
        n = self.count("1.0", "end", "displaylines")
        n = min(3, max(1, n[0] if isinstance(n, tuple) else (n or 1)))
        if "\n" in self._text and 1 < self.master.winfo_height() < theme.px(self, 260):
            n = 1
        if n != int(super().cget("height")):
            super().configure(height=n)

    def configure(self, cnf=None, **kw):
        if "text" not in kw:
            return super().configure(cnf, **kw)
        self._text = kw.pop("text") or ""
        super().configure(state="normal")
        self.delete("1.0", "end")
        self.insert("1.0", self._text)
        lines = self._text.count("\n") + 1
        super().configure(state="disabled", height=min(3, max(1, lines)), **kw)
        self.after_idle(self._fit)

    def cget(self, key):
        return self._text if key == "text" else super().cget(key)

    def mark(self, a: int, b: int, color: str, tag: str):
        self.tag_configure(tag, background=color, foreground="#000000")
        self.tag_add(tag, f"1.0+{a}c", f"1.0+{b}c")


class ResultsList(tk.Frame):
    """Tabella dei risultati basata su un widget Text: a differenza di ttk.Treeview permette di
    colorare solo le parole trovate dentro l'estratto, con il colore della riga di ricerca.
    Espone la parte dell'interfaccia di Treeview usata dalla schermata di ricerca."""

    COLUMNS = (("Imp.", 66), ("Nome", 200), ("Tipo", 50), ("Cartella", 160), ("Pag.", 56), ("Rilev.", 50),
               ("Creato", 128), ("Modificato", 128), ("Estratto", 0))
    DATES = {"Creato": "ctime", "Modificato": "mtime"}       # sorted on the timestamp, not on the text
    NARROW = {"Nome": 180, "Cartella": 136}      # small screens (logical width): the same columns stay in view
    MIN_COL, MAX_COL = 28, 1500                  # logical width of a column resized with the mouse
    HEAD_END = 30000     # last tab stop of the header: its line is longer than any row, so it can always scroll

    def __init__(self, master, saved: dict | None = None):
        """saved: logical widths of the columns resized by the user, {name in COLUMNS: width}."""
        self.bg, fg, head_bg = theme.PANEL, theme.TEXT, theme.BG
        self.sel_bg = theme.SELECT_BG
        super().__init__(master, bg=self.bg)
        self.container = self
        import tkinter.font as tkfont

        self.font = tkfont.Font(family=theme.ui_font(), size=10)
        bold = tkfont.Font(family=theme.mono_font(), size=9, weight="bold")
        # tab stops are physical pixels: scale the logical widths, and keep each column at least as wide
        # as its translated heading (plus room for the sort arrow)
        narrow = self.NARROW if self.winfo_screenwidth() / (theme.scaling(self) or 1.0) < 1500 else {}
        self.widths = [max(theme.px(self, narrow.get(t, w)), bold.measure(tr(t) + " ▼") + theme.px(self, 14)) if w else 0
                       for t, w in self.COLUMNS]
        for i, (t, w) in enumerate(self.COLUMNS):
            mine = (saved or {}).get(t)
            if w and isinstance(mine, (int, float)):
                self.widths[i] = theme.px(self, max(self.MIN_COL, min(self.MAX_COL, mine)))
        self.head_font, self._sorted = bold, (None, False)
        stops = self._stops()
        self.head = tk.Text(self, height=1, wrap="none", bd=0, padx=6, pady=6, font=bold, bg=head_bg, fg=theme.TEXT_DIM,
                            tabs=stops + [self.HEAD_END], cursor="arrow", highlightthickness=0)
        self.on_resize = None          # callback(column name, logical width) when a column has been resized
        self._drag = None              # column being resized: (index, mouse x, width at the start)
        self.handles = [self._handle(i, head_bg) for i in range(len(self.COLUMNS) - 1)]
        self.on_sort = None            # callback(indice colonna) quando si clicca un'intestazione
        self.set_header()
        self.head.bind("<Button-1>", self._head_click)
        self.head.configure(cursor="hand2")
        self.text = tk.Text(self, wrap="none", bd=0, padx=6, pady=2, font=self.font, bg=self.bg, fg=fg,
                            tabs=stops, cursor="arrow", highlightthickness=0, spacing1=4, spacing3=4,
                            insertwidth=0, exportselection=False)
        ys = ttk.Scrollbar(self, orient="vertical", command=self.text.yview)
        xs = ttk.Scrollbar(self, orient="horizontal", command=self.text.xview)
        self._xs = xs
        self.text.configure(yscrollcommand=ys.set, xscrollcommand=self._xscrolled)
        self.grid_rowconfigure(1, weight=1)
        self.grid_columnconfigure(0, weight=1)
        self.head.grid(row=0, column=0, sticky="ew")
        self.text.grid(row=1, column=0, sticky="nsew")
        ys.grid(row=1, column=1, sticky="ns")
        xs.grid(row=2, column=0, sticky="ew")
        self.text.tag_configure("selrow", background=self.sel_bg, foreground="#ffffff")
        self.text.tag_lower("selrow")
        # è una lista, non un testo: niente selezione del testo col mouse (trascinamento, Maiusc/Ctrl+clic,
        # doppio/triplo clic), che colorava pezzi di righe e sembrava una selezione multipla
        self.text.configure(selectbackground=self.bg, inactiveselectbackground=self.bg, selectforeground=fg)
        for seq in ("<B1-Motion>", "<Shift-Button-1>", "<Control-Button-1>", "<Triple-1>",
                    "<B1-Leave>", "<ButtonRelease-1>", "<Shift-B1-Motion>"):
            self.text.bind(seq, lambda e: "break")
        self.text.bind("<Button-1>", self._click)
        self.text.bind("<Double-1>", self._double)
        self.text.bind("<Up>", lambda e: self._move(-1))
        self.text.bind("<Down>", lambda e: self._move(1))
        self.text.bind("<Key>", lambda e: "break" if e.keysym not in ("Up", "Down", "Prior", "Next") else None)
        self._items: list[str] = []
        self._full: list[list[str]] = []   # valori completi delle celle (per il tooltip)
        self._paths: list[str] = []        # percorso del file di ogni riga (tooltip di Nome e Cartella)
        for lvl, color in theme.LEVEL_COLORS.items():   # pallini dell'importanza nel loro colore
            self.text.tag_configure(f"dot{lvl}", foreground=color)
        self._sel: str | None = None
        self._tip: tk.Toplevel | None = None
        self._tip_key = None
        self.text.bind("<Motion>", self._on_motion)
        self.text.bind("<Leave>", lambda e: self._hide_tip())

    def set_header(self, col: int | None = None, rev: bool = False):
        self._sorted = (col, rev)
        titles = []
        for i, (t, _w) in enumerate(self.COLUMNS):
            arrow = "" if i != col else " ▼" if rev else " ▲"
            room = self.widths[i] and max(1, self.widths[i] - self.head_font.measure(arrow))
            titles.append(self._fit(tr(t), room, self.head_font) + arrow)
        self.head.configure(state="normal")
        self.head.delete("1.0", "end")
        self.head.insert("1.0", "\t".join(titles) + "\t")       # last tab: up to HEAD_END
        self.head.configure(state="disabled")
        if hasattr(self, "_xs"):
            self._sync_later()                                     # when the rows have been laid out again

    _head_job = None

    def _sync_later(self):
        if self._head_job is None:
            self._head_job = self.after(30, self._sync_head)

    def destroy(self):
        if self._head_job is not None:
            self.after_cancel(self._head_job)
            self._head_job = None
        super().destroy()

    def _head_click(self, e):
        # colonna = numero di tabulazioni prima del punto cliccato (vale anche con la tabella scorsa)
        idx = self.head.index(f"@{e.x},{e.y}")
        col = min(self.head.get("1.0", idx).count("\t"), len(self.COLUMNS) - 1)
        if self.on_sort:
            self.on_sort(col)
        return "break"

    def _xscrolled(self, first, last):
        """Any horizontal scroll of the rows (bar, keys, wheel, selection): the header follows."""
        self._xs.set(first, last)
        self._sync_head()

    def _sync_head(self):
        self._head_job = None
        # in pixels: the two texts have lines of different length, so the same fraction is a different place
        info = self.text.dlineinfo("@0,0")
        offset = int(self.text.cget("padx")) - info[0] if info else 0
        self.head.xview_moveto(0)
        if offset > 0:
            self.head.xview_scroll(offset, "pixels")
        for handle, stop in zip(self.handles, self._stops()):
            handle.place(x=stop - offset - theme.px(self, 10), y=0, relheight=1)     # in the gap before the heading

    # ------------------------------------------------- width of the columns
    def _stops(self) -> list[int]:
        """Where each column after the first one starts."""
        stops = []
        for w in self.widths[:-1]:
            stops.append(w + (stops[-1] if stops else 0))
        return stops

    def _handle(self, col: int, bg: str) -> tk.Frame:
        """Line on the right border of a heading: dragging it changes the width of the column."""
        handle = tk.Frame(self.head, bg=bg, width=theme.px(self, 9), cursor="sb_h_double_arrow")
        line = tk.Frame(handle, bg=theme.BORDER_STRONG, width=max(1, theme.px(self, 1)), cursor="sb_h_double_arrow")
        line.place(relx=0.5, rely=0.2, relheight=0.6, anchor="n")
        for w in (handle, line):
            w.bind("<Button-1>", lambda e: self._resize_start(col, e.x_root))
            w.bind("<B1-Motion>", lambda e: self._resize_to(e.x_root))
            w.bind("<ButtonRelease-1>", lambda e: self._resize_end())
        return handle

    def _resize_start(self, col: int, x: int):
        self._drag = (col, x, self.widths[col])
        return "break"

    def _resize_to(self, x: int):
        if self._drag is None:
            return
        col, x0, before = self._drag
        width = max(theme.px(self, self.MIN_COL), min(theme.px(self, self.MAX_COL), before + x - x0))
        if width == self.widths[col]:
            return
        self.widths[col] = width
        stops = self._stops()
        # the rows in view now, the others when the button is released
        first, last = (int(self.text.index(f"@0,{y}").split(".")[0]) for y in (0, self.text.winfo_height()))
        self._refit(col, first, last)
        self.text.configure(tabs=stops)
        self.head.configure(tabs=stops + [self.HEAD_END])
        self.set_header(*self._sorted)

    def _resize_end(self):
        if self._drag is None:
            return
        (col, _x, before), self._drag = self._drag, None
        if self.widths[col] == before:
            return
        self._refit(col, 1, len(self._items))
        if self.on_resize:
            self.on_resize(self.COLUMNS[col][0], round(self.widths[col] / (theme.scaling(self) or 1.0)))

    def _refit(self, col: int, first: int, last: int):
        """Cells of a column cut again at its width; colors and selection of the rows stay."""
        for line in range(max(1, first), min(last, len(self._items)) + 1):
            cells = self.text.get(f"{line}.0", f"{line}.end").split("\t", col + 1)
            new = self._fit(self._full[line - 1][col], self.widths[col])
            if new != cells[col]:
                at = sum(len(c) + 1 for c in cells[:col])
                tags = self.text.tag_names(f"{line}.{at}")
                self.text.delete(f"{line}.{at}", f"{line}.{at + len(cells[col])}")
                self.text.insert(f"{line}.{at}", new, tags)

    def _fit(self, value: str, width: int, font=None) -> str:
        font = font or self.font
        if not width or font.measure(value) <= width - theme.px(self, 12):
            return value
        while value and font.measure(value + "…") > width - theme.px(self, 12):
            value = value[:-1]
        return value + "…"

    # --------------------------------------------------- API tipo Treeview
    def get_children(self):
        return list(self._items)

    def delete(self, *items):
        self.text.delete("1.0", "end")
        self._items.clear()
        self._full.clear()
        self._paths.clear()
        self._hide_tip()
        self._sel = None

    def insert(self, _parent, _index, values, groups=None, level: int = 0, path: str = ""):
        iid = f"r{len(self._items)}"
        cells = [self._fit(str(v), w) for v, w in zip(values[:-1], self.widths)]
        prefix = "\t".join(cells) + "\t"
        snippet = str(values[-1])
        line = len(self._items) + 1
        if self._items:
            self.text.insert("end", "\n")
        self.text.insert("end", prefix + snippet)
        # il testo inserito dopo una riga colorata ne erediterebbe il colore: si toglie, poi si mette il suo
        for lvl in theme.LEVEL_COLORS:
            self.text.tag_remove(f"lvl{lvl}", f"{line}.0", f"{line}.end+1c")
        if level:
            tag = f"lvl{level}"
            self.text.tag_configure(tag, background=theme.tint(theme.LEVEL_COLORS[level]))
            self.text.tag_add(tag, f"{line}.0", f"{line}.end+1c")
            self.text.tag_lower(tag)
            self.text.tag_add(f"dot{level}", f"{line}.0", f"{line}.{len(cells[0])}")
            self.text.tag_raise(f"dot{level}")
        for gi, terms in enumerate(groups or []):
            tag = f"hit{gi}"
            self.text.tag_configure(tag, background=preview.color(gi), foreground="#000000")
            for a, b in preview.find_hits(snippet, terms):
                self.text.tag_add(tag, f"{line}.{len(prefix) + a}", f"{line}.{len(prefix) + b}")
        self._items.append(iid)
        self._full.append([str(v) for v in values[:-1]])
        self._paths.append(path)
        return iid

    # ------------------------------------------------------------ tooltip
    FOLDER_COL = 3      # index of "Cartella" in COLUMNS: a click there opens the folder in Explorer

    def _cell_at(self, e) -> tuple[int, int] | None:
        """(row line, column index) under the mouse, or None outside the rows."""
        idx = self.text.index(f"@{e.x},{e.y}")
        line = int(idx.split(".")[0])
        bbox = self.text.bbox(idx)
        if not (1 <= line <= len(self._items)) or not bbox or e.y > bbox[1] + bbox[3]:
            return None
        return line, self.text.get(f"{line}.0", idx).count("\t")

    def _on_motion(self, e):
        """Sul nome (o sulla colonna) troncato mostra il valore completo in un tooltip."""
        cell = self._cell_at(e)
        on_folder = bool(cell and cell[1] == self.FOLDER_COL and self._paths[cell[0] - 1])
        self.text.configure(cursor="hand2" if on_folder else "arrow")
        idx = self.text.index(f"@{e.x},{e.y}")
        line, col = (int(x) for x in idx.split("."))
        bbox = self.text.bbox(idx)
        if not (1 <= line <= len(self._full)) or not bbox or e.y > bbox[1] + bbox[3]:
            return self._hide_tip()
        ncol = self.text.get(f"{line}.0", idx).count("	")
        if ncol >= len(self._full[line - 1]):
            return self._hide_tip()   # colonna Estratto: niente tooltip
        full = self._full[line - 1][ncol]
        shown = self.text.get(f"{line}.0", f"{line}.end").split("	")[ncol]
        path = self._paths[line - 1]
        if ncol in (1, self.FOLDER_COL) and path:   # Nome e Cartella: sempre il percorso completo
            full = path if ncol == 1 else os.path.dirname(path)
        elif shown == full:
            return self._hide_tip()   # non troncato
        key = (line, ncol)
        if key != self._tip_key:
            self._show_tip(full, e.x_root + 14, e.y_root + 18)
            self._tip_key = key
        elif self._tip:
            self._tip.geometry(f"+{e.x_root + 14}+{e.y_root + 18}")

    def _show_tip(self, text, x, y):
        self._hide_tip()
        tip = tk.Toplevel(self)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=text, bg=theme.PANEL_3, fg=theme.TEXT, relief="solid", bd=1, padx=6, pady=3,
                 font=(theme.ui_font(), 10), wraplength=theme.px(self, 700), justify="left").pack()
        tip.geometry(f"+{x}+{y}")
        self._tip = tip

    def _hide_tip(self):
        if self._tip is not None:
            self._tip.destroy()
        self._tip = None
        self._tip_key = None

    def selection(self):
        return (self._sel,) if self._sel else ()

    def selection_set(self, iid, notify: bool = True):
        if iid not in self._items:
            return
        self._sel = iid
        line = self._items.index(iid) + 1
        self.text.tag_remove("sel", "1.0", "end")
        self.text.tag_remove("selrow", "1.0", "end")
        self.text.tag_add("selrow", f"{line}.0", f"{line}.end+1c")
        self.see(iid)
        if notify:
            self.event_generate("<<TreeviewSelect>>")

    def focus(self, iid=None):
        self.text.focus_set()

    def see(self, iid):
        if iid in self._items:
            self.text.see(f"{self._items.index(iid) + 1}.0")
            self._sync_later()

    def _click(self, e):
        self.text.tag_remove("sel", "1.0", "end")
        line = int(self.text.index(f"@{e.x},{e.y}").split(".")[0])
        if 1 <= line <= len(self._items) and self._items[line - 1] != self._sel:
            self.selection_set(self._items[line - 1])
        self.text.focus_set()
        cell = self._cell_at(e)
        if cell and cell[1] == self.FOLDER_COL and self._paths[cell[0] - 1]:
            reveal_once(self._paths[cell[0] - 1])     # folder opened in Explorer, file selected
        return "break"

    def _double(self, e):
        cell = self._cell_at(e)
        if cell and cell[1] == self.FOLDER_COL:
            return "break"          # the first click already opened the folder
        self._click(e)
        self.event_generate("<<ResultOpen>>")
        return "break"

    def _move(self, delta):
        if self._items:
            i = self._items.index(self._sel) if self._sel else -1
            self.selection_set(self._items[max(0, min(len(self._items) - 1, i + delta))])
        return "break"


def fmt_time(ts) -> str:
    """Data e ora da timestamp (creazione/modifica del file), ordinabile come testo."""
    import time as _t

    return _t.strftime("%Y-%m-%d %H:%M", _t.localtime(ts)) if ts else ""


def shorten(text: str, n: int = 80) -> str:
    return text if len(text) <= n else text[: n // 2 - 1] + "…" + text[-(n // 2 - 1):]


def highlight(textbox: ctk.CTkTextbox, content: str, groups: list[list[str]]):
    """Colora lo sfondo dei termini trovati con il colore della riga di ricerca."""
    tb = textbox._textbox
    for tag in tb.tag_names():
        if tag.startswith("hit"):
            tb.tag_remove(tag, "1.0", "end")
    # posizioni carattere -> "riga.colonna" del testo mostrato (a capo inseriti da wrap_for_display,
    # stessa lunghezza): molto più veloce di "1.0+Nc" quando i risultati sono migliaia
    import bisect

    shown = tb.get("1.0", "end-1c")
    starts = [0] + [i + 1 for i, ch in enumerate(shown) if ch == "\n"]

    def idx(pos):
        ln = bisect.bisect_right(starts, pos) - 1
        return f"{ln + 1}.{pos - starts[ln]}"

    found = set()
    for gi, terms in enumerate(groups):
        tag = f"hit{gi}"
        tb.tag_configure(tag, background=preview.color(gi), foreground="#000000")
        spans = []
        group_hits = preview.find_hits(content, terms)     # una sola ricerca per gruppo (serve anche sotto)
        found.update(group_hits)
        for start, end in group_hits:
            spans += [idx(start), idx(end)]
        for k in range(0, len(spans), 2000):  # tag_add accetta molti intervalli in una chiamata
            tb.tag_add(tag, *spans[k:k + 2000])
    hits = sorted(found)
    if hits:
        tb.see(idx(hits[0][0]))
    return [(idx(a), idx(b)) for a, b in hits]


class SearchPage(ctk.CTkFrame):
    def __init__(self, master, app: "App"):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.results: dict[str, dict] = {}
        self.current: dict | None = None
        self.boolean = tk.BooleanVar(value=False)
        self.groups: list[list[str]] = []

        # ---- a sinistra: cartelle in cui cercare
        cfp = ctk.CTkFrame(self, width=250, corner_radius=8)
        cfp.pack(side="left", fill="y", padx=(0, 12))
        cfp.pack_propagate(False)
        theme.caption(cfp, tr("Cerca in"), app.fonts).pack(anchor="w", padx=10, pady=(10, 4))
        btns = ctk.CTkFrame(cfp, fg_color="transparent")
        btns.pack(fill="x", padx=8, pady=(0, 6))
        ctk.CTkButton(btns, text=tr("Tutti"), width=60, height=26, command=lambda: self.check_all(True)).pack(side="left")
        ctk.CTkButton(btns, text=tr("Nessuno"), width=70, height=26, fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=lambda: self.check_all(False)).pack(side="left", padx=6)
        self.cf_list = ctk.CTkScrollableFrame(cfp, fg_color="transparent", height=50)
        self.cf_vars: dict[str, tk.BooleanVar] = {}
        self.filters: dict = {}

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(side="left", fill="both", expand=True)

        head = ctk.CTkFrame(body, fg_color="transparent")
        head.pack(fill="x", pady=(0, 4))
        ctk.CTkLabel(head, text=tr("Ricerca"), font=app.h1).pack(side="left")
        help_text = (tr("Una ricerca per riga, ognuna con il suo colore: le righe sono in OR. In ogni riga "
                        "devono comparire tutte le parole (anche come inizio parola); \"tra virgolette\" = frase. Avanzata: ogni riga usa "
                        'AND, OR, NOT, "frase esatta", radice*, NEAR(a b, 5).  Ctrl+Invio per cercare.')
                     + " " + tr("Regex: espressione regolare sul testo, con l'editor dei pattern pronti."))
        self.help = ctk.CTkLabel(body, text=help_text, wraplength=1000, justify="left", anchor="w",
                                 text_color=theme.TEXT_DIM)
        theme.autowrap(self.help)
        self.help_head, self._help_shown = head, None

        # top band: search on the left, results on the right; below, at full width, text and preview
        px = lambda n: theme.px(body, n)       # plain tk PanedWindow sizes are physical pixels
        self.vpane = tk.PanedWindow(body, orient="vertical", sashwidth=px(6), bd=0, bg=theme.BG)
        self.vpane.pack(fill="both", expand=True)
        self.top = ctk.CTkFrame(self.vpane, fg_color="transparent")
        # the search set in the page: kept here, the form that shows it is made again when it changes window
        self.important = tk.BooleanVar(value=False)
        # fonti in cui cercare: testo dei documenti e tabelle dedicate dei moduli aggiuntivi
        self.sources = {"text": tk.BooleanVar(value=True), "meta": tk.BooleanVar(value=False),
                        "archive": tk.BooleanVar(value=True), "db": tk.BooleanVar(value=True)}
        self.regex = tk.BooleanVar(value=False)
        self.exact = tk.BooleanVar(value=False)
        self.in_names = tk.BooleanVar(value=False)
        self.any_order = tk.BooleanVar(value=False)
        self.fuzzy = tk.StringVar(value="No")
        self._help_text = help_text
        self.windows: dict[str, PaneWindow] = {}         # panes in a window of their own
        self._split_job = None
        self._make_form(self.top)
        # ---- filtri: periodo (data di modifica o di creazione) e dimensione del file
        flt = ctk.CTkFrame(cfp, fg_color="transparent")
        flt.pack(side="bottom", fill="x", padx=8, pady=(0, 10))
        theme.caption(flt, tr("Cerca nei dati"), app.fonts).pack(anchor="w", pady=(6, 2))
        for key, label in (("text", "Testo dei documenti"), ("meta", "Metadati (ExifTool)"),
                           ("archive", "File dentro gli archivi"), ("db", "Contenuto dei database")):
            ctk.CTkCheckBox(flt, text=tr(label), variable=self.sources[key], font=app.fonts.small,
                            checkbox_width=18, checkbox_height=18).pack(anchor="w", pady=1)
        theme.caption(flt, tr("Filtri"), app.fonts).pack(anchor="w", pady=(6, 4))
        self.date_field = tk.StringVar(value=tr("Modificato"))
        ctk.CTkSegmentedButton(flt, values=[tr("Modificato"), tr("Creato")], variable=self.date_field).pack(
            fill="x")
        self.flt = {k: tk.StringVar() for k in ("date_from", "date_to", "size_min", "size_max")}
        for row_label, a, b, hint in ((tr("Dal / al"), "date_from", "date_to", tr("aaaa-mm-gg")),
                                      (tr("MB da / a"), "size_min", "size_max", "0.5")):
            ctk.CTkLabel(flt, text=row_label, anchor="w", font=app.fonts.small,
                         text_color=theme.TEXT_DIM).pack(fill="x", pady=(6, 0))
            r = ctk.CTkFrame(flt, fg_color="transparent")
            r.pack(fill="x")
            ctk.CTkEntry(r, textvariable=self.flt[a], placeholder_text=hint, height=28, width=100).pack(
                side="left", fill="x", expand=True)
            ctk.CTkEntry(r, textvariable=self.flt[b], placeholder_text=hint, height=28, width=100).pack(
                side="left", fill="x", expand=True, padx=(4, 0))
        ctk.CTkLabel(flt, text=tr("Lingua del documento"), anchor="w", font=app.fonts.small,
                     text_color=theme.TEXT_DIM).pack(fill="x", pady=(6, 0))
        self.all_langs = tr("Tutte le lingue")
        self.lang_codes: dict[str, str] = {}
        self.lang_var = tk.StringVar(value=self.all_langs)
        self.lang_menu = ctk.CTkOptionMenu(flt, values=[self.all_langs], variable=self.lang_var, height=28,
                                           dynamic_resizing=False)
        self.lang_menu.pack(fill="x")
        ctk.CTkButton(flt, text=tr("Azzera filtri"), height=24, font=app.fonts.small, fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER,
                      command=self.clear_filters).pack(fill="x", pady=(6, 0))
        # packed after the filters: on short screens the folder list (it scrolls) gives way, not the filters
        self.cf_list.pack(fill="both", expand=True, padx=2, pady=(0, 8))
        self._rx_proc = None
        self._job: searches.Background | None = None     # ricerca normale in corso (in un thread)
        self._rx_groups: list = []
        self._reselect = None
        self._notice_job = None

        # ---- risultati: in alto a destra, per tutta l'altezza della fascia
        self._ext_off: set[str] = set()
        self._rows: list[tuple[dict, list]] = []
        self._sort = None
        self._make_results(self.top)

        # ---- sotto, a tutta larghezza: testo estratto e anteprima con importanza e note
        bottom = ctk.CTkFrame(self.vpane, fg_color="transparent")
        self.lbl = ctk.CTkLabel(bottom, text="", anchor="w", corner_radius=6)
        self.lbl.pack(fill="x")
        # panes in a window of their own: a button in the page to put each one back (see _dock)
        self.away = ctk.CTkFrame(bottom, fg_color="transparent")
        self.notes = AnnotationBar(bottom, app, inline=True)           # importance and notes, full width
        self.notes.pack(side="bottom", fill="x", pady=(6, 0))
        self.hpane = tk.PanedWindow(bottom, orient="horizontal", sashwidth=px(6), bd=0, bg=theme.BG)
        self.hpane.pack(fill="both", expand=True)
        self.raw_hits: list[str] = []
        self.raw_page = None
        self._langs_read = False                 # the language list has arrived at least once
        self._raw_wait = False                   # text on its way from the database
        self._raw_mark = None                    # ... then mark this occurrence (page, k)
        self._raw_asked = None                   # page asked for
        self._raw_args = None                    # what the text pane shows, to draw it again elsewhere
        self._raw_cur = None                     # occurrence marked in it
        self._panes_opened = False
        self.bottom = bottom
        self._make_raw(self.hpane)
        self.preview = self._make_preview(self.hpane)
        self.vpane.add(bottom, minsize=px(self.MIN_BOTTOM))
        self._dock_top()
        self._dock()
        self.split = {"v": 0.45, "h": 0.4}      # share of the first pane; follows the sash when it is dragged
        for w in (self.vpane, self.hpane):
            tk.Misc.bind(w, "<Configure>", self._split_later, add="+")
        self.vpane.bind("<ButtonRelease-1>", lambda e=None: self._sash_moved("v"))
        self.hpane.bind("<ButtonRelease-1>", lambda e=None: self._sash_moved("h"))
        self._fit_head()
        tk.Misc.bind(self, "<Configure>", lambda e: self._fit_head(), add="+")

    MIN_BOTTOM = 230       # preview zone, logical pixels

    # ------------------------------------------------------------ disposizione
    def _fit_head(self):
        """Title and explanation; on very short windows only a sign next to Cerca, with the text as tooltip."""
        h = self.winfo_height() / (theme.scaling(self) or 1.0)
        show = not 1 < h < 590
        if show == self._help_shown:
            return
        self._help_shown = show
        if show:
            self.help_head.pack(fill="x", pady=(0, 4), before=self.vpane)
            self.help.pack(fill="x", pady=(0, 8), after=self.help_head)
        else:
            self.help.pack_forget()
            self.help_head.pack_forget()
        self._show_help_sign()

    def _show_help_sign(self):
        if self._help_shown is False:
            self.help_sign.pack(side="right", padx=(10, 0))
        else:
            self.help_sign.pack_forget()

    def _split_later(self, _e=None):
        if self._split_job is None:
            self._split_job = self.after(40, self._place_split)

    def _place_split(self):
        """Sashes at their share of the window. The top band is never lower than the search form."""
        self._split_job = None
        h, w = self.vpane.winfo_height(), self.hpane.winfo_width()
        if h <= 1:
            return
        need = theme.px(self, 200) if "form" in self.windows else self.form.winfo_reqheight()
        n = len(self.hpane.panes())
        # no pane left below: only the path, importance and notes; the results take the rest
        low = (theme.px(self, self.MIN_BOTTOM) if n
               else self.lbl.winfo_reqheight() + self.away.winfo_reqheight() + self.notes.winfo_reqheight()
               + theme.px(self, 8))
        self.vpane.paneconfigure(self.bottom, minsize=low)
        if len(self.vpane.panes()) == 2:        # one: search form and results are both in their own window
            self.vpane.paneconfigure(self.top, minsize=need)
            y = max(need, min(int(h * self.split["v"]) if n else h, h - low - theme.px(self, 6)))
            if abs(self.vpane.sash_coord(0)[1] - y) > 2:
                self.vpane.sash_place(0, 1, y)
        if n < 2 or w <= 1:
            return
        x = max(theme.px(self, 120), min(int(w * self.split["h"]), w - theme.px(self, 400)))
        if abs(self.hpane.sash_coord(0)[0] - x) > 2:
            self.hpane.sash_place(0, x, 1)

    def _sash_moved(self, which: str):
        pane, i, size = ((self.vpane, 1, self.vpane.winfo_height()) if which == "v"
                         else (self.hpane, 0, self.hpane.winfo_width()))
        if size > 1 and (which == "v" and self.hpane.panes() and len(self.vpane.panes()) == 2 or which == "h" and len(self.hpane.panes()) == 2):
            self.split[which] = min(0.9, max(0.05, pane.sash_coord(0)[i] / size))

    # ------------------------------------- panes in windows of their own
    PANES = (("raw", "Testo estratto"), ("preview", "Anteprima"), ("form", "Ricerca"), ("results", "Risultati"))

    def _make_form(self, master, detached: bool = False):
        """Search form. What is set in it lives in the variables of the page, except the text of the search."""
        app = self.app
        self.form = form = ctk.CTkFrame(master, fg_color="transparent")
        self.query = ctk.CTkTextbox(form, height=64, wrap="none", border_width=2,
                                    font=ctk.CTkFont(size=14))
        self.query.pack(fill="both", expand=True)
        self.query.bind("<Control-Return>", lambda e=None: (self.search(), "break")[1])
        self.query.bind("<KeyRelease>", lambda e=None: self.color_query())
        self.query.bind("<<Paste>>", lambda e=None: self.after(10, self.color_query))
        go = ctk.CTkFrame(form, fg_color="transparent")
        go.pack(fill="x", pady=(6, 6))
        ctk.CTkButton(go, text=tr("Cerca"), width=110, height=32, command=self.search).pack(side="left")
        detach_button(go, lambda: self.toggle_pane("form"), detached).pack(side="right", padx=(6, 0))
        self.help_sign = ctk.CTkLabel(go, text="ⓘ", text_color=theme.ACCENT, font=app.h1, cursor="hand2")
        attach_tooltip(self.help_sign, self._help_text)
        # visibile solo mentre una ricerca lavora (regex in un processo separato, le altre in un thread)
        self.btn_stop = ctk.CTkButton(go, text=tr("Ferma ricerca"), width=130, height=32, fg_color=theme.WARN_BTN,
                                      hover_color=theme.WARN_BTN_HOVER, command=self.stop_regex)
        side = ctk.CTkFrame(form, fg_color="transparent")
        side.pack(anchor="w")
        rxrow = ctk.CTkFrame(side, fg_color="transparent")
        ctk.CTkCheckBox(rxrow, text=tr("Regex"), variable=self.regex).pack(side="left")
        ctk.CTkButton(rxrow, text=tr("Editor regex..."), width=110, height=24, font=app.fonts.small,
                      fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=self.open_regex_editor).pack(side="left", padx=(6, 0))
        fz = ctk.CTkFrame(side, fg_color="transparent")
        ctk.CTkLabel(fz, text=tr("Fuzzy (errori):")).pack(side="left", padx=(0, 6))
        ctk.CTkSegmentedButton(fz, values=["No", "1", "2", "3", "4"], variable=self.fuzzy).pack(side="left")
        self.options = [ctk.CTkCheckBox(side, text=tr("Avanzata"), variable=self.boolean),
                        ctk.CTkCheckBox(side, text=tr("Solo documenti importanti"), variable=self.important),
                        rxrow,
                        ctk.CTkCheckBox(side, text=tr("Cerca frase esatta"), variable=self.exact),
                        ctk.CTkCheckBox(side, text=tr("Cerca nel nome del file"), variable=self.in_names),
                        ctk.CTkCheckBox(side, text=tr("Frase in qualsiasi ordine"), variable=self.any_order),
                        fz]
        rows = (len(self.options) + 1) // 2
        for i, w in enumerate(self.options):
            w.grid(row=i % rows, column=i // rows, sticky="w", padx=(0 if i < rows else 14, 0),
                   pady=(0 if i % rows == 0 else 4, 0))
        bar = ctk.CTkFrame(form, fg_color="transparent")
        bar.pack(fill="x", pady=(8, 2))
        small_btn = {"height": 28, "width": 10, "font": app.fonts.small, "fg_color": theme.NEUTRAL,
                     "hover_color": theme.NEUTRAL_HOVER}
        ctk.CTkButton(bar, text=tr("Salva ricerca..."), command=self.save_search, **small_btn).pack(
            side="left", fill="x", expand=True)
        self.btn_saved = ctk.CTkButton(bar, text=tr("Ricerche salvate"), command=self.open_saved, **small_btn)
        self.btn_saved.pack(side="left", fill="x", expand=True, padx=6)
        ctk.CTkButton(bar, text=tr("Esporta risultati..."), command=self.export_results,
                      **small_btn).pack(side="left", fill="x", expand=True)
        self.update_saved_badge()
        tk.Misc.bind(form, "<Configure>", self._split_later, add="+")

    def _make_results(self, master, detached: bool = False):
        """Results table, with the notice and the buttons of the extensions above it."""
        self.results_box = tk.Frame(master, bg=theme.BG)
        self.notice = ctk.CTkLabel(self.results_box, text="", text_color=theme.WARN, anchor="w", justify="left",
                                   corner_radius=6)
        theme.autowrap(self.notice, pad=16)
        # sopra la tabella: un pulsante per ogni estensione presente nei risultati, per filtrarli
        self.ext_row = tk.Frame(self.results_box, bg=theme.BG)
        self.ext_row.pack(fill="x")
        detach_button(self.ext_row, lambda: self.toggle_pane("results"), detached).pack(side="right", anchor="n",
                                                                                       padx=(6, 0))
        self.ext_bar = tk.Frame(self.ext_row, bg=theme.BG)
        self.ext_bar.pack(side="left", fill="x", expand=True, anchor="n")
        self.ext_bar.bind("<Configure>", lambda e=None: self._flow_ext(getattr(e, "width", None)))
        self._ext_btns: dict[str, ctk.CTkButton] = {}
        self._ext_extra: list = []
        self._ext_width = 0
        self.tree = ResultsList(self.results_box, self.app.cfg.result_columns)
        self.tree.on_resize = self._column_resized
        self.tree.pack(fill="both", expand=True)
        self.tree.on_sort = self.sort_results
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<<ResultOpen>>", lambda e=None: self.preview.open_original())

    def _make_raw(self, master, detached: bool = False):
        self.raw_box = ctk.CTkFrame(master, fg_color="transparent")
        head = ctk.CTkFrame(self.raw_box, fg_color="transparent")
        head.pack(fill="x")
        theme.caption(head, tr("Testo estratto"), self.app.fonts).pack(side="left", padx=(6, 0))
        detach_button(head, lambda: self.toggle_pane("raw"), detached).pack(side="right")
        self.raw = ctk.CTkTextbox(self.raw_box, wrap="word", width=100, height=50)
        self.raw.pack(fill="both", expand=True)

    def _make_preview(self, master, detached: bool = False) -> PreviewPanel:
        p = PreviewPanel(master, self.app, notes=self.notes, on_detach=lambda: self.toggle_pane("preview"),
                         detached=detached)
        p.on_occurrence = self.sync_raw
        p.on_step = self.step_raw
        return p

    def _pane(self, which: str):
        return {"raw": self.raw_box, "preview": self.preview, "form": self.form, "results": self.results_box}[which]

    def _dock_top(self):
        """Puts the attached ones of search form (left) and results in the top band; no band when both are away."""
        for which in ("form", "results"):
            if which not in self.windows:
                self._pane(which).pack_forget()
        if "form" not in self.windows:
            alone = "results" in self.windows
            self.form.pack(side="left", fill="both" if alone else "y", expand=alone, padx=(0, 0 if alone else 12))
        if "results" not in self.windows:
            self.results_box.pack(side="left", fill="both", expand=True)
        shown = str(self.top) in map(str, self.vpane.panes())
        if {"form", "results"} <= set(self.windows):
            if shown:
                self.vpane.forget(self.top)
        elif not shown:
            self.vpane.add(self.top, before=self.bottom, minsize=theme.px(self, 200))

    def _dock(self):
        """Puts the attached panes in the bottom block (text on the left, preview on the right)."""
        for p in self.hpane.panes():
            self.hpane.forget(p)
        for which, minsize in (("raw", 120), ("preview", 400)):
            if which not in self.windows:
                self.hpane.add(self._pane(which), minsize=theme.px(self, minsize), stretch="always")
        self._show_away()

    def _show_away(self):
        """A button for each pane in its own window, to put it back."""
        for b in self.away.winfo_children():
            b.destroy()
        self.away.pack_forget()
        row = None
        for i, (which, title) in enumerate((w, t) for w, t in self.PANES if w in self.windows):
            if i % 2 == 0:                      # two on each line: four would not fit in a small window
                row = ctk.CTkFrame(self.away, fg_color="transparent")
                row.pack(fill="x", pady=(2 if i else 0, 0))
            ctk.CTkButton(row, text=f"⧉  {tr('Riaggancia')}: {tr(title)}", height=26,
                          command=lambda w=which: self.after(1, self.attach, w)).pack(side="right", padx=(6, 0))
        if self.windows:
            self.away.pack(fill="x", pady=(2, 2), after=self.lbl)

    def _focus(self):
        """Widget with the focus, or None."""
        try:
            return self.focus_get()
        except (KeyError, tk.TclError):         # in a menu that tkinter does not know
            return None

    def focus_pane(self, which: str):
        """Keyboard to a detached pane: ready to write in the search form, or to move in the results."""
        widget = {"form": self.query._textbox, "results": self.tree.text}.get(which, self.windows.get(which))
        if widget is not None:
            widget.focus_force()

    def toggle_pane(self, which: str):
        self.attach(which) if which in self.windows else self.detach(which)

    def detach(self, which: str, save: bool = True):
        if which in self.windows:
            return
        state = self.app.cfg.search_panes.get(which) or {}
        win = self.windows[which] = PaneWindow(self, which, tr(dict(self.PANES)[which]), state, focus=save)
        self._move(which, win.body, True)
        if save:
            self.remember_panes(now=True)

    def attach(self, which: str):
        win = self.windows.get(which)
        if win is None:
            return
        self.app.cfg.search_panes[which] = {**win.place(), "open": False}
        del self.windows[which]
        self._move(which, self.hpane if which in ("raw", "preview") else self.top, False)
        win.destroy()
        self.app.save_config()

    def remake(self, which: str):
        """A detached pane at the new size of its window."""
        self._move(which, self.windows[which].body, True)

    def _move(self, which: str, master, detached: bool):
        """Tk cannot move a widget to another window: the pane is made again there with the same content."""
        old = self._pane(which)
        if which == "raw":
            at, cur = self.raw.yview()[0], self._raw_cur
            self._make_raw(master, detached)
            if self._raw_args:
                self.show_raw(*self._raw_args)
                self.raw.yview_moveto(at)
            if cur:
                self._mark_raw(cur[1])
        elif which == "form":
            self._remake_form(master, detached)
        elif which == "results":
            self._remake_results(master, detached)
        else:
            old.notes.save_note()
            self.preview = self._make_preview(master, detached)
            self.preview.adopt(old, self.current)
        old.destroy()
        if detached:
            self._pane(which).pack(fill="both", expand=True)
        if which in ("raw", "preview"):
            self._dock()
        else:
            self._dock_top()
            self._show_away()
        if which == "form" and detached:
            self.windows[which].leave_room(self.form)
        self._split_later()

    def _remake_form(self, master, detached: bool):
        """The form again in another window: same text, cursor and scroll, "Stop" still there if it was."""
        old, stop = self.query._textbox, self.btn_stop.winfo_manager()
        text, cursor, x, y = old.get("1.0", "end-1c"), old.index("insert"), old.xview()[0], old.yview()[0]
        typing = self._focus() is old
        self._make_form(master, detached)
        new = self.query._textbox
        new.insert("1.0", text)
        self.color_query()
        new.mark_set("insert", cursor)
        new.xview_moveto(x)
        new.yview_moveto(y)
        self._show_help_sign()
        if stop:
            self.btn_stop.pack(side="left", padx=(8, 0))
        if typing:
            new.focus_set()

    def _remake_results(self, master, detached: bool):
        """The table again in another window: same rows, filter, order, selected result and scroll. Nothing is
        searched or loaded again."""
        old, notice = self.tree, self.notice
        kids, chosen = old.get_children(), old.selection()
        row = kids.index(chosen[0]) if chosen else None
        x, y, focused = old.text.xview()[0], old.text.yview()[0], self._focus() is old.text
        self._make_results(master, detached)
        self.notice.configure(**{k: notice.cget(k) for k in ("text", "fg_color", "text_color")})
        if notice.winfo_manager():
            self.notice.pack(fill="x", pady=(0, 4), before=self.ext_row)
        self._build_ext_bar()
        self.results.clear()
        for r, groups in self._visible_rows():
            self._insert_row(r, groups)
        self.tree.set_header(*(self._sort or (None, False)))
        kids = self.tree.get_children()
        if row is not None and row < len(kids):
            self.tree.selection_set(kids[row], notify=False)
        self.tree.text.xview_moveto(x)
        self.tree.text.yview_moveto(y)
        if focused:
            self.tree.focus()

    def remember_panes(self, now: bool = False):
        """Which panes are detached and where their windows are, in config.json."""
        panes = self.app.cfg.search_panes
        before = {k: dict(v) for k, v in panes.items()}
        for which, win in self.windows.items():
            if win.winfo_exists():
                panes[which] = {**win.place(), "open": True}
        if now or panes != before:
            self.app.save_config()

    def open_saved_panes(self):
        """First time the page is shown: the panes that were detached when the program was closed."""
        if self._panes_opened:
            return
        self._panes_opened = True
        for which, _t in self.PANES:
            if (self.app.cfg.search_panes.get(which) or {}).get("open"):
                self.detach(which, save=False)

    def destroy(self):
        for win in list(self.windows.values()):
            try:
                win.destroy()
            except tk.TclError:
                pass
        self.windows.clear()
        super().destroy()

    # ---------------------------------- ricostruzione dell'interfaccia (zoom, DPI, lingua)
    def snapshot(self) -> dict:
        """Search and results, to put them back in a rebuilt page (no new search). A regex still running is
        stopped: the results found so far stay."""
        if self._rx_proc is not None:
            self._regex_take_rows()
            self._cancel_regex()
        running = self._job is not None      # ricerca normale a metà: la pagina nuova la rifà
        self._cancel_regex()
        self.remember_panes()
        return {"running": running, "panes": list(self.windows), "panes_opened": self._panes_opened,
                "spec": self.spec(), "rows": self._rows, "groups": self.groups, "rx_groups": self._rx_groups,
                "sort": self._sort, "ext_off": self._ext_off, "current": self.current, "split": self.split,
                "auto_fuzzy": getattr(self, "_auto_fuzzy", 0)}

    def restore(self, snap: dict):
        self._panes_opened = snap["panes_opened"]
        for which in snap["panes"]:
            self.detach(which, save=False)
        self.load_spec(snap["spec"])
        self.split = snap["split"]
        self._rx_groups, self._auto_fuzzy = snap["rx_groups"], snap["auto_fuzzy"]
        if snap["running"]:
            self.after(50, self.search)
            return
        if snap["auto_fuzzy"]:
            self.set_notice(tr("Nessun risultato esatto: mostrati quelli con 1 errore di battitura o di OCR"), alert=True)
        if not snap["rows"]:
            return
        self.groups, self._rows, self._sort = snap["groups"], snap["rows"], snap["sort"]
        self._ext_off = snap["ext_off"]
        self._build_ext_bar()
        self.show_results(select_first=False)
        current = next((i for i in self.tree.get_children() if self.results[i] is snap["current"]), None)
        if current is not None:
            self.tree.selection_set(current)

    def refresh_folders(self):
        """Cartelle monitorate con spunta (dove cercare); quelle nuove partono selezionate."""
        old = {d: v.get() for d, v in self.cf_vars.items()}
        for w in self.cf_list.winfo_children():
            w.destroy()
        self.cf_vars.clear()
        font = ctk.CTkFont()
        for d in self.app.cfg.watch_dirs:
            v = tk.BooleanVar(value=old.get(d, True))
            # shortened to the width of the panel (logical pixels, like the font); full path in the tooltip
            short = next((t for t in (shorten(d, n) for n in range(40, 8, -2)) if font.measure(t) <= 170), shorten(d, 8))
            cb = ctk.CTkCheckBox(self.cf_list, text=short, variable=v)
            cb.pack(anchor="w", pady=3, padx=4)
            attach_tooltip(cb, d)
            self.cf_vars[d] = v
        if not self.app.cfg.watch_dirs:
            ctk.CTkLabel(self.cf_list, text=tr("Nessuna cartella monitorata.\nAggiungila in Impostazioni."),
                         justify="left", text_color=theme.TEXT_DIM).pack(anchor="w", padx=4)
        self.refresh_languages()
        self.update_saved_badge()

    def refresh_languages(self):
        if self.app.work:
            self.app.work.read(f"lang{id(self)}", lambda db: db.languages(), self._set_languages, owner=self,
                               error=lambda _exc: self._set_languages([]))

    def _set_languages(self, langs):
        self._langs_read = True
        self.lang_codes = {f"{lang_mod.name(code)} ({n})": code for code, n in langs}
        current = self.lang_var.get()
        self.lang_menu.configure(values=[self.all_langs, *self.lang_codes])
        if current != self.all_langs and current not in self.lang_codes:
            code = next((c for name, c in self.lang_codes.items() if name.split(" (")[0] == current.split(" (")[0]),
                        None)
            self.lang_var.set(next((n for n, c in self.lang_codes.items() if c == code), self.all_langs))

    def clear_filters(self):
        for v in self.flt.values():
            v.set("")
        self.lang_var.set(self.all_langs)

    # ------------------------------------------------- ricerca come dizionario
    def raw_filters(self) -> dict:
        return {"date_field": "created" if self.date_field.get() == tr("Creato") else "modified",
                **{k: v.get().strip() for k, v in self.flt.items()},
                "lang": self.lang_codes.get(self.lang_var.get(), "")}

    def spec(self) -> dict:
        """La ricerca impostata nella pagina (per eseguirla, salvarla o esportarla)."""
        folders = self.selected_folders()
        return {"query": self.query.get("1.0", "end").strip(), "regex": self.regex.get(),
                "advanced": self.boolean.get(), "exact": self.exact.get(), "in_names": self.in_names.get(),
                "any_order": self.any_order.get(), "fuzzy": 0 if self.fuzzy.get() == "No" else int(self.fuzzy.get()),
                "important": self.important.get(), "sources": list(self.selected_sources()),
                # tutte le cartelle selezionate = tutte le monitorate, anche quelle aggiunte in futuro
                "folders": [] if len(folders) == len(self.cf_vars) else folders,
                "filters": self.raw_filters()}

    def load_spec(self, spec: dict):
        """Rimette nella pagina una ricerca salvata."""
        spec = {**searches.DEFAULT_SPEC, **spec}
        self.query.delete("1.0", "end")
        self.query.insert("1.0", spec["query"])
        for var, key in ((self.regex, "regex"), (self.boolean, "advanced"), (self.exact, "exact"),
                         (self.in_names, "in_names"), (self.any_order, "any_order"), (self.important, "important")):
            var.set(bool(spec[key]))
        self.fuzzy.set(str(spec["fuzzy"]) if spec["fuzzy"] else "No")
        for k, v in self.sources.items():
            v.set(k in spec["sources"])
        for d, v in self.cf_vars.items():
            v.set(not spec["folders"] or d in spec["folders"])
        f = spec["filters"] or {}
        self.date_field.set(tr("Creato") if f.get("date_field") == "created" else tr("Modificato"))
        for k, v in self.flt.items():
            v.set(f.get(k, ""))
        code = f.get("lang")
        if code and not self._langs_read and code not in self.lang_codes.values():
            self.lang_codes[lang_mod.name(code)] = code       # elenco delle lingue non ancora letto
        self.lang_var.set(next((n for n, c in self.lang_codes.items() if c == code), self.all_langs))
        self.refresh_languages()
        self.color_query()

    # ---------------------------------------------- ricerche salvate, export
    def update_saved_badge(self):
        n = self.app.saved.new_count()
        self.btn_saved.configure(text=tr("Ricerche salvate") + (f"  ({n} " + tr("nuovi") + ")" if n else ""),
                                 text_color=theme.WARN if n else theme.TEXT)

    def save_search(self):
        spec = self.spec()
        if getattr(self, "_auto_fuzzy", 0) and not spec["fuzzy"] and not spec["regex"]:
            spec["fuzzy"] = 1     # i risultati mostrati erano quelli tolleranti: si salva così
        if not spec["query"]:
            messagebox.showinfo(tr("Ricerca"), tr("Scrivi prima cosa cercare."))
            return
        try:
            searches.parse_filters(spec["filters"])
        except ValueError as exc:
            messagebox.showerror(tr("Ricerca"), str(exc))
            return
        saved_ui.SaveSearchDialog(self, self.app, spec)

    def open_saved(self):
        saved_ui.SavedSearchesWindow.open(self.app)

    def run_saved(self, item: dict, only_new: bool = False):
        """Apre una ricerca salvata: la rimette nella pagina e la esegue (only_new: solo i file nuovi)."""
        self.app.show("search")
        self.load_spec(item["spec"])
        new_ids = set(item.get("new") or [])

        def keep_new():
            self._rows = [x for x in self._rows if x[0]["id"] in new_ids]
            self._build_ext_bar(reset=True)
            self.show_results()
            self.set_notice(tr("Solo i file nuovi della ricerca salvata «{name}»", name=item["name"]))

        self.search(then=keep_new if only_new and new_ids else None)
        self.app.saved.mark_seen(item["id"])
        self.update_saved_badge()

    def export_results(self):
        if not self._rows:
            messagebox.showinfo(tr("Esporta"), tr("Nessun risultato da esportare: fai prima una ricerca."))
            return
        rows = [dict(r, snippet_text=r["snippet"] or r.get("long_snippet") or make_snippet(r["content"], g, 300))
                for r, g in self._visible_rows()]
        if not rows:
            messagebox.showinfo(tr("Esporta"), tr("Nessun risultato da esportare: fai prima una ricerca."))
            return
        export.ask_and_export(self, rows, kind="results",
                              title=self.query.get("1.0", "end").strip().splitlines()[0][:80])

    def selected_sources(self) -> tuple:
        chosen = tuple(k for k, v in self.sources.items() if v.get())
        return chosen or ("text",)

    def read_filters(self) -> dict:
        """Filtri di data (aaaa-mm-gg, anche solo aaaa o aaaa-mm), di dimensione (MB) e di lingua."""
        return searches.parse_filters(self.raw_filters())

    def open_regex_editor(self):
        current = self.query.get("1.0", "end").strip() if self.regex.get() else ""

        def use(pattern):
            self.regex.set(True)
            self.query.delete("1.0", "end")
            self.query.insert("1.0", pattern)
            self.search()

        RegexEditor(self, current, use, self.app.fonts)

    def check_all(self, value: bool):
        for v in self.cf_vars.values():
            v.set(value)

    def selected_folders(self) -> list[str]:
        return [cid for cid, v in self.cf_vars.items() if v.get()]

    def _read_raw(self, fn, done):
        """Testo del riquadro grezzo letto nell'altro thread; intanto sync_raw aspetta."""
        def ready(res):
            self._raw_wait = False
            mark, self._raw_mark = self._raw_mark, None
            done(res)
            if mark and self.raw_page == mark[0]:
                self._mark_raw(mark[1])
            elif mark and mark[0] != self._raw_asked:
                self.sync_raw(*mark)

        def failed(exc):
            self._raw_wait, self._raw_mark = False, None
            raise exc

        self._raw_wait, self._raw_mark = True, None
        self.app.work.read(f"raw{id(self)}", fn, ready, owner=self, error=failed)

    def _drop_raw(self):
        """Svuota il riquadro del testo e scarta quello che si stava leggendo."""
        if self._raw_wait:
            self.app.work.cancel(f"raw{id(self)}")
        self._raw_wait, self._raw_mark = False, None
        self._raw_args = self._raw_cur = None
        self.raw.delete("1.0", "end")
        self.raw_hits = []
        self.preview.raw_ready(0)

    @staticmethod
    def meta_raw(db, r: dict) -> str:
        """Risultato nei metadati: tutti i metadati del file, una riga, poi il testo estratto."""
        parts = [db.meta_text(r["sha256"]) or r["content"]]
        pages = db.get_document_text(r["sha256"], cap=SHOW_LIMIT)
        if pages:
            body = []
            for p in pages:
                label = p["label"] or tr("pagina {n}", n=p["page_no"])
                body.append(f"[{label}]\n{p['content']}" if len(pages) > 1 else p["content"])
            line = "\u2500" * 32
            parts.append(line + "\n" + tr("Testo estratto") + "\n" + line + "\n" + "\n\n".join(body))
        return "\n".join(parts)

    def show_raw(self, content: str, page_no, first: int | None = None):
        self._raw_args, self._raw_cur = (content, page_no, first), None
        content = unicodedata.normalize("NFC", content)  # anche per testi estratti prima della correzione
        shown = text_window(content, self.groups, first)
        self.raw.delete("1.0", "end")
        self.raw.insert("1.0", preview.wrap_for_display(shown))
        self.raw_hits = highlight(self.raw, shown, self.groups)
        if len(shown) < len(content):
            self.raw.insert("end", "\n\n" + tr("[Testo molto lungo: qui ne sono mostrati {n} caratteri su {total}, a "
                                              "partire dalla prima occorrenza. L'anteprima a destra lo mostra tutto.]",
                                              n=f"{len(shown):,}".replace(",", "."),
                                              total=f"{len(content):,}".replace(",", ".")))
        self.raw_page = page_no
        self.preview.raw_ready(len(self.raw_hits))

    def sync_raw(self, page_no: int, k: int):
        """Il testo raw segue l'occorrenza mostrata a destra: stessa pagina, k-esimo termine trovato."""
        if not self.current or self.current.get("source") == "meta":
            return      # metadati + testo intero: il riquadro non segue le pagine dell'anteprima
        if self._raw_wait:
            self._raw_mark = (page_no, k)       # testo in arrivo: si segna appena c'è
            return
        if page_no == self.raw_page:
            self._mark_raw(k)
            return
        sha, name = self.current["sha256"], self.current["original_name"]

        def show(pages):
            page = next((p for p in pages if p["page_no"] == page_no), None)
            if page is None:
                return
            self.show_raw(page["content"], page_no)
            label = page["label"] or tr("pagina {n}", n=page_no)
            self.say(f"{shorten(name, 60)}  –  {label}")

        self._raw_asked = page_no
        self._read_raw(lambda db: db.get_document_text(sha, page_no), show)
        self._raw_mark = (page_no, k)

    def step_raw(self, delta: int) -> tuple[int, int]:
        """Next or previous occurrence in the extracted text, when the preview has none to show."""
        n = len(self.raw_hits)
        k = (self._raw_cur[1] + delta) % n if self._raw_cur else 0 if delta > 0 else n - 1
        self._mark_raw(k)
        return k, n

    def _mark_raw(self, k: int):
        self._raw_cur = (self.raw_page, k)
        tb = self.raw._textbox
        tb.tag_remove("cur", "1.0", "end")
        if 0 <= k < len(self.raw_hits):
            pos, end = self.raw_hits[k]
            tb.tag_configure("cur", underline=True, borderwidth=2, relief="solid")
            tb.tag_add("cur", pos, end)
            tb.tag_raise("cur")
            tb.see(pos)

    def color_query(self):
        """Sfondo di ogni riga non vuota della textarea con il suo colore."""
        tb = self.query._textbox
        for tag in tb.tag_names():
            if tag.startswith("line"):
                tb.tag_remove(tag, "1.0", "end")
        n_lines = int(tb.index("end-1c").split(".")[0])
        gi = 0
        for ln in range(1, n_lines + 1):
            if not tb.get(f"{ln}.0", f"{ln}.end").strip():
                continue
            tag = f"line{gi}"
            tb.tag_configure(tag, background=preview.color(gi), foreground="#000000")
            tb.tag_add(tag, f"{ln}.0", f"{ln}.end")
            gi += 1

    NOTICE_ALERT_BG = "#D32F2F"   # rosso pieno: leggibile con testo bianco nel tema chiaro e scuro

    def set_notice(self, text: str = "", alert: bool = False):
        """Avviso accanto a "Esporta risultati...". alert=True: testo bianco su sfondo rosso,
        con qualche lampeggio quando compare (es. risultati mostrati con 1 errore tollerato)."""
        if self._notice_job is not None:
            try:
                self.after_cancel(self._notice_job)
            except tk.TclError:
                pass
            self._notice_job = None
        if text:
            self.notice.pack(fill="x", pady=(0, 4), before=self.ext_row)
        else:
            self.notice.pack_forget()      # no empty line above the results
        if not alert or not text:
            self.notice.configure(text=f"  {text}  " if text else "", text_color=theme.MARK_TEXT,
                                  fg_color=theme.MARK_BG if text else "transparent")
            return
        self.notice.configure(text=f"  ⚠  {text}  ", fg_color=self.NOTICE_ALERT_BG, text_color="#FFFFFF")
        self._blink_notice(6)

    def _blink_notice(self, left: int):
        """Alterna rosso pieno / testo rosso su sfondo trasparente; finisce sempre sul rosso pieno."""
        if left <= 0 or not self.winfo_exists():
            self._notice_job = None
            return
        on = left % 2 == 0
        self.notice.configure(fg_color="transparent" if on else self.NOTICE_ALERT_BG,
                              text_color=self.NOTICE_ALERT_BG if on else "#FFFFFF")
        self._notice_job = self.after(280, lambda: self._blink_notice(left - 1))

    def say(self, text: str, mark: bool = False):
        """Riga sopra il testo estratto. mark=True: messaggio della ricerca (in corso, nessun risultato...), nero su
        bianco in entrambi i temi; altrimenti il percorso del risultato scelto, con i colori normali."""
        mark = mark and bool(text)
        self.lbl.configure(text=f"  {text}  " if mark else text, fg_color=theme.MARK_BG if mark else "transparent",
                           text_color=theme.MARK_TEXT if mark else theme.TEXT)
        self.lbl.pack_configure(fill="none" if mark else "x", anchor="w")       # sfondo solo dietro al testo

    def search(self, then=None):
        """then: funzione da chiamare quando i risultati sono in tabella (non per le ricerche regex)."""
        q = self.query.get("1.0", "end").strip()
        self.color_query()
        if not q or not self.app.ensure_db():
            return
        folders = self.selected_folders()
        if not folders:
            messagebox.showinfo(tr("Ricerca"), tr("Seleziona almeno una cartella nella lista a sinistra."))
            return
        try:
            self.filters = self.read_filters()
        except ValueError as exc:
            messagebox.showerror(tr("Ricerca"), str(exc))
            return
        self.set_notice("")
        self._cancel_regex()
        if self.regex.get():
            return self.search_regex(q, folders)
        preview.exact_words = self.exact.get()
        # "Cerca frase esatta": ogni riga è una frase di parole intere, una dopo l'altra.
        # Nessun risultato: si riprova da soli tollerando 1 errore di battitura o di OCR
        self._job = searches.Background(self.app.db, self.spec(), self.app.cfg.watch_dirs, self.app.call_in_gui,
                                        lambda job: self._search_done(job, then), on_row=_prepare_row)
        self.after(250, self._search_tick, self._job)

    def _search_tick(self, job):
        """Ricerca che dura più di un attimo: via i risultati vecchi, tempo trascorso e "Ferma ricerca"."""
        if self._job is not job or not self.winfo_exists():
            return
        if not self.btn_stop.winfo_manager():
            self._clear_results()
            self.btn_stop.pack(side="left", padx=(8, 0))
        text = tr("Nessun risultato esatto: cerco anche con 1 errore...") if job.retrying else tr("Ricerca in corso...")
        self.say(f"{text} {int(time.monotonic() - job.t0)} s · {tr('Attendi...')}", mark=True)
        self.after(500, self._search_tick, job)

    def _clear_results(self):
        self.tree.delete(*self.tree.get_children())
        self.results.clear()
        self._rows = []
        self._sort = None
        self.current = None
        self._drop_raw()
        self._build_ext_bar(reset=True)

    def _search_done(self, job, then):
        if self._job is not job or not self.winfo_exists():
            return                      # sostituita da un'altra ricerca
        self._job = None
        self.btn_stop.pack_forget()
        if job.stopped or job.error:
            self._clear_results()
            self.say("")
            if job.error:
                messagebox.showerror(tr("Ricerca"), tr("Ricerca non valida:\n{exc}", exc=job.error))
            else:
                self.set_notice(tr("Ricerca fermata"))
            return
        res = job.result
        self.groups = res.groups
        self._auto_fuzzy = res.fuzzy_used
        if res.fuzzy_used:
            self.set_notice(tr("Nessun risultato esatto: mostrati quelli con 1 errore di battitura o di OCR"), alert=True)
        self._rows = res.rows
        self._sort = None
        self._build_ext_bar(reset=True)
        self._drop_raw()                 # prima: show_results seleziona il primo risultato e riempie il testo
        self.show_results()
        if then:
            then()

    def _cells(self, r: dict) -> tuple:
        page = r["label"] or str(r["page_no"])
        return (theme.level_mark(r.get("level")), r["original_name"], self._ext_of(r)[1:].upper(),
                os.path.dirname(r["path"]), page,
                f"{r['score']:.1f}", fmt_time(r.get("ctime")), fmt_time(r.get("mtime")))

    def _insert_row(self, r: dict, groups: list) -> str:
        snip = r["snippet"] or r.get("row_snippet") or make_snippet(r["content"], groups, 160)
        iid = self.tree.insert("", "end", values=self._cells(r) + (snip,), groups=groups,
                               level=r.get("level") or 0, path=r.get("path") or "")
        self.results[iid] = r
        return iid

    def show_results(self, select_first: bool = True, keep: dict | None = None):
        """keep: risultato che resta selezionato dopo aver ridisegnato la tabella (senza ricaricare
        testo e anteprima, che sono già i suoi)."""
        self.tree.delete(*self.tree.get_children())
        self.results.clear()
        visible = self._visible_rows()
        for r, groups in visible:
            self._insert_row(r, groups)
        docs = len({r["sha256"] for r, _g in visible})
        if any(r["doc_type"] in preview.WORD_TYPES for r, _g in visible):
            wordworker.server.warm()        # Word is ready by the time one of them is chosen
        text = tr("{n} risultati in {docs} documenti", n=len(visible), docs=docs)
        if len(visible) != len(self._rows):
            text += " · " + tr("filtro per estensione: {n} di {total}", n=len(visible), total=len(self._rows))
        self.say(text if self._rows else tr("Nessun risultato"), mark=True)
        self.tree.set_header(*(self._sort or (None, False)))
        kids = self.tree.get_children()
        same = next((i for i in kids if self.results[i] is keep), None) if keep is not None else None
        if same is not None:
            self._reselect = keep
            self.tree.selection_set(same)
            self.tree.focus(same)
            self.tree.see(same)
            self.after(300, lambda: setattr(self, "_reselect", None))
        elif kids and select_first:
            self.tree.selection_set(kids[0])
            self.tree.focus(kids[0])

    def _column_resized(self, name: str, width: int):
        self.app.cfg.result_columns[name] = width
        self.app.save_config()

    def sort_results(self, col: int):
        """Clic sull'intestazione: A-Z, di nuovo Z-A (la colonna Estratto non si ordina)."""
        if col >= len(ResultsList.COLUMNS) - 1 or not self._rows:
            return
        rev = not self._sort[1] if self._sort and self._sort[0] == col else False
        self._sort = (col, rev)
        full = [x for x in self._rows if str(self._cells(x[0])[col]).strip()]
        empty = [x for x in self._rows if not str(self._cells(x[0])[col]).strip()]
        date = ResultsList.DATES.get(ResultsList.COLUMNS[col][0])
        full.sort(key=lambda x: x[0][date] if date else _sort_value(self._cells(x[0])[col]), reverse=rev)
        self._rows = full + empty
        self.show_results(keep=self.current)

    # ------------------------------------------------- filtro per estensione
    @staticmethod
    def _ext_of(r: dict) -> str:
        return os.path.splitext(r.get("original_name") or r.get("path") or "")[1].lower()

    def _visible_rows(self) -> list[tuple[dict, list]]:
        """Risultati mostrati: quelli delle estensioni selezionate nei pulsanti sopra la tabella."""
        if not self._ext_off:
            return self._rows
        return [x for x in self._rows if self._ext_of(x[0]) not in self._ext_off]

    def _build_ext_bar(self, reset: bool = False):
        """Un pulsante per ogni estensione presente nei risultati (con il numero di risultati):
        acceso = mostrata, spento = nascosta. Con una ricerca nuova tornano tutte accese."""
        for w in self.ext_bar.winfo_children():
            w.destroy()
        self._ext_btns, self._ext_extra = {}, []
        counts: dict[str, int] = {}
        for r, _g in self._rows:
            e = self._ext_of(r)
            counts[e] = counts.get(e, 0) + 1
        self._ext_off = set() if reset else self._ext_off & set(counts)
        if not counts:
            self.ext_bar.configure(height=1)
            return
        small = {"height": 24, "font": self.app.fonts.small}
        if len(counts) > 2:
            for text, value in ((tr("Tutte"), True), (tr("Nessuna"), False)):
                b = ctk.CTkButton(self.ext_bar, text=text, width=60, fg_color=theme.NEUTRAL,
                                  hover_color=theme.NEUTRAL_HOVER, command=lambda v=value: self._ext_all(v), **small)
                self._ext_extra.append(b)
        for e, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])):
            name = e or tr("senza estensione")
            self._ext_btns[e] = ctk.CTkButton(self.ext_bar, text=f"{name}  {n}", width=40,
                                              command=lambda x=e: self._toggle_ext(x), **small)
        self._paint_ext()
        self._ext_width = 0
        self.after_idle(self._flow_ext)

    def _flow_ext(self, width: int | None = None):
        """Dispone i pulsanti su più righe secondo la larghezza disponibile."""
        buttons = self._ext_extra + list(self._ext_btns.values())
        if not buttons:
            return
        width = width or self.ext_bar.winfo_width()
        if width <= 1 or width == self._ext_width:
            return
        self._ext_width = width
        row = col = used = 0
        for b in buttons:
            w = b.winfo_reqwidth() + 4
            if col and used + w > width:
                row, col, used = row + 1, 0, 0
            b.grid(row=row, column=col, padx=(0, 4), pady=(0, 4), sticky="w")
            col, used = col + 1, used + w

    def _paint_ext(self):
        for e, b in self._ext_btns.items():
            on = e not in self._ext_off
            b.configure(fg_color=theme.BTN if on else theme.NEUTRAL,
                        hover_color=theme.BTN_HOVER if on else theme.NEUTRAL_HOVER,
                        text_color=theme.BTN_TEXT if on else theme.TEXT_DIM)

    def _toggle_ext(self, ext: str):
        self._ext_off ^= {ext}
        self._paint_ext()
        self.show_results(keep=self.current)

    def _ext_all(self, on: bool):
        self._ext_off = set() if on else set(self._ext_btns)
        self._paint_ext()
        self.show_results(keep=self.current)

    # ------------------------------------------------------------- regex
    def search_regex(self, pattern: str, folders: list[str]):
        """Ricerca regex in un processo separato (vedi regexworker): un pattern lento su un testo lungo non
        congela la finestra, i risultati si contano man mano e la ricerca si può fermare."""
        pattern = " ".join(x.strip() for x in pattern.splitlines() if x.strip())
        err = regex_error(pattern)
        if err:
            messagebox.showerror(tr("Ricerca"), tr("Regex non valida: {err}", err=err))
            return
        self.tree.delete(*self.tree.get_children())
        self.results.clear()
        self._rows = []
        self._build_ext_bar(reset=True)
        job = {"db": str(self.app.cfg.db_file), "spec": self.spec(), "folders": list(self.app.cfg.watch_dirs),
               "limit": 500, "parent": os.getpid()}
        try:
            proc = regexworker.start(job)
        except OSError as exc:
            messagebox.showerror(tr("Ricerca"), tr("Ricerca non valida:\n{exc}", exc=exc))
            return
        rows: list[dict] = []
        self._rx_proc, self._rx_rows, self._rx_t0 = proc, rows, time.monotonic()
        self._rx_groups = [[preview.RawRegex(pattern)]]
        self._sort = None
        self.current = None
        self._raw_args = self._raw_cur = None
        self.raw.delete("1.0", "end")
        self.raw_hits = []
        self.preview.raw_ready(0)
        self.btn_stop.pack(side="left", padx=(8, 0))

        def reader():
            status = None
            for kind, data in regexworker.read(proc):
                if kind == "row":
                    rows.append(data)
                else:
                    status = (kind, data)
                    break
            try:
                proc.wait(timeout=5)
            except Exception:  # noqa: BLE001
                proc.kill()
            self.app.events.put((self._regex_done, (proc, rows, status)))

        threading.Thread(target=reader, daemon=True, name="regex-search").start()
        self._regex_tick(proc)

    def _regex_tick(self, proc):
        """Mentre la ricerca lavora: secondi trascorsi e risultati trovati finora."""
        if self._rx_proc is not proc or not self.winfo_exists():
            return
        self._regex_take_rows()
        self.say(tr("Ricerca regex in corso...") + " " + tr(
            "{s} s · {n} risultati finora", s=int(time.monotonic() - self._rx_t0), n=len(self._rx_rows))
                 + " · " + tr("Attendi..."), mark=True)
        self.after(500, self._regex_tick, proc)

    def _regex_take_rows(self):
        """Mette in tabella i risultati arrivati dal processo dall'ultima volta (man mano che li trova)."""
        new = self._rx_rows[len(self._rows):]
        if not new:
            return
        first = not self._rows
        for r in new:
            self._rows.append((r, self._rx_groups))
            if self._ext_of(r) not in self._ext_off:
                self._insert_row(r, self._rx_groups)
        self._build_ext_bar()
        kids = self.tree.get_children()
        if first and kids:
            self.tree.selection_set(kids[0])
            self.tree.focus(kids[0])

    def stop_regex(self):
        """Pulsante "Ferma ricerca". Regex: chiude il processo; restano i risultati trovati fin lì."""
        if self._job is not None:
            self._job.stop()
        proc = self._rx_proc
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass

    def _cancel_regex(self):
        """Una ricerca nuova sostituisce quella in corso, regex o normale (i suoi risultati si scartano)."""
        job, self._job = self._job, None
        if job is not None:
            job.stop()
            self.btn_stop.pack_forget()
        proc, self._rx_proc = self._rx_proc, None
        if proc is not None:
            try:
                proc.kill()
            except OSError:
                pass
            self.btn_stop.pack_forget()

    def _regex_done(self, proc, rows, status):
        if proc is not self._rx_proc:
            return                      # sostituita da un'altra ricerca
        self._rx_proc = None
        self.btn_stop.pack_forget()
        if status and status[0] == "error":
            self.say("")
            messagebox.showerror(tr("Ricerca"), tr("Ricerca non valida:\n{exc}", exc=status[1]))
            return
        if status is None:              # processo chiuso prima della fine (Ferma ricerca)
            self.set_notice(tr("Ricerca regex fermata: mostrati i risultati trovati fin qui"))
        self._regex_take_rows()
        if self._sort is None:          # dal più ricco di occorrenze (se non hai già scelto un ordine)
            self._rows.sort(key=lambda x: -x[0]["score"])
        self._build_ext_bar()
        self.show_results(keep=self.current)
        if not self._rows:
            self.say(tr("Nessun risultato"), mark=True)

    def on_select(self, _e=None):
        sel = self.tree.selection()
        if not sel:
            return
        r = self.results[sel[0]]
        if getattr(self, "_reselect", None) is r:
            self._reselect = None          # tabella ridisegnata: stesso risultato, niente da ricaricare
            return
        if r.get("matches") is not None:
            self.groups = self._rx_groups  # regex: si evidenzia tutto ciò che corrisponde all'espressione
        self.current = r
        if r.get("source") != "meta" and r["content"] is not None:
            if self._raw_wait:
                self._drop_raw()
            self.show_raw(r["content"], r["page_no"], first=r.get("first"))
        else:
            self._drop_raw()
            meta, self._raw_asked = r.get("source") == "meta", r["page_no"]
            self._read_raw((lambda db: self.meta_raw(db, r)) if meta else (lambda db: row_text(db, r)),
                           lambda text: self.show_raw(text, None if meta else r["page_no"], first=r.get("first")))
        page = r["label"] or tr("pagina {n}", n=r["page_no"])
        text = f"{shorten(r['path'], 90)}  –  {page}  ({r['method']})"
        if r.get("matches") is not None:
            # regex: un risultato per pagina o foglio intero (un foglio Excel = una riga, anche se lungo
            # centinaia di pagine di anteprima); qui si dice quante occorrenze contiene
            text = (f"{shorten(r['path'], 60)}  –  {page}  ·  "
                    + tr("{n} occorrenze in questo foglio/pagina: scorrile con ◀ Occorrenze ▶",
                         n=f"{int(r['score']):,}".replace(",", ".")))
        self.say(text)
        self.preview.show(r, self.groups)
        self._raise_panes()

    def _raise_panes(self):
        """The detached panes may be behind the main window: choosing a result brings them forward (no focus)."""
        if sys.platform == "win32":
            import ctypes

            pid = ctypes.c_ulong()
            front = ctypes.windll.user32.GetForegroundWindow()
            if front and ctypes.windll.user32.GetWindowThreadProcessId(front, ctypes.byref(pid)) \
                    and pid.value != os.getpid():
                return                      # the user is in another program: nothing jumps in front of it
        # text and preview first: where windows overlap, they do not cover the results or the form in use
        order = [w for w in ("raw", "preview", "form", "results") if w in self.windows]
        used = self._focus()
        used = used.winfo_toplevel() if used is not None else None
        order.sort(key=lambda w: self.windows[w] is used)
        for which in order:
            win = self.windows[which]
            if win.winfo_exists() and win.state() == "iconic":
                if which != "form":             # minimized on purpose: it has nothing new to show
                    win.show_again()
            elif win.winfo_exists() and win.state() != "withdrawn":
                win.lift()


# ======================================================================
class DocumentsPage(ctk.CTkFrame):
    """Elenco dei file indicizzati (restano al loro posto): filtro per nome, stato e cartella, anteprima.
    Con important=True è la scheda "Importanti": solo i file a cui è stato dato un colore, con la nota."""

    COLUMNS = [("level", "Imp.", 84), ("name", "Nome", 260), ("folder", "Cartella", 240), ("type", "Tipo", 60),
               ("status", "Stato", 110), ("lang", "Lingua", 90), ("pages", "Pagine", 60), ("ocr", "OCR", 45),
               ("chars", "Caratteri", 80),
               ("created", "Creato", 128), ("modified", "Modificato", 128), ("hash", "SHA-256", 200)]
    IMPORTANT_COLUMNS = [("level", "Imp.", 84), ("name", "Nome", 260), ("note", "Nota", 300),
                         ("folder", "Cartella", 240), ("created", "Creato", 128), ("modified", "Modificato", 128),
                         ("type", "Tipo", 60), ("lang", "Lingua", 90)]

    def __init__(self, master, app: "App", important: bool = False):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.important = important
        self.rows: dict[str, dict] = {}
        self.all_rows: list[dict] = []
        self._late: dict | None = None        # colori e note cambiati mentre si legge l'elenco
        self._fill = None                     # righe ancora da mettere nella tabella
        self._fill_sort = None                # ordine con cui sono state preparate
        self._touched: set[int] = set()       # documenti cambiati dopo averle preparate
        self._keep: set[int] = set()          # documenti da riselezionare mentre si riempie
        self._shown: list | None = None       # righe della tabella, con le loro celle
        self.ALL = tr("Tutti")
        self.status_names = {self.ALL: None, tr("Indicizzati"): "done", tr("In coda"): "pending",
                             tr("Saltati"): "skipped", tr("Errori"): "error"}
        self.filter = tk.StringVar(value=self.ALL)
        self.text_filter = tk.StringVar()
        self._filter_job = None

        head = ctk.CTkFrame(self, fg_color="transparent")
        head.pack(fill="x", pady=(0, 4 if important else 12))
        ctk.CTkLabel(head, text=tr("Importanti") if important else tr("Documenti"), font=app.h1).pack(side="left")
        self.big_panel = None
        if not important:
            # file oltre il limite di dimensione: si analizzano solo dopo l'approvazione, in una vista a parte
            self.btn_big = ctk.CTkButton(head, text=tr("File grandi"), width=150, fg_color=theme.NEUTRAL,
                                         hover_color=theme.NEUTRAL_HOVER, command=self.toggle_big)
            self.btn_big.pack(side="left", padx=(18, 0))
        if important:
            ctk.CTkLabel(self, text=tr("I documenti a cui hai dato un colore di importanza. Il colore e la nota si "
                                       "scelgono nell'anteprima, sotto il nome del file."),
                         text_color=theme.TEXT_DIM, anchor="w").pack(fill="x", pady=(0, 10))
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(bar, text=tr("Cerca nel nome:")).pack(side="left", padx=(0, 6))
        entry = ctk.CTkEntry(bar, textvariable=self.text_filter, width=220)
        entry.pack(side="left")
        entry.bind("<KeyRelease>", lambda e: self._schedule_filter())
        if not important:
            ctk.CTkSegmentedButton(bar, values=list(self.status_names), variable=self.filter,
                                   command=lambda _v: self.refresh()).pack(side="left", padx=(12, 0))
        ctk.CTkLabel(bar, text=tr("Cartella:")).pack(side="left", padx=(12, 6))
        self.cf_filter = tk.StringVar(value=self.ALL)
        self.cf_menu = ctk.CTkOptionMenu(bar, variable=self.cf_filter, values=[self.ALL], width=200,
                                         dynamic_resizing=False, command=lambda _v: self.refresh())
        self.cf_menu.pack(side="left")
        ctk.CTkButton(bar, text=tr("Aggiorna"), command=self.refresh).pack(side="left", padx=8)
        # actions on the selected documents: on the title row, which has room for them; in a single row
        # with the filters they were pushed out of the window on narrow or zoomed screens
        actions = ctk.CTkFrame(head, fg_color="transparent")
        actions.pack(side="right")
        ctk.CTkButton(actions, text=tr("Esporta..."), width=110, fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER, command=self.export).pack(side="right", padx=(8, 0))
        ctk.CTkButton(actions, text=tr("Rianalizza"), fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=self.reanalyse).pack(side="right")
        ctk.CTkButton(actions, text=tr("Mostra in Esplora risorse"), fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER, command=self.reveal).pack(side="right", padx=8)
        self.actions = actions

        self.bar = bar
        px = lambda n: theme.px(self, n)       # plain tk PanedWindow sizes are physical pixels
        hpane = tk.PanedWindow(self, orient="horizontal", sashwidth=px(6), bd=0, bg=theme.BG)
        hpane.pack(fill="both", expand=True)
        self.hpane = hpane
        if not important:
            self.big_panel = BigFilesPanel(self, app, self._big_changed)
        left = ctk.CTkFrame(hpane, fg_color="transparent")
        self.tree = make_tree(left, self.IMPORTANT_COLUMNS if important else self.COLUMNS)
        self.tree.configure(selectmode="extended")  # Ctrl / Maiusc + clic per selezionare più documenti
        if important:
            self.tree._sort = ("level", True)       # i più importanti in alto
        attach_tree_tooltip(self.tree, self._tooltip)
        self.tree.container.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.on_select)
        self.tree.bind("<Double-1>", self._double)
        self.tree.bind("<ButtonRelease-1>", self._folder_click, add="+")
        self.tree.bind("<Motion>", self._folder_cursor, add="+")
        self.tree.bind("<Control-a>", lambda e: (self._all_rows_in(), self.tree.selection_set(self.tree.get_children()), "break")[-1])
        self.count = ctk.CTkLabel(left, text="", anchor="w")
        self.count.pack(fill="x", pady=(6, 0))
        self.preview = PreviewPanel(hpane, app)
        hpane.add(left, minsize=px(360), width=px(720))
        hpane.add(self.preview, minsize=px(420))

    # ------------------------------------------------------- file grandi
    def toggle_big(self):
        """Passa dall'elenco dei documenti alla sezione "File grandi" e ritorno."""
        showing = bool(self.big_panel.winfo_ismapped())
        if showing:
            self.big_panel.pack_forget()
            self.actions.pack(side="right")
            self.bar.pack(fill="x", pady=(0, 10))
            self.hpane.pack(fill="both", expand=True)
            self.refresh()
        else:
            self.bar.pack_forget()
            self.actions.pack_forget()
            self.hpane.pack_forget()
            self.big_panel.pack(fill="both", expand=True)
            self.big_panel.refresh()
        self._big_changed()

    def _big_changed(self):
        if self.big_panel is None or not self.app.ensure_db(quiet=True):
            return
        if self.big_panel.winfo_ismapped():
            self.btn_big.configure(text="\u2190 " + tr("Documenti"), fg_color=theme.BTN, hover_color=theme.BTN_HOVER)
            return
        limit = self.app.cfg.max_file_mb * 1024 * 1024
        self.app.work.read(f"bign{id(self)}", lambda db: sum(1 for r in db.big_files(limit) if r["big"] != 2),
                           self._big_count, owner=self)

    def _big_count(self, n: int):
        if self.big_panel.winfo_ismapped():
            return
        self.btn_big.configure(text=tr("File grandi") + (f"  ({n})" if n else ""),
                               fg_color=theme.WARN_BTN if n else theme.NEUTRAL,
                               hover_color=theme.WARN_BTN_HOVER if n else theme.NEUTRAL_HOVER)

    # ------------------------------------------------------------ elenco
    def refresh(self):
        if not self.app.ensure_db(quiet=True):
            return
        self._big_changed()
        if self.big_panel is not None and self.big_panel.winfo_ismapped():
            self.big_panel.refresh()
            return
        status = None if self.important else self.status_names.get(self.filter.get())
        dirs = list(self.app.cfg.watch_dirs)
        self.cf_menu.configure(values=[self.ALL] + dirs)
        if self.cf_filter.get() not in dirs:
            self.cf_filter.set(self.ALL)
        folder = self.cf_filter.get() if self.cf_filter.get() in dirs else None
        important, self._late = self.important, {}
        self.app.work.read(f"docs{id(self)}", lambda db: db.list_documents(status, folder, limit=200000,
                                                                          important=important), self._listed, owner=self)

    def _listed(self, rows: list[dict]):
        late, self._late = self._late, None
        for r in rows if late else ():
            if r["id"] in late:                # colore o nota cambiati mentre si leggeva l'elenco
                r["level"], r["note"] = late[r["id"]]
        self.all_rows = rows
        self.apply_filter()

    def _schedule_filter(self):
        if self._filter_job:
            self.after_cancel(self._filter_job)
        self._filter_job = self.after(200, self.apply_filter)

    def _values(self, r: dict) -> tuple:
        cells = {"level": theme.level_mark(r["level"]), "name": r["original_name"],
                 "note": (r["note"] or "").replace("\n", " "), "folder": os.path.dirname(r["path"]),
                 "type": r["doc_type"], "status": tr(r["status"]), "pages": r["page_count"] or "",
                 "ocr": r["ocr_pages"] or "", "chars": r["char_count"] or "", "created": fmt_time(r["ctime"]),
                 "modified": fmt_time(r["mtime"]), "hash": r["sha256"], "lang": lang_mod.name(r.get("lang"))}
        return tuple(cells[k] for k, _t, _w in (self.IMPORTANT_COLUMNS if self.important else self.COLUMNS)
                     if k != "level")    # l'importanza è la colonna #0, con i pallini colorati

    def _folder_row(self, e):
        """Row data when the mouse is on a cell of the Folder column, else None."""
        if self.tree.identify_region(e.x, e.y) != "cell":
            return None
        col, iid = self.tree.identify_column(e.x), self.tree.identify_row(e.y)
        if not iid or col == "#0":
            return None
        cols = self.tree["columns"]
        ci = int(col[1:]) - 1
        if ci >= len(cols) or cols[ci] != "folder":
            return None
        return self.rows.get(iid)

    def _folder_click(self, e):
        """A click on the Folder cell opens the folder in Explorer with the file selected
        (not with Ctrl/Shift, which extend the selection)."""
        if e.state & 0x0005:
            return
        r = self._folder_row(e)
        if r:
            reveal_once(r["path"])

    def _folder_cursor(self, e):
        self.tree.configure(cursor="hand2" if self._folder_row(e) else "")

    def _double(self, e):
        if self._folder_row(e):
            return "break"          # the click already opened the folder
        self.preview.open_original()

    def _tooltip(self, iid, col):
        r = self.rows.get(iid)
        if not r:
            return None
        if col == "name":
            return r["path"]
        if col == "folder":
            return os.path.dirname(r["path"])
        if col == "#0" and r.get("level"):
            return tr(theme.LEVEL_NAMES[r["level"]])
        return None

    def apply_filter(self):
        """Mostra i documenti il cui nome contiene tutte le parole scritte (senza accenti/maiuscole)."""
        if self.app.work is None:
            return
        shown, self._touched = self._shown, set()
        words, rows, sort = [fold(w) for w in self.text_filter.get().split()], self.all_rows, self.tree._sort
        keys = [k for k, _t, _w in (self.IMPORTANT_COLUMNS if self.important else self.COLUMNS) if k != "level"]

        def prepare(_db):
            """Righe e celle da mostrare, già in ordine (con decine di migliaia di file richiede tempo)."""
            out = [(r, self._values(r)) for r in rows
                   if not words or all(w in fold(r["original_name"]) for w in words)]
            if sort:
                col, rev = sort
                at = keys.index(col) if col in keys else None
                out = sorted_items([(str(x[0]["level"] or "") if at is None else x[1][at], x) for x in out], rev)
            return out, out == shown

        self.app.work.read(f"fill{id(self)}", prepare, lambda res: self._fill_start(*res, bool(words), sort), owner=self)

    FIRST, STEP = 200, 100      # righe messe subito nella tabella, poi per volta

    def _fill_start(self, out: list, same: bool, filtered: bool, sort):
        shown = (tr("{n} documenti su {total}", n=len(out), total=len(self.all_rows)) if filtered
                 else tr("{n} documenti", n=len(out)))
        self.count.configure(text=shown)
        if same and self._fill is None and self._shown is not None and sort == self._fill_sort:
            return                          # stesso elenco già mostrato
        self._keep = {self.rows[i]["id"] for i in self.tree.selection() if i in self.rows} | (
            self._keep if self._fill else set())
        self._shown = out
        self._fill, self._fill_sort = iter(out), sort
        self.tree._resort = self.apply_filter
        old = self.tree.get_children()
        self.tree.delete(*old)
        self.rows.clear()
        if sort:
            sort_arrows(self.tree)
        self._fill_rows(self.FIRST, self._fill)

    def _fill_rows(self, n: int | None, fill):
        """Aggiunge le prossime n righe; il resto dopo, così la finestra risponde sempre."""
        if fill is not self._fill or not self.winfo_exists():
            return
        end = time.monotonic() + 0.02
        k = 0
        for r, values in fill:
            if r["id"] in self._touched:       # colore o nota cambiati dopo aver preparato le celle
                values = self._values(r)
            tags = (f"lvl{r['level']}",) if r["level"] else ()
            iid = self.tree.insert("", "end", values=values, tags=tags)
            set_level(self.tree, iid, r["level"])
            self.rows[iid] = r
            if r["id"] in self._keep:
                self.tree.selection_add(iid)
            k += 1
            if n is not None and k >= n and time.monotonic() > end:
                self.after(5, self._fill_rows, self.STEP, fill)
                return
        self._fill, self._keep = None, set()
        self.tree._resort = None

    def _all_rows_in(self):
        """Per le azioni su tutto l'elenco: aggiunge subito le righe che mancano ancora."""
        if self._fill is not None:
            self._fill_rows(None, self._fill)

    def export(self):
        """Esporta l'elenco come è mostrato (filtro e ordine compresi), con importanza e note."""
        self._all_rows_in()
        rows = [self.rows[i] for i in self.tree.get_children() if i in self.rows]
        if not rows:
            messagebox.showinfo(tr("Esporta"), tr("L'elenco è vuoto."))
            return
        export.ask_and_export(self, rows, kind="documents", title=tr("Importanti") if self.important else tr("Documenti"))

    def update_row(self, path_id: int, level: int, note: str):
        if self._late is not None:
            self._late[path_id] = (level, note or None)
        self._touched.add(path_id)
        self._shown = None                    # la tabella non è più quella preparata: la prossima si rifà
        for iid, r in self.rows.items():
            if r["id"] == path_id:
                r["level"], r["note"] = level, note or None
                self.tree.item(iid, values=self._values(r), tags=(f"lvl{level}",) if level else ())
                set_level(self.tree, iid, level)
        for r in self.all_rows:
            if r["id"] == path_id:
                r["level"], r["note"] = level, note or None

    # ---------------------------------------------------------- anteprima
    def on_select(self, _e=None):
        sel = self.tree.selection()
        if len(sel) != 1:
            return
        r = dict(self.rows[sel[0]])
        r.setdefault("page_no", 1)
        r.setdefault("label", None)
        self.preview.show(r, [])

    def reveal(self):
        sel = self.tree.selection()
        if sel:
            reveal(self.rows[sel[0]]["path"])

    def reanalyse(self):
        """Estrae di nuovo il testo dei documenti selezionati (es. dopo aver cambiato modello OCR)."""
        sel = self.tree.selection()
        if not sel:
            messagebox.showinfo(tr("Documenti"), tr("Seleziona uno o più documenti."))
            return
        shas = {self.rows[i]["sha256"] for i in sel}

        def save(db):
            with db.transaction() as c:
                c.executemany("UPDATE files SET status='pending', error=NULL WHERE sha256=?", [(x,) for x in shas])

        def done(_res):
            self.app.wake_indexer()
            if self.winfo_exists():
                self.refresh()

        self.app.work.write(save, done)


# ======================================================================
class BigFilesPanel(ctk.CTkFrame):
    """Sezione "File grandi" di Documenti: i file oltre il limite di dimensione non si analizzano da soli.
    Sopra quelli in attesa (Analizza = in coda come un file normale, Blocca = messo da parte), sotto quelli
    bloccati (Sblocca = torna sopra)."""

    def __init__(self, master, app: "App", changed):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.changed = changed
        self._shown = None
        self._waiting: list[str] = []         # contenuti in attesa mostrati nell'elenco
        self.note = ctk.CTkLabel(self, text="", text_color=theme.TEXT_DIM, anchor="w", justify="left")
        self.note.pack(fill="x", pady=(0, 10))
        self.blocks = {}
        for key, title in (("wait", "In attesa di approvazione"), ("lock", "Bloccati")):
            head = ctk.CTkFrame(self, fg_color="transparent")
            head.pack(fill="x", pady=(4, 4))
            self.lbl = ctk.CTkLabel(head, text=tr(title), font=app.fonts.bold, anchor="w")
            self.lbl.pack(side="left")
            if key == "wait":
                self.btn_all = ctk.CTkButton(head, text=tr("Autorizza tutti"), width=150, command=self._approve_all)
                self.btn_all.pack(side="right")
            box = ctk.CTkScrollableFrame(self, fg_color=theme.PANEL, border_width=1, border_color=theme.BORDER,
                                         corner_radius=8)
            box.pack(fill="both", expand=True, pady=(0, 10))
            box.grid_columnconfigure(0, weight=1)
            self.blocks[key] = (box, self.lbl, title)

    def refresh(self):
        if not self.app.ensure_db(quiet=True):
            return
        mb = self.app.cfg.max_file_mb
        self.app.work.read(f"big{id(self)}", lambda db: db.big_files(mb * 1024 * 1024),
                           lambda rows: self._show_files(mb, rows), owner=self)

    def _show_files(self, mb: int, rows: list[dict]):
        shown = (mb, [(r["sha256"], r["big"], r["path"]) for r in rows])
        if shown == self._shown:
            return
        self._shown = shown
        self.note.configure(text=tr(
            "I file più grandi di {mb} MB non vengono analizzati da soli: decidi tu. \"Analizza\" li mette in coda "
            "come file normali (i testi enormi, es. CSV da GB, vengono letti a pezzi senza bloccare il programma; "
            "l'indice può crescere molto). \"Blocca\" li mette da parte.", mb=mb))
        groups = {"wait": [r for r in rows if r["big"] != 2], "lock": [r for r in rows if r["big"] == 2]}
        self._waiting = [r["sha256"] for r in groups["wait"]]
        self.btn_all.configure(state="normal" if self._waiting else "disabled")
        empty = {"wait": "Nessun file in attesa.", "lock": "Nessun file bloccato."}
        for key, (box, lbl, title) in self.blocks.items():
            for w in box.winfo_children():
                w.destroy()
            items = groups[key]
            total = sum(r["size_bytes"] for r in items)
            lbl.configure(text=tr(title) + f"  ({len(items)})" + (f"   ·   {self._size(total)}" if items else ""))
            if not items:
                ctk.CTkLabel(box, text=tr(empty[key]), text_color=theme.TEXT_DIM, anchor="w").grid(
                    row=0, column=0, sticky="w", padx=12, pady=10)
            for i, r in enumerate(items):
                self._row(box, i, r, key)

    @staticmethod
    def _size(size: int) -> str:
        return f"{size / 1024 ** 3:.2f} GB" if size >= 1024 ** 3 else f"{size / 1024 ** 2:.0f} MB"

    def _approve_all(self):
        """Tutti i file in attesa mostrati nell'elenco vanno in coda; quelli bloccati restano bloccati."""
        shas = list(self._waiting)
        self._write(lambda db: db.approve_big(shas), wake=True)

    def _write(self, fn, wake: bool):
        def done(_res):
            if wake:
                self.app.wake_indexer()         # approvati: in coda subito, come file normali
            if self.winfo_exists():
                self.refresh()
                self.changed()

        self.app.work.write(fn, done)

    def _row(self, box, i: int, r: dict, key: str):
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.grid(row=i, column=0, sticky="ew", padx=6, pady=3)
        row.grid_columnconfigure(0, weight=1)
        size_txt = self._size(r["size_bytes"])
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(text, text=shorten(r["name"], 70) + "   ·   " + size_txt, font=self.app.fonts.bold,
                     anchor="w", height=20).pack(fill="x")
        ctk.CTkLabel(text, text=shorten(os.path.dirname(r["path"]), 110), text_color=theme.TEXT_DIM,
                     font=self.app.fonts.small, anchor="w", height=18).pack(fill="x")
        sha = r["sha256"]
        if key == "wait":
            ctk.CTkButton(row, text=tr("Analizza"), width=100, command=lambda: self._set(sha, 3)).grid(
                row=0, column=1, padx=(8, 0))
            ctk.CTkButton(row, text=tr("Blocca"), width=90, fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                          command=lambda: self._set(sha, 2)).grid(row=0, column=2, padx=(8, 4))
        else:
            ctk.CTkButton(row, text=tr("Sblocca"), width=100, fg_color=theme.NEUTRAL,
                          hover_color=theme.NEUTRAL_HOVER, command=lambda: self._set(sha, 0)).grid(
                row=0, column=1, padx=(8, 4))

    def _set(self, sha: str, state: int):
        self._write(lambda db: db.set_big(sha, state), wake=state == 3)


# ======================================================================
class ToolsPanel(ctk.CTkFrame):
    """Stato e installazione degli strumenti di terze parti."""

    def __init__(self, master, app: "App", settings: "SettingsPage"):
        super().__init__(master, fg_color="transparent")
        self.app = app
        self.settings = settings
        self.worker = Worker(app)
        ctk.CTkLabel(self, text=tr("Strumenti di terze parti necessari al programma. Vengono scaricati nella cartella "
                                "tools accanto al programma e funzionano in modo portatile, senza installazione."),
                     wraplength=820, justify="left", text_color=theme.TEXT_DIM).pack(anchor="w", pady=(4, 10))
        self.rows_frame = ctk.CTkScrollableFrame(self, corner_radius=10, height=330)
        self.rows_frame.pack(fill="x")
        self.rows_frame.grid_columnconfigure(1, weight=1)
        self.buttons: list[ctk.CTkButton] = []

        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", pady=10)
        self.btn_all = ctk.CTkButton(bar, text=tr("Installa tutto ciò che manca"), width=220, command=self.install_all)
        self.btn_all.pack(side="left")
        ctk.CTkButton(bar, text=tr("Ricontrolla"), width=110, fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=self.refresh).pack(side="left", padx=8)
        self.dl_label = ctk.CTkLabel(self, text="", anchor="w")
        self.dl_label.pack(fill="x")
        self.dl_bar = ctk.CTkProgressBar(self)
        self.dl_bar.set(0)
        self.dl_bar.pack(fill="x", pady=(2, 10))
        self.log = LogBox(self, height=70)
        self.log.pack(fill="both", expand=True)
        self._rows_h = 330
        tk.Misc.bind(self, "<Configure>", self._fit_rows, add="+")
        self.after(200, self.refresh)

    def _fit_rows(self, e):
        # 270 = description, buttons, progress and a usable log
        h = int(max(120, min(330, e.height / (theme.scaling(self) or 1.0) - 270)))
        if h != self._rows_h:
            self._rows_h = h
            self.rows_frame.configure(height=h)

    def on_download(self, label: str, done: int, total: int):
        mb = 1_048_576
        if total:
            if self.dl_bar.cget("mode") != "determinate":
                self.dl_bar.stop()
                self.dl_bar.configure(mode="determinate")
            self.dl_bar.set(min(1.0, done / total))
            self.dl_label.configure(text=f"{label}   {done / mb:.1f} / {total / mb:.1f} MB  ({done * 100 // total}%)")
        else:
            # durata sconosciuta (estrazione o server senza dimensione)
            if self.dl_bar.cget("mode") != "indeterminate":
                self.dl_bar.configure(mode="indeterminate")
                self.dl_bar.start()
            self.dl_label.configure(text=f"{label}   {done / mb:.1f} MB" if done else f"{label}...")

    def _progress(self, label, done, total):
        self.app.events.put((self.on_download, (label, done, total)))

    def refresh(self):
        for w in self.rows_frame.winfo_children():
            w.destroy()
        self.buttons.clear()
        statuses = tools.check_all(self.app.cfg)
        for i, s in enumerate(statuses):
            color = theme.OK if s.ok else (theme.WARN if s.optional else theme.ERR)
            ctk.CTkLabel(self.rows_frame, text="●", text_color=color, font=ctk.CTkFont(size=18)).grid(
                row=i, column=0, padx=(14, 8), pady=8)
            box = ctk.CTkFrame(self.rows_frame, fg_color="transparent")
            box.grid(row=i, column=1, sticky="w")
            ctk.CTkLabel(box, text=s.name, font=ctk.CTkFont(size=14, weight="bold")).pack(anchor="w")
            ctk.CTkLabel(box, text=s.detail, text_color=theme.TEXT_DIM, font=ctk.CTkFont(size=12),
                         wraplength=560, justify="left").pack(anchor="w")
            if s.installable:
                b = ctk.CTkButton(self.rows_frame, text=tr("Reinstalla") if s.ok else tr("Installa"), width=110,
                                  fg_color=theme.NEUTRAL if s.ok else None, command=lambda k=s.key: self.install(k))
                b.grid(row=i, column=2, padx=14)
                self.buttons.append(b)
        return statuses

    def _busy(self, busy: bool):
        state = "disabled" if busy else "normal"
        self.btn_all.configure(state=state)
        for b in self.buttons:
            b.configure(state=state)

    def _start(self, job):
        if self.worker.busy:
            return
        self._busy(True)
        self.dl_bar.set(0)
        self.dl_label.configure(text="")
        self.worker.start(job, self.log.write, lambda i, n: None, self.on_done)

    def install(self, key: str):
        cfg = self.settings.apply()
        self._start(lambda log, progress, stop: tools.INSTALLERS[key](cfg, log, self._progress))

    def install_all(self):
        cfg = self.settings.apply()
        self._start(lambda log, progress, stop: tools.install_missing(cfg, log, self._progress))

    def on_done(self, _res, exc):
        self._busy(False)
        self.dl_bar.stop()
        self.dl_bar.configure(mode="determinate")
        self.dl_label.configure(text="")
        if exc:
            self.log.write(tr("ERRORE: {exc}", exc=exc))
        self.settings.reload_vars()
        self.app.save_config()
        self.refresh()
        self.log.write(tr("Fatto."))


# ======================================================================
class HotkeyError(ValueError):
    """Scorciatoia della ricerca rapida non valida (messaggio già tradotto)."""


class SettingsPage(ctk.CTkFrame):
    MODULES = (("mod_archives", "Archivi compressi: testo dei file contenuti (7-Zip)"),
            ("mod_sqlite", "Database SQLite"),
            ("mod_dbf", "Database dBASE / FoxPro (.dbf, dbfread)"),
            ("mod_access", "Database Access (.mdb/.accdb, driver Microsoft)"))
    NUMBERS = (("cpu_limit", "CPU massima mentre usi il PC (%)"),
               ("cpu_limit_idle", "CPU massima con il PC inattivo (%)"),
               ("idle_minutes", "PC inattivo dopo (minuti)"),
               ("busy_threshold", "Aspetta se gli altri programmi usano più di (% CPU)"),
               ("ocr_threads", "Thread OCR"),
               ("rescan_hours", "Controllo completo delle cartelle ogni (ore)"),
               ("max_file_mb", "Salta i file più grandi di (MB)"),
               ("ui_zoom", "Dimensione interfaccia (%) — 100 = come lo zoom di Windows"),
               ("ocr_dpi", "Risoluzione OCR (DPI)"))

    def __init__(self, master, app: "App"):
        super().__init__(master, fg_color="transparent")
        self.app = app
        cfg = app.cfg
        f = app.fonts
        self.vars = {"db_path": tk.StringVar(value=cfg.db_path), "ocr_model": tk.StringVar(value=cfg.ocr_model),
                     "quick_hotkey": tk.StringVar(value=cfg.quick_hotkey)}
        for key, _label in self.NUMBERS:
            self.vars[key] = tk.StringVar(value=str(getattr(cfg, key)))
        self._zoom = app.zoom_of(app)                  # la dimensione è quella dello schermo della finestra
        self.vars["ui_zoom"].set(str(self._zoom))
        self.autostart = tk.BooleanVar(value=daemon_ui.autostart_enabled())   # stato reale di Windows
        self.exif = tk.BooleanVar(value=cfg.exif_enabled)
        self.mods = {k: tk.BooleanVar(value=getattr(cfg, k)) for k, _l in self.MODULES}
        ctk.CTkLabel(self, text=tr("Impostazioni"), font=app.h1).pack(anchor="w", pady=(0, 12))
        actions = ctk.CTkFrame(self, fg_color="transparent")
        actions.pack(side="bottom", fill="x", pady=(10, 0))
        self.btn_save = ctk.CTkButton(actions, text=tr("Salva"), width=140, command=self.save)
        self.btn_save.pack(side="left")
        self.btn_undo = ctk.CTkButton(actions, text=tr("Annulla modifiche"), fg_color=theme.NEUTRAL,
                                      hover_color=theme.NEUTRAL_HOVER, command=self.discard)
        self.btn_undo.pack(side="left", padx=8)
        ctk.CTkButton(actions, text=tr("Ripristina impostazioni predefinite"), fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER, command=self.defaults).pack(side="left")
        self.dirty_lbl = ctk.CTkLabel(actions, text="", text_color=theme.WARN, font=app.fonts.bold)
        self.dirty_lbl.pack(side="left", padx=14)
        tabs = ctk.CTkTabview(self)
        tabs.pack(fill="both", expand=True)
        folders_tab = tabs.add(tr("Cartelle ed estensioni"))
        cfg_tab = tabs.add(tr("Configurazione"))
        tools_tab = tabs.add(tr("Strumenti esterni"))
        backup_tab = tabs.add(tr("Backup"))
        self._build_backup(backup_tab)
        self.tools_panel = ToolsPanel(tools_tab, app, self)
        self.tools_panel.pack(fill="both", expand=True)
        self.tabs = tabs

        # ---- cartelle ed estensioni
        frow = ctk.CTkFrame(folders_tab, fg_color="transparent")
        frow.pack(fill="x", pady=(4, 8))
        self.folders = daemon_ui.FolderList(frow, cfg.watch_dirs, f)
        self.folders.pack(side="left", fill="both", expand=True, padx=(0, 8))
        self.excluded = daemon_ui.FolderList(frow, cfg.exclude_paths, f, title=tr("Sottocartelle escluse"))
        self.excluded.pack(side="left", fill="both", expand=True)
        tables = ctk.CTkFrame(folders_tab, fg_color="transparent")
        tables.pack(fill="both", expand=True)
        from .config import DEFAULT_EXCLUDE, DEFAULT_EXCLUDE_DIRS, DEFAULT_INCLUDE

        # skipped-folders list packed first (right): the extension tables must not squeeze it away
        self.dirs = daemon_ui.ListEditor(tables, tr("Cartelle saltate (per nome)"), cfg.exclude_dirs, f,
                                         DEFAULT_EXCLUDE_DIRS, kind="dir")
        self.dirs.pack(side="right", fill="y")
        self.inc, self.exc = daemon_ui.ext_tables(tables, cfg, f)

        # ---- configurazione
        form = ctk.CTkScrollableFrame(cfg_tab, fg_color="transparent")
        form.pack(fill="both", expand=True)
        form.grid_columnconfigure(1, weight=1)
        r = 0

        def section(title):
            nonlocal r
            theme.caption(form, tr(title), f).grid(row=r, column=0, columnspan=3, sticky="w", pady=(14, 6))
            r += 1

        def field(label, key, browse=None, width=None):
            nonlocal r
            ctk.CTkLabel(form, text=tr(label)).grid(row=r, column=0, sticky="w", padx=(0, 12), pady=4)
            e = ctk.CTkEntry(form, textvariable=self.vars[key], width=width or 140)
            e.grid(row=r, column=1, sticky="ew" if browse else "w", pady=4)
            if browse:
                ctk.CTkButton(form, text="...", width=40, command=browse).grid(row=r, column=2, padx=(6, 0))
            r += 1

        section("Avvio")
        # effetto immediato, come l'interruttore del Monitor e la voce del menu dell'icona
        ctk.CTkCheckBox(form, text=tr("Avvia DocIndexer con Windows (in background, icona vicino all'orologio)"),
                        variable=self.autostart, command=lambda: app.set_autostart(self.autostart.get())).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=4)
        r += 1
        # voce del tasto destro di Esplora file: effetto immediato, lo stato è quello del registro di Windows
        self.shellmenu = tk.BooleanVar(value=shellmenu.enabled())
        ctk.CTkCheckBox(form, text=tr("Aggiungi la voce «Aggiungi a DocIndexer» al menu del tasto destro delle "
                                      "cartelle in Esplora file"),
                        variable=self.shellmenu, command=lambda: app.set_context_menu(self.shellmenu.get())).grid(
            row=r, column=0, columnspan=3, sticky="w", pady=4)
        r += 1
        ctk.CTkLabel(form, text=tr("Su Windows 11 la voce è in «Mostra altre opzioni» (o Maiusc+F10). Non servono "
                                   "permessi di amministratore."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w")
        r += 1
        section("Ricerca rapida")
        ctk.CTkLabel(form, text=tr("Apre una barra di ricerca sopra qualsiasi programma. Esempi: ctrl+alt+d, ctrl+alt+space, "
                                   "ctrl+shift+f, win+alt+d, ctrl+alt+f9. Vuoto = disattivata. Si apre anche dal "
                                   "menu dell'icona vicino all'orologio."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w")
        r += 1
        field("Scorciatoia da tastiera", "quick_hotkey", width=220)
        err = getattr(app, "hotkey_error", None)
        if err:
            ctk.CTkLabel(form, text=err, text_color=theme.WARN, anchor="w").grid(row=r, column=0, columnspan=3,
                                                                                 sticky="w")
            r += 1
        section("Lavoro in background")
        ctk.CTkLabel(form, text=tr("DocIndexer usa una parte del processore che sale quando il PC è inattivo e si "
                                   "ferma se gli altri programmi sono già impegnati: così non rallenta il lavoro "
                                   "e non scalda il processore."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w")
        r += 1
        for key, label in self.NUMBERS[:-1]:
            field(label, key)
            if key == "ui_zoom":
                ctk.CTkLabel(form, text=tr("Ogni schermo ha la sua dimensione: qui e con Ctrl si cambia quella dello schermo in cui si trova la finestra."),
                             text_color=theme.TEXT_DIM, wraplength=760, justify="left").grid(
                    row=r, column=0, columnspan=3, sticky="w")
                r += 1
                ctk.CTkLabel(form, text=tr("Ctrl e + / Ctrl e − cambiano la dimensione al volo, Ctrl+0 torna a 100. Segue anche le Dimensioni testo di Windows (Accessibilità)."),
                             text_color=theme.TEXT_DIM, wraplength=760, justify="left").grid(
                    row=r, column=0, columnspan=3, sticky="w", pady=(0, 6))
                r += 1
        section("Moduli aggiuntivi")
        ctk.CTkLabel(form, text=tr("Ogni modulo salva i suoi dati in una tabella dedicata; in Ricerca scegli in quali "
                                   "dati cercare. ExifTool e 7-Zip si scaricano da Strumenti esterni."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w")
        r += 1
        ctk.CTkCheckBox(form, text=tr("Leggi i metadati con ExifTool (autore, date, fotocamera, GPS, software...), "
                                      "se è installato in Strumenti esterni"),
                        variable=self.exif).grid(row=r, column=0, columnspan=3, sticky="w", pady=4)
        r += 1
        for key, label in self.MODULES:
            ctk.CTkCheckBox(form, text=tr(label), variable=self.mods[key]).grid(row=r, column=0, columnspan=3,
                                                                                 sticky="w", pady=4)
            r += 1
        section("OCR (RapidOCR)")
        OcrModelPicker(form, app, self.vars["ocr_model"]).grid(row=r, column=0, columnspan=3, sticky="w", pady=4)
        r += 1
        ctk.CTkLabel(form, text=tr("Il modello latino riconosce insieme italiano, inglese, turco e le altre lingue "
                                "europee in alfabeto latino. Per cirillico, greco, arabo... scegli il modello e "
                                "scaricalo da Strumenti esterni."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").grid(
            row=r, column=0, columnspan=3, sticky="w")
        r += 1
        field(*self.NUMBERS[-1][::-1])
        section("Database SQLite")
        field("File database", "db_path", browse=self.pick_db)

        btns = ctk.CTkFrame(cfg_tab, fg_color="transparent")
        btns.pack(fill="x", pady=10)
        ctk.CTkButton(btns, text=tr("Verifica OCR"), width=160, fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=self.test_ocr).pack(side="left", padx=8)

        self._saved = self.snapshot()
        self._blink_on = False
        self.after(600, self._watch)

    # ------------------------------------------------- modifiche non salvate
    def snapshot(self) -> tuple:
        """Stato del modulo: serve a capire se ci sono modifiche non salvate."""
        return (tuple(self.folders.get()), tuple(self.excluded.get()), tuple(self.inc.get()), tuple(self.exc.get()),
                tuple(self.dirs.get()), tuple((k, v.get().strip()) for k, v in sorted(self.vars.items())),
                bool(self.autostart.get()), bool(self.exif.get()),
                tuple((k, bool(v.get())) for k, v in self.mods.items()))

    def dirty(self) -> bool:
        try:
            return self.snapshot() != self._saved
        except (tk.TclError, AttributeError):
            return False

    def _watch(self):
        """Ogni 0,6 s: se ci sono modifiche il pulsante Salva lampeggia e compare l'avviso."""
        if not self.winfo_exists():
            return
        if self.dirty():
            self._blink_on = not self._blink_on
            self.btn_save.configure(fg_color=theme.WARN_BTN if self._blink_on else theme.BTN,
                                    hover_color=theme.WARN_BTN_HOVER)
            self.dirty_lbl.configure(text="● " + tr("Modifiche non salvate"))
            self.btn_undo.configure(state="normal")
        else:
            self.btn_save.configure(fg_color=theme.BTN, hover_color=theme.BTN_HOVER)
            self.dirty_lbl.configure(text="")
            self.btn_undo.configure(state="disabled")
        self.after(600, self._watch)

    def discard(self):
        """Annulla modifiche: il modulo torna alle impostazioni salvate."""
        self.app.call_in_gui(self.app._rebuild_settings)

    def defaults(self):
        """Riporta il modulo ai valori predefiniti (le cartelle monitorate e il database restano).
        Le modifiche vanno poi salvate con Salva."""
        if not messagebox.askyesno(tr("Impostazioni"), tr("Riportare estensioni, cartelle saltate, lavoro in "
                                                         "background, OCR e dimensione ai valori predefiniti? Le "
                                                         "cartelle monitorate e il database restano. Poi premi Salva.")):
            return
        d = AppConfig()
        self.inc.set(d.include_ext)
        self.exc.set(d.exclude_ext)
        self.dirs.set(d.exclude_dirs)
        for key, _label in self.NUMBERS:
            self.vars[key].set(str(getattr(d, key)))
        self.vars["ocr_model"].set(d.ocr_model)
        self.vars["quick_hotkey"].set(d.quick_hotkey)
        self.autostart.set(d.autostart)
        self.exif.set(d.exif_enabled)
        for k, v in self.mods.items():
            v.set(getattr(d, k))

    def reload_vars(self):
        self.vars["ocr_model"].set(self.app.cfg.ocr_model)
        self._saved = self.snapshot()

    def pick_db(self):
        f = filedialog.asksaveasfilename(title=tr("File database"), defaultextension=".db", confirmoverwrite=False,
                                         filetypes=[("SQLite", "*.db *.sqlite"), (tr("Tutti"), "*.*")])
        if f:
            self.vars["db_path"].set(f)

    def apply(self) -> AppConfig:
        cfg = self.app.cfg
        nums = {k: int(self.vars[k].get().strip() or getattr(cfg, k)) for k, _l in self.NUMBERS}
        dirs = [d for d in self.folders.get() if os.path.isdir(d)]
        dirs = [d for d in dirs if d not in daemon_ui.overlapping(dirs)]
        cfg.watch_dirs = dirs
        cfg.include_ext = self.inc.get()
        cfg.exclude_ext = self.exc.get()
        cfg.exclude_dirs = self.dirs.get()
        cfg.exclude_paths = self.excluded.get()
        zoom = nums.pop("ui_zoom")              # dello schermo in cui si trova la finestra
        if zoom != self._zoom:
            self.app.set_screen_zoom(self.app, zoom)
            self._zoom = self.app.zoom_of(self.app)
        for k, v in nums.items():
            setattr(cfg, k, max(1, v))
        cfg.cpu_limit, cfg.cpu_limit_idle = min(cfg.cpu_limit, 100), min(cfg.cpu_limit_idle, 100)
        hk = self.vars["quick_hotkey"].get().strip().lower()
        if hk:
            try:
                hotkey.parse(hk)
            except ValueError:
                raise HotkeyError(tr("Scorciatoia non valida: {text}. Esempio: ctrl+alt+d", text=hk)) from None
        cfg.quick_hotkey = hk
        v = self.vars["db_path"].get().strip()
        cfg.db_path = portable(v) if v else "data/docindexer.db"
        self.app.default_ocr = self.vars["ocr_model"].get() or ocr.DEFAULT_MODEL
        return cfg

    def save(self):
        old_db = self.app.cfg.db_path
        old_scale = self._zoom
        old_hotkey = self.app.cfg.quick_hotkey
        try:
            default_model = self.vars["ocr_model"].get().strip() or ocr.DEFAULT_MODEL
            self.apply()
            self.app.default_ocr = default_model
            self.app.cfg.autostart = bool(self.autostart.get())
            self.app.cfg.exif_enabled = bool(self.exif.get())
            for k, v in self.mods.items():
                setattr(self.app.cfg, k, bool(v.get()))
            daemon_ui.set_autostart(self.app.cfg.autostart)
            self.app.save_config()
            self.app.ocr_var.set(default_model)
        except HotkeyError as exc:
            messagebox.showerror(tr("Impostazioni"), str(exc))
            return False
        except ValueError:
            messagebox.showerror(tr("Impostazioni"), tr("I valori numerici devono essere numeri interi."))
            return False
        self._saved = self.snapshot()
        if self.app.cfg.quick_hotkey != old_hotkey:
            self.app.start_hotkey()
            if self.app.hotkey_error:
                messagebox.showwarning(tr("Ricerca rapida"), self.app.hotkey_error)
        if self.app.cfg.db_path != old_db:
            self.app.reset_db()
        elif self.app.indexer:
            self.app.indexer.settings_changed()
        self.app.pages["search"].refresh_folders()
        messagebox.showinfo(tr("Impostazioni"), tr("Impostazioni salvate."))
        if self._zoom != old_scale:
            self.app.after(50, self.app.apply_zoom)      # new interface size right away
        return True

    # ----------------------------------------------------------- backup
    def _build_backup(self, tab):
        box = ctk.CTkFrame(tab, fg_color="transparent")
        box.pack(fill="both", expand=True, padx=8, pady=8)
        theme.caption(box, tr("Backup e ripristino"), self.app.fonts).pack(anchor="w", pady=(4, 6))
        ctk.CTkLabel(box, text=tr("Il backup è un file .zip con il database (indice, note, colori di importanza), "
                                  "le impostazioni, i pattern regex e le ricerche salvate. I documenti non sono "
                                  "inclusi: DocIndexer non li copia mai, ricorda solo dove sono. Si può fare anche "
                                  "mentre l'indicizzazione lavora."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").pack(anchor="w", pady=(0, 12))
        row = ctk.CTkFrame(box, fg_color="transparent")
        row.pack(anchor="w")
        ctk.CTkButton(row, text=tr("Crea backup..."), width=180, command=self.app.do_backup).pack(side="left")
        ctk.CTkButton(row, text=tr("Ripristina da backup..."), width=200, fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER, command=self.app.do_restore).pack(side="left", padx=8)
        ctk.CTkLabel(box, text=tr("Il ripristino sostituisce database e impostazioni attuali e riavvia DocIndexer. "
                                  "Il database attuale resta accanto con l'estensione .before-restore."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").pack(anchor="w", pady=(12, 0))
        theme.caption(box, tr("Spazio del database"), self.app.fonts).pack(anchor="w", pady=(24, 6))
        ctk.CTkLabel(box, text=tr("Quando si toglie una cartella, DocIndexer cancella i suoi dati e restituisce lo "
                                  "spazio al disco da solo, in background. Il pulsante lo fa subito, anche con "
                                  "l'indicizzazione in pausa."),
                     text_color=theme.TEXT_DIM, wraplength=760, justify="left").pack(anchor="w", pady=(0, 12))
        ctk.CTkButton(box, text=tr("Compatta database"), width=180, command=self.app.compact_db).pack(anchor="w")

    def test_ocr(self):
        """Prova il modello scelto su una scritta disegnata al volo."""
        import time
        from PIL import ImageDraw, ImageFont

        key = self.vars["ocr_model"].get() or ocr.DEFAULT_MODEL
        sample = "Prova OCR 2026"
        img = Image.new("RGB", (900, 160), "white")
        try:
            font = ImageFont.truetype("arial.ttf", 64)
        except OSError:
            font = ImageFont.load_default(64)
        ImageDraw.Draw(img).text((30, 40), sample, fill="black", font=font)
        try:
            t = time.perf_counter()
            words = [w for w, _s, q in ocr.recognize(img, key) if q]
            ms = (time.perf_counter() - t) * 1000
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(tr("OCR"), tr("OCR non disponibile:\n{exc}", exc=exc))
            return
        m = ocr.get_model(key)
        messagebox.showinfo(tr("OCR"), f"RapidOCR {m.version}: {tr(m.name)}\n\n"
                            + tr("Testo di prova: {sample}", sample=sample) + "\n"
                            + tr("Riconosciuto: {text}", text=" ".join(words) or tr("(niente)")) + f"\n({ms:.0f} ms)")


# ======================================================================
class App(ctk.CTk):
    MENU = (("monitor", "Monitor"), ("search", "Ricerca"), ("important", "Importanti"),
            ("documents", "Documenti"), ("duplicates", "Duplicati"), ("settings", "Impostazioni"))

    def __init__(self, background: bool = False, add_folder: str | None = None):
        self.cfg = AppConfig.load()
        # portable mode: external disk with a different letter (E: -> F:) -> stored paths follow it
        self.relocated = portable_drive.relocate(self.cfg)
        # cartella da aggiungere chiesta dal tasto destro di Esplora file (--add-folder), con nessun DocIndexer aperto
        self.pending_folder = add_folder
        self.indexer: Indexer | None = None
        self.tray = None
        self.saved = searches.SavedSearches()      # ricerche salvate (con avviso sui file nuovi)
        self.hotkey = None
        self.hotkey_error: str | None = None
        self._saved_busy = False
        self._saved_mark = None
        self._ticks = 0
        set_language(self.cfg.language)
        theme.apply()                      # tema scuro di PCSnex, prima di creare i widget
        super().__init__()
        hide_until_ready(self)                         # niente lampo della barra bianca all'apertura
        self._zoom_job = None
        self._zoom_again = False           # Ctrl+0 riapplica sempre (es. Dimensioni testo di Windows cambiate)
        self._rebuild = False              # le pagine vanno rifatte: finestra su uno schermo con un altro zoom
        theme.apply_ui_scale(self, self.cfg)           # Windows zoom x zoom of the screen
        self.title(tr("DocIndexer - Indicizzatore documenti"))
        theme.set_icon(self)
        theme.place_window(self, 1280, 800, min_size=(1000, 640))   # never larger than the screen
        self.fonts = theme.Fonts()
        self.h1 = self.fonts.page
        self.events: queue.Queue = queue.Queue()
        # modello OCR: salvato in config.json, si cambia da Importa / Elaborazione / Impostazioni
        self.default_ocr = (self.cfg.ocr_model if self.cfg.ocr_model in ocr.MODELS or self.cfg.ocr_model == ocr.AUTO
                            else ocr.DEFAULT_MODEL)
        self.ocr_var = tk.StringVar(master=self, value=self.default_ocr)
        self.ocr_var.trace_add("write", lambda *_: self._ocr_changed())
        self.db: Database | None = None
        self.work: dbwork.DbWork | None = None     # letture e scritture del database fuori da questo thread
        self._opening: dict | None = None
        self._db_ready = False
        self.current = "monitor"
        style_treeview()
        self.protocol("WM_DELETE_WINDOW", self.on_close)
        # prima apertura (o termini nuovi): lingua e termini d'uso, prima di costruire l'interfaccia
        if welcome.needed(self.cfg):
            self.withdraw()
            welcome.run(self, self.cfg, on_accept=lambda: self._after_welcome(background), on_reject=self.destroy)
            return
        self._init_rest(background)

    def _after_welcome(self, background: bool) -> None:
        """Termini accettati: salva lingua e accettazione, poi completa l'avvio."""
        self.save_config()
        set_language(self.cfg.language)
        self.title(tr("DocIndexer - Indicizzatore documenti"))
        if not background:
            self.deiconify()
        self._init_rest(background)

    def _init_rest(self, background: bool) -> None:
        if background:
            self.withdraw()               # avvio automatico: solo l'icona vicino all'orologio
        self._open_db()
        self._build()
        self.bind_zoom(self)
        low = " - WARNING: ui_zoom below 80" if self.zoom_of(self) < 80 else ""
        self.after(1500, lambda: dpi.log(self, "start" + low, self.zoom_of(self)))
        self.after(100, self._pump)
        # niente barra di Windows (c'è l'intestazione del tema); poi si apre ingrandita nell'area di lavoro
        if not background:
            self.after(50, apply_frameless, self, 60, self.maximize)
        self.after(600, self._when_open, self._start_daemon)
        self.after(1000, self._tick)

    def _build(self):
        """Intestazione, schede e pagine (ricostruite quando cambia la lingua)."""
        self._build_header()
        theme.rule(self).pack(fill="x")
        tabs = ctk.CTkFrame(self, fg_color=theme.BG, corner_radius=0)
        tabs.pack(fill="x", padx=20, pady=(10, 0))
        self.tabbar = theme.TabBar(tabs, self.fonts, [(k, tr(t)) for k, t in self.MENU], self.show)
        self.tabbar.pack(side="left", anchor="sw")
        # manuale: si apre in una finestra a parte, nella lingua del programma (come in DroidSnex)
        ctk.CTkButton(tabs, text="📖  " + tr("Manuale"), command=self.open_manual, width=10, height=34,
                      corner_radius=4, fg_color="transparent", hover_color=theme.HOVER, text_color=theme.TEXT_DIM,
                      font=self.fonts.body).pack(side="right", anchor="sw")
        # termini d'uso accettati alla prima apertura, da rileggere quando si vuole
        ctk.CTkButton(tabs, text=terms.labels(language())[0], command=lambda: welcome.show_terms(self), width=10,
                      height=34, corner_radius=4, fg_color="transparent", hover_color=theme.HOVER,
                      text_color=theme.TEXT_DIM, font=self.fonts.body).pack(side="right", anchor="sw")
        theme.rule(self).pack(fill="x", padx=20)

        content = ctk.CTkFrame(self, fg_color="transparent")
        content.pack(fill="both", expand=True, padx=20, pady=(14, 16))
        self.pages = {
            "monitor": daemon_ui.MonitorPage(content, self),
            "search": SearchPage(content, self),
            "important": DocumentsPage(content, self, important=True),
            "documents": DocumentsPage(content, self),
            "duplicates": dupes_ui.DuplicatesPage(content, self),
            "settings": SettingsPage(content, self),
        }
        self.show(self.current)
        self.after(300, self._when_open, lambda: self.ensure_db(quiet=True) and self.refresh_stats())

    def _build_header(self):
        """Intestazione come in PCSnex: logo Panchang alto 17, versione, crediti; a destra lingua e stato."""
        header = ctk.CTkFrame(self, fg_color=theme.BG, corner_radius=0, height=58)
        header.pack(fill="x")
        header.pack_propagate(False)
        window_buttons(self, header, self.on_close).pack(side="right", anchor="n")
        if frameless.IS_WINDOWS:
            frameless.enable_drag(self, header)
        brand = ctk.CTkFrame(header, fg_color="transparent")
        brand.pack(side="left", padx=(18, 0))
        if frameless.IS_WINDOWS:
            frameless.enable_drag(self, brand)
        logo = theme.logo(17)
        if logo is not None:
            ctk.CTkLabel(brand, text="", image=logo).pack(side="left")
        else:
            ctk.CTkLabel(brand, text="DOCINDEXER", font=(theme.mono_font(), 15, "bold")).pack(side="left")
        ctk.CTkLabel(brand, text=f"   v{__version__}", font=(theme.mono_font(), 12),
                     text_color=theme.TEXT_DIM).pack(side="left", pady=(3, 0))
        ctk.CTkLabel(brand, text="  ·  " + tr("indicizzatore documenti"), font=(theme.mono_font(), 12),
                     text_color=theme.TEXT_FAINT).pack(side="left", pady=(3, 0))

        # crediti, su tre righe (e-mail e siti cliccabili)
        credits = ctk.CTkFrame(header, fg_color="transparent")
        credits.pack(side="left", padx=(28, 0))
        small = self.fonts.small
        ctk.CTkLabel(credits, text="Cumini Andrea", font=(theme.ui_font(), 12, "bold"), text_color=theme.TEXT_SOFT,
                     height=17, anchor="w").pack(anchor="w")
        row = ctk.CTkFrame(credits, fg_color="transparent")
        row.pack(anchor="w")
        mail = ctk.CTkLabel(row, text="andrea@osintinfo.net", font=small, height=17, cursor="hand2",
                            text_color=theme.ACCENT)
        mail.pack(side="left")
        mail.bind("<Button-1>", lambda e: __import__("webbrowser").open("mailto:andrea@osintinfo.net"))
        ctk.CTkLabel(row, text=tr("   tel. +393394601972"), font=small, height=17,
                     text_color=theme.TEXT_DIM).pack(side="left")
        sites = ctk.CTkFrame(credits, fg_color="transparent")
        sites.pack(anchor="w")
        for i, site in enumerate(("www.osintinfo.net", "www.seityai.com")):
            web = ctk.CTkLabel(sites, text=site, font=small, height=17, cursor="hand2", text_color=theme.ACCENT)
            web.pack(side="left", padx=(12 if i else 0, 0))
            web.bind("<Button-1>", lambda e, s=site: __import__("webbrowser").open("https://" + s))

        right = ctk.CTkFrame(header, fg_color="transparent")
        right.pack(side="right", padx=(0, 14))
        self.status = ctk.CTkLabel(right, text="", font=self.fonts.caption, text_color=theme.TEXT_DIM)
        self.status.pack(side="left", padx=(0, 14))
        theme.caption(right, tr("Lingua"), self.fonts).pack(side="left", padx=(0, 8))
        self.lang_menu = ctk.CTkOptionMenu(right, values=list(LANGUAGES.values()), width=150, height=28,
                                           font=self.fonts.body, dropdown_font=self.fonts.body,
                                           command=self._set_language)
        self.lang_menu.set(LANGUAGES[language()])
        self.lang_menu.pack(side="left")
        # battito dell'indicizzazione: sempre visibile, in tutte le schede
        self.pulse = daemon_ui.ActivityPulse(header, self)
        self.pulse.pack(side="left", fill="x", expand=True, padx=(28, 18))

        def fit_header(e):
            # narrow window or large zoom: drop the credits rather than overlap status and language
            logical = e.width / (theme.scaling(header) or 1.0)
            if logical < 1250 and credits.winfo_manager():
                credits.pack_forget()
            elif logical >= 1250 and not credits.winfo_manager():
                credits.pack(side="left", padx=(28, 0), after=brand)

        tk.Misc.bind(header, "<Configure>", fit_header, add="+")

    # ---------------------------------------------------------------- lingua
    def _busy(self) -> bool:
        pages = getattr(self, "pages", {})
        workers = []
        if "settings" in pages:
            workers.append(pages["settings"].tools_panel.worker)
        return any(w.busy for w in workers)

    def _set_language(self, name: str) -> None:
        code = next((c for c, n in LANGUAGES.items() if n == name), "it")
        if code == language():
            return
        if self._busy():
            messagebox.showinfo(tr("Lingua"), tr("Attendi la fine del download in corso."))
            self.lang_menu.set(LANGUAGES[language()])
            return
        set_language(code)
        self.cfg.language = code
        self.save_config()
        shellmenu.refresh()                # testo del tasto destro di Esplora file nella nuova lingua
        # ricostruisce l'interfaccia nella nuova lingua, restando sulla stessa scheda
        snap = self._search_snapshot()
        for w in self.winfo_children():
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        self.title(tr("DocIndexer - Indicizzatore documenti"))
        self._build()
        self._search_restore(snap)
        if self.tray:                      # menu dell'icona nella nuova lingua
            self.tray.stop()
            self.tray = daemon_ui.Tray(self)
            self.tray.start()

    # ---------------------------------------------------------------- zoom
    def zoom_of(self, window) -> int:
        """Interface size (%) of the screen a window is on."""
        return dpi.zoom_in({"default": self.cfg.ui_zoom, "screens": self.cfg.screen_zoom}, dpi.screen_key(window))

    def set_screen_zoom(self, window, percent: int):
        """Sets the size for the screen a window is on (all screens, if Windows does not tell which)."""
        percent, key = max(theme.ZOOM_MIN, min(theme.ZOOM_MAX, int(percent))), dpi.screen_key(window)
        if key:
            self.cfg.screen_zoom.pop(key, None)          # last one set = last in the list
            self.cfg.screen_zoom[key] = percent
        else:
            self.cfg.ui_zoom = percent

    def bind_zoom(self, window):
        """Ctrl + / Ctrl - / Ctrl+0 change the interface size, like a browser.
        Bound on the tag of a window (the main one, or a detached pane), so every widget inside it gets them;
        the size changes on the screen that window is on."""
        keys = (("<Control-plus>", 1), ("<Control-equal>", 1), ("<Control-KP_Add>", 1),
                ("<Control-minus>", -1), ("<Control-KP_Subtract>", -1),
                ("<Control-Key-0>", 0), ("<Control-KP_0>", 0), ("<Control-KP_Insert>", 0))
        for seq, step in keys:
            try:
                window.bind(seq, lambda e, d=step: self.zoom_step(d, window), add="+")
            except tk.TclError:
                pass                                  # keysym unknown on this keyboard layout

    def dpi_changed(self):
        """Windows zoom changed, or the window moved to a screen with another zoom (Windows' or ours): CTk rescales itself,
        but existing tables, lists and drawings do not, so the pages are rebuilt as for a zoom change."""
        self.after(200, lambda: dpi.log(self, "display DPI or zoom changed", self.zoom_of(self)))
        self._rebuild = True
        if self._zoom_job is not None:
            self.after_cancel(self._zoom_job)
        self._zoom_job = self.after(350, self.apply_zoom)

    def zoom_step(self, step: int, window=None):
        """step +1 / -1 = 10 % larger / smaller (50-300 %), 0 = back to 100 %, on the screen the window is on.
        Saved in config.json."""
        window = window or self
        cur = self.zoom_of(window)
        new = 100 if step == 0 else max(theme.ZOOM_MIN, min(theme.ZOOM_MAX, int(round(cur / 10.0)) * 10 + 10 * step))
        if new == cur and step != 0:       # Ctrl+0 always re-applies (e.g. new Windows text size)
            return "break"
        settings = getattr(self, "pages", {}).get("settings")
        if settings is not None and settings.dirty():
            # the pages are rebuilt at the new size: unsaved settings would be lost
            messagebox.showinfo(tr("Impostazioni"), tr("Salva o annulla le modifiche alle impostazioni prima di cambiare la dimensione dell'interfaccia."))
            return "break"
        self.set_screen_zoom(window, new)
        self.save_config()
        try:
            self.status.configure(text=tr("Dimensione interfaccia {p}%", p=new))
        except tk.TclError:
            pass
        if self._zoom_job is not None:
            self.after_cancel(self._zoom_job)
        self._zoom_again = self._zoom_again or (step == 0 and window is self)
        self._zoom_job = self.after(350, self.apply_zoom)   # several steps in a row: one rebuild
        return "break"

    def _open_panes(self):
        if self.current == "search" and self.state() != "withdrawn":
            self.pages["search"].open_saved_panes()

    def _detached(self) -> list:
        try:
            return [w for w in self.pages["search"].windows.values() if w.winfo_exists()]
        except (AttributeError, KeyError, tk.TclError):
            return []

    def _search_snapshot(self) -> dict | None:
        try:
            return self.pages["search"].snapshot()
        except (KeyError, AttributeError, ValueError, tk.TclError):
            return None

    def _search_restore(self, snap: dict | None):
        if snap is None:
            return
        try:
            self.pages["search"].restore(snap)
        except (KeyError, tk.TclError):
            pass

    def apply_zoom(self):
        """Apply the zooms in cfg to the running windows: rescale, then rebuild the pages (like a language
        change) so tables, lists and drawings sized in pixels follow too. The search text is kept."""
        self._zoom_job = None
        if not self._rebuild and theme.zoom_changes(self, self.cfg) is False and not self._zoom_again:
            theme.set_ui_zoom(self.cfg)            # only the screen of a detached pane: it redraws itself
            return
        settings = getattr(self, "pages", {}).get("settings")
        if settings is None or self._busy() or settings.dirty() or self.grab_current() is not None:
            # download running, unsaved settings or a dialog open: rebuilding now would lose them, try later
            self._zoom_job = self.after(2000, self.apply_zoom)
            return
        self._rebuild = self._zoom_again = False
        snap = self._search_snapshot()
        zoomed = self.state() == "zoomed"
        for w in self.winfo_children():        # first: rescaling widgets about to be destroyed is slow
            if not isinstance(w, tk.Toplevel):
                w.destroy()
        theme.set_ui_zoom(self.cfg)
        style_treeview()
        self.fonts = theme.Fonts()
        self.h1 = self.fonts.page
        self._build()
        self._search_restore(snap)
        if zoomed:
            # a new window scaling resizes the window: maximize it again
            try:
                self.state("normal")
                self.state("zoomed")
            except tk.TclError:
                pass
        try:
            self.status.configure(text=tr("Dimensione interfaccia {p}%", p=self.zoom_of(self)))
        except tk.TclError:
            pass

    # ---------------------------------------------------------------- manuale
    def open_manual(self):
        """Il manuale docs/manual/<lingua>/MANUAL.md in una finestra del programma (inglese se la lingua manca)."""
        path = manual.manual_path(language())
        if path is None:
            messagebox.showerror(tr("Manuale"), tr("Manuale non trovato: {p}",
                                                   p=os.path.join(manual.MANUAL_DIR, language(), "MANUAL.md")))
            return
        if self.state() == "withdrawn":              # dal menu dell'icona con la finestra nascosta
            self.show_window()
        try:
            manual.open_manual(self, path)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(tr("Manuale"), tr("Impossibile aprire il manuale: {e}", e=exc))

    # ------------------------------------------------------------------
    def show(self, key: str):
        settings = getattr(self, "pages", {}).get("settings")
        if (key != "settings" and getattr(self, "current", None) == "settings" and settings is not None
                and settings.dirty()):
            answer = messagebox.askyesnocancel(
                tr("Impostazioni"), tr("Ci sono modifiche alle impostazioni non salvate.\n\n"
                                       "Sì = salva, No = annulla le modifiche, Annulla = resta nelle impostazioni."))
            if answer is None:
                self.tabbar.select("settings")
                return
            if answer:
                if not settings.save():
                    self.tabbar.select("settings")
                    return
            else:
                self.current = key
                self._rebuild_settings()      # modulo riportato alle impostazioni salvate
                return
        self.current = key
        for k, page in self.pages.items():
            page.pack_forget()
        self.pages[key].pack(fill="both", expand=True)
        self.tabbar.select(key)
        if key in ("documents", "important"):
            self.pages[key].refresh()
        elif key == "search":
            self.pages[key].refresh_folders()
            self.after(300, self._open_panes)
        elif key == "monitor":
            self.refresh_stats()

    # ---------------------------------------------------------------- demone
    def annotations_changed(self, path_id):
        """Colore o nota cambiati: la riga del file si aggiorna sul posto negli elenchi (senza ricaricarli,
        così la selezione e l'anteprima restano dove sono); la scheda Importanti si ricarica quando si apre."""
        def show(res):
            (level, note), ids = res
            for pid in ids:                              # copies of the same content share it
                for key in ("documents", "important"):
                    self.pages[key].update_row(pid, level, note)

        # nella coda delle scritture: un cambio dopo l'altro, nessuno si perde
        self.work.write(lambda db: (db.annotation(path_id), db.same_content_ids(path_id)), show)

    def wake_indexer(self):
        if self.indexer:
            self.indexer.wake.set()

    def call_in_gui(self, fn, *args):
        """Da altri thread (icona, istanza unica): esegue fn nel thread dell'interfaccia."""
        self.events.put((fn, args))

    def _start_daemon(self):
        preview.cleanup_temp(all_processes=True)   # resti di sessioni chiuse male e vecchie anteprime in cache
        if not self.ensure_db(quiet=False):
            return
        self.single = daemon_ui.SingleInstance()
        pending, self.pending_folder = self.pending_folder, None
        hello = daemon_ui.add_message(pending) if pending else b"show"
        if not self.single.acquire(lambda: self.call_in_gui(self.show_window),
                                   on_add=lambda p: self.call_in_gui(self.add_folder, p), hello=hello):
            # c'è già un DocIndexer attivo: gli si chiede di mostrarsi (o di aggiungere la cartella) e questa esce
            self.destroy()
            return
        shellmenu.refresh()      # voce del tasto destro: comando aggiornato se l'exe è stato spostato
        self.tray = daemon_ui.Tray(self)
        self.tray.start()
        self.start_hotkey()
        # mentre si usa la finestra (ricerca, anteprime, ricerca rapida) l'indicizzazione lascia il passo
        for seq in ("<KeyPress>", "<ButtonPress>", "<MouseWheel>"):
            self.bind_all(seq, self._user_input, add="+")
        if pending and self.add_folder(pending):
            pass                 # cartella aggiunta dal tasto destro: l'indicizzazione è già partita
        elif not self.cfg.watch_dirs:
            self.show_window()
            daemon_ui.SetupWizard(self, self.cfg, self.fonts, self._setup_done)
        else:
            self._run_indexer()
        self.after(1500, self.check_tools)

    def _setup_done(self, ok: bool):
        if not ok and not self.cfg.watch_dirs:
            if not messagebox.askyesno("DocIndexer", tr("Senza cartelle da monitorare DocIndexer non può "
                                                        "indicizzare nulla. Vuoi configurarle adesso?")):
                return
            daemon_ui.SetupWizard(self, self.cfg, self.fonts, self._setup_done)
            return
        self._run_indexer()
        self._rebuild_settings()

    def _rebuild_settings(self):
        """Ricrea la pagina Impostazioni dalle impostazioni salvate (Annulla modifiche, No al cambio scheda,
        fine della configurazione guidata). La pagina vecchia va distrutta: se restasse impacchettata
        resterebbe disegnata sopra le altre schede."""
        content = self.pages["monitor"].master
        old = self.pages.get("settings")
        sub = None
        if old is not None and old.winfo_exists():
            try:
                sub = old.tabs.get()            # resta sulla stessa sotto-scheda (es. Configurazione)
            except (tk.TclError, AttributeError):
                pass
            old.pack_forget()
            old.destroy()
        self.pages["settings"] = SettingsPage(content, self)
        if sub:
            try:
                self.pages["settings"].tabs.set(sub)
            except (tk.TclError, ValueError):
                pass
        self.pages["search"].refresh_folders()
        self.show(self.current)

    def _ensure_ocr_model(self):
        """Il modello OCR principale è incluso nel programma: va copiato in tools\\rapidocr PRIMA che parta
        l'indicizzazione, altrimenti al primo avvio le immagini lette subito finiscono in errore."""
        try:
            if not tools.check_model(self.cfg, ocr.DEFAULT_MODEL).ok:
                tools.install_model(self.cfg, lambda _m: None)
        except Exception:  # noqa: BLE001
            pass

    def _run_indexer(self):
        if self.indexer is None:
            self._ensure_ocr_model()
            self.indexer = Indexer(self.cfg, self.db)
            if self.relocated:
                old, new, n = self.relocated
                self.indexer.log(tr("Disco del programma passato da {old} a {new}: aggiornati {n} percorsi.",
                                    old=old, new=new, n=n))
                self.relocated = None
            self.indexer.start()
        else:
            self.indexer.settings_changed()

    def indexer_rescan(self):
        if self.indexer:
            self.indexer.rescan()

    # --------------------------------------------------------- ricerca rapida
    def quick_search(self):
        quick.QuickSearch.toggle(self)

    def start_hotkey(self):
        """(Ri)registra la scorciatoia globale della ricerca rapida."""
        if self.hotkey:
            self.hotkey.stop()
            self.hotkey = None
        self.hotkey_error = None
        spec = (self.cfg.quick_hotkey or "").strip()
        if not spec:
            return
        self.hotkey = hotkey.start(spec, lambda: self.call_in_gui(self.quick_search))
        if self.hotkey and self.hotkey.error:
            self.hotkey_error = tr("La scorciatoia {key} non è disponibile (la usa già un altro programma?): "
                                   "scegline un'altra in Impostazioni > Configurazione.", key=hotkey.pretty(spec))
            self.hotkey = None

    # -------------------------------------------------------- ricerche salvate
    def check_saved(self, soon: bool = False):
        """Riesegue in background le ricerche salvate con avviso e segnala i file nuovi."""
        if self._saved_busy or not self._db_ready or not any(i.get("alert") for i in self.saved.items):
            return
        self._saved_busy = True
        db_path, watch = self.cfg.db_file, list(self.cfg.watch_dirs)

        def work():
            db = Database(db_path)
            try:
                found = self.saved.check(db, watch)
            except Exception:  # noqa: BLE001
                found = []
            finally:
                db.close()
            self.call_in_gui(self._saved_checked, found)

        threading.Thread(target=work, daemon=True, name="saved-searches").start()

    def _saved_checked(self, found):
        self._saved_busy = False
        if "search" in getattr(self, "pages", {}):
            self.pages["search"].update_saved_badge()
        saved_ui.SavedSearchesWindow.refresh_open(self)
        if found and self.tray:
            lines = [tr("«{name}»: {n} nuovi file", name=item["name"], n=n) for item, n in found]
            self.tray.notify("\n".join(lines[:4]), tr("Ricerche salvate"))

    def _check_index(self):
        """Indice cambiato dall'ultima volta: si rifanno le ricerche salvate."""
        def ready(mark):
            if mark != self._saved_mark:
                self._saved_mark = mark
                self.check_saved()

        self.work.read("mark", lambda db: tuple(db.conn.execute(
            "SELECT (SELECT COUNT(*) FROM paths), (SELECT MAX(id) FROM document_contents),"
            " (SELECT COUNT(*) FROM files WHERE status='done')").fetchone()), ready,
            error=lambda _exc: None, skip_busy=True)

    def compact_db(self):
        """The indexer does it, a slice at a time: the Monitor shows it working and its log says when it is done."""
        if self.indexer:
            self.indexer.compact()
            self.status.configure(text=tr("Pulizia del database"))

    # ----------------------------------------------------------------- backup
    def do_backup(self):
        if not self.ensure_db():
            return
        target = filedialog.asksaveasfilename(title=tr("Crea backup"), initialfile=backup.default_name(),
                                              defaultextension=".zip", filetypes=[(tr("Backup DocIndexer"), "*.zip")])
        if not target:
            return
        self.status.configure(text=tr("Backup in corso..."))
        db = self.db

        def work():
            try:
                out = backup.create(db, target, __version__)
                self.call_in_gui(self._backup_done, out, None)
            except Exception as exc:  # noqa: BLE001
                self.call_in_gui(self._backup_done, None, exc)

        threading.Thread(target=work, daemon=True, name="backup").start()

    def _backup_done(self, out, exc):
        self.refresh_stats()
        if exc:
            messagebox.showerror(tr("Backup"), tr("Backup non riuscito:\n{exc}", exc=exc))
        else:
            size = os.path.getsize(out) / 1048576
            messagebox.showinfo(tr("Backup"), tr("Backup creato:\n{path}\n({mb} MB)", path=out, mb=f"{size:.1f}"))

    def do_restore(self):
        src = filedialog.askopenfilename(title=tr("Ripristina da backup"),
                                         filetypes=[(tr("Backup DocIndexer"), "*.zip")])
        if not src:
            return
        try:
            info = backup.inspect(src)
        except ValueError:
            messagebox.showerror(tr("Backup"), tr("Il file scelto non è un backup di DocIndexer."))
            return
        when = info.get("created") or "?"
        if not messagebox.askyesno(tr("Ripristina da backup"),
                                   tr("Ripristinare il backup del {when}?\n\nDatabase e impostazioni attuali vengono "
                                      "sostituiti e DocIndexer si riavvia.", when=when), icon="warning"):
            return
        if self.indexer:
            self.indexer.stop()
            self.indexer = None
        self._stop_work()
        if self.db:
            self.db.close_all()
        self.db = None
        self._db_ready = False
        try:
            backup.restore(src, self.cfg.db_file)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror(tr("Backup"), tr("Ripristino non riuscito:\n{exc}", exc=exc))
            self.reset_db()
            return
        self.restart()

    def restart(self):
        """Riavvia DocIndexer (dopo un ripristino): nuova istanza, poi questa si chiude."""
        import subprocess

        cmd = [sys.executable] + ([] if getattr(sys, "frozen", False) else [os.path.abspath(sys.argv[0])])
        if getattr(self, "single", None):
            self.single.release()
            self.single = None
        subprocess.Popen(cmd, close_fds=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.quit_app()

    # ------------------------------------------------ tasto destro di Esplora file
    def set_context_menu(self, enabled: bool) -> None:
        """Voce «Aggiungi a DocIndexer» del tasto destro attivata / disattivata subito (Impostazioni)."""
        if not shellmenu.set_enabled(bool(enabled)):
            messagebox.showerror("DocIndexer", tr("Impossibile modificare il menu del tasto destro di Esplora file."))
        settings = getattr(self, "pages", {}).get("settings")
        if settings is not None and settings.winfo_exists():
            settings.shellmenu.set(shellmenu.enabled())

    def add_folder(self, path: str) -> bool:
        """Aggiunge una cartella alle cartelle monitorate (tasto destro «Aggiungi a DocIndexer») e la indicizza.
        Niente doppioni: se c'è già, o è dentro una cartella monitorata, si avvisa e basta; se invece contiene
        cartelle già monitorate prende il loro posto. True se la configurazione è cambiata."""
        self.show_window()
        title = tr("Aggiungi a DocIndexer")
        path = os.path.normpath(os.path.abspath(path))
        if not os.path.isdir(path):
            messagebox.showerror(title, tr("Cartella non trovata:\n{path}", path=path))
            return False

        def key(d: str) -> str:
            return os.path.normcase(os.path.normpath(d))

        def inside(child: str, parent: str) -> bool:
            return key(child).startswith(key(parent).rstrip(os.sep) + os.sep)

        dirs = list(self.cfg.watch_dirs)
        excluded = [e for e in self.cfg.exclude_paths if key(e) == key(path)]
        if any(key(d) == key(path) for d in dirs):
            messagebox.showinfo(title, tr("La cartella è già monitorata:\n{path}", path=path))
            return False
        parent = next((d for d in dirs if inside(path, d)), None)
        children = [d for d in dirs if inside(d, path)]
        if parent and not excluded:
            messagebox.showinfo(title, tr("La cartella è già compresa in una cartella monitorata:\n{parent}",
                                          parent=parent))
            return False
        if parent:
            # era tra le sottocartelle escluse di una cartella monitorata: basta togliere l'esclusione
            msg = tr("La cartella era tra le sottocartelle escluse: ora viene indicizzata.\n{path}", path=path)
        else:
            dirs = [d for d in dirs if d not in children] + [path]
            msg = tr("Cartella aggiunta alle cartelle monitorate:\n{path}\n\nL'indicizzazione inizia subito.",
                     path=path)
            if children:
                msg += "\n\n" + tr("Le cartelle monitorate che contiene ({n}) ora sono comprese in questa.",
                                    n=len(children))
        self.cfg.watch_dirs = dirs
        self.cfg.exclude_paths = [e for e in self.cfg.exclude_paths if key(e) != key(path)]
        self.save_config()
        self._sync_settings_folders(path, children)
        self._run_indexer()
        messagebox.showinfo(title, msg)
        return True

    def _sync_settings_folders(self, path: str, children: list[str]) -> None:
        """La pagina Impostazioni mostra la nuova cartella. Con modifiche non salvate non si perde niente:
        la cartella entra nel modulo e il resto delle modifiche resta da salvare."""
        settings = getattr(self, "pages", {}).get("settings")
        if settings is None or not settings.winfo_exists():
            return
        if not settings.dirty():
            self._rebuild_settings()
            return
        key = lambda d: os.path.normcase(os.path.normpath(d))  # noqa: E731
        drop = {key(c) for c in children} | {key(path)}
        settings.folders.set([d for d in settings.folders.get() if key(d) not in drop] + list(
            d for d in self.cfg.watch_dirs if key(d) == key(path)))
        settings.excluded.set([e for e in settings.excluded.get() if key(e) != key(path)])
        saved = list(settings._saved)
        saved[0], saved[1] = tuple(self.cfg.watch_dirs), tuple(self.cfg.exclude_paths)
        settings._saved = tuple(saved)
        self.pages["search"].refresh_folders()

    def set_autostart(self, enabled: bool) -> None:
        """Avvio con Windows attivato / disattivato subito (Monitor, menu dell'icona, Impostazioni)."""
        enabled = bool(enabled)
        if not daemon_ui.set_autostart(enabled):
            messagebox.showerror("DocIndexer", tr("Impossibile modificare l'avvio automatico di Windows."))
            enabled = daemon_ui.autostart_enabled()
        self.cfg.autostart = enabled
        self.save_config()
        pages = getattr(self, "pages", {})
        if "monitor" in pages:
            pages["monitor"].autostart.set(enabled)
        settings = pages.get("settings")
        if settings is not None:
            settings.autostart.set(enabled)
            saved = list(settings._saved)       # già salvato: non conta come modifica in sospeso
            saved[6] = enabled
            settings._saved = tuple(saved)
        if self.tray and self.tray.icon is not None:
            try:
                self.tray.icon.update_menu()
            except Exception:  # noqa: BLE001
                pass

    def toggle_pause(self):
        self.cfg.paused = not self.cfg.paused
        self.save_config()
        if self.indexer:
            self.indexer.set_paused(self.cfg.paused)
        self.refresh_stats()

    def _user_input(self, _event=None):
        """Tasto, clic o rotellina nella finestra: l'indicizzazione si ferma al prossimo punto di pausa e
        riprende 2,5 s dopo l'ultimo input, così ricerca e interfaccia non diventano lente."""
        ix = self.indexer
        if ix is not None:
            ix.throttle.hold(2.5)

    def set_resource_level(self, level: int):
        """Slider "Risorse per l'indicizzazione" del Monitor (e "Riduci al minimo"): imposta tetto di CPU,
        thread OCR, priorità e risparmio energetico, li applica subito e li salva. Il modulo di Impostazioni
        si aggiorna con i nuovi valori (senza risultare modificato se non lo era già)."""
        level = max(1, min(len(RESOURCE_LEVELS), int(level)))
        _name, cpu, idle, threads = RESOURCE_LEVELS[level]
        cfg = self.cfg
        cfg.resource_level, cfg.cpu_limit, cfg.cpu_limit_idle, cfg.ocr_threads = level, cpu, idle, threads
        self.save_config()
        if self.indexer:
            self.indexer.apply_resources()
        settings = self.pages.get("settings") if hasattr(self, "pages") else None
        if settings is not None:
            try:
                was_dirty = settings.dirty()
                for key in ("cpu_limit", "cpu_limit_idle", "ocr_threads"):
                    settings.vars[key].set(str(getattr(cfg, key)))
                if not was_dirty:
                    settings._saved = settings.snapshot()
            except (tk.TclError, AttributeError, KeyError):
                pass

    def maximize(self):
        """Ingrandita nell'area di lavoro (sopra la barra delle applicazioni)."""
        try:
            if self.state() != "zoomed":
                self.state("zoomed")
        except tk.TclError:
            pass

    def show_window(self):
        was_hidden = self.state() == "withdrawn"
        hide_until_ready(self)
        self.deiconify()
        self.after(30, apply_frameless, self, 60, self.maximize if was_hidden else None)
        for w in self._detached():
            if w.state() == "withdrawn":
                w.show_again()
        if getattr(self, "current", None) == "search":
            self.after(400, self._open_panes)
        self.lift()
        self.focus_force()
        self.attributes("-topmost", True)
        self.after(300, lambda: self.attributes("-topmost", False))
        self.after(350, self._lift_panes)

    def _lift_panes(self):
        """The detached panes in front of the main window, which has just been shown."""
        for w in self._detached():
            if w.state() in ("normal", "zoomed"):
                w.lift()

    def _tick(self):
        """Ogni secondo: monitor, stato nell'intestazione, suggerimento dell'icona."""
        try:
            self.pages["monitor"].resources.sample()     # storico di CPU e RAM anche a finestra nascosta
            self._ticks += 1
            if self._ticks % 60 == 0 and self._db_ready:  # ogni minuto: indice cambiato -> ricerche salvate
                self._check_index()
            if self.state() != "withdrawn" or self.tray:
                self.refresh_stats()
        except Exception:  # noqa: BLE001
            pass
        self.after(1000, self._tick)

    def _tray_text(self, s: dict) -> str:
        if self.cfg.paused:
            return "DocIndexer · " + tr("In pausa")
        todo = s["pending"] + s["processing"]
        return "DocIndexer · " + tr("{done} indicizzati, {todo} da fare", done=s["done"], todo=todo)

    def quit_app(self):
        if self.hotkey:
            self.hotkey.stop()
        try:
            self.pages["search"].remember_panes()
            self.pages["search"]._cancel_regex()     # la ricerca regex in corso non resta accesa
        except (AttributeError, KeyError, tk.TclError):
            pass
        if self.indexer:
            self.indexer.stop()
        wordworker.server.close()
        preview.cleanup_temp()             # nessuna anteprima resta sul disco
        if self.tray:
            self.tray.stop()
        if getattr(self, "single", None):
            self.single.release()
        self.destroy()

    def _ocr_changed(self):
        """Il modello scelto in Importa / Elaborazione resta salvato per le prossime aperture."""
        key = self.ocr_var.get() or ocr.DEFAULT_MODEL
        self.cfg.ocr_model = key
        self.default_ocr = key
        self.save_config()
        settings = self.pages.get("settings") if hasattr(self, "pages") else None
        if settings is not None and settings.vars["ocr_model"].get() != key:
            settings.vars["ocr_model"].set(key)

    def save_config(self):
        """Salva config.json mantenendo come modello OCR quello predefinito, non quello del lavoro corrente."""
        current = self.cfg.ocr_model
        self.cfg.ocr_model = self.default_ocr
        try:
            self.cfg.save()
        finally:
            self.cfg.ocr_model = current

    def check_tools(self):
        self._ensure_ocr_model()           # di solito già fatto all'avvio dell'indicizzazione
        missing = [s.name for s in tools.check_all(self.cfg) if not s.ok and not s.optional]
        if missing and messagebox.askyesno(
                tr("Strumenti mancanti"),
                tr("Mancano alcuni strumenti necessari:") + "\n\n- " + "\n- ".join(missing)
                + "\n\n" + tr("Vuoi aprire la pagina per installarli?")):
            self.show("settings")
            self.pages["settings"].tabs.set(tr("Strumenti esterni"))

    def _pump(self):
        try:
            for _ in range(200):
                fn, args = self.events.get_nowait()
                fn(*args)
        except queue.Empty:
            pass
        self.after(80, self._pump)

    def reset_db(self):
        if "search" in getattr(self, "pages", {}):
            self.pages["search"]._cancel_regex()     # la ricerca in corso legge ancora il database di prima
        if self.indexer:
            self.indexer.stop()
            self.indexer = None
        self._stop_work()
        if self.db:
            self.db.close()
        self.db = None
        self._db_ready = False
        if self.ensure_db(quiet=True):
            self._run_indexer()
            self.refresh_stats()

    def ensure_db(self, quiet: bool = False) -> bool:
        if self._db_ready and self.db:
            return True
        try:
            opening, self._opening = self._opening, None
            if opening is not None:              # apertura cominciata all'avvio in un altro thread
                opening["thread"].join()
                if opening["error"]:
                    raise opening["error"]
                self.db = opening["db"]
            else:
                self.db = Database(self.cfg.db_file)
                self.db.initialize()
            self.work = dbwork.DbWork(self.db, self)
            self._db_ready = True
            self.status.configure(text=f"DB: {os.path.basename(self.cfg.db_path)}")
            return True
        except Exception as exc:  # noqa: BLE001
            self.status.configure(text=tr("DB non connesso"))
            if not quiet:
                messagebox.showerror(tr("Database"), tr("Impossibile aprire il database:\n{exc}\n\nControlla il percorso in Impostazioni.",
                                                    exc=exc))
            return False

    def _open_db(self):
        """All'avvio il database si apre in un altro thread: dopo una chiusura brusca può richiedere tempo."""
        state = {"db": None, "error": None}

        def work():
            db = Database(self.cfg.db_file)
            try:
                db.initialize()
                state["db"] = db
            except Exception as exc:  # noqa: BLE001
                state["error"] = exc
            finally:
                db.close()

        state["thread"] = threading.Thread(target=work, daemon=True, name="db-open")
        state["thread"].start()
        self._opening = state

    def _when_open(self, fn):
        """fn() quando il database aperto da _open_db è pronto (o non si è aperto)."""
        if self._opening is not None and self._opening["thread"].is_alive():
            self.after(50, self._when_open, fn)
        else:
            fn()

    def _stop_work(self):
        work, self.work = self.work, None
        if work is not None:
            work.stop()

    def refresh_stats(self):
        """Conteggi letti in un altro thread; se quelli di prima non sono ancora arrivati non se ne chiedono altri."""
        if self._db_ready:
            self.work.read("stats", lambda db: {**db.stats(), "db_size": db.db_size()}, self._show_stats,
                           error=lambda _exc: None, skip_busy=True)

    def _show_stats(self, s: dict):
        if self.state() == "withdrawn":
            if self.tray:
                self.tray.update(self._tray_text(s))
            return
        if self.current == "monitor":
            self.pages["monitor"].refresh(s)
        text = tr("{total} file, {done} indicizzati", total=s["total"], done=s["done"])
        zoom = self.zoom_of(self)
        if zoom < 80:                                  # very small interface: always show the way back
            text += "  ·  " + tr("Dimensione interfaccia {p}%", p=zoom) + " (Ctrl+0 = 100%)"
        self.status.configure(text=text)
        if self.tray:
            self.tray.update(self._tray_text(s))

    def destroy(self):
        self._destroyed = True
        self._stop_work()                # finisce di salvare note e colori
        super().destroy()

    def mainloop(self, *args, **kwargs):
        """CustomTkinter, al primo mainloop, nasconde la finestra, elabora gli eventi in sospeso e poi ne
        ripristina lo stato: se nel frattempo il programma è stato chiuso (seconda istanza, termini rifiutati,
        uscita dall'icona) quel ripristino fallisce con «application has been destroyed». Non è un errore."""
        try:
            super().mainloop(*args, **kwargs)
        except tk.TclError:
            if not getattr(self, "_destroyed", False):
                raise

    def on_close(self):
        """Chiudere la finestra la nasconde: DocIndexer continua a lavorare (icona vicino all'orologio)."""
        if self.tray and self.tray.icon is not None:
            for w in self._detached():             # they come back with the main window
                w.page.remember_panes()
                w.withdraw()
            self.withdraw()
        else:
            self.quit_app()


def run_mainloop(root):
    """Avvia il ciclo di eventi di una finestra principale. Se la finestra è già stata distrutta durante l'avvio
    (vedi App.mainloop) il TclError non è un errore; se invece esiste ancora, l'errore è vero e si propaga."""
    try:
        root.mainloop()
    except tk.TclError:
        try:
            root.winfo_exists()
        except tk.TclError:
            return
        raise


def main():
    folder = shellmenu.folder_from_argv(sys.argv)
    if folder and daemon_ui.send_to_running(daemon_ui.add_message(folder)):
        return       # tasto destro «Aggiungi a DocIndexer»: la cartella va al DocIndexer già aperto
    background = "--background" in sys.argv and not folder
    if not folder and daemon_ui.send_to_running(b"" if background else b"show"):
        return       # DocIndexer è già aperto: si mostra quello (avvio con Windows: niente), senza creare un'altra finestra
    run_mainloop(App(background=background, add_folder=folder))

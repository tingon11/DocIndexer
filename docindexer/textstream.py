# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Anteprima di testo a pezzi: di un file enorme si carica solo il punto del risultato, il resto mentre si scorre.

Il testo sta nel database a "pagine" (circa 1 MB l'una nei file letti a pezzi). Qui ogni pagina si divide in
pezzi di circa PIECE caratteri, tagliati a fine riga: arrivando in fondo (o in cima) al riquadro si aggiunge il
pezzo successivo (o precedente) e si toglie quello più lontano, così il riquadro resta sempre leggero. Il
database si legge in un thread: la finestra non aspetta mai il disco."""
from __future__ import annotations

import bisect
import threading

from . import preview

PIECE = 40_000        # caratteri per pezzo
KEEP = 6              # pezzi tenuti nel riquadro
EDGE = 0.04           # si carica quando manca meno di così al bordo


def cut_pieces(text: str, size: int = PIECE) -> list[tuple[int, int]]:
    """(inizio, fine) dei pezzi del testo, tagliati dopo un a capo o, se non ce ne sono, dopo uno spazio."""
    out, pos = [], 0
    while pos < len(text):
        end = min(len(text), pos + size)
        if end < len(text):
            cut = text.rfind("\n", pos, end)
            if cut <= pos:
                cut = text.rfind(" ", pos, end)
            if cut > pos:
                end = cut + 1
        out.append((pos, end))
        pos = end
    return out


class TextStream:
    """Riempie un CTkTextbox un pezzo per volta. fetch(page_no, step) legge una pagina: step 0 = quella (o la
    prima dopo, se manca), +1 / -1 = la successiva / la precedente; ritorna (page_no, testo) o None."""

    def __init__(self, box, fetch, post, page_no: int, groups: list, first_hit, empty: str):
        self.box, self.tb = box, box._textbox
        self.fetch, self.post, self.groups, self.first_hit, self.empty = fetch, post, groups, first_hit, empty
        self.pieces: list[dict] = []       # pezzi nel riquadro, dall'alto in basso
        self.closed = False
        self._busy = False
        self._pages: dict[int, tuple[str, list]] = {}      # ultime pagine lette
        self._ends = {1: False, -1: False}                 # inizio / fine del documento raggiunti
        for tag in self.tb.tag_names():
            if tag.startswith("hit"):
                self.tb.tag_remove(tag, "1.0", "end")
        self.tb.delete("1.0", "end")
        self.tb.configure(yscrollcommand=self._scrolled)
        self._run(lambda: self._start(page_no), self._started)

    def close(self) -> None:
        self.closed = True

    # ------------------------------------------------------- lettura (thread)
    def _run(self, work, done) -> None:
        self._busy = True

        def go():
            try:
                res = work()
            except Exception:  # noqa: BLE001  database chiuso o file tolto dall'indice nel frattempo
                res = None
            self.post(self._finish, done, res)

        threading.Thread(target=go, daemon=True, name="text-stream").start()

    def _finish(self, done, res) -> None:
        if self.closed or not self.box.winfo_exists():
            return
        self._busy = False
        done(res)

    def _load(self, page_no: int, step: int) -> int | None:
        got = self.fetch(page_no, step)
        if got is None:
            return None
        n, text = got
        while len(self._pages) >= 3:
            self._pages.pop(next(iter(self._pages)))
        self._pages[n] = (text, cut_pieces(text))
        return n

    def _piece(self, page: int, i: int) -> dict:
        text, cuts = self._pages[page]
        a, b = cuts[i]
        body = text[a:b]
        shown = preview.wrap_for_display(body)
        starts = [0] + [k + 1 for k, ch in enumerate(shown) if ch == "\n"]
        hits = []
        for gi, terms in enumerate(self.groups):
            for s, e in preview.find_hits(body, terms):
                spans = []
                for pos in (s, e):
                    ln = bisect.bisect_right(starts, pos) - 1
                    spans.append((ln, pos - starts[ln]))
                hits.append((gi, *spans))
        if not shown.endswith("\n"):
            shown += "\n"                 # ogni pezzo è fatto di righe intere: aggiungere e togliere resta semplice
        return {"page": page, "i": i, "text": shown, "lines": shown.count("\n"), "hits": hits}

    def _start(self, page_no: int) -> dict | None:
        page = self._load(page_no, 0)
        if page is None:
            page = self._load(page_no, -1)
        if page is None:
            return None
        text, cuts = self._pages[page]
        if not cuts:
            return None
        hit = self.first_hit(text, self.groups) if self.groups else None
        i = bisect.bisect_right([a for a, _b in cuts], hit) - 1 if hit is not None else 0
        return self._piece(page, i)

    def _next(self, page: int, i: int, step: int) -> dict | None:
        """Pezzo accanto a (page, i): stessa pagina, oppure la prossima / precedente."""
        if page not in self._pages:
            self._load(page, 0)
        if page in self._pages and 0 <= i + step < len(self._pages[page][1]):
            return self._piece(page, i + step)
        while True:
            page = self._load(page, step)
            if page is None:
                return None
            n = len(self._pages[page][1])
            if n:
                return self._piece(page, 0 if step > 0 else n - 1)

    # -------------------------------------------------------- riquadro (GUI)
    def _started(self, piece) -> None:
        if piece is None:
            self.tb.insert("1.0", self.empty)
            return
        self._insert(piece, 1)
        if piece["hits"]:
            ln, col = min(h[1] for h in piece["hits"])
            self.tb.see(f"{ln + 1}.{col}")
        self._check()

    def _insert(self, piece: dict, step: int) -> None:
        if step > 0:
            base = 1 + sum(p["lines"] for p in self.pieces)
            self.tb.insert(f"{base}.0", piece["text"])
            self.pieces.append(piece)
        else:
            base = 1
            top = int(self.tb.index("@0,0").split(".")[0])
            self.tb.insert("1.0", piece["text"])
            self.pieces.insert(0, piece)
            self.tb.yview(f"{top + piece['lines']}.0")      # quello che si sta leggendo resta dov'è
        by_tag: dict[int, list[str]] = {}
        for gi, (l0, c0), (l1, c1) in piece["hits"]:
            by_tag.setdefault(gi, []).extend((f"{base + l0}.{c0}", f"{base + l1}.{c1}"))
        for gi, spans in by_tag.items():
            self.tb.tag_configure(f"hit{gi}", background=preview.color(gi), foreground="#000000")
            for k in range(0, len(spans), 2000):
                self.tb.tag_add(f"hit{gi}", *spans[k:k + 2000])
        while len(self.pieces) > KEEP:                      # via il pezzo più lontano da dove si legge
            if step > 0:
                old = self.pieces.pop(0)
                top = int(self.tb.index("@0,0").split(".")[0])
                self.tb.delete("1.0", f"{old['lines'] + 1}.0")
                self.tb.yview(f"{max(1, top - old['lines'])}.0")
                self._ends[-1] = False
            else:
                old = self.pieces.pop()
                last = 1 + sum(p["lines"] for p in self.pieces)
                self.tb.delete(f"{last}.0", f"{last + old['lines']}.0")
                self._ends[1] = False

    def _scrolled(self, a, b) -> None:
        self.box._y_scrollbar.set(a, b)
        if not self.closed and not self._busy:
            self._check(float(a), float(b))

    def _check(self, a: float | None = None, b: float | None = None) -> None:
        """Vicino a un bordo: si chiede il pezzo che manca da quella parte."""
        if self._busy or self.closed or not self.pieces:
            return
        if a is None:
            a, b = self.tb.yview()
        step = 1 if b > 1 - EDGE and not self._ends[1] else -1 if a < EDGE and not self._ends[-1] else 0
        if not step:
            return
        edge = self.pieces[-1 if step > 0 else 0]

        def done(piece):
            if piece is None:
                self._ends[step] = True
            else:
                self._insert(piece, step)
            self.box.after(30, self._check)      # la finestra disegna, poi si guarda se serve altro

        self._run(lambda: self._next(edge["page"], edge["i"], step), done)

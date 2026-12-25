# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Espressioni regolari "leggibili": pattern pronti, blocchi da comporre e un editor con prova dal vivo.

Nell'editor l'utente non scrive per forza la regex a mano: sceglie pattern pronti (e-mail, telefono,
IBAN...) e blocchi (cifra, lettera, ripetizioni, "oppure"...) che vengono inseriti nel punto del
cursore, e sotto vede la spiegazione in parole della regex e i risultati su un testo di prova.
"""
from __future__ import annotations

import json
import re
import tkinter as tk

import customtkinter as ctk

from . import theme
from . import dialogs as messagebox   # avvisi nel tema
from .dialogs import decorate
from .config import DATA_DIR
from .i18n import tr

PATTERNS_FILE = DATA_DIR / "regex_patterns.json"   # pattern pronti dell'utente (modificabili)

# (nome, regex, esempio) — i nomi passano da tr() quando sono mostrati.
# La ricerca ignora maiuscole/minuscole: dove contano (targhe, documenti, Bitcoin) si usa (?-i:...).
# I (?<!...) e (?!...) ai bordi evitano di trovare un pezzo di un numero o di un codice più lungo; \xa0 è lo
# spazio unificatore, frequente nei PDF e nei documenti Word. Niente gruppi numerati o \1: i pattern si
# possono unire in OR nell'editor. Ogni pattern ha esempi giusti e sbagliati in tests/test_regexlib.py.
PATTERNS: list[tuple[str, str, str]] = [
    ("Indirizzo e-mail",
     r"(?<![\w+-])(?<!\w\.)\w+(?:(?:\.|[+-]+)\w+)*@(?!\dx\.)[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}",
     "mario.rossi@example.com"),
    # cellulari: 3xx + 7 cifre (o 6 se c'è il +39); fissi: 02, 06 o prefisso di 3-4 cifre
    ("Telefono italiano",
     r"(?:(?<![\w+])|(?<=tel)|(?<=cell)|(?<=fax))(?<!\d[.,-])(?<!\+\d\d[ \xa0.-])(?<!\+\d\d\d[ \xa0.-])"
     r"(?:(?:\+|00)39\)?[ \xa0.-]?3\d{2}[ \xa0./-]?\d{3}[ \xa0.-]?\d{3}"
     r"|(?:(?:\+|00)39\)?[ \xa0.-]?)?(?:"
     r"3\d{2}[ \xa0./-]?(?:\d{7}|\d{3}[ \xa0.-]\d{4}|\d{4}[ \xa0.-]\d{3}|\d{2}[ \xa0.-]\d{5}"
     r"|\d{3}[ \xa0.-]\d{2}[ \xa0.-]\d{2}|\d{2}[ \xa0.-]\d{2}[ \xa0.-]\d{3})"
     r"|0[1-9]\d{7,8}"
     r"|(?:\(0\d{1,3}\)[ \xa0./-]?|0(?:[26]|[1-9]\d{1,2})[ \xa0./-])"
     r"(?:\d{5,8}|\d{3,4}[ \xa0.-]\d{3,4}|\d{2}[ \xa0.-]\d{3}[ \xa0.-]\d{3}|\d{3}[ \xa0.-]\d{2}[ \xa0.-]\d{2}"
     r"|\d{2}(?:[ \xa0.-]\d{2}){3}|\d{2}[ \xa0.-]\d{2}[ \xa0.-]\d{2,3})))"
     r"(?!\w|[.,:-]\d)",
     "+39 333 123 4567"),
    ("Telefono internazionale",
     r"(?<![\w+])\+[1-9](?:\)?[ \xa0./-]?\(?\d){7,14}(?!\w|,\d)", "+90 532 123 45 67"),
    # IT e SM con la loro struttura (anche "IT 60 X 05428 11101 000000123456"), poi gli altri paesi
    ("IBAN",
     r"\b(?:(?:IT|SM)[ \xa0]?\d{2}[ \xa0]?[A-Z][ \xa0]?(?:\d[ \xa0]?){10}(?:[A-Z0-9][ \xa0]?){11}[A-Z0-9]"
     r"|(?:MT|MU|SC)\d{2}(?:[ \xa0]?[A-Z0-9]{4}){6}[ \xa0]?[A-Z0-9]{2,3}"
     r"|(?:A[DELTZ]|B[AEGHRY]|C[HRYZ]|D[EKO]|E[EGS]|F[IOR]|G[BEILRT]|H[RU]|I[ELQS]|JO|K[WZ]|L[BCITUVY]"
     r"|M[CDEKNR]|N[ILO]|OM|P[KLST]|QA|R[OSU]|S[ADEIKOTV]|T[LNR]|UA|V[AG]|XK)\d{2}"
     r"(?:[A-Z0-9]{11,30}|[ \xa0][A-Z0-9]{4}(?:[ \xa0](?=[A-Z]{0,3}\d)[A-Z0-9]{4}){1,6}"
     r"(?:[ \xa0](?=[A-Z]{0,2}\d)[A-Z0-9]{1,3})?))\b",
     "IT60 X054 2811 1010 0000 0123 456"),
    # giorno 01-31 (donne 41-71); le lettere LMNPQRSTUV al posto delle cifre sono l'omocodia
    ("Codice fiscale",
     r"\b(?=[A-Z]*\d)[A-Z]{6}[\dLMNP-V]{2}[A-EHLMPR-T][0-7LMNP-T][\dLMNP-V][A-MZ][\dLMNP-V]{3}[A-Z]\b",
     "RSSMRA80A01H501U"),
    # le cifre 8-10 sono il codice della provincia: 001-100, 120, 121, 888, 999
    ("Partita IVA",
     r"(?<![\w+])(?<!\d[.,])(?:IT[ \xa0-]?)?(?!0{7})\d{7}(?:0(?!00)\d{2}|100|12[01]|888|999)\d(?!\w|[.,]\d)",
     "IT01234560017"),
    ("Targa italiana",
     r"\b(?:(?-i:[A-HJ-NPR-TV-Z]{2}[ \xa0-]?\d{3}[ \xa0-]?[A-HJ-NPR-TV-Z]{2})"
     r"|[A-HJ-NPR-TV-Z]{2}\d{3}[A-HJ-NPR-TV-Z]{2})\b",
     "AB 123 CD"),
    ("Indirizzo IP (v4)",
     r"(?<![\w.])(?:(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)\.){3}(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?!\w|\.\d)",
     "192.168.1.10"),
    # la punteggiatura finale e la parentesi che chiude la frase non fanno parte dell'indirizzo
    ("Indirizzo web (URL)",
     r"(?:https?://|(?<!\w)www\.)(?:[^\s<>\"'()]|\([^\s<>\"'()]*\))*"
     r"(?:\([^\s<>\"'()]*\)|[^\s<>\"'().,;:!?\[\]{}»”’])",
     "https://www.osintinfo.net"),
    # lo stesso separatore tra giorno, mese e anno
    ("Data (gg/mm/aaaa)",
     r"(?<![^\W_])(?<!\d[/.])(?<!\b\d-)(?<!\b\d\d-)(?=\d+(?:/\d+/|\.\d+\.|-\d+-)\d)"
     r"(?:0?[1-9]|[12]\d|3[01])[/.-](?:0?[1-9]|1[0-2])[/.-]"
     r"(?:[12]\d{3}(?![^\W_])|\d{2}(?![^\W_]|[/.]\d|-\d{1,3}(?![\d/.])))",
     "02/03/2026"),
    ("Data (aaaa-mm-gg)", r"(?<!\d)[12]\d{3}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])(?!\d)", "2026-03-02"),
    ("Ora (hh:mm)",
     r"(?:(?<![^\W_])|(?<=\dT))(?<!\d:)(?<!\b[\da-f]{2}:)(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?(?!\d|:\w)",
     "17:24:01"),
    # Visa, Mastercard, Maestro, JCB (16 cifre) e American Express (15)
    ("Carta di credito",
     r"(?<!\w)(?<!\d[.,])(?<!\d{4}[ \xa0-])(?:(?:4\d{3}|5[0-8]\d{2}|6\d{3}|2[2-7]\d{2}|35\d{2})(?:[ \xa0-]?\d{4}){3}"
     r"|3[47]\d{2}[ \xa0-]?\d{6}[ \xa0-]?\d{5})(?!\w|[ \xa0-]\d{4}(?!\d))",
     "4111 1111 1111 1111"),
    ("Importo in euro",
     r"(?:(?:€|\b(?:euro|EUR)\b)[ \xa0]?\d+(?:[.,]\d+)*"
     r"|(?<!\w)(?<!\d[.,])\d+(?:[.,]\d+)*[ \xa0]?(?:€|(?:euro|EUR)\b))",
     "€ 1.250,00"),
    ("Indirizzo Bitcoin",
     r"\b(?:bc1[ac-hj-np-z02-9]{39}(?:[ac-hj-np-z02-9]{20})?"
     r"|(?-i:(?=[a-z1-9]*[A-Z])(?=[A-Z1-9]*[a-z])[13][a-km-zA-HJ-NP-Z1-9]{25,34}))\b",
     "bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq"),
    # le prime due cifre sono l'ente che assegna il codice; anche scritto 35-693803-564380-9
    ("IMEI",
     r"(?<!\w)(?<!\d[.,-])(?:01|3[0359]|4[459]|5[0-4]|86|9[189])"
     r"(?:\d{13}|[ \xa0-]\d{6}[ \xa0-]\d{6}[ \xa0-]\d|\d{4}[ \xa0-]\d{2}[ \xa0-]\d{6}[ \xa0-]\d)(?!\w|[.,-]\d)",
     "356938035643809"),
    # passaporti e carte d'identità (AA 1234567), carta d'identità elettronica (CA12345AB)
    ("Passaporto / documento",
     r"\b(?-i:[A-Z]{2}[ \xa0]?\d{7}|[A-Z]{1,2}\d{6,9}|C[A-Z]\d{5}[A-Z]{2})\b", "YA1234567"),
    # latitudine fino a 90, longitudine fino a 180
    ("Coordinate GPS",
     r"(?<![\w.])-?(?:90\.0{4,}|[1-8]?\d\.\d{4,})(?:°?[ \xa0]?[NS]\b)?°?\s*[,;]\s*"
     r"-?(?:180\.0{4,}|(?:1[0-7]\d|[1-9]?\d)\.\d{4,})(?!\d|\.\d)",
     "41.9028, 12.4964"),
    # almeno una lettera; esclusi i colori (#ffd400), le ancore degli URL e le entità HTML (&#39;)
    ("Hashtag",
     r"(?<![\w&/#])#(?!(?=[a-f]*\d)(?:[\da-f]{6}|[\da-f]{3})\b)(?=\w*[^\W\d_])\w+", "#osint"),
    ("Nome utente (@)", r"(?<!\w)(?<!\w[.+-])@\w{2,}(?:\.\w+)*", "@utente"),
]


# Regex predefinite delle versioni precedenti -> nome del pattern: chi le ha ancora nel proprio file dei
# pattern (salvato alla prima modifica) riceve quella attuale; le regex cambiate dall'utente non si toccano.
OLD_DEFAULTS: dict[str, str] = {
    r"(?<![\w.+-])[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}": "Indirizzo e-mail",
    r"(?:\+39[ .]?)?(?:3\d{2}|0\d{1,3})[ .-]?\d{3,4}[ .-]?\d{3,4}": "Telefono italiano",
    r"\+\d{1,3}[ .-]?\(?\d{1,4}\)?(?:[ .-]?\d{2,4}){2,4}": "Telefono internazionale",
    r"\b[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?\b": "IBAN",
    r"\b[A-Z]{6}\d{2}[A-EHLMPR-T]\d{2}[A-Z]\d{3}[A-Z]\b": "Codice fiscale",
    r"\b(?:IT ?)?\d{11}\b": "Partita IVA",
    r"\b[A-Z]{2} ?\d{3} ?[A-Z]{2}\b": "Targa italiana",
    r"\b(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)\b": "Indirizzo IP (v4)",
    r"https?://[^\s<>\"']+|www\.[^\s<>\"']+": "Indirizzo web (URL)",
    r"\b(?:0?[1-9]|[12]\d|3[01])[/.-](?:0?[1-9]|1[0-2])[/.-](?:\d{4}|\d{2})\b": "Data (gg/mm/aaaa)",
    r"\b\d{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12]\d|3[01])\b": "Data (aaaa-mm-gg)",
    r"\b(?:[01]?\d|2[0-3]):[0-5]\d(?::[0-5]\d)?\b": "Ora (hh:mm)",
    r"\b(?:\d{4}[ -]?){3}\d{4}\b": "Carta di credito",
    r"(?:€ ?\d[\d.]*(?:,\d{2})?|(?<![\d.])\d[\d.]*(?:,\d{2})? ?(?:€|euro|EUR))": "Importo in euro",
    r"\b(?:bc1[a-z0-9]{25,59}|[13][a-km-zA-HJ-NP-Z1-9]{25,34})\b": "Indirizzo Bitcoin",
    r"\b\d{15}\b": "IMEI",
    r"\b[A-Z]{1,2}\d{6,9}\b": "Passaporto / documento",
    r"-?\d{1,2}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}": "Coordinate GPS",
    r"#\w+": "Hashtag",
    r"(?<!\w)@\w{2,}": "Nome utente (@)",
    r"[\w.+-]+@[\w-]+(?:\.[\w-]+)*\.[A-Za-z]{2,}": "Indirizzo e-mail",
    r"(?:€ ?\d[\d.]*(?:,\d{2})?|\d[\d.]*(?:,\d{2})? ?(?:€|euro|EUR))": "Importo in euro",
}
_OLD_EXAMPLES = {"IT01234567890"}   # esempio della partita IVA senza un codice provincia valido


def _update(p: dict) -> dict:
    """Pattern salvato con una vecchia regex predefinita -> quella attuale (il nome resta quello salvato)."""
    name = OLD_DEFAULTS.get(p["regex"])
    for n, regex, example in PATTERNS:
        if n == name:
            return dict(p, regex=regex, example=example if p.get("example") in _OLD_EXAMPLES else p.get("example", ""))
    return p


def load_patterns() -> list[dict]:
    """Pattern pronti: quelli salvati dall'utente, oppure i predefiniti la prima volta.
    Ogni pattern è {"name", "regex", "example"}; i nomi dei predefiniti si traducono con tr()."""
    try:
        data = json.loads(PATTERNS_FILE.read_text(encoding="utf-8"))
        return [_update(p) for p in data if isinstance(p, dict) and p.get("name") and p.get("regex")]
    except (OSError, ValueError):
        return default_patterns()


def default_patterns() -> list[dict]:
    return [{"name": n, "regex": r, "example": e} for n, r, e in PATTERNS]


def save_patterns(patterns: list[dict]) -> None:
    PATTERNS_FILE.parent.mkdir(parents=True, exist_ok=True)
    PATTERNS_FILE.write_text(json.dumps(patterns, ensure_ascii=False, indent=2), encoding="utf-8")


class PatternDialog(ctk.CTkToplevel):
    """Crea o modifica un pattern pronto: nome, espressione regolare, esempio (per la prova)."""

    def __init__(self, master, fonts, pattern: dict | None, on_save):
        super().__init__(master, fg_color=theme.BG)
        self.on_save = on_save
        decorate(self, tr("Modifica pattern") if pattern else tr("Nuovo pattern"), minimize=False, maximize=False)
        theme.place_window(self, 640, 420, master=master.winfo_toplevel(), min_size=(520, 340))
        try:
            self.transient(master.winfo_toplevel())
        except tk.TclError:
            pass
        p = pattern or {}
        self.vars = {}
        for i, (key, label) in enumerate((("name", "Nome"), ("regex", "Espressione regolare"),
                                          ("example", "Esempio (facoltativo)"))):
            theme.caption(self, tr(label), fonts).pack(anchor="w", padx=16, pady=(14 if i == 0 else 8, 4))
            v = tk.StringVar(value=tr(p.get(key, "")) if key == "name" else p.get(key, ""))
            e = ctk.CTkEntry(self, textvariable=v, height=32,
                             font=ctk.CTkFont(family=theme.mono_font() if key == "regex" else theme.ui_font(),
                                              size=13))
            e.pack(fill="x", padx=16)
            v.trace_add("write", lambda *_: self.check())
            self.vars[key] = v
        self.msg = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=600, font=fonts.small)
        self.msg.pack(fill="x", padx=16, pady=(8, 0))
        btns = ctk.CTkFrame(self, fg_color="transparent")
        btns.pack(fill="x", side="bottom", padx=16, pady=14)
        ctk.CTkButton(btns, text=tr("Salva"), command=self.save).pack(side="right")
        ctk.CTkButton(btns, text=tr("Annulla"), fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=self.destroy).pack(side="right", padx=8)
        self.check()
        self.after(150, self.grab_set)

    def check(self) -> bool:
        rx, ex = self.vars["regex"].get().strip(), self.vars["example"].get()
        err = validate(rx) if rx else tr("La regex è vuota")
        if err:
            self.msg.configure(text=tr("Regex non valida: {err}", err=err), text_color=theme.ERR)
            return False
        if ex:
            ok = re.search(rx, ex, re.IGNORECASE) is not None
            self.msg.configure(text=(tr("L'esempio corrisponde alla regex.") if ok
                                     else tr("Attenzione: l'esempio non corrisponde alla regex.")),
                               text_color=theme.OK if ok else theme.WARN)
        else:
            self.msg.configure(text=explain(rx), text_color=theme.TEXT_DIM)
        return True

    def save(self):
        name = self.vars["name"].get().strip()
        if not name:
            self.msg.configure(text=tr("Scrivi un nome per il pattern."), text_color=theme.ERR)
            return
        if not self.check():
            return
        self.on_save({"name": name, "regex": self.vars["regex"].get().strip(),
                      "example": self.vars["example"].get().strip()})
        self.destroy()


# blocchi per comporre una regex: (etichetta, testo da inserire)
BLOCKS: list[tuple[str, str]] = [
    ("una cifra", r"\d"),
    ("una lettera", r"[A-Za-zÀ-ÿ]"),
    ("lettera o cifra", r"\w"),
    ("uno spazio", r"\s"),
    ("qualsiasi carattere", "."),
    ("una o più volte", "+"),
    ("zero o più volte", "*"),
    ("facoltativo", "?"),
    ("esattamente N volte", "{3}"),
    ("da N a M volte", "{2,4}"),
    ("oppure", "|"),
    ("gruppo ( )", "(?:)"),
    ("uno tra [ ]", "[]"),
    ("inizio/fine parola", r"\b"),
    ("punto letterale", r"\."),
]

# spiegazione dei pezzi più comuni di una regex, dal più lungo al più corto
_EXPLAIN = [
    (r"\d", "cifra"), (r"\D", "non cifra"), (r"\w", "lettera/cifra"), (r"\W", "non lettera"),
    (r"\s", "spazio"), (r"\S", "non spazio"), (r"\b", "confine di parola"), (r"\.", "punto"),
    (r"\+", "segno +"), (r"\-", "trattino"), (r"\(", "parentesi ("), (r"\)", "parentesi )"),
    ("(?:", "gruppo:"), ("(?-i:", "gruppo:"), ("(?<!", "non preceduto da:"), ("(?<=", "preceduto da:"), ("(?=", "seguito da:"),
    ("(?!", "non seguito da:"), ("+", "una o più volte"), ("*", "zero o più volte"), ("?", "facoltativo"),
    ("|", "OPPURE"), (".", "qualsiasi carattere"), ("^", "inizio riga"), ("$", "fine riga"),
]


def explain(pattern: str) -> str:
    """Traduzione approssimata in parole della regex (aiuta a capire cosa si sta cercando)."""
    out, i = [], 0
    while i < len(pattern):
        ch = pattern[i]
        m = re.match(r"\{(\d+)(?:,(\d*))?\}", pattern[i:])
        if m:
            a, b = m.group(1), m.group(2)
            out.append(tr("{a} volte", a=a) if b is None else
                       tr("da {a} a {b} volte", a=a, b=b) if b else tr("almeno {a} volte", a=a))
            i += m.end()
            continue
        if ch == "[":
            j = pattern.find("]", i + 1)
            if j > i:
                body = pattern[i + 1:j]
                neg = body.startswith("^")
                out.append((tr("nessuno tra") if neg else tr("uno tra")) + f" [{body.lstrip('^')}]")
                i = j + 1
                continue
        for tok, words in _EXPLAIN:
            if pattern.startswith(tok, i):
                out.append(tr(words))
                i += len(tok)
                break
        else:
            if ch == "\\" and i + 1 < len(pattern):
                out.append(f"«{pattern[i + 1]}»")
                i += 2
            elif ch == ")":
                out.append(tr("fine gruppo"))
                i += 1
            else:
                j = i
                while j < len(pattern) and pattern[j] not in "\\[](){}|.*+?^$":
                    j += 1
                out.append(f"«{pattern[i:j]}»" if j > i else ch)
                i = max(j, i + 1)
    return " · ".join(out)


def validate(pattern: str) -> str | None:
    """None se la regex è valida, altrimenti il messaggio d'errore."""
    try:
        re.compile(pattern)
        return None
    except re.error as exc:
        return str(exc)


class RegexEditor(ctk.CTkToplevel):
    """Editor di regex: pattern pronti e blocchi a sinistra, regex e spiegazione al centro, prova sotto."""

    def __init__(self, master, initial: str, on_ok, fonts: theme.Fonts):
        super().__init__(master, fg_color=theme.BG)
        decorate(self, tr("Editor di espressioni regolari"))
        theme.place_window(self, 1100, 760, master=master.winfo_toplevel(), min_size=(900, 600))
        self.on_ok = on_ok
        self.fonts = fonts
        try:
            self.transient(master.winfo_toplevel())
        except tk.TclError:
            pass

        left = ctk.CTkFrame(self, fg_color=theme.PANEL, width=350, corner_radius=4,
                            border_width=1, border_color=theme.BORDER)
        left.pack(side="left", fill="y", padx=(14, 8), pady=14)
        left.pack_propagate(False)
        theme.caption(left, tr("Pattern pronti"), fonts).pack(anchor="w", padx=12, pady=(12, 4))
        self.patterns = load_patterns()
        self.lst = ctk.CTkScrollableFrame(left, fg_color="transparent", height=300)
        self.lst.pack(fill="x", padx=6)
        prow = ctk.CTkFrame(left, fg_color="transparent")
        prow.pack(fill="x", padx=8, pady=(4, 0))
        ctk.CTkButton(prow, text="+ " + tr("Nuovo pattern"), height=26, font=fonts.small,
                      command=self.new_pattern).pack(side="left", fill="x", expand=True)
        ctk.CTkButton(prow, text=tr("Predefiniti"), height=26, font=fonts.small, fg_color=theme.NEUTRAL,
                      hover_color=theme.NEUTRAL_HOVER, command=self.reset_patterns).pack(side="left", padx=(4, 0))
        self._fill_patterns()
        theme.caption(left, tr("Blocchi"), fonts).pack(anchor="w", padx=12, pady=(12, 4))
        grid = ctk.CTkFrame(left, fg_color="transparent")
        grid.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        for i, (label, tok) in enumerate(BLOCKS):
            ctk.CTkButton(grid, text=tr(label), height=24, font=fonts.small,
                          fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                          command=lambda t=tok: self.insert(t)).grid(row=i // 2, column=i % 2, sticky="ew",
                                                                    padx=2, pady=2)
        grid.grid_columnconfigure((0, 1), weight=1)

        def fit_list(e):
            # short window: the pattern list (it scrolls) gives way, so every block button stays visible
            room = e.height / (theme.scaling(left) or 1.0) - (len(BLOCKS) + 1) // 2 * 28 - 130
            h = int(max(80, min(300, room)))
            if h != self._list_h:
                self._list_h = h
                self.lst.configure(height=h)

        self._list_h = 300
        tk.Misc.bind(left, "<Configure>", fit_list, add="+")

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(side="left", fill="both", expand=True, padx=(0, 14), pady=14)
        theme.caption(body, tr("Espressione regolare"), fonts).pack(anchor="w")
        self.entry = ctk.CTkTextbox(body, height=70, font=ctk.CTkFont(family=theme.mono_font(), size=14),
                                    wrap="char", border_width=1, border_color=theme.BORDER)
        self.entry.pack(fill="x", pady=(4, 6))
        self.entry.insert("1.0", initial or "")
        self.entry.bind("<KeyRelease>", lambda e: self.update_view())
        self.explain_lbl = ctk.CTkLabel(body, text="", anchor="w", justify="left", wraplength=680,
                                        text_color=theme.TEXT_SOFT, font=fonts.body)
        self.explain_lbl.pack(fill="x")
        self.err_lbl = ctk.CTkLabel(body, text="", anchor="w", text_color=theme.ERR, font=fonts.small)
        self.err_lbl.pack(fill="x")

        theme.caption(body, tr("Prova su un testo"), fonts).pack(anchor="w", pady=(12, 4))
        self.sample = ctk.CTkTextbox(body, height=200, wrap="word", border_width=1, border_color=theme.BORDER)
        self.sample.pack(fill="both", expand=True)
        self.sample.insert("1.0", tr("Scrivi o incolla qui un testo di prova: i risultati si evidenziano mentre "
                                     "componi la regex."))
        self.sample.bind("<KeyRelease>", lambda e: self.update_view())
        self.count_lbl = ctk.CTkLabel(body, text="", anchor="w", text_color=theme.TEXT_DIM, font=fonts.small)
        self.count_lbl.pack(fill="x", pady=(4, 0))

        btns = ctk.CTkFrame(body, fg_color="transparent")
        btns.pack(fill="x", pady=(10, 0))
        ctk.CTkButton(btns, text=tr("Usa nella ricerca"), width=170, command=self.ok).pack(side="right")
        ctk.CTkButton(btns, text=tr("Annulla"), width=110, fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=self.destroy).pack(side="right", padx=8)
        ctk.CTkButton(btns, text=tr("Svuota"), width=110, fg_color=theme.NEUTRAL, hover_color=theme.NEUTRAL_HOVER,
                      command=lambda: (self.entry.delete("1.0", "end"), self.update_view())).pack(side="left")
        self.update_view()
        self.after(150, self.grab_set)
        self.entry.focus_set()

    # ------------------------------------------------- pattern pronti modificabili
    def _fill_patterns(self):
        """Ogni riga: nome (clic = inserisci), ✎ modifica, ✕ elimina."""
        for w in self.lst.winfo_children():
            w.destroy()
        for i, p in enumerate(self.patterns):
            row = ctk.CTkFrame(self.lst, fg_color="transparent")
            row.pack(fill="x", pady=1)
            ctk.CTkButton(row, text=tr(p["name"]), anchor="w", height=26, fg_color="transparent",
                          hover_color=theme.HOVER, text_color=theme.TEXT,
                          command=lambda p=p: self.insert(p["regex"], p.get("example") or None)).pack(
                side="left", fill="x", expand=True)
            ctk.CTkButton(row, text="✎", width=26, height=24, fg_color="transparent", hover_color=theme.HOVER,
                          text_color=theme.TEXT_SOFT, command=lambda i=i: self.edit_pattern(i)).pack(side="left")
            ctk.CTkButton(row, text="✕", width=26, height=24, fg_color="transparent", hover_color=theme.HOVER,
                          text_color=theme.ERR, command=lambda i=i: self.delete_pattern(i)).pack(side="left")

    def _store(self):
        save_patterns(self.patterns)
        self._fill_patterns()

    def new_pattern(self):
        """Nuovo pattern; se nel campo c'è già una regex la si propone (così si salva quella composta)."""
        def add(p):
            self.patterns.append(p)
            self._store()

        PatternDialog(self, self.fonts, {"name": "", "regex": self.pattern(), "example": ""}
                      if self.pattern() else None, add)

    def edit_pattern(self, i: int):
        def upd(p):
            self.patterns[i] = p
            self._store()

        PatternDialog(self, self.fonts, self.patterns[i], upd)

    def delete_pattern(self, i: int):
        if messagebox.askyesno(tr("Elimina pattern"),
                               tr("Eliminare il pattern \"{name}\"?", name=tr(self.patterns[i]["name"])), parent=self):
            del self.patterns[i]
            self._store()

    def reset_patterns(self):
        if messagebox.askyesno(tr("Predefiniti"), tr("Ripristinare i pattern predefiniti? I pattern creati o "
                                                     "modificati da te andranno persi."), parent=self):
            self.patterns = default_patterns()
            self._store()

    def pattern(self) -> str:
        return self.entry.get("1.0", "end").strip().replace("\n", "")

    def insert(self, token: str, sample: str | None = None):
        """Inserisce il pezzo nel punto del cursore; un pattern pronto, se c'è già qualcosa, va in OR."""
        current = self.pattern()
        if sample is not None and current:
            token = "|" + token
        self.entry.insert("insert", token)
        if token.endswith(("(?:)", "[]")):
            self.entry.mark_set("insert", "insert-1c")   # cursore dentro le parentesi
        if sample:
            self.sample.insert("end", "\n" + sample)
        self.entry.focus_set()
        self.update_view()

    def update_view(self):
        pat = self.pattern()
        err = validate(pat) if pat else None
        self.err_lbl.configure(text=(tr("Regex non valida: {err}", err=err) if err else ""))
        self.explain_lbl.configure(text=explain(pat) if pat and not err else "")
        tb = self.sample._textbox
        tb.tag_remove("hit", "1.0", "end")
        tb.tag_configure("hit", background="#ffd400", foreground="#000000")
        n = 0
        if pat and not err:
            text = self.sample.get("1.0", "end-1c")
            for m in re.finditer(pat, text, re.IGNORECASE | re.MULTILINE):
                if m.end() > m.start():
                    tb.tag_add("hit", f"1.0+{m.start()}c", f"1.0+{m.end()}c")
                    n += 1
        self.count_lbl.configure(text=tr("{n} corrispondenze nel testo di prova", n=n))

    def ok(self):
        pat = self.pattern()
        err = validate(pat) if pat else tr("La regex è vuota")
        if err:
            self.err_lbl.configure(text=tr("Regex non valida: {err}", err=err))
            return
        self.on_ok(pat)
        self.destroy()

# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Lingua e alfabeto di un testo, senza librerie esterne.

  script(text)  alfabeto prevalente: latin, cyrillic, greek, arabic, hangul, thai, devanagari, tamil,
                telugu, cjk
  detect(text)  codice della lingua (it, en, ru, el...) o dell'alfabeto se la lingua non si capisce

Prima si conta a quale alfabeto appartengono le lettere; per gli alfabeti condivisi da più lingue
(latino, cirillico) si contano le parole più frequenti di ogni lingua ("il", "the", "der"...), in pezzi
presi da tutto il documento.
Serve a mostrare la lingua dei documenti, a filtrare la ricerca e a scegliere il modello OCR.
"""
from __future__ import annotations

import re
from collections import Counter

# intervalli Unicode -> alfabeto
_RANGES = (
    (0x0041, 0x024F, "latin"), (0x1E00, 0x1EFF, "latin"),
    (0x0370, 0x03FF, "greek"), (0x1F00, 0x1FFF, "greek"),
    (0x0400, 0x052F, "cyrillic"),
    (0x0600, 0x06FF, "arabic"), (0x0750, 0x077F, "arabic"), (0xFB50, 0xFDFF, "arabic"), (0xFE70, 0xFEFF, "arabic"),
    (0x0900, 0x097F, "devanagari"),
    (0x0B80, 0x0BFF, "tamil"),
    (0x0C00, 0x0C7F, "telugu"),
    (0x0E00, 0x0E7F, "thai"),
    (0x1100, 0x11FF, "hangul"), (0xAC00, 0xD7AF, "hangul"), (0x3130, 0x318F, "hangul"),
    (0x3040, 0x30FF, "cjk"), (0x4E00, 0x9FFF, "cjk"), (0x3400, 0x4DBF, "cjk"),
)

# alfabeto -> modello OCR (ocr.MODELS) che lo riconosce
SCRIPT_MODEL = {"latin": "multi", "cjk": "multi", "cyrillic": "cyrillic", "greek": "el", "arabic": "arabic",
                "hangul": "korean", "thai": "th", "devanagari": "devanagari", "tamil": "ta", "telugu": "te"}

# parole più frequenti (già senza accenti, come il testo normalizzato). Le liste latine contengono anche
# le parole in comune tra più lingue ("a", "e", "di"...): ognuna pesa meno se è di più lingue
_STOP = {
    "it": "il lo la i gli le l un uno una di a da in con su per tra fra e o ed ad del dello della dell dei degli "
          "delle al allo alla all ai agli alle dal dallo dalla dall dai dalle nel nello nella nell nei nelle sul "
          "sullo sulla sull sui sulle che chi cui non come anche piu ma se si ci ne mi ti questo questa questi "
          "queste quello quella quale quanto essere sono stato stata era erano ha hanno aveva viene solo dove "
          "quando dopo prima presso ogni sua suo suoi molto cosi quindi",
    "en": "the and of to in is that for it with as was on be by this are from at or have an a i which not but "
          "they you were has had his her he she we their our your will would can could may all any been if when "
          "who what there these those its than then other into about only must shall should do does no so such",
    "fr": "le la les l de des du d et est un une que qui qu dans pour pas sur au aux avec ce cet cette ces sont "
          "par plus ne se il ils elle elles nous vous on ou mais a en je son sa ses leur leurs ont ete etre avoir "
          "fait comme tout tous sans entre y etait peut aussi",
    "de": "der die das den dem des und ist nicht ein eine einen einem einer eines zu von mit sich auf fur im in "
          "auch es an am als werden wird wurde aus er sie wir ich oder sind war hat haben bei nach zum zur uber "
          "um wie noch nur aber dass durch wenn kann vom so bis unter vor",
    "es": "el la los las lo de del al y e o u que en un una unos unas es por con no se para a como mas pero su "
          "sus le les ya este esta estos estas ese esa son fue ha han ser era muy sin sobre entre hasta cuando "
          "donde tambien porque desde todo todos hay si mi yo nos",
    "pt": "o a os as e de do da dos das em um uma uns umas que para com nao no na nos nas por pelo pela se mais "
          "como mas foi ao aos sao ser esta este isso voce seu sua seus suas ou quando muito ja tambem so ele ela "
          "eles entre era depois sem mesmo ter tem foram pelos pelas ate",
    "sq": "dhe te ne per nga me nje eshte qe se si por edhe jane do ka u i e ky kjo jo mund ishte nuk ose kane "
          "duke sipas tij saj tyre kete cdo mbi pas para tek ku kur shume vetem gjithe pa deri nese",
    "tr": "ve bir bu da de icin ile ne var olan gibi daha cok kadar ama sonra ben sen o biz siz olarak degil mi "
          "her ki en ise veya oldu oldugu tarafindan bunu buna hem once ya yok cunku uzere sadece",
    "nl": "de het een en van in is dat op te zijn voor met die niet aan er ook als bij door maar om ze wordt "
          "worden naar uit of deze dit heeft hebben was over kan nog wel meer dan je ik hij zij wij tot geen moet",
    "ro": "si de la in cu pe un o care nu este din ca sa mai sunt ce fost pentru au dar acest aceasta a al ai "
          "ale prin sau se fi era lui ei dupa fara intre pana daca cand unei unui iar doar lor are cele",
    "pl": "i w z na nie sie do jest to ze o jak a od po tak za co ale juz przez dla oraz lub ktory ktora ktore "
          "jego jej ich byl byla bylo sa przy pod bez tym tego ten ta czy moze tylko byc aby gdy",
    "hr": "i je u na da se za su od ne kao sa iz ali bi ili sam smo ste to koji koja koje o s a nije bio bila "
          "bilo biti sve sto kako samo ako jer po prema nakon kod te ove ovo ima mogu",
    "ru": "и в не на что с он я как а по это из у к все она так его но за то же вы",
    "uk": "і в не на що з він я як а по це із у до та але ти вони ми ви за його її",
    "bg": "и в на не да се за от с че е по са като това но той тя ще ли",
    "sr": "и у на да се за је су од не као са из али би или сам смо сте то који",
    "el": "και το να η της του τα με σε που την των για δεν στο ειναι ο οι στην απο θα",
}
_STOP_SETS = {k: set(v.split()) for k, v in _STOP.items()}
_LATIN = ("it", "en", "fr", "de", "es", "pt", "sq", "tr", "nl", "ro", "pl", "hr")
_CYRILLIC = ("ru", "uk", "bg", "sr")

LANG_NAMES = {
    "it": "Italiano", "en": "Inglese", "fr": "Francese", "de": "Tedesco", "es": "Spagnolo", "pt": "Portoghese",
    "sq": "Albanese", "tr": "Turco", "nl": "Olandese", "ro": "Rumeno", "pl": "Polacco", "hr": "Croato",
    "ru": "Russo", "uk": "Ucraino", "bg": "Bulgaro", "sr": "Serbo", "el": "Greco",
    "latin": "Alfabeto latino", "cyrillic": "Cirillico", "greek": "Greco", "arabic": "Arabo", "hangul": "Coreano",
    "thai": "Thailandese", "devanagari": "Devanagari", "tamil": "Tamil", "telugu": "Telugu",
    "cjk": "Cinese / giapponese",
}
VERSION = "2"     # cambia quando cambia il riconoscimento: le lingue già salvate si ricalcolano da sole
_SAMPLE = 20000   # caratteri esaminati: bastano per decidere e restano veloci
_WINDOWS = 20     # nei testi lunghi: pezzi presi in punti diversi, non solo le prime pagine (indici, elenchi di nomi)
_WORD = re.compile(r"[^\W\d_]+")
# indirizzi web, e-mail, percorsi, domini e nomi di file: non sono parole ("com" non è portoghese)
_NOT_TEXT = re.compile(r"\S*(?://|@|\\)\S*|\b[\w-]+(?:\.[\w-]+)+")
# quante lingue latine hanno la stessa parola: "a" o "de" dicono poco, "della" dice tutto
_SHARED = Counter(w for lang in _LATIN for w in _STOP_SETS[lang])


def sample(text: str) -> str:
    """Pezzi distribuiti in tutto il testo (il testo intero se è corto)."""
    if len(text) <= _SAMPLE:
        return text
    size = _SAMPLE // _WINDOWS
    step = (len(text) - size) / (_WINDOWS - 1)
    return "\n".join(text[int(i * step):int(i * step) + size] for i in range(_WINDOWS))


def script_counts(text: str) -> Counter:
    counts: Counter = Counter()
    for ch in text[:_SAMPLE]:
        if not ch.isalpha():
            continue
        o = ord(ch)
        for lo, hi, name in _RANGES:
            if lo <= o <= hi:
                counts[name] += 1
                break
    return counts


def script(text: str, min_letters: int = 20) -> str | None:
    counts = script_counts(text)
    if sum(counts.values()) < min_letters:
        return None
    return counts.most_common(1)[0][0]


def detect(text: str) -> str | None:
    """Codice della lingua, oppure l'alfabeto se non si riconosce la lingua; None se c'è troppo poco testo."""
    from .textnorm import fold

    text = sample(text)
    sc = script(text)
    if sc is None:
        return None
    if sc == "latin":
        return _detect_latin(Counter(_WORD.findall(fold(_NOT_TEXT.sub(" ", text))))) or sc
    candidates = _CYRILLIC if sc == "cyrillic" else ("el",) if sc == "greek" else ()
    if not candidates:
        return sc
    words = Counter(_WORD.findall(fold(text)))
    total = sum(words.values())
    if total < 8:
        return sc
    scores = {lang: sum(n for w, n in words.items() if w in _STOP_SETS[lang]) for lang in candidates}
    best = max(scores, key=scores.get)
    # almeno il 4% delle parole tra quelle frequenti della lingua, altrimenti solo l'alfabeto
    return best if scores[best] >= max(3, total * 0.04) else sc


def _detect_latin(words: Counter) -> str | None:
    """Lingua in alfabeto latino, None se non è chiara.

    Una parola ripetuta non basta: oltre il 7% del testo non conta più (elenchi "... nato a ..."), le parole
    comuni a più lingue pesano meno, le lettere singole pesano poco e servono parole diverse tra loro: almeno
    tre, o due se nessun'altra lingua ci va vicino.
    """
    total = sum(words.values())
    if total < 8:
        return None
    cap = max(3, total * 0.07)
    scores, found = {}, {}
    for lang in _LATIN:
        score = hits = 0.0
        kinds = longer = 0
        for w in _STOP_SETS[lang]:
            n = min(words.get(w, 0), cap)
            if n:
                hits += n
                own = _SHARED[w] == 1           # di questa sola lingua
                longer += len(w) > 1
                kinds += len(w) > 1 or own      # le lettere singole proprie (es. "w" e "z" in polacco) valgono
                score += n / _SHARED[w] * (1.0 if len(w) > 1 else 0.5 if own else 0.25)
        scores[lang], found[lang] = score, (hits, kinds, longer)
    first, second = sorted(scores, key=scores.get, reverse=True)[:2]
    hits, kinds, longer = found[first]
    if not longer or kinds < 2 or hits < max(3, total * 0.04):
        return None
    if scores[first] < scores[second] * (1.2 if kinds > 2 else 2):
        return None
    return first


def name(code: str | None) -> str:
    from .i18n import tr

    return tr(LANG_NAMES.get(code, code)) if code else ""

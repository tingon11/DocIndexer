# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Codifica dei file di testo: da byte a caratteri giusti.

Ordine delle prove, dalla più sicura alla meno sicura:
  1. BOM (UTF-8, UTF-16, UTF-32), UTF-16 senza BOM, ISO-2022-JP;
  2. UTF-8, anche con qualche byte rovinato: un file enorme con una sola lettera spezzata resta UTF-8;
  3. codifica dichiarata dal documento (HTML, RTF, e-mail), se c'è;
  4. codifiche "storiche" senza segni di riconoscimento: si decodifica un campione con ognuna e si tiene quella
     le cui lettere somigliano di più a una lingua vera (vedi _LANGS). Con pochissime lettere è un'ipotesi.
"""
from __future__ import annotations

import codecs
import math
import re
import unicodedata
from functools import lru_cache

SAMPLE = 256 * 1024
_MAX_WORDS = 3000

# ------------------------------------------------------------- UTF-8
_UTF8_CHAR = re.compile(rb"[\xc2-\xdf][\x80-\xbf]|[\xe0-\xef][\x80-\xbf]{2}|[\xf0-\xf4][\x80-\xbf]{3}")
# lettera spezzata da un a capo (testi mandati a capo ogni N byte): in UTF-8 valido non capita mai
_SPLIT_CHAR = re.compile(rb"([\xc2-\xdf]|[\xe0-\xef][\x80-\xbf]?|[\xf0-\xf4][\x80-\xbf]{0,2})(\r?\n)([\x80-\xbf]+)")
_TAIL = 8             # byte tenuti da parte tra un blocco e l'altro: una lettera spezzata ci sta tutta


def _join_split(data: bytes) -> bytes:
    def fix(m):
        lead = m.group(1)
        need = (2 if lead[0] < 0xE0 else 3 if lead[0] < 0xF0 else 4) - len(lead)
        return lead + m.group(3) + m.group(2) if len(m.group(3)) == need else m.group(0)

    return _SPLIT_CHAR.sub(fix, data)


def is_utf8(data: bytes, whole: bool = True) -> bool:
    """UTF-8, tollerando pochi byte rovinati (meno di uno ogni 10 lettere non ASCII). whole=False: è solo l'inizio
    di un testo più lungo e l'ultima lettera può essere tagliata a metà."""
    try:
        codecs.getincrementaldecoder("utf-8")().decode(data, final=whole)
        return True
    except UnicodeDecodeError:
        pass
    good = len(_UTF8_CHAR.findall(data))
    bad = sum(len(run) for run in re.findall(rb"[\x80-\xff]+", _UTF8_CHAR.sub(b"", data)))
    return good >= 10 and bad * 10 <= good


# ------------------------------------------------------------- UTF-16 / 32
def bom(data: bytes) -> str | None:
    if data.startswith(codecs.BOM_UTF8):
        return "utf-8-sig"
    if data.startswith((codecs.BOM_UTF32_LE, codecs.BOM_UTF32_BE)):
        return "utf-32"
    if data.startswith((codecs.BOM_UTF16_LE, codecs.BOM_UTF16_BE)):
        return "utf-16"
    return None


def utf16_without_bom(head: bytes) -> str | None:
    """UTF-16 senza BOM. Testo latino: metà dei byte sono zeri, tutti sulle posizioni pari o dispari. Altri
    alfabeti: su un lato ci sono sempre gli stessi pochi valori (0x04 cirillico, 0x03 greco...) più gli zeri di
    spazi e a capo."""
    head = head[:4096]
    head = head[:len(head) // 2 * 2]
    if len(head) < 4:
        return None
    even, odd = head[0::2], head[1::2]
    zero_even, zero_odd = even.count(0) / len(even), odd.count(0) / len(odd)
    if zero_odd > 0.4 and zero_even < 0.05:
        return "utf-16-le"
    if zero_even > 0.4 and zero_odd < 0.05:
        return "utf-16-be"
    if len(head) < 16:
        return None
    for enc, high, low, zh, zl in (("utf-16-le", odd, even, zero_odd, zero_even),
                                   ("utf-16-be", even, odd, zero_even, zero_odd)):
        if zh < 0.01 or zl > 0.01:
            continue
        try:
            text = codecs.getincrementaldecoder(enc)().decode(head)
        except UnicodeDecodeError:
            continue
        good = sum(c.isalnum() or unicodedata.category(c)[0] == "M" or c.isspace() or 0x20 < ord(c) < 0x7F
                   or 0x3000 <= ord(c) < 0x3020 or 0xFF00 < ord(c) < 0xFF20 for c in text)
        # alfabeti: un solo valore alto domina; ideogrammi: tanti valori, ma tutti lettere
        if good >= 0.97 * len(text) and (len(head) >= 128 or len(set(high)) < 0.6 * len(high)):
            return enc
    return None


# ------------------------------------------------------------- codifiche storiche
# Lettere non ASCII di ogni lingua, dalla più alla meno frequente (per gli alfabeti non latini: tutte).
_RU = "оеаинтсрвлкмдпуяыьгзбчйхжшюцщэфъё"
_WEST = {"it": "èàùòìé", "fr": "éèàêçâîôûùëïœ", "de": "üäöß", "es": "óíáñéúü¿¡", "pt": "ãçáéóíõêâúàô",
         "nl": "ëéïèö", "nord": "åäöæøé", "is": "áðíöþúýæóé", "sq": "ëç", "ca": "àéèóçíòúï·ü",
         # nomi di molti paesi mescolati: tutte le lettere, nessuna in particolare
         "mix": "éáíóúñüöäèàçãêôëïâîûùòìßåøæõýðþ"}
_LANGS: dict[str, dict[str, str]] = {
    "cp1252": _WEST,
    "cp1250": {"pl": "ąęłóżśćńź", "cs": "íáěéřčšžýůúťďňó", "sk": "áíéčžšýúľťôďňäĺŕó", "hu": "áéőóöüíűú",
               "ro": "ăîâşţ", "hr": "čćšžđ"},
    "cp1254": {"tr": "ıüşğçöİâî"},
    "cp1257": {"lt": "ėšįųžūčąę", "lv": "āīēšūļžņčģķ"},
    "cp1251": {"ru": _RU, "uk": "оанитвіресклупдмязьбгйчхжцюїєшфщґ", "bg": "аоиетнрсвлкдпмзуяъгбчжщшцйхфюь",
               "sr": "аоиенрстујквдмплзбгчшцжћхњђљфџ", "be": "аніоретсўлкуывдмпзяыьбгчйцжхюшёэф"},
    "cp1253": {"el": "αοιετνσηυρπκμλςάίόδγέήώχθφβύωξζψϊΐϋΰ"},
    "cp1255": {"he": "יוהלאמרתבשנםדעקחפטגכסזןךצףץ"},
    "cp1256": {"ar": "البينمرتدةعسفقكأحجهىشصطخإضزءذثئغآظؤو", "fa": "ایرندهمتسبلوشکگزفقخعجپحچصطآضغذظثژ"},
    "cp874": {"th": "านรอกเงมยลวดทส่้ตะ็ัีิปบคหแจพชขใไูโุืถำ์ผธศษณึญฐภซฟฉฮฎฏฤๆๅ"},
}
_LANGS["koi8-r"] = {"ru": _RU}
_LANGS["koi8-u"] = {"uk": _LANGS["cp1251"]["uk"]}
_LANGS["cp866"] = {k: _LANGS["cp1251"][k] for k in ("ru", "bg")}
_LANGS["cp1125"] = {"uk": _LANGS["cp1251"]["uk"]}
_LANGS["mac_cyrillic"] = {"ru": _RU}
_LANGS["iso8859-5"] = {k: _LANGS["cp1251"][k] for k in ("ru", "bg", "sr")}
_LANGS["iso8859-2"] = _LANGS["cp1250"]
_LANGS["iso8859-7"] = _LANGS["cp1253"]
_LANGS["cp852"] = _LANGS["cp1250"]
_LANGS["cp850"] = {k: _WEST[k] for k in ("it", "fr", "de", "es", "pt", "nord", "sq")}
_LANGS["cp857"] = _LANGS["cp1254"]
_LANGS["cp737"] = _LANGS["cp1253"]
_LANGS["mac_roman"] = _LANGS["cp850"]

# quanto è improbabile in partenza: (una volta, per ogni lettera)
_PRIOR = {"cp1252": (0.0, 0.0), "cp1251": (1.0, 0.0), "cp1250": (3.0, 0.0), "cp1254": (3.0, 0.0),
          "cp1253": (2.0, 0.0), "cp1257": (5.0, 0.1), "cp1255": (4.0, 0.1), "cp1256": (4.0, 0.1),
          "cp874": (6.0, 0.1), "koi8-r": (3.0, 0.0), "koi8-u": (4.0, 0.02), "cp866": (3.0, 0.0), "cp1125": (4.0, 0.02),
          "iso8859-5": (5.0, 0.1), "iso8859-2": (3.5, 0.05), "iso8859-7": (2.5, 0.02), "mac_cyrillic": (6.0, 0.02),
          "cp850": (6.0, 1.3), "cp852": (6.0, 0.6), "cp857": (8.0, 1.3), "cp737": (6.0, 0.3),
          "mac_roman": (7.0, 1.4)}
_MULTI_BELOW = -4.2
_FLOOR = math.log(0.0008)         # carattere che la lingua non usa
_CONTROL = math.log(0.00001)      # byte non definito o carattere di controllo
_SIGNS = {**dict.fromkeys("“”‘’–—…«»°\u00a0", math.log(0.1)),
          **dict.fromkeys("€№„‚•·§©®™£ºª²³±½¼×´¨¿¡", math.log(0.01))}
_WORDS = re.compile(rb"[A-Za-z\x80-\xff]*[\x80-\xff][A-Za-z\x80-\xff]*")


def _table(letters: str) -> dict[str, float]:
    total = sum(1 / (i + 3) for i in range(len(letters)))
    out = dict(_SIGNS)
    for i, ch in reversed(list(enumerate(letters))):
        p = math.log(1 / (i + 3) / total)
        if ch.upper() != ch and len(ch.upper()) == 1:
            out.setdefault(ch.upper(), p - 0.4)
        out[ch] = p
    return out


@lru_cache(maxsize=None)
def _byte_scores(enc: str, lang: str) -> tuple[list[float], list[int]]:
    """Per ogni byte: punteggio nella lingua e tipo (0 altro, 1 minuscola, 2 maiuscola, 3 lettera senza caso)."""
    table, scores, kinds = _table(_LANGS[enc][lang]), [], []
    for b in range(256):
        try:
            ch = bytes([b]).decode(enc)
        except UnicodeDecodeError:
            ch = ""
        if not ch or (b >= 0x80 and ord(ch) < 0xA0):
            scores.append(_CONTROL)
        else:
            scores.append(table.get(ch, _FLOOR))
        kinds.append(0 if not ch.isalpha() else 1 if ch.islower() else 2 if ch.isupper() else 3)
    return scores, kinds


def _score(words: list[bytes], enc: str, lang: str) -> float:
    scores, kinds = _byte_scores(enc, lang)
    latin = ord(max(_LANGS[enc][lang])) < 0x250
    once, each = _PRIOR[enc]
    total = -once
    for w in words:
        prev = -1
        for i, b in enumerate(w):
            kind = kinds[b]
            if b >= 0x80:
                total += scores[b] - each
            if prev >= 0:
                pk = kinds[prev]
                if (b >= 0x80 or prev >= 0x80) and pk and kind:
                    if pk == 1 and kind == 2:                         # "aB": maiuscole e minuscole scambiate
                        total -= 3.0
                    if not latin and (b < 0x80) != (prev < 0x80):     # lettere latine attaccate a cirilliche
                        total -= 3.0
                    if latin and b >= 0x80 and prev >= 0x80:          # in alfabeto latino le accentate sono isolate
                        total -= 1.0
                elif i + 1 < len(w) and b >= 0x80 and not kind and pk and kinds[w[i + 1]] and b not in (0x92, 0xB7):
                    total -= 3.0                                      # segno in mezzo a una parola ("ni–o")
            prev = b
    return total



# lingue asiatiche: più byte per carattere. (codifica, intervallo dei caratteri comuni)
def _multibyte(data: bytes) -> str | None:
    high = [r for r in re.findall(rb"[\x80-\xff][\x40-\xff]*", data[:65536])]
    if sum(map(len, high)) < 8:
        return None
    best, best_score = None, 0.0
    for enc in ("euc_kr", "euc_jp", "shift_jis", "gb18030", "big5"):
        real = "cp949" if enc == "euc_kr" else "cp932" if enc == "shift_jis" else enc
        try:
            text = codecs.getincrementaldecoder(real)().decode(data[:65536])
        except UnicodeDecodeError:
            continue
        chars = [c for c in text if ord(c) >= 0x80]
        if len(chars) < 4:
            continue
        kana = sum("\u3041" <= c <= "\u30ff" for c in chars)
        hangul = sum("\uac00" <= c <= "\ud7a3" for c in chars)
        half = sum("\uff61" <= c <= "\uff9f" for c in chars)
        marks = sum(c in "\u3000、。，．！？：；（）《》“”「」・" for c in chars)
        common = 0
        for c in chars:
            if "\u4e00" <= c <= "\u9fff":
                try:
                    if enc == "big5":
                        common += 0xA4 <= c.encode("big5")[0] <= 0xC6
                    elif enc == "gb18030":
                        common += 0xB0 <= c.encode("gb2312")[0] <= 0xD7
                    else:
                        common += 0x88 <= c.encode("cp932")[0] <= 0x97
                except UnicodeEncodeError:
                    pass
        n = len(chars)
        if enc == "euc_kr":
            score = (hangul + marks) / n if hangul > 0.5 * n else 0
        elif enc in ("euc_jp", "shift_jis"):
            score = (kana + common + marks - half) / n + 0.05 if kana > 0.15 * n else 0
        else:
            score = (common + marks) / n - (kana + hangul) / n
        if score > best_score:
            best, best_score = real, score
    return best if best_score >= 0.85 else None


def _legacy(data: bytes) -> tuple[str, float]:
    """(codifica, punteggio medio per lettera) di un testo che non è Unicode."""
    words = _WORDS.findall(data)
    if len(words) > _MAX_WORDS:                      # campione distribuito in tutto il testo
        words = words[::len(words) // _MAX_WORDS + 1]
    words = [w[:64] for w in words]
    n = sum(b >= 0x80 for w in words for b in w)
    if not n:
        return "cp1252", 0.0
    best, best_score = "cp1252", -math.inf
    for enc, langs in _LANGS.items():
        for lang in langs:
            s = _score(words, enc, lang)
            if s > best_score:
                best, best_score = enc, s
    mean = best_score / n
    # poche parole russe possono essere anche cinese o coreano validi: si passa a quelli solo se nessuna lingua
    # con lettere da un byte va bene
    if mean < _MULTI_BELOW:
        multi = _multibyte(data)
        if multi:
            return multi, -1.0
    return best, mean


def declared(data: bytes) -> str | None:
    """Codifica scritta nella pagina HTML o nella testata XML, se Python la conosce."""
    m = re.search(rb"""(?:charset|encoding)\s*=\s*["']?\s*([A-Za-z0-9_:.\-]+)""", data[:4096], re.I)
    return known(m.group(1).decode("ascii")) if m else None


def known(name: str | None) -> str | None:
    """Nome Python della codifica; None se è sconosciuta o se non dice niente: "latin-1", "ascii" e
    "windows-1252" sono spesso scritte per abitudine anche dove il testo è altro."""
    try:
        name = codecs.lookup((name or "").strip()).name
        b"a".decode(name)                # scarta i codec che non sono codifiche di testo (hex, zip...)
    except (LookupError, ValueError):
        return None
    if name in ("iso8859-1", "cp1252", "ascii", "utf-8", "utf-8-sig") or name.startswith(("utf-16", "utf-32", "utf-7")):
        return None
    return {"gb2312": "gb18030", "gbk": "gb18030", "shift_jis": "cp932", "euc_kr": "cp949",
            "iso8859-9": "cp1254"}.get(name, name)


def guess(data: bytes, hint: str | None = None, whole: bool = True) -> str:
    """Codifica del testo (nome Python). hint = codifica dichiarata dal documento; whole=False se data è solo una
    parte del testo."""
    enc = bom(data) or utf16_without_bom(data)
    if enc:
        return enc
    if data.isascii():
        return "iso2022_jp" if b"\x1b$B" in data or b"\x1b$@" in data else "utf-8"
    if is_utf8(data, whole):
        return "utf-8"
    return known(hint) or _legacy(data)[0]


def decode(data: bytes, hint: str | None = None) -> str:
    """Testo da byte, con la codifica riconosciuta. Non solleva mai errori."""
    enc = guess(data, hint)
    if enc == "utf-8":
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            data = _join_split(data)
    return data.decode(enc, "replace")


class StreamDecoder:
    """Decodifica un file a blocchi. La codifica si decide al primo blocco con caratteri non ASCII, non solo
    dall'inizio del file: un elenco può avere la prima lettera accentata dopo parecchi MB."""

    def __init__(self):
        self.enc: str | None = None
        self._dec = None
        self._held = b""

    def decode(self, chunk: bytes, final: bool = False) -> str:
        if self._dec is None:
            if chunk.isascii() and b"\x00" not in chunk and b"\x1b$" not in chunk:
                return chunk.decode("ascii")
            self.enc = guess(chunk, whole=final)
            self._dec = codecs.getincrementaldecoder(self.enc)(errors="replace")
        if self.enc == "utf-8":
            data = _join_split(self._held + chunk)
            cut = len(data) if final else max(0, len(data) - _TAIL)
            data, self._held = data[:cut], data[cut:]
            return self._dec.decode(data, final=final)
        return self._dec.decode(chunk, final=final)


def looks_like_text(head: bytes, whole: bool = True) -> bool:
    """I primi byte di un file sono testo in una codifica conosciuta (non un formato binario)?"""
    if not head:
        return False
    if bom(head) or utf16_without_bom(head):
        return True
    if b"\x00" in head:
        return False
    if is_utf8(head, whole):
        return True
    try:
        head.decode("cp1252")
        return True
    except UnicodeDecodeError:
        pass
    control = sum(b < 0x20 and b not in b"\t\n\x0c\r\x1a\x1b" for b in head)
    return control <= len(head) // 100 and _legacy(head)[1] > -4.5


# ------------------------------------------------------------- file già indicizzati
def _old_guess(data: bytes, whole: bool) -> str:
    """Come decideva DocIndexer fino alla 1.0.7: serve solo a trovare i testi da rileggere."""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return "utf-16"
    head = data[:4096]
    if len(head) >= 4:
        even, odd = head[0::2].count(0) / len(head[0::2]), head[1::2].count(0) / len(head[1::2])
        if odd > 0.4 and even < 0.05:
            return "utf-16-le"
        if even > 0.4 and odd < 0.05:
            return "utf-16-be"
    try:
        codecs.getincrementaldecoder("utf-8-sig")().decode(data, final=whole)
        return "utf-8"
    except UnicodeDecodeError:
        pass
    data = data[:SAMPLE]
    letters = near = control = 0
    prev = False
    for i, b in enumerate(data):
        high = b >= 0xC0
        if high:
            letters += 1
            near += prev or (i + 1 < len(data) and data[i + 1] >= 0xC0)
        elif b < 0x20 and b not in (0x09, 0x0A, 0x0C, 0x0D):
            control += 1
        prev = high
    return "cp1251" if letters >= 4 and near / letters > 0.8 and control <= len(data) // 100 else "cp1252"


def was_misread(path, stream_bytes: int) -> bool:
    """Il testo di questo file era stato letto con una codifica diversa da quella che si riconosce adesso?
    I file oltre stream_bytes si leggevano a pezzi, decidendo dai primi 256 KB."""
    with open(path, "rb") as fh:
        data = fh.read(stream_bytes + 1)
    whole = len(data) <= stream_bytes
    if not whole:
        data = data[:SAMPLE]
    if data.isascii() and b"\x00" not in data and b"\x1b$" not in data:
        return False
    old, new = _old_guess(data, whole), guess(data, declared(data), whole)
    return old != new and not (old == "utf-8" and new == "utf-8-sig")

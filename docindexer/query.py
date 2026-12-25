# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Costruzione della ricerca: dalla textarea alla query FTS5 e ai modelli per l'evidenziazione.

Ogni riga è una ricerca a sé (righe in OR). In una riga:
  parola            la parola (anche come inizio parola, o intera con "parola esatta")
  "frase di parole" le parole una dopo l'altra
Opzioni:
  any_order  le parole di una frase possono stare in qualsiasi ordine ("uno due tre" trova anche
             "due tre uno"), sempre una accanto all'altra
  fuzzy 1-4  ricerca approssimata: ogni parola trova anche le parole del testo che distano al massimo
             N modifiche (distanza di Levenshtein: lettera aggiunta, tolta o cambiata), tollerando anche
             gli scambi tipici dell'OCR (0/o, 1/l, rn/m, cl/d...)
Modalità avanzata: la riga è passata a FTS5 così com'è (AND, OR, NOT, NEAR, "frase", radice*).

Il risultato contiene la query FTS5 e, per ogni riga, i termini da evidenziare: stringhe (gestite
da preview.term_patterns) oppure espressioni regolari già pronte (frasi permutate, varianti fuzzy).
"""
from __future__ import annotations

import itertools
import re
import time
from dataclasses import dataclass, field
from typing import Callable, Iterable

from .textnorm import fold

_FTS_OPERATORS = {"AND", "OR", "NOT", "NEAR"}
MAX_ORDER_WORDS = 6        # oltre, le permutazioni sarebbero troppe (720)
MAX_COMBINATIONS = 400     # limite alle frasi generate (permutazioni x varianti fuzzy)
MAX_VARIANTS = 60          # varianti fuzzy per parola


@dataclass
class QueryPlan:
    fts: str
    groups: list[list] = field(default_factory=list)   # per riga: termini (str o re.Pattern)
    variants: dict[str, list[str]] = field(default_factory=dict)  # parola -> varianti fuzzy trovate


def parse_line(line: str) -> list[tuple[str, list[str]]]:
    """[("word", [w]) | ("phrase", [w1, w2, ...])] con le parole normalizzate."""
    items = []
    for phrase, word in re.findall(r'"([^"]*)"|([^\W_]+)', line):
        if phrase:
            words = [fold(w) for w in re.findall(r"[^\W_]+", phrase)]
            if words:
                items.append(("phrase" if len(words) > 1 else "word", words))
        elif word:
            items.append(("word", [fold(word)]))
    return items


def _fold_advanced(line: str) -> str:
    return re.sub(r"\w+", lambda m: m.group(0) if m.group(0) in _FTS_OPERATORS else fold(m.group(0)), line)


def _phrase_regex(seqs: list[list[str]], whole_last: bool) -> re.Pattern:
    alts = [r"\W+".join(re.escape(w) for w in seq) for seq in seqs]
    return re.compile(r"(?<!\w)(?:" + "|".join(alts) + ")" + (r"(?!\w)" if whole_last else ""))


def build(query: str, *, advanced: bool = False, exact: bool = False, any_order: bool = False,
          fuzzy: int = 0, vocabulary: Callable[[], Iterable[list[str]]] | None = None,
          whole_line_phrase: bool = False, on_partial: Callable[[QueryPlan], None] | None = None) -> QueryPlan:
    """whole_line_phrase ("Cerca frase esatta"): ogni riga è una frase unica di parole intere,
    anche senza virgolette.
    on_partial(plan): fuzzy search only, called now and then while the vocabulary is still being read, with the
    plan made of the variants found so far."""
    opts = {"advanced": advanced, "exact": exact, "any_order": any_order, "fuzzy": fuzzy,
            "whole_line_phrase": whole_line_phrase}
    variants_cache: dict[str, list[str]] = {}
    if fuzzy and not advanced:
        # tutte le parole insieme: il vocabolario (anche milioni di parole) si scorre una volta sola
        words = {w for line in query.splitlines() for _k, ws in parse_line(line) for w in ws}
        if words:
            partial = (lambda found: on_partial(_plan(query, found, **opts))) if on_partial else None
            found = fuzzy_matches(words, vocabulary() if vocabulary else [], fuzzy, on_found=partial)
            variants_cache = {w: found[w] or [w] for w in words}
    return _plan(query, variants_cache, **opts)


def _plan(query: str, variants_cache: dict[str, list[str]], *, advanced: bool, exact: bool, any_order: bool,
          fuzzy: int, whole_line_phrase: bool) -> QueryPlan:
    from .preview import search_terms  # import qui per evitare il ciclo preview <-> query

    plan = QueryPlan(fts="")
    star = "" if exact else "*"

    def variants(w: str) -> list[str]:
        return variants_cache.get(w) or [w]

    lines_fts = []
    for line in query.splitlines():
        line = line.strip()
        if not line:
            continue
        if advanced:
            lines_fts.append(f"({_fold_advanced(line)})")
            plan.groups.append(search_terms(line))
            continue
        fts_items, hl = [], []
        items = parse_line(line)
        if whole_line_phrase:
            words = [w for _k, ws in items for w in ws]
            items = [("phrase" if len(words) > 1 else "word", words)] if words else []
        for kind, words in items:
            if kind == "word" and not fuzzy:
                fts_items.append(f'"{words[0]}"{star}')
                hl.append(words[0])
                continue
            orders = [list(p) for p in itertools.permutations(words)] if (
                any_order and kind == "phrase" and len(words) <= MAX_ORDER_WORDS) else [words]
            seqs = []
            for order in orders:
                for combo in itertools.product(*(variants(w) for w in order)):
                    seqs.append(list(combo))
                    if len(seqs) >= MAX_COMBINATIONS:
                        break
                if len(seqs) >= MAX_COMBINATIONS:
                    break
            # le varianti fuzzy sono parole intere del testo: niente prefisso
            last = "" if fuzzy else star
            fts_items.append("(" + " OR ".join('"' + " ".join(s) + '"' + last for s in seqs) + ")")
            hl.append(_phrase_regex(seqs, whole_last=bool(fuzzy) or exact))
        if fts_items:
            lines_fts.append("(" + " ".join(fts_items) + ")")
            plan.groups.append(hl)
    plan.fts = " OR ".join(lines_fts)
    plan.variants = {w: v for w, v in variants_cache.items()}
    return plan


# scambi tipici dell'OCR: lettere e cifre che si confondono. Si confrontano anche le parole "ridotte"
# a una forma comune, così "c0ntratto", "contrafto" o "rnodulo" trovano "contratto" e "modulo"
_OCR_SEQ = (("rn", "m"), ("vv", "w"), ("cl", "d"), ("ii", "u"), ("ri", "n"))
_OCR_CHARS = str.maketrans({"0": "o", "1": "l", "i": "l", "j": "l", "7": "l", "f": "t", "5": "s", "8": "b",
                            "3": "e", "4": "a", "9": "g", "q": "g"})


def ocr_form(word: str) -> str:
    for a, b in _OCR_SEQ:
        word = word.replace(a, b)
    return word.translate(_OCR_CHARS)


def fuzzy_matches(words: Iterable[str], chunks: Iterable[list[str]], max_dist: int,
                  ocr: bool = True, on_found: Callable[[dict[str, list[str]]], None] | None = None,
                  every: float = 1.0) -> dict[str, list[str]]:
    """Per ogni parola, le parole del vocabolario (letto a blocchi) a distanza di Levenshtein <= max_dist, la
    più vicina per prima. ocr=True: anche le parole che, ridotte alla forma comune degli scambi OCR, distano al
    massimo max_dist - 1 (una lettera letta male non conta come errore).
    on_found(variants so far): called while reading, when there are new ones, at most every `every` seconds and
    for a small share of the time (a slow on_found is called less often)."""
    from rapidfuzz import process
    from rapidfuzz.distance import Levenshtein

    # parole molto corte: una tolleranza alta trova di tutto, la si limita
    todo = [(w, min(max_dist, max(1, len(w) // 2)), ocr_form(w) if ocr and len(w) >= 4 else None) for w in words]
    best: dict[str, dict[str, float]] = {w: {} for w, _d, _t in todo}

    def ranked() -> dict[str, list[str]]:
        return {w: [t for t, _d in sorted(f.items(), key=lambda x: (x[1], x[0]))][:MAX_VARIANTS]
                for w, f in best.items()}

    told: dict[str, list[str]] = {w: [] for w in best}
    due = time.monotonic() + every
    for chunk in chunks:
        for w, dist, target in todo:
            found = best[w]
            before = len(found)
            cands = [t for t in chunk if abs(len(t) - len(w)) <= dist]
            for t, d, _i in process.extract(w, cands, scorer=Levenshtein.distance, score_cutoff=dist,
                                            limit=MAX_VARIANTS):
                found[t] = min(found.get(t, 99), d)
            if target:
                # la forma OCR accorcia la parola al massimo della metà: le altre non serve nemmeno ridurle
                terms = [t for t in chunk if len(target) - dist <= len(t) <= 2 * (len(target) + dist)]
                for _f, d, k in process.extract(target, [ocr_form(t) for t in terms], scorer=Levenshtein.distance,
                                                score_cutoff=dist - 1, limit=MAX_VARIANTS):
                    found[terms[k]] = min(found.get(terms[k], 99), d + 0.5)
            if len(found) > MAX_VARIANTS and len(found) != before:
                best[w] = dict(sorted(found.items(), key=lambda x: (x[1], x[0]))[:MAX_VARIANTS])
        if on_found and time.monotonic() >= due:
            now, t0 = ranked(), time.monotonic()
            if now != told:
                told = now
                on_found(now)
            end = time.monotonic()
            due = end + max(every, 5 * (end - t0))
    return ranked()

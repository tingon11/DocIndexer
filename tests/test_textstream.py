# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Occurrences of a text preview: the count of the whole document must match the pieces shown in the box.

Run: python -m unittest discover tests
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from docindexer import preview, textstream  # noqa: E402

GROUPS = [["giardino"], ["fiorito", "giardino"]]


def stream(pages: dict) -> textstream.TextStream:
    """A TextStream without window: only what reads and cuts the text."""
    s = object.__new__(textstream.TextStream)
    s.groups, s._pages = GROUPS, {}
    s.fetch = lambda n, step: (n, pages[n])
    return s


def run_scan(pages: dict, groups=GROUPS, stopped=lambda: False, every=0.5):
    out = []
    textstream.scan(iter(pages.items()), groups, stopped, lambda f, d: out.append((f, d)), every)
    return out


class ScanTest(unittest.TestCase):
    PAGES = {
        1: "\n".join(f"riga {i} " + ("giardino fiorito" if i % 90 == 0 else "niente") for i in range(9000)),
        2: "nessun termine qui",
        5: "Giardino\nfiorito, giardino",
    }

    def test_counts_match_the_pieces_shown(self):
        (found, done), = run_scan(self.PAGES, every=99)
        self.assertTrue(done)
        self.assertEqual(sum(n for _p, _i, n in found), 100 * 2 + 3)     # the word in both rows counts once
        self.assertGreater(len({i for p, i, _n in found if p == 1}), 1)   # more than one piece
        s = stream(self.PAGES)
        for page, i, n in found:
            s._load(page, 0)
            self.assertEqual(len(s._piece(page, i)["order"]), n)

    def test_order_points_at_the_words(self):
        s = stream(self.PAGES)
        s._load(5, 0)
        piece = s._piece(5, 0)
        lines = piece["text"].split("\n")
        words = [lines[l0][c0:c1] for (l0, c0), (_l1, c1) in piece["order"]]
        self.assertEqual(words, ["Giardino", "fiorito", "giardino"])

    def test_regex(self):
        groups = [[preview.RawRegex(r"giardino\s+fiorito")]]
        (found, _done), = run_scan(self.PAGES, groups, every=99)
        self.assertEqual(sum(n for _p, _i, n in found), 101)              # also over a line break

    def test_reports_while_counting(self):
        out = run_scan(self.PAGES, every=-1)
        self.assertGreater(len(out), 2)
        self.assertEqual([d for _f, d in out], [False] * (len(out) - 1) + [True])

    def test_stops_when_closed(self):
        self.assertEqual(run_scan(self.PAGES, stopped=lambda: True), [])


if __name__ == "__main__":
    unittest.main()

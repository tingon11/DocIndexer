"""Results given while a search is still running: python -m unittest discover -s tests"""
from __future__ import annotations

import os
import random
import sys
import tempfile
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from docindexer import query, searches  # noqa: E402
from docindexer.db import Database, pack  # noqa: E402
from docindexer.textnorm import fold  # noqa: E402

FOLDER = os.path.join("C:" + os.sep, "docs")


def fill(db: Database, texts: list[str], source: str = "text", start: int = 0) -> None:
    with db.transaction() as c:
        for i, text in enumerate(texts, start):
            sha = f"{i:064x}"
            c.execute("INSERT INTO files (sha256, size_bytes, status) VALUES (?, 1, 'done')", (sha,))
            c.execute("INSERT INTO paths (path, name, ext, size_bytes, mtime, ctime, sha256) VALUES (?,?,?,1,?,?,?)",
                      (os.path.join(FOLDER, f"file{i}.txt"), f"file{i}.txt", ".txt", i, i, sha))
            if source == "text":
                cur = c.execute("INSERT INTO document_contents (sha256, page_no, method, content) VALUES (?,1,'x',?)",
                                (sha, pack(text)))
                fts = "contents_fts"
            else:
                cur = c.execute("INSERT INTO archive_items (sha256, inner_path, page_no, method, content)"
                                " VALUES (?,'in.txt',1,'x',?)", (sha, pack(text)))
                fts = "archive_fts"
            c.execute(f"INSERT INTO {fts} (rowid, search_text) VALUES (?,?)", (cur.lastrowid, fold(text)))


class Stream(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = Database(os.path.join(self.tmp.name, "t.db"))
        self.db.initialize()

    def tearDown(self):
        self.db.close_all()
        self.tmp.cleanup()

    def run_it(self, limit=500, **spec):
        found = []
        res = searches.run(self.db, {"sources": ["text", "archive"], **spec}, [FOLDER], limit=limit, auto_fuzzy=True,
                           on_found=lambda r, g: found.append(r))
        return found, [r for r, _g in res.rows], res

    def test_normal_search_comes_in_final_order(self):
        rnd = random.Random(1)
        texts = ["contratto " * rnd.randint(1, 9) + "altro " * rnd.randint(0, 60) for _ in range(80)]
        fill(self.db, texts[:50])
        fill(self.db, texts[50:], "archive", 50)
        found, rows, _res = self.run_it(query="contratto")
        self.assertEqual(len(rows), 80)
        self.assertEqual([id(r) for r in found], [id(r) for r in rows])
        self.assertEqual([r["score"] for r in rows], sorted((r["score"] for r in rows), reverse=True))
        self.assertEqual({r["source"] for r in rows}, {"text", "archive"})
        self.assertEqual([r["id"] for r in self.run_it(query="contratto", limit=10)[1]], [r["id"] for r in rows[:10]])

    def test_names_come_first(self):
        fill(self.db, ["niente", "file1 citato qui"])
        found, rows, _res = self.run_it(query="file1", in_names=True)
        self.assertEqual([r["method"] for r in rows], ["nome file", "x"])
        self.assertEqual([id(r) for r in found], [id(r) for r in rows])

    def test_fuzzy_gives_results_before_the_end(self):
        fill(self.db, ["il contratto", "un contrato firmato", "il xontratto", "nulla"])
        read, seen = [], []
        real = self.db.vocabulary

        def slow(stop=None, near=()):
            for chunk in real(stop, near):
                for w in chunk:                 # one word at a time
                    read.append(w)
                    yield [w]

        self.db.vocabulary = slow
        whole = query.fuzzy_matches
        query.fuzzy_matches = lambda *a, **k: whole(*a, **{**k, "every": 0})
        try:
            res = searches.run(self.db, {"query": "contratti"}, [FOLDER], auto_fuzzy=True,
                               on_found=lambda r, g: seen.append((len(read), r)))
        finally:
            query.fuzzy_matches = whole
        total = len(read)
        self.assertEqual(res.fuzzy_used, 1)
        self.assertLess(seen[0][0], total)
        self.assertEqual({id(r) for _n, r in seen}, {id(r) for r, _g in res.rows})
        self.assertEqual(len(seen), len(res.rows))          # nothing given twice

    def test_vocabulary_is_complete_whatever_comes_first(self):
        fill(self.db, ["zebra contratto cosa casa àncora 2024 日本 д ￿ 😀 a z co con", "conto cz d"])
        self.db.VOCAB_KEEP = 0
        every = sorted(w for (w,) in self.db.conn.execute("SELECT term FROM contents_vocab"))
        for near in ((), ("contratto",), ("z",), ("日本", "casa"), ("co", "contratto", "2024"), ("\ud7ff",)):
            got = [w for chunk in self.db.vocabulary(near=near) for w in chunk]
            self.assertEqual(sorted(got), every, near)
        got = [w for chunk in self.db.vocabulary(near=("contratto",)) for w in chunk]
        self.assertTrue(all(w.startswith("con") for w in got[:3]), got)

    def test_stopped_search_keeps_what_it_found(self):
        fill(self.db, ["contratto"] * 30)
        done, box = threading.Event(), {}

        def on_row(_r, _g):
            if len(box["job"].rows) == 5:
                box["job"].stop()

        gate = threading.Event()
        real = self.db.search_fts
        self.db.search_fts = lambda *a, **k: (gate.wait(5), real(*a, **k))[1]
        box["job"] = job = searches.Background(self.db, {"query": "contratto"}, [FOLDER],
                                               lambda fn, *a: fn(*a), lambda _j: done.set(), on_row=on_row)
        gate.set()
        self.assertTrue(done.wait(10))
        self.assertTrue(job.stopped)
        self.assertIsNone(job.error)
        self.assertEqual(len(job.rows), 6)


if __name__ == "__main__":
    unittest.main()

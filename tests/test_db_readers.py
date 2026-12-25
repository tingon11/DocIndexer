# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Reading while the indexer writes: python -m unittest discover tests"""
import tempfile
import threading
import unittest
from pathlib import Path

from docindexer.db import Database


class ReadersDoNotWait(unittest.TestCase):
    def test_connection_opens_and_closes_during_a_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = Database(Path(tmp) / "t.db")
            db.initialize()
            done = threading.Event()

            def read():                 # like the text preview: a new connection, one page, closed
                db.text_page("x", 1)
                db.close()
                done.set()

            with db.transaction():
                threading.Thread(target=read, daemon=True).start()
                finished = done.wait(10)
            done.wait(10)
            db.close_all()
            self.assertTrue(finished, "a reader waited for the end of the write")


if __name__ == "__main__":
    unittest.main()

# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Codifiche dei file di testo: ogni lingua nelle sue codifiche, file grandi, testi rovinati, reindicizzazione.

Avvio: python -m unittest discover tests
"""
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from docindexer import textenc  # noqa: E402
from docindexer.config import AppConfig  # noqa: E402
from docindexer.db import Database  # noqa: E402
from docindexer.extractors import Extractor, _mail_text, _xml_text  # noqa: E402
from docindexer.indexer import Indexer  # noqa: E402

WEST = ("cp1252", "iso8859-1", "cp850")
CENTRAL = ("cp1250", "iso8859-2", "cp852")
CYRILLIC = ("cp1251", "koi8-r", "cp866", "iso8859-5")
TEXTS = {
    "it": ("Perché la città è così? Però il caffè è già pronto, più tardi andrà lunedì.", WEST),
    "fr": ("Les élèves français étaient très fatigués, où êtes-vous né à l'hôpital ?", WEST),
    "de": ("Die Straße ist schön, die Mädchen hören Bücher für Männer", WEST),
    "es": ("¿Dónde está el niño? Mañana comerá en la habitación número 3", WEST),
    "pt": ("A educação não é só informação, também são ações", WEST),
    "sv": ("Räksmörgås på en båt är bättre än öl", WEST),
    "nomi": ("José Müller; Zoë Brontë; Søren Kjær; Núñez; François; Åsa", WEST[:2]),
    "sq": ("Shqipëria është një vend i bukur, çdo ditë", WEST),
    "pl": ("Zażółć gęślą jaźń. Proszę się zgłosić do urzędu, który będzie otwarty w środę", CENTRAL),
    "cs": ("Příliš žluťoučký kůň úpěl ďábelské ódy, protože měl hlad", CENTRAL),
    "hu": ("Árvíztűrő tükörfúrógép, a fiú később megérkezett és örült", CENTRAL),
    "hr": ("Čovjek je došao kući i više neće ići u školu, žao mi je, đak", CENTRAL),
    "tr": ("Doğan çalışıyor, İstanbul'da yağmur yağıyor. Öğretmen sınıfa girdi", ("cp1254", "iso8859-9", "cp857")),
    "lt": ("Ačiū už pagalbą, šiandien gražus oras, mėnulis šviečia į ąžuolą", ("cp1257",)),
    "ru": ("Привет, это обычный русский текст. Иванов Иван Иванович, город Москва", CYRILLIC + ("mac_cyrillic",)),
    "RU": ("ИВАНОВ ИВАН ИВАНОВИЧ", CYRILLIC),
    "uk": ("Привіт, це український текст. Міністерство внутрішніх справ України", ("cp1251", "koi8-u", "cp1125")),
    "bg": ("Здравейте, това е български текст, който съдържа букви", ("cp1251", "cp866", "iso8859-5")),
    "el": ("Καλημέρα, αυτό είναι ένα ελληνικό κείμενο. Η Ελλάδα είναι ωραία χώρα", ("cp1253", "iso8859-7", "cp737")),
    "he": ("שלום, זה טקסט בעברית לבדיקה של הקידוד", ("cp1255",)),
    "ar": ("مرحبا، هذا نص باللغة العربية لاختبار الترميز في البرنامج", ("cp1256",)),
    "th": ("สวัสดีครับ นี่คือข้อความภาษาไทยสำหรับทดสอบ", ("cp874",)),
    "ja": ("こんにちは、これは日本語のテキストです。東京に住んでいます。", ("cp932", "euc_jp", "iso2022_jp")),
    "zh": ("你好，这是一个中文文本，用来测试编码识别的程序。", ("gb18030",)),
    "tw": ("你好，這是一個中文文本，用來測試編碼識別的程式。", ("big5",)),
    "ko": ("안녕하세요, 이것은 한국어 텍스트입니다. 서울에 살고 있습니다.", ("cp949",)),
}
UNICODE = ("utf-8", "utf-8-sig", "utf-16", "utf-16-le", "utf-16-be", "utf-32")


class Codifiche(unittest.TestCase):
    def test_every_language(self):
        for lang, (text, encodings) in TEXTS.items():
            doc = f"id;nome\r\n1;{text}\r\n2;abc def\r\n" * 5
            for enc in encodings + UNICODE:
                with self.subTest(lang=lang, enc=enc):
                    data = doc.encode(enc)
                    self.assertEqual(textenc.decode(data), doc)
                    self.assertTrue(textenc.looks_like_text(data))

    def test_one_accent(self):
        self.assertEqual(textenc.decode("un caffè".encode("cp1252")), "un caffè")
        self.assertEqual(textenc.decode("“ciao” – l’uomo… 5 €".encode("cp1252")), "“ciao” – l’uomo… 5 €")

    def test_plain_and_empty(self):
        self.assertEqual(textenc.decode(b""), "")
        self.assertEqual(textenc.decode(b"abc\r\n12"), "abc\r\n12")

    def test_utf8_letter_split_by_newline(self):
        # testo UTF-8 mandato a capo ogni N byte, anche in mezzo a una lettera
        raw = ("Привет, это текст. " * 20).encode()
        cut = raw.index("т, это".encode()) + 1
        data = raw[:cut] + b"\r\n" + raw[cut:]
        self.assertEqual(textenc.guess(data), "utf-8")
        self.assertEqual(textenc.decode(data).replace("\r\n", ""), raw.decode())

    def test_utf8_with_bad_bytes(self):
        data = ("Привет, это текст. " * 20).encode() + b"\xff\xd0 fine"
        self.assertTrue(textenc.decode(data).startswith("Привет, это текст."))

    def test_binary_is_not_text(self):
        import random
        import zlib

        rnd = random.Random(1)
        for i in range(200):
            blob = bytes(rnd.randrange(256) for _ in range(4096))
            self.assertFalse(textenc.looks_like_text(blob, whole=False))
            self.assertFalse(textenc.looks_like_text(zlib.compress(blob[:2000]), whole=False))
            words = b"".join(rnd.randrange(3000).to_bytes(4, "little") for _ in range(1024))
            self.assertFalse(textenc.looks_like_text(words, whole=False))


class FileGrandi(unittest.TestCase):
    def read(self, data: bytes, page: int) -> str:
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "a.txt"
            f.write_bytes(data)
            ex = SimpleNamespace(STREAM_PAGE=page)
            return " ".join(p.text for p in Extractor._text_pages(ex, f))

    def test_same_text_at_any_block_size(self):
        text = "\n".join(f"{i} Привет, это обычный текст номер {i}" for i in range(400))
        for enc in ("utf-8", "utf-8-sig", "utf-16", "cp1251", "koi8-r"):
            for page in (997, 4096, 100_000):
                with self.subTest(enc=enc, page=page):
                    self.assertEqual(self.read(text.encode(enc), page), text.replace("\n", " "))

    def test_split_letters_at_any_block_size(self):
        raw = ("Привет это обычный текст " * 200).encode()
        data = b"\r\n".join(raw[i:i + 77] for i in range(0, len(raw), 77))
        for page in (101, 997, 4096, 100_000):
            with self.subTest(page=page):
                got = self.read(data, page)
                self.assertNotIn("Ð", got)
                self.assertEqual(got.replace(" ", ""), raw.decode().replace(" ", ""))

    def test_first_accent_far_from_the_start(self):
        text = "riga senza accenti\n" * 1000 + "Перевод: обычный русский текст\n" * 5
        self.assertIn("Перевод: обычный", self.read(text.encode("cp1251"), 1000))


class Documenti(unittest.TestCase):
    def test_declared_charset(self):
        text = "Я"
        self.assertEqual(textenc.decode(text.encode("koi8-r"), textenc.declared(b'<meta charset="koi8-r">')), text)
        self.assertIsNone(textenc.declared(b'<meta charset="inventato">'))

    def test_xml(self):
        xml = '<?xml version="1.0" encoding="{}"?><a>Привет, это текст</a>'
        for enc in ("utf-8", "utf-16", "windows-1251", "koi8-r"):
            with self.subTest(enc=enc):
                self.assertIn("Привет, это текст", _xml_text(xml.format(enc).encode(enc)))
        self.assertIn("これは日本語", _xml_text('<?xml version="1.0" encoding="shift_jis"?><a>これは日本語</a>'
                                            .encode("shift_jis")))

    def test_mail_without_charset(self):
        import email
        from email import policy

        for head in (b"", b"Content-Type: text/plain; charset=inventato\n",
                     b"Content-Type: text/plain; charset=windows-1251\n"):
            raw = b"From: a@b.it\n" + head + "\nПривет, это обычный текст".encode("cp1251")
            self.assertIn("Привет, это обычный текст",
                          _mail_text(email.message_from_bytes(raw, policy=policy.default)))

    def test_rtf_without_word(self):
        text = "Привет, это обычный текст"
        hexed = "".join(f"\\'{b:02x}" if b >= 0x80 else chr(b) for b in text.encode("cp1251"))
        uni = "".join(f"\\u{ord(c)}?" if ord(c) > 127 else c for c in text)
        ex = SimpleNamespace(_via_word_com=lambda p: 1 / 0)
        for body in (r"{\rtf1\ansi\ansicpg1251 " + hexed + r"\par}", r"{\rtf1\ansi\ansicpg1252\uc1 " + uni + r"\par}"):
            with tempfile.TemporaryDirectory() as tmp:
                f = Path(tmp) / "a.rtf"
                f.write_bytes(body.encode("ascii"))
                self.assertIn(text, Extractor._rtf(ex, f)[0].text)


class Reindicizzazione(unittest.TestCase):
    def test_only_misread_files_go_back_in_queue(self):
        good = "Привет, это обычный текст. " * 20
        files = {"spezzato.txt": good.encode()[:201] + b"\r\n" + good.encode()[201:],
                 "koi.txt": good.encode("koi8-r"), "utf8.txt": good.encode(), "bom.txt": good.encode("utf-8-sig"),
                 "cp1251.txt": good.encode("cp1251"), "ascii.txt": b"abc " * 50,
                 "it.txt": ("perché è già così " * 20).encode("cp1252")}
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            db = Database(tmp / "t.db")
            db.initialize()
            try:
                with db.transaction() as c:
                    for name, data in files.items():
                        (tmp / name).write_bytes(data)
                        c.execute("INSERT INTO files (sha256, size_bytes, doc_type, mime, status, extracted_at)"
                                  " VALUES (?,?,'text','text/plain','done','2026-01-01 00:00:00')", (name, len(data)))
                        c.execute("INSERT INTO paths (path, name, ext, size_bytes, mtime, sha256)"
                                  " VALUES (?,?,'.txt',?,0,?)", (str(tmp / name), name, len(data), name))
                ix = SimpleNamespace(
                    db=db, _retypes=None, _retype_missing=False, cfg=AppConfig(), modules_changed=lambda: None,
                    extractor=SimpleNamespace(module_on=lambda t: True, STREAM_BYTES=Extractor.STREAM_BYTES),
                    wake=SimpleNamespace(set=lambda: None), throttle=SimpleNamespace(pace=lambda: None))
                Indexer._retype_some(ix)
                queued = {r[0] for r in db.conn.execute("SELECT sha256 FROM files WHERE status='pending'")}
                self.assertEqual(queued, {"spezzato.txt", "koi.txt"})
                self.assertEqual(db.retype_todo(), [])        # una volta sola
            finally:
                db.close()


if __name__ == "__main__":
    unittest.main()

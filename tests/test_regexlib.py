# DocIndexer — Copyright (C) 2026 Andrea Cumini <andrea@osintinfo.net> — www.osintinfo.net
# Licenza GNU AGPL-3.0 con i termini aggiuntivi del file NOTICE (attribuzione all'autore).
"""Pattern pronti dell'editor regex: cosa devono trovare e cosa no.

Avvio: python -m unittest discover tests
"""
import json
import re
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from docindexer import regexlib  # noqa: E402

FLAGS = re.IGNORECASE | re.MULTILINE     # come Database.iter_regex
RX = {name: re.compile(rx, FLAGS) for name, rx, _ in regexlib.PATTERNS}

# nome -> [(testo, [tutto quello che si deve trovare])]
CASES = {
    "Indirizzo e-mail": [
        ("scrivi a mario.rossi@example.com.", ["mario.rossi@example.com"]),
        ("<a+b_c@mail.example.co.uk>;x@y.it", ["a+b_c@mail.example.co.uk", "x@y.it"]),
        ("Indice.......info@example.it", ["info@example.it"]),
        ("a--b@c.it", ["a--b@c.it"]),
        ("mailto:INFO@EXAMPLE.IT", ["INFO@EXAMPLE.IT"]),
        ("icona@2x.png", []), ("mario@localhost", []), ("@utente", []), ("a @ b.it", []),
    ],
    "Telefono italiano": [
        *[(t, [t]) for t in (
            "+39 333 123 4567", "+393331234567", "0039 333 1234567", "3331234567", "333 1234567", "333/1234567",
            "333-123-4567", "333.123.4567", "333 12 34 567", "333 123 45 67", "347 1234 567", "+39 335 123456",
            "+39\xa0333\xa01234567", "02 12345678", "02 1234 5678", "02 12 34 56 78", "0212345678", "06/1234567",
            "011 1234567", "081-1234567", "0123 456789", "(02) 12345678", "+39 02 1234567", "+39 0123 456789",
            "0541 12 34 56", "06 123 45 67")],
        ("Tel.: 3331234567, fax 02-1234567.", ["3331234567", "02-1234567"]),
        ("(+39) 333 1234567", ["+39) 333 1234567"]),
        ("Tel3331234567", ["3331234567"]),
        ("(tel. 333 1234567)", ["333 1234567"]),
        ("333 1234567 / 347 7654321", ["333 1234567", "347 7654321"]),
        *[(t, []) for t in (
            "12345678901234567890", "93331234567", "33312345678", "01234567890", "01/12/2025", "01-12-2025",
            "02.03.2026", "02 03 2026", "02/03/2026 10:30", "06.12.25 10:30", "01122025", "2026-03-02",
            "IT60X0542811101000000123456", "4111 1111 1111 1111", "3782 822463 10005", "345.678.901",
            "0.3331234567", "978-3-16-148410-0", "+44 333 123 4567", "+393331234567890", "a3331234567f",
            "356938035643809", "00100", "1.333.123.456")],
    ],
    "Telefono internazionale": [
        *[(t, [t]) for t in (
            "+90 532 123 45 67", "+393331234567", "+1 (212) 555-1234", "+1-212-555-1234", "+44 (0)20 7946 0958",
            "+44 20 7946 0958", "+355 69 123 4567", "+49 30 123456", "+48\xa0601\xa0234\xa0567")],
        *[(t, []) for t in (
            "+12", "+1234", "+12 345", "5321234567", "+12345678901234567890", "1+90 532 123 45 67",
            "+12.345.678,90", "+0 123 456 789")],
    ],
    "IBAN": [
        *[(t, [t]) for t in (
            "IT60 X054 2811 1010 0000 0123 456", "IT60X0542811101000000123456",
            "IT 60 X 05428 11101 000000123456", "it60x0542811101000000123456", "SM86U0322509800000000270100",
            "DE89 3704 0044 0532 0130 00", "DE89370400440532013000", "GB29 NWBK 6016 1331 9268 19",
            "FR14 2004 1010 0505 0001 3M02 606", "NO93 8601 1117 947", "BE68 5390 0754 7034",
            "ES91 2100 0418 4502 0005 1332", "MT84MALT011000012345MTLCAST001S", "NL91 ABNA 0417 1643 00",
            "MT84 MALT 0110 0001 2345 MTLC AST0 01S", "SC18 SSCB 1101 0000 0000 0000 1497 USD",
            "MU17 BOMM 0101 1010 3030 0200 000M UR")],
        ("IBAN: ES91 2100 0418 4502 0005 1332 BANCA", ["ES91 2100 0418 4502 0005 1332"]),
        ("IT60X0542811101000000123456 presso la banca", ["IT60X0542811101000000123456"]),
        *[(t, []) for t in (
            "IT60 X054 2811 1010", "IT60X05428111010000001234567", "AB12 CDEF GHIL MNOP", "FF12 1234 1234 1234 1234",
            "de20 anni sono pochi oggi", "RSSMRA80A01H501U", "XX60X0542811101000000123456")],
    ],
    "Codice fiscale": [
        *[(t, [t]) for t in ("RSSMRA80A01H501U", "rssmra80a01h501u", "RSSMRA80A41H501Y", "BNCLRA85T71F205X",
                             "RSSMRA80A01H50MW", "RSSMRA80A01Z404X")],
        ("CF:RSSMRA80A01H501U.", ["RSSMRA80A01H501U"]),
        *[(t, []) for t in ("RSSMRA80F01H501U", "RSSMRA80A81H501U", "RSSMRA80A01X501U", "RSSMRA80A01H501",
                            "RSSMRA80A01H501UU", "RSSMRMLMALMHLMLM")],
    ],
    "Partita IVA": [
        *[(t, [t]) for t in ("IT01234560017", "IT 01234560017", "01234560017", "12345671002", "01234569990")],
        ("P.IVA: 01234560017.", ["01234560017"]),
        *[(t, []) for t in ("01234567890", "00000000000", "0123456001", "012345600170", "+01234560017",
                            "0.01234560017", "3331234567")],
    ],
    "Targa italiana": [
        *[(t, [t]) for t in ("AB 123 CD", "AB123CD", "ab123cd", "AB-123-CD", "ZZ\xa0999\xa0ZZ")],
        *[(t, []) for t in ("AI 123 CD", "AB 123 CQ", "circa 100 km", "da 100 ml", "al 200 per", "AB 1234 CD",
                            "XAB123CD", "AB123CDE")],
    ],
    "Indirizzo IP (v4)": [
        *[(t, [t]) for t in ("192.168.1.10", "8.8.8.8", "255.255.255.255", "0.0.0.0", "10.0.0.1")],
        ("http://10.0.0.1:8080/ e 10.0.0.2.", ["10.0.0.1", "10.0.0.2"]),
        *[(t, []) for t in ("256.1.1.1", "1.2.3.4.5", "1.2.3", "v1.2.3.4", "192.168.001.010", "1.1.1.999")],
    ],
    "Indirizzo web (URL)": [
        *[(t, [t]) for t in ("https://www.osintinfo.net", "http://a.it/b?c=d&e=f#g", "www.example.com/a/",
                             "https://it.wikipedia.org/wiki/Roma_(citta)", "https://a.it/x_(b)/c")],
        ("Sitohttps://a.it/b", ["https://a.it/b"]),
        ("Vedi (https://a.it/pagina).", ["https://a.it/pagina"]),
        ("www.a.it, https://b.it; http://c.it!", ["www.a.it", "https://b.it", "http://c.it"]),
        ('<a href="https://a.it/b">', ["https://a.it/b"]),
        *[(t, []) for t in ("https://", "www.", "awww.example.com", "example.com", "ftp://a.it")],
    ],
    "Data (gg/mm/aaaa)": [
        *[(t, [t]) for t in ("02/03/2026", "2/3/2026", "02.03.2026", "02-03-2026", "31/12/99", "1.2.34")],
        ("dal 01/02/2026-15/03/2026.", ["01/02/2026", "15/03/2026"]),
        ("scan_02-03-2026_a.pdf", ["02-03-2026"]),
        ("02.03.2026, 10:30", ["02.03.2026"]),
        *[(t, []) for t in ("32/01/2026", "10/13/2026", "00/01/2026", "02/03-2026", "10.5-20", "10.10.10.10",
                            "192.168.1.10", "02/03/20265", "02-12-34-56", "2026-03-02", "12/2026", "02/03/0026")],
    ],
    "Data (aaaa-mm-gg)": [
        ("2026-03-02", ["2026-03-02"]), ("2026-03-02T10:00:00Z", ["2026-03-02"]),
        ("foto_2026-03-02_1.jpg", ["2026-03-02"]),
        *[(t, []) for t in ("2026-13-02", "2026-03-32", "12026-03-02", "2026-03-021", "2026/03/02", "0026-03-02")],
    ],
    "Ora (hh:mm)": [
        *[(t, [t]) for t in ("17:24:01", "17:24", "9:05", "00:00", "23:59:59")],
        ("ore:17:24.", ["17:24"]), ("2026-03-02T10:30:00Z", ["10:30:00"]), ("10:30am", ["10:30"]),
        ("9:00-18:30", ["9:00", "18:30"]),
        *[(t, []) for t in ("24:00", "12:60", "10:20:30:40", "00:11:22:33:44:55", "aa:10:20:bb:cc:dd", "16:9",
                            "112:30", "12:345", "2001:10:20:30::1")],
    ],
    "Carta di credito": [
        *[(t, [t]) for t in ("4111 1111 1111 1111", "4111111111111111", "5500-0000-0000-0004", "2221000000000009",
                             "3782 822463 10005", "378282246310005", "6011 1111 1111 1117", "3530 1113 3330 0000")],
        ("4111 1111 1111 1111 12/27", ["4111 1111 1111 1111"]),
        *[(t, []) for t in ("1234 5678 9012 3456", "0000000000000000", "41111111111111112", "0.4111111111111111",
                            "IT60 X054 2811 1010 0000 0123 456", "ES91 2100 0418 4502 0005 1332",
                            "4111 1111 1111 1111 1111", "356938035643809")],
    ],
    "Importo in euro": [
        *[(t, [t]) for t in ("€ 1.250,00", "€1250", "1.250,00 €", "1.250,00€", "100 euro", "EUR 1,250.00",
                             "Euro 50,5", "99 EUR", "12,50\xa0€", "€ 1.000.000")],
        ("costa € 1.250.", ["€ 1.250"]), ("Totale.....100 €", ["100 €"]), ("10 €/mq", ["10 €"]),
        *[(t, []) for t in ("20 europei", "1.250,00", "100 $", "100 eurogol", "€", "neuro 50")],
    ],
    "Indirizzo Bitcoin": [
        *[(t, [t]) for t in ("bc1qar0srrr7xfkvy5l643lydnw9re59gtzzwf5mdq", "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa",
                             "3J98t1WpEZ73CNmQviecrnyiWrnqRhWNLy",
                             "bc1p5cyxnuxmeuwuvkwfem96lqzszd02n6xdcjrs20cac6yqjjwudpxqkedrcr")],
        *[(t, []) for t in ("123456789123456789123456789123", "1a79a4d6be2f8c3179ce1f4d5b3a6c78",
                            "bc1qar0srrr7", "1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfN0", "x1A1zP1eP5QGefi2DMPTfTL5SLmv7DivfNa")],
    ],
    "IMEI": [
        *[(t, [t]) for t in ("356938035643809", "35-693803-564380-9", "35 693803 564380 9", "356938-03-564380-9",
                             "867686021234565")],
        *[(t, []) for t in ("123456789012345", "3569380356438091", "35693803564380", "0.356938035643809",
                            "378282246310005", "x356938035643809")],
    ],
    "Passaporto / documento": [
        *[(t, [t]) for t in ("YA1234567", "AA 1234567", "CA12345AB", "C1234567", "AN1234567", "E12345678")],
        *[(t, []) for t in ("nr1234567", "id123456", "al 1234567", "YA12345", "ABC1234567", "YA1234567890",
                            "DA12345AB", "RSSMRA80A01H501U")],
    ],
    "Coordinate GPS": [
        *[(t, [t]) for t in ("41.9028, 12.4964", "41.9028,12.4964", "-33.86880, 151.20930", "41.9028; 12.4964",
                             "90.0000, -180.0000", "41.9028° N, 12.4964")],
        ("maps/@41.9028,12.4964,17z", ["41.9028,12.4964"]),
        *[(t, []) for t in ("123.4567, 12.4964", "91.9028, 12.4964", "41.9028, 181.4964", "41.90, 12.49",
                            "41.9028 12.4964", "1.41.9028, 12.4964", "41.9028, 12.4964.5")],
    ],
    "Hashtag": [
        ("#osint", ["#osint"]), ("(#Città_2026) #a", ["#Città_2026", "#a"]), ("#covid19", ["#covid19"]),
        ("#facade", ["#facade"]),
        *[(t, []) for t in ("#123", "#ffd400", "#fd0", "C#sharp", "https://a.it/b#sezione", "https://a.it/#x",
                            "&#39;", "&#x27;", "##titolo", "# titolo")],
    ],
    "Nome utente (@)": [
        ("@utente", ["@utente"]), ("(@mario.rossi).", ["@mario.rossi"]), ("ciao @a_b, @c1", ["@a_b", "@c1"]),
        *[(t, []) for t in ("mario@example.com", "mario.@example.com", "@", "@a", "10 @ 5")],
    ],
}


class PatternTests(unittest.TestCase):
    def test_cases(self):
        self.assertEqual(set(CASES), set(RX))
        for name, cases in CASES.items():
            for text, expected in cases:
                with self.subTest(name=name, text=text):
                    self.assertEqual([m.group(0) for m in RX[name].finditer(text)], expected)

    def test_examples_and_no_numbered_groups(self):
        for name, rx, example in regexlib.PATTERNS:
            with self.subTest(name=name):
                self.assertEqual(RX[name].search(example).group(0), example)
                self.assertEqual(RX[name].groups, 0)        # si possono unire in OR nell'editor
                self.assertTrue(regexlib.explain(rx))

    def test_long_runs_stay_fast(self):
        n = 20_000
        units = ("1", "0", "3", ".", "a", "A", "a.", "1.", "1 ", "1-", "1:", "1,", "+", "+1", "(", "(1", "@", "a@",
                 "#", "#1", "- ", " ", "€", "€1", "www.", "www.(", "a-", "a--", "a+.", "A1", "IT60", "1..", "a..", "03 ", "33 ")
        for name, rx in RX.items():
            for u in units:
                with self.subTest(name=name, unit=u):
                    t = time.perf_counter()
                    for _ in rx.finditer(u * (n // len(u)) + "!"):
                        pass
                    self.assertLess(time.perf_counter() - t, 1.0)

    def test_saved_old_defaults_are_updated(self):
        current = {n: (r, e) for n, r, e in regexlib.PATTERNS}
        self.assertEqual(set(regexlib.OLD_DEFAULTS.values()), set(current))
        saved = [{"name": "X " + n, "regex": r, "example": "y"} for r, n in regexlib.OLD_DEFAULTS.items()]
        saved.append({"name": "Mio", "regex": r"\d{11}", "example": "1"})
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "p.json"
            f.write_text(json.dumps(saved), encoding="utf-8")
            with mock.patch.object(regexlib, "PATTERNS_FILE", f):
                got = regexlib.load_patterns()
        for p, n in zip(got, regexlib.OLD_DEFAULTS.values()):
            self.assertEqual(p, {"name": "X " + n, "regex": current[n][0], "example": "y"})
        self.assertEqual(got[-1], saved[-1])


if __name__ == "__main__":
    unittest.main()

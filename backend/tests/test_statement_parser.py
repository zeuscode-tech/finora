"""Harmless in-memory fixture tables only. No unbounded archive or live external link."""

from io import BytesIO
from xml.sax.saxutils import escape
from zipfile import ZipFile, ZIP_DEFLATED
from unittest import TestCase, mock
from types import SimpleNamespace as NS
from datetime import date, datetime, timezone
from apps.ingestion.parser import read_csv, read_xlsx, Reject
from apps.ingestion.isolated import parse_private
from apps.ingestion.normalization import config, normalize, instant, decimal


def workbook(tables, numeric=False, formula_sheet=None, hidden=None):
    out = BytesIO()
    ns = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
    dr = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
    pkg = "http://schemas.openxmlformats.org/package/2006/relationships"
    with ZipFile(out, "w", ZIP_DEFLATED) as z:
        z.writestr(
            "[Content_Types].xml",
            '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml"/></Types>',
        )
        z.writestr(
            "xl/workbook.xml",
            f'<workbook xmlns="{ns}" xmlns:r="{dr}"><sheets>'
            + "".join(
                '<sheet name="%s" sheetId="%s" r:id="r%s" state="%s"/>'
                % (name, i, i, "hidden" if name == hidden else "visible")
                for i, name in enumerate(tables, 1)
            )
            + "</sheets></workbook>",
        )
        z.writestr(
            "xl/_rels/workbook.xml.rels",
            f'<Relationships xmlns="{pkg}">'
            + "".join(
                f'<Relationship Id="r{i}" Target="worksheets/sheet{i}.xml" Type="{dr}/worksheet"/>'
                for i in range(1, len(tables) + 1)
            )
            + "</Relationships>",
        )
        for i, (name, rows) in enumerate(tables.items(), 1):
            rr = []
            for n, row in enumerate(rows, 1):
                cells = []
                for j, v in enumerate(row):
                    pos = chr(65 + j) + str(n)
                    if formula_sheet == name and n == 1 and j == 0:
                        cells.append(f'<c r="{pos}"><f>1+1</f><v>2</v></c>')
                    elif numeric and n > 1 and j == 2:
                        cells.append(f'<c r="{pos}"><v>{escape(v)}</v></c>')
                    else:
                        cells.append(
                            f'<c r="{pos}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
                        )
                rr.append(f'<row r="{n}">{"".join(cells)}</row>')
            z.writestr(
                f"xl/worksheets/sheet{i}.xml",
                f'<worksheet xmlns="{ns}"><sheetData>{"".join(rr)}</sheetData></worksheet>',
            )
    return out.getvalue()


class ParserTests(TestCase):
    def test_csv_dialect_evidence(self):
        self.assertEqual(
            read_csv('\ufeffA;B\r\n1;"two\nlines with ""quotes"""\r\n'.encode(), ";")[
                -1
            ],
            [3, ["1", 'two\nlines with "quotes"']],
        )
        self.assertEqual(
            read_csv(b"A\tB\r1\t+not-a-formula", "\t")[-1][1], ["1", "+not-a-formula"]
        )

    def test_bounded_rejections(self):
        for data in (b"bad\x00", b"\xff", b"x" * 4097, b",".join([b"x"] * 21)):
            with self.subTest(data=data[:10]), self.assertRaises(Reject):
                read_csv(data)
        with mock.patch("apps.ingestion.parser.MAX_COORD", 2), self.assertRaises(
            Reject
        ):
            read_csv(b"a\nb\nc")

    def test_workbook_selection_and_exact_numeric(self):
        data = workbook(
            {
                "Notes": [["ignore"]],
                "Ledger": [
                    ["date", "label", "amount"],
                    ["2024-04-01", "Synthetic", "9999999999999999.01"],
                ],
            },
            numeric=True,
        )
        names, selected, rows = read_xlsx(data, "Ledger")
        self.assertEqual(
            (names, selected, rows[-1][1][-1]),
            (["Notes", "Ledger"], "Ledger", "9999999999999999.01"),
        )
        self.assertEqual(parse_private(data, "xlsx", {"sheet": "Ledger"})["rows"], rows)

    def test_formula_and_archive_policy_small_fixtures(self):
        data = workbook(
            {"Visible": [["a"]], "Hidden": [["b"]]},
            formula_sheet="Hidden",
            hidden="Hidden",
        )
        with self.assertRaisesRegex(Reject, "unsupported_active_content"):
            read_xlsx(data)
        for kwargs in ({"MEMBERS": 1}, {"EXPANDED": 12}, {"XML_MAX": 12}):
            with mock.patch.multiple(
                "apps.ingestion.parser", **kwargs
            ), self.assertRaisesRegex(Reject, "archive_limits"):
                read_xlsx(workbook({"A": [["x"]]}))
        with self.assertRaises(Reject):
            read_xlsx(b"plain text")
        with self.assertRaises(Reject):
            read_xlsx(
                workbook({"A": [["a", "b", "c"], ["x", "x", "1E+5"]]}, numeric=True)
            )

    def test_isolated_csv(self):
        self.assertEqual(parse_private(b"a,b\nc,d", "csv")["rows"][-1], [2, ["c", "d"]])

    def test_locale_and_currency_scales(self):
        for raw, d, g, u, good in [
            ("1,234.56", ".", ",", 2, True),
            ("1.234,56", ",", ".", 2, True),
            ("12,34.56", ".", ",", 2, False),
            ("100.5", ".", "", 0, False),
            ("100", ".", "", 0, True),
            ("1.001", ".", "", 3, True),
            ("1.0001", ".", "", 3, False),
            ("1e1", ".", "", 2, False),
            ("0", ".", "", 2, False),
        ]:
            with self.subTest(raw=raw):
                if good:
                    self.assertTrue(decimal(raw, {"decimal": d, "grouping": g}, u))
                else:
                    with self.assertRaises(Reject):
                        decimal(raw, {"decimal": d, "grouping": g}, u)

    def test_dst_no_guess(self):
        m = {"date_format": "local_datetime", "timezone": "America/New_York"}
        for s in ("2024-03-10 02:30:00", "2024-11-03 01:30:00"):
            with self.assertRaisesRegex(Reject, "ambiguous_or_missing_local_time"):
                instant(s, m)
        self.assertEqual(
            instant("2024-11-03T01:30:00-04:00", m | {"date_format": "offset"})[0].hour,
            5,
        )

    def test_debits_and_credits(self):
        m = config(
            dict(
                columns={"date": 0, "description": 1, "debit": 2, "credit": 3},
                timezone="UTC",
                assume_currency=True,
            )
        )
        a = NS(
            currency_id="USD",
            currency=NS(minor_units=2, enabled=True),
            opening_timezone="UTC",
            opened_at=date(2020, 1, 1),
        )
        row = ["2024-01-01", "Synthetic", "2", ""]
        self.assertEqual(
            normalize(row, m, a, "UTC", datetime.now(timezone.utc))["amount"], "-2.00"
        )
        with self.assertRaises(Reject):
            normalize(row[:-1] + ["1"], m, a, "UTC", datetime.now(timezone.utc))

    def test_isolation_blocks_even_opening_a_network_socket(self):
        # Benign local assertion; never connects or sends a single packet.
        import subprocess, sys
        from apps.ingestion import parser

        code = 'import importlib.util,sys,socket,errno;s=importlib.util.spec_from_file_location("p",sys.argv[1]);m=importlib.util.module_from_spec(s);s.loader.exec_module(m);m.restrict()\ntry: socket.socket()\nexcept OSError as e: sys.exit(0 if e.errno==errno.EPERM else 3)\nsys.exit(2)'
        r = subprocess.run(
            [sys.executable, "-I", "-c", code, parser.__file__],
            env={},
            capture_output=True,
            timeout=10,
        )
        self.assertEqual(r.returncode, 0)

    def test_numeric_lexemes_are_not_reinterpreted_as_locale_grouping(self):
        m = config(
            {
                "columns": {"date": 0, "description": 1, "amount": 2},
                "timezone": "UTC",
                "assume_currency": True,
                "decimal": ",",
                "grouping": ".",
            }
        )
        a = NS(
            currency_id="KWD",
            currency=NS(minor_units=3, enabled=True),
            opening_timezone="UTC",
            opened_at=date(2020, 1, 1),
        )
        r = ["2024-01-01", "Synthetic", "1.234"]
        now = datetime.now(timezone.utc)
        self.assertEqual(normalize(r, m, a, "UTC", now, [2])["amount"], "1.234")
        self.assertEqual(normalize(r, m, a, "UTC", now, [])["amount"], "1234.000")

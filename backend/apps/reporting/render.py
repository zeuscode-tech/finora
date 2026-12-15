"""Bounded local renderers. They can read only the reviewed encrypted report copy."""

import csv
import io
import json
import re
import unicodedata
from pathlib import Path

from reportlab.lib.pagesizes import A4
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from . import evidence

CSV_LIMIT = 64 * 1024**2
PDF_LIMIT = 6 * 1024**2
PDF_PAGES = 48
CSV_ROWS = 250_000
COLUMNS = ("section", "path", "field", "currency", "value", "status", "source_id", "details_json")
EXACT = re.compile(r"-?\d+(?:\.\d+)?\Z", re.ASCII)
NUMERIC = {
    "opening",
    "closing",
    "opening_amount",
    "stock_entered",
    "inflows",
    "outflows",
    "net",
    "internal_net",
    "translation_effect",
    "amount",
    "percent",
    "margin_percent",
    "revenue",
    "expense",
    "surplus",
    "native_amount",
    "base_amount",
    "face_amount",
    "cancelled_face_amount",
    "settled_amount",
    "outstanding_amount",
    "overdue_amount",
    "upcoming_amount",
    "total_amount",
    "signed_amount",
    "obligation_amount",
    "rate",
    "variance",
    "observed_closing",
    "expected_closing",
    "operating",
    "financing",
    "investing",
    "nonoperating",
    "transfer",
    "unresolved",
}
TITLES = {
    "cash-flow": "Cash flow",
    "operating-result": "Cash-basis operating result",
    "obligations": "Obligations",
}


class RenderLimit(ValueError):
    pass


class UnsupportedText(ValueError):
    pass


def cell(value, *, numeric=False):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    text = str(value)
    if numeric and EXACT.fullmatch(text):
        return text
    # A quote must precede even a formula sign hidden behind whitespace, BOM or controls.
    scan = unicodedata.normalize("NFKC", text)
    i = 0
    while i < len(scan) and (scan[i].isspace() or unicodedata.category(scan[i]) in {"Cf", "Cc"}):
        i += 1
    return (
        "'" + text if scan[i : i + 1] in {"=", "+", "-", "@"} or text[:1] in {"\t", "\n", "\r"} else text
    )


def metadata(snapshot, generated_at):
    return {
        "report_type": snapshot.report_type,
        "report_status": snapshot.status,
        "basis": "Immutable reviewed snapshot; later source changes are not included.",
        "completeness_label": "Reviewed complete scope"
        if snapshot.status == "complete"
        else "INCOMPLETE — known subtotals only; no definitive margin",
        "data_revision": snapshot.data_revision,
        "fingerprint": snapshot.fingerprint,
        "evidence_digest": snapshot.evidence_digest,
        "evidence_count": snapshot.evidence_count,
        "captured_at": snapshot.captured_at.isoformat(),
        "generated_at": generated_at.isoformat(),
        "download_expires_at": snapshot.expires_at.isoformat(),
        "snapshot_id": str(snapshot.pk),
    }


def leaves(node, path="", currency=""):
    if isinstance(node, dict):
        currency = node.get("currency") or currency
        for key in sorted(node):
            if key in {"report_token", "account_options"}:  # internal picker is not a financial metric
                continue
            code = key if re.fullmatch("[A-Z]{3}", key) else currency
            prefix = f"{path}.{key}" if path else key
            yield from leaves(node[key], prefix, code)
    elif isinstance(node, list):
        if not node:
            yield path, "items", currency, None
        for i, item in enumerate(node):
            yield from leaves(item, f"{path}[{i}]", currency)
    else:
        yield path, path.rsplit(".", 1)[-1], currency, node


def csv_bytes(snap, data, generated_at):
    out = io.BytesIO()
    line = io.StringIO(newline="")
    writer = csv.writer(line, quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    count = 0

    def append(cols):
        nonlocal count
        line.seek(0)
        line.truncate()
        writer.writerow(cols)
        chunk = line.getvalue().encode("utf-8")
        count += 1
        if count > CSV_ROWS or out.tell() + len(chunk) > CSV_LIMIT:
            raise RenderLimit("CSV output limit")
        out.write(chunk)

    append(COLUMNS)
    status = snap.status
    for field, value in metadata(snap, generated_at).items():
        append(("metadata", field, field, "", cell(value), status, "", ""))
    for section in (
        "scope",
        "issues",
        "accounts",
        "native",
        "base_flow",
        "obligations",
        "categories",
        "comparison",
        "buckets",
        "activity",
    ):
        unit = data["scope"]["base_currency"] if section == "base_flow" else ""
        for path, field, ccy, value in leaves(data.get(section), section, unit):
            append(
                (
                    "projection",
                    path,
                    field,
                    cell(ccy),
                    cell(value, numeric=field in NUMERIC),
                    status,
                    "",
                    "",
                )
            )
    for idx, row in enumerate(evidence.all_rows(snap), 1):
        # JSON begins with '{' and quotes all user values. It is data, not a
        # spreadsheet expression or HTML. No uploaded originals/bytes are stored.
        details = json.dumps(
            row, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        )
        src = (
            row.get("source_id")
            or row.get("id")
            or row.get("opening_id")
            or (row.get("check") or {}).get("id")
            or ""
        )
        currency = row.get("currency") or row.get("native_currency") or ""
        append(
            (
                "evidence",
                str(idx),
                cell(row["type"]),
                cell(currency),
                cell(row.get("native_amount"), numeric=True),
                status,
                cell(src),
                details,
            )
        )
    return out.getvalue()


def fonts():
    # Only packaged files, not template-controlled file paths, resources or URLs.
    root = Path("/usr/share/fonts/truetype/dejavu")
    for name, fn in (("FinoraSans", "DejaVuSans.ttf"), ("FinoraBold", "DejaVuSans-Bold.ttf")):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(root / fn), validate=1))
    return pdfmetrics.getFont("FinoraSans").face.charToGlyph


class Page:
    def __init__(self, title, status):
        self.buffer = io.BytesIO()
        self.doc = canvas.Canvas(self.buffer, pagesize=A4, pageCompression=1, invariant=1)
        self.width, self.height = A4
        self.chars = fonts()
        self.title, self.status = title, status
        self.doc.setTitle("Finora | " + title)
        self.doc.setAuthor("Finora")
        # Preserve required font notices inside each distributed PDF (Info/Subject).
        self.doc.setSubject(Path(__file__).with_name("font_notice.txt").read_text(encoding="utf-8"))
        self.n = 0
        self.start()

    def start(self):
        if self.n >= PDF_PAGES:
            raise RenderLimit("PDF page limit")
        self.n += 1
        c = self.doc
        c.setFillColorRGB(0.06, 0.12, 0.19)
        c.rect(0, self.height - 88, self.width, 88, fill=1, stroke=0)
        c.setFont("FinoraBold", 12)
        c.setFillColorRGB(0.61, 0.89, 0.84)
        c.drawString(38, self.height - 27, "FINORA   /   MANAGEMENT REPORT")
        c.setFillColorRGB(1, 1, 1)
        c.setFont("FinoraBold", 20)
        c.drawString(38, self.height - 59, self.title)
        c.setFont("FinoraSans", 9)
        c.setFillColorRGB(0.23, 0.26, 0.31)
        c.drawString(
            38,
            self.height - 108,
            "Status: "
            + self.status.upper()
            + ("   •   Known subtotals only" if self.status != "complete" else ""),
        )
        y = self.height - 136
        c.setFont("FinoraBold", 9)
        c.drawString(38, y, "Metric / scope")
        c.drawString(298, y, "Captured value")
        c.line(38, y - 5, self.width - 38, y - 5)
        self.y = y - 21

    def end(self, new=False):
        c = self.doc
        c.setFont("FinoraSans", 8)
        c.setFillColorRGB(0.29, 0.31, 0.34)
        c.drawString(38, 29, "Private • Summary report (full source evidence is available in CSV)")
        c.drawRightString(self.width - 38, 29, f"Page {self.n}")
        c.showPage()
        if new:
            self.start()

    def wrap(self, value, width):
        value = str(value).replace("\r\n", "\n").replace("\r", "\n").replace("\t", "    ")
        lines = []
        for para in value.split("\n"):
            line = ""
            size = 0
            for ch in para:
                if ch == "\x00" or unicodedata.category(ch).startswith("C") or ord(ch) not in self.chars:
                    raise UnsupportedText("Character not covered by embedded font; select CSV")
                cw = pdfmetrics.stringWidth(ch, "FinoraSans", 9)
                if size + cw > width and line:
                    lines.append(line)
                    line = ""
                    size = 0
                line += ch
                size += cw
            lines.append(line)
        return lines

    def row(self, label, value):
        key = self.wrap(label, 244)
        val = self.wrap("Unknown / not applicable" if value is None else value, 254)
        c = self.doc
        for i in range(max(len(key), len(val))):
            if self.y < 58:
                self.end(new=True)
            c.setFont("FinoraSans", 9)
            c.setFillColorRGB(0.2, 0.24, 0.3)
            if i < len(key):
                c.drawString(38, self.y, key[i])
            c.setFillColorRGB(0.02, 0.1, 0.14)
            if i < len(val):
                c.drawString(298, self.y, val[i])
            self.y -= 12
        self.y -= 5

    def finish(self):
        self.end()
        self.doc.save()
        out = self.buffer.getvalue()
        if len(out) > PDF_LIMIT:
            raise RenderLimit("PDF output limit")
        return out


def pdf_bytes(snap, d, generated):
    p = Page(TITLES[snap.report_type], snap.status)
    md = metadata(snap, generated)
    scope = d["scope"]
    for label, value in (
        ("Organization", scope.get("organization_name")),
        ("Organization ID", scope["organization_id"]),
        ("Local period (end exclusive)", f"{scope['from']} to {scope['to_exclusive']}"),
        ("Elapsed UTC interval [start, end)", f"{scope['start']} to {scope['end_exclusive']}"),
        ("Workspace timezone", scope["timezone"]),
        ("Known at", scope["known_at"]),
        ("Date status", "Partial final day" if scope.get("partial_day") else "Completed local interval"),
        ("Account scope", scope["account_scope"]),
        (
            "Selected account identifiers",
            ", ".join(scope.get("account_ids", []))
            or (
                "Organization-wide; commitments not bound to accounts"
                if snap.report_type == "obligations"
                else "No applicable accounts"
            ),
        ),
        ("Method", scope["policy"]),
        ("Policy / flow mode", scope["currency_mode"]),
        ("Display mode", scope["display"]),
        ("Buckets / comparison", f"{scope['bucket']} / {scope['comparison']}"),
        ("Base currency for flows only", scope["base_currency"]),
        ("Report basis", md["basis"]),
        ("Capture assessment", md["completeness_label"]),
        ("Reasons", ", ".join(d["issues"]) or "No issues reported for this scope"),
    ):
        p.row(label, value)
    for k in (
        "data_revision",
        "fingerprint",
        "evidence_digest",
        "evidence_count",
        "captured_at",
        "generated_at",
        "download_expires_at",
        "snapshot_id",
    ):
        p.row(k.replace("_", " ").title(), md[k])
    p.row(
        "Source detail",
        "CSV includes individual captured evidence and bucket details. No consolidated foreign-currency stock.",
    )
    if snap.report_type != "obligations":

        def group(label, f, keys):
            for name in keys:
                p.row(label + " • " + name.replace("_", " "), f.get(name))
            for block in ("external_known", "nature", "operating_known"):
                for k, v in f.get(block, {}).items():
                    if k == "complete":
                        p.row(
                            label + " • Operating completeness",
                            "Complete within this group" if v else "Incomplete: known subtotals only",
                        )
                        continue
                    caption = k.replace("_", " ") + (
                        " (% within this group)" if k == "margin_percent" else ""
                    )
                    p.row(label + " • " + block.replace("_", " ") + " • " + caption, v)

        for code, f in sorted(d["native"].items()):
            group(
                "Native " + code,
                f,
                ("opening", "stock_entered", "inflows", "outflows", "net", "closing", "internal_net"),
            )
        for a in d["accounts"]:
            p.row("Account • " + a["name"], a["account_id"])
            for name in ("opening", "stock_entered", "inflows", "outflows", "net", "closing"):
                p.row("Account " + a["currency"] + " • " + name.replace("_", " "), a.get(name))
            coverage = a.get("coverage_detail")
            if coverage is None:
                p.row("Coverage evidence", "Not assessed / not applicable")
            else:
                p.row("Saved source coverage", coverage.get("state"))
                for field in ("known_at", "reviewed_at", "gap_count", "source_count"):
                    p.row("Coverage • " + field.replace("_", " "), coverage.get(field))
            check = a.get("check")
            if check:
                for field in ("id", "status", "variance"):
                    if field in check:
                        p.row("Observed reconciliation • " + field, check[field])
        f = d["base_flow"]
        if f is None:
            p.row("Historical base-valued flows", None)
        else:
            group(
                "Base flow " + scope["base_currency"],
                f,
                (
                    "inflows",
                    "outflows",
                    "net",
                    "internal_net",
                    "translation_effect",
                    "known_count",
                    "missing_count",
                ),
            )
        for category in d.get("categories", ()):
            label = category.get("name") or "Uncategorized"
            p.row(
                f"Category • {label} ({category['group']}, {category['currency']}, {category['kind']})",
                category.get("signed_amount"),
            )
    else:
        obligations = d.get("obligations") or {}
        p.row(
            "Commitment scope / as of",
            f"Organization-wide as of {obligations.get('as_of', scope.get('as_of'))}",
        )
        p.row(
            "Register coverage",
            "Includes recorded commitments only; not proof of absence of other debts.",
        )
        for g in obligations.get("groups", ()):
            p.row(g["direction"].title() + " • " + g["currency"], f"{g['count']} commitments")
            for k in (
                "face_amount",
                "cancelled_face_amount",
                "settled_amount",
                "outstanding_amount",
                "upcoming_amount",
                "overdue_amount",
            ):
                p.row(k.replace("_", " ").title(), g.get(k))
            for b in g.get("aging", ()):
                p.row(
                    "Aging • " + b["band"].replace("_", " "),
                    f"{b['amount']} {g['currency']} ({b['count']} commitments)",
                )
    if (comp := d.get("comparison")) is not None:
        for key in ("from", "to_exclusive", "status"):
            p.row("Comparison • " + key.replace("_", " "), comp.get(key))
        for key, delta in comp.get("delta", {}).items():
            p.row(
                "Change • " + key,
                f"{delta.get('amount') if delta.get('amount') is not None else 'Unavailable'}; "
                + (
                    delta.get("reason")
                    or (
                        str(delta.get("percent")) + "%"
                        if delta.get("percent") is not None
                        else "percentage unavailable"
                    )
                ),
            )
    return p.finish()


def render(snapshot, fmt, generated_at):
    """No database locks, file system plaintext, arbitrary asset paths or network."""
    if snapshot.report_type not in TITLES:
        raise ValueError("Not an exportable report")
    d = evidence.read_projection(snapshot)
    if fmt == "csv":
        return csv_bytes(snapshot, d, generated_at)
    if fmt == "pdf":
        return pdf_bytes(snapshot, d, generated_at)
    raise ValueError("Unknown format")

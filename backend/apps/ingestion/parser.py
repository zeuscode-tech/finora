"""Small, fail-closed parser for explicitly supported CSV and OOXML statement layouts.

The worker invokes this module as an isolated interpreter; it never extracts files,
follows relationships outside the package, or interprets formulas/cached results.
"""

import csv
import io
import json
import re
import posixpath
import zipfile
import zlib
import encodings.cp437
import encodings.utf_8_sig
from datetime import date, timedelta
from defusedxml import ElementTree as XML

MIB = 1024 * 1024
FILE, ROWS, COLS, FIELD = 10 * MIB, 20_000, 20, 4096
XML_MAX, EXPANDED, MEMBERS, RATIO = 12 * MIB, 32 * MIB, 96, 150
MAX_COORD = ROWS + 21
SAFE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
MAIN = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
DOCREL = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
q = lambda tag: "{%s}%s" % (MAIN, tag)


class Reject(ValueError):
    pass


def check(ok, code):
    if not ok:
        raise Reject(code)


def safe_cell(value):
    check(len(value) <= FIELD and not SAFE.search(value), "unsafe_or_long_cell")
    return value


def read_csv(data, delimiter=","):
    check(delimiter in (",", ";", "\t"), "invalid_delimiter")
    try:
        text = data.decode("utf-8-sig", "strict")
    except UnicodeError:
        raise Reject("invalid_encoding") from None
    check(not SAFE.search(text), "control_character")
    check(len(text.splitlines()) <= 40050, "physical_line_limit")
    csv.field_size_limit(FIELD)
    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter, strict=True)
    rows = []
    try:
        for cells in reader:
            check(len(rows) < MAX_COORD and len(cells) <= COLS, "table_limit")
            check(sum(map(len, cells)) <= 32768, "record_size")
            rows.append([reader.line_num, [safe_cell(c) for c in cells]])
    except csv.Error:
        raise Reject("invalid_csv") from None
    return rows


def package(data):
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except (ValueError, zipfile.BadZipFile):
        raise Reject("invalid_workbook") from None
    objects = {}
    total = 0
    infos = archive.infolist()
    check(0 < len(infos) <= MEMBERS, "archive_limits")
    for info in infos:
        n = info.filename
        check(
            not info.flag_bits & 1 and info.compress_type in (0, 8),
            "unsupported_member",
        )
        permitted = re.fullmatch(
            r"(?:\[Content_Types\]\.xml|_rels/\.rels|docProps/[\w.-]+\.xml|xl/(?:workbook|styles|sharedStrings|calcChain)\.xml|xl/theme/theme\d+\.xml|xl/_rels/workbook\.xml\.rels|xl/worksheets/sheet\d+\.xml)",
            n,
        )
        check(permitted and n not in objects, "unsupported_member")
        total += info.file_size
        check(
            info.file_size <= XML_MAX
            and total <= EXPANDED
            and info.file_size <= max(4096, info.compress_size * RATIO),
            "archive_limits",
        )
        try:
            with archive.open(info) as f:
                xml = f.read(min(XML_MAX, info.file_size) + 1)
            check(len(xml) == info.file_size, "archive_length")
            el = XML.fromstring(
                xml, forbid_dtd=True, forbid_entities=True, forbid_external=True
            )
        except (
            ValueError,
            XML.ParseError,
            zipfile.BadZipFile,
            RuntimeError,
            UnicodeError,
            zlib.error,
        ):
            raise Reject("invalid_xml") from None
        objects[n] = el
        for x in el.iter():
            tag = x.tag.rsplit("}", 1)[-1]
            check(
                tag
                not in {
                    "f",
                    "formula",
                    "formula1",
                    "formula2",
                    "externalReferences",
                    "oleObjects",
                    "connections",
                    "definedName",
                    "hyperlink",
                    "drawing",
                    "legacyDrawing",
                    "sheetProtection",
                },
                "unsupported_active_content",
            )
            if tag == "Relationship":
                check(
                    x.get("TargetMode", "Internal") == "Internal"
                    and ":" not in x.get("Target", "")
                    and "\\" not in x.get("Target", "")
                    and ".." not in x.get("Target", "").split("/"),
                    "external_relationship",
                )
            if tag in ("Default", "Override"):
                content = x.get("ContentType", "").lower()
                check(
                    not any(
                        term in content
                        for term in (
                            "macro",
                            "vba",
                            "oleobject",
                            "external",
                            "activex",
                            "packageobject",
                        )
                    ),
                    "unsupported_active_content",
                )
    check(
        {"[Content_Types].xml", "xl/workbook.xml", "xl/_rels/workbook.xml.rels"}
        <= objects.keys(),
        "invalid_workbook",
    )
    return objects


def read_xlsx(data, selected=None, numeric_cells=None):
    parts = package(data)
    wb = parts["xl/workbook.xml"]
    prop = wb.find(q("workbookPr"))
    epoch1904 = prop is not None and prop.get("date1904", "0") in ("true", "1")
    rel = {
        x.get("Id"): x.get("Target", "") for x in parts["xl/_rels/workbook.xml.rels"]
    }
    sheets = {}
    for s in wb.iter(q("sheet")):
        target = rel.get(s.get("{%s}id" % DOCREL), "")
        path = (
            target.lstrip("/")
            if target.startswith("/")
            else posixpath.join("xl", target)
        )
        name = s.get("name", "")
        check(
            0 < len(name) <= 31
            and name not in sheets
            and path in parts
            and re.fullmatch(r"xl/worksheets/sheet\d+\.xml", path),
            "invalid_sheet",
        )
        if s.get("state", "visible") == "visible":
            sheets[name] = path
    check(sheets, "no_visible_sheet")
    if selected:
        check(selected in sheets, "unknown_sheet")
    name = selected or next(iter(sheets))
    sh = parts[sheets[name]]
    strings = []
    if "xl/sharedStrings.xml" in parts:
        for item in parts["xl/sharedStrings.xml"].iter(q("si")):
            check(len(strings) < 100000, "shared_string_limit")
            strings.append(safe_cell("".join(t.text or "" for t in item.iter(q("t")))))
    styles = parts.get("xl/styles.xml")
    date_styles = set()
    if styles is not None:
        xfs = styles.find(q("cellXfs"))
        if xfs is not None:
            for i, xf in enumerate(xfs):
                if xf.get("numFmtId") in {"14", "15", "16", "17", "22"}:
                    date_styles.add(i)
    rows = []
    previous = 0
    for r in sh.iter(q("row")):
        n = int(r.get("r", "0"))
        check(previous < n <= MAX_COORD and len(rows) < MAX_COORD, "sparse_or_unsorted")
        previous = n
        cells = []
        for c in r.findall(q("c")):
            m = re.fullmatch(r"([A-T])([1-9][0-9]{0,4})", c.get("r", ""))
            check(m is not None and int(m[2]) == n, "cell_coordinates")
            col = ord(m[1]) - ord("A")
            check(col >= len(cells), "cell_coordinates")
            cells.extend([""] * (col - len(cells)))
            cell_type = c.get("t", "n")
            value = c.findtext(q("v"), "")
            if cell_type == "s":
                check(
                    re.fullmatch(r"\d{1,6}", value) and int(value) < len(strings),
                    "invalid_string_index",
                )
                value = strings[int(value)]
            elif cell_type == "inlineStr":
                value = "".join(t.text or "" for t in c.iter(q("t")))
            elif cell_type == "n":
                if value:
                    if numeric_cells is not None:
                        numeric_cells.setdefault(str(n), []).append(col)
                    check(
                        re.fullmatch(r"-?\d{1,22}(?:\.\d{1,16})?", value),
                        "unsupported_numeric_lexeme",
                    )
                    if int(c.get("s", "0")) in date_styles:
                        check(
                            value.isdigit()
                            and int(value) < 2957000
                            and (epoch1904 or int(value) != 60),
                            "unsupported_excel_date",
                        )
                        start = date(1904, 1, 1) if epoch1904 else date(1899, 12, 31)
                        value = (
                            start
                            + timedelta(
                                days=int(value) - (not epoch1904 and int(value) > 60)
                            )
                        ).isoformat()
            elif cell_type not in ("str", "d"):
                raise Reject("unsupported_cell_type")
            cells.append(safe_cell(value))
        rows.append([n, cells])
    return list(sheets), name, rows


def parse(data, fmt, opts):
    check(0 < len(data) <= FILE, "file_size")
    if fmt == "csv":
        check(not data.startswith(b"PK"), "content_mismatch")
        delim = opts.get("delimiter", ",")
        suggested = None
        if opts.get("inspect"):
            try:
                suggested = (
                    csv.Sniffer()
                    .sniff(data[:8192].decode("utf-8-sig", "strict"), delimiters=",;\t")
                    .delimiter
                )
            except (csv.Error, UnicodeError):
                pass
            delim = suggested or ","
        rs = read_csv(data, delim)
        return {"sheets": [], "sheet": "", "rows": rs, "suggested_delimiter": suggested}
    check(fmt == "xlsx" and data.startswith(b"PK\x03\x04"), "content_mismatch")
    numeric = {}
    names, selected, rs = read_xlsx(data, opts.get("sheet"), numeric)
    return {"sheets": names, "sheet": selected, "rows": rs, "numeric": numeric}


def restrict():
    """Linux seccomp allowlist, no_new_privs, no open/socket/exec/clone; finite CPU/AS/FD."""
    import ctypes as C
    import errno
    import resource
    import sys

    if not sys.platform.startswith("linux"):
        raise Reject("parser_isolation_unavailable")
    for kind, limit in (
        (resource.RLIMIT_CPU, 12),
        (resource.RLIMIT_AS, 384 * MIB),
        (resource.RLIMIT_FSIZE, 0),
        (resource.RLIMIT_NOFILE, 16),
        (resource.RLIMIT_CORE, 0),
    ):
        resource.setrlimit(kind, (limit, limit))
    libc = C.CDLL(None)
    check(libc.prctl(38, 1, 0, 0, 0) == 0, "parser_isolation_unavailable")
    sc = C.CDLL("libseccomp.so.2")
    sc.seccomp_init.argtypes = [C.c_uint]
    sc.seccomp_init.restype = C.c_void_p
    sc.seccomp_rule_add.argtypes = [C.c_void_p, C.c_uint, C.c_int, C.c_uint]
    sc.seccomp_syscall_resolve_name.argtypes = [C.c_char_p]
    sc.seccomp_load.argtypes = [C.c_void_p]
    sc.seccomp_release.argtypes = [C.c_void_p]
    ctx = sc.seccomp_init(0x00050000 | errno.EPERM)
    check(ctx, "parser_isolation_unavailable")
    for (
        name
    ) in "read write close fstat newfstatat lseek ioctl brk mmap munmap mremap madvise futex getpid gettid clock_gettime gettimeofday rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack exit exit_group".split():
        n = sc.seccomp_syscall_resolve_name(name.encode())
        if n >= 0:
            check(
                sc.seccomp_rule_add(ctx, 0x7FFF0000, n, 0) == 0,
                "parser_isolation_unavailable",
            )
    check(sc.seccomp_load(ctx) == 0, "parser_isolation_unavailable")
    sc.seccomp_release(ctx)


if __name__ == "__main__":
    import sys

    try:
        # Only these stdin/stdout pipes and read-only parser code are inherited.
        options = json.loads(sys.stdin.buffer.readline(4097))
        restrict()
        result = parse(sys.stdin.buffer.read(FILE + 1), options["format"], options)
        sys.stdout.write(json.dumps(result, ensure_ascii=False, separators=(",", ":")))
    except Exception as exc:
        sys.stdout.write(
            json.dumps(
                {
                    "error": (
                        str(exc)
                        if isinstance(exc, Reject)
                        else "invalid_or_unavailable_parser"
                    )
                }
            )
        )

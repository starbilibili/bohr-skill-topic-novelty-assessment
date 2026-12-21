"""Local parsers and shared I/O. All positions refer to the input, never a renamed copy."""

import base64
import copy
import csv
import hashlib
import io
import json
import math
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
import unicodedata
import xml.etree.ElementTree as ET
import zipfile
import zlib
from html.parser import HTMLParser
from pathlib import Path

VERSION = "2.0"
ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from harness_core import (
    AccumulatedValidationError,
    BRIEF_MAX_TOKENS,
    ErrorAccumulator,
    HARD_MAX_CHARS,
    compile_final_reply_brief,
    estimate_tokens,
    md_bullets,
    md_table,
    paginate_items,
    prune_closed,
    separate,
    status_of,
    with_status,
)
from harness_core.bounded_io import decode_cursor, truncate_text_bounded
from harness_core import common_schema as _cs

tokens = estimate_tokens


def digest(data):
    return hashlib.sha256(data).hexdigest()


def hashfile(path):
    h = hashlib.sha256()
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(1048576), b""):
            h.update(chunk)
    return h.hexdigest()


def uid(*values):
    return digest(json.dumps(values, ensure_ascii=False, sort_keys=True).encode())[:20]


def dump(obj):
    return json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"


def load(path):
    return json.loads(Path(path).read_text("utf-8-sig"))


def ensure_dir(path):
    path = Path(path)
    if path.exists():
        return
    ensure_dir(path.parent)
    path.mkdir(exist_ok=True)
    try:
        os.chmod(path, 0o755)
    except OSError:
        pass


def write(path, value):
    path = Path(path)
    ensure_dir(path.parent)
    data = (
        value
        if isinstance(value, bytes)
        else (value if isinstance(value, str) else dump(value)).encode("utf8")
    )
    with tempfile.NamedTemporaryFile(dir=path.parent, suffix=".tmp", delete=False) as f:
        f.write(data)
    try:
        os.chmod(f.name, 0o644)
    except OSError:
        pass
    os.replace(f.name, path)


def yaml(text):
    """Indentation maps/sequences, scalar values and JSON flow syntax. No evaluation."""
    try:
        return json.loads(text)
    except ValueError:
        pass
    rows = []
    for line in text.splitlines():
        s = line.strip()
        if not s or s.startswith("#") or s in ("---", "..."):
            continue
        n = len(line) - len(line.lstrip())
        if s.startswith("- ") and re.match(r'[^{}"\[\]]+:(?: |$)', s[2:]):
            rows.append((n, "-"))
            n, s = n + 2, s[2:]
        rows.append((n, s))

    def scalar(s):
        try:
            return json.loads(s)
        except ValueError:
            if s.startswith("[") and s.endswith("]"):
                return [scalar(a.strip()) for a in s[1:-1].split(",") if a.strip()]
            return s.strip("'")

    def sequence(i):
        return rows[i][1] == "-" or rows[i][1].startswith("- ")

    def block(i, depth, indentless=False):
        seq = sequence(i)
        out = [] if seq else {}
        while i < len(rows) and rows[i][0] == depth:
            if indentless and not sequence(i):
                break
            s = rows[i][1]
            i += 1
            if seq:
                if not s.startswith("-"):
                    raise ValueError("mixed YAML block")
                value = s[1:].strip()
            else:
                match = re.match(r"""("[^"]*"|'[^']*'|[^:]+)(:)(.*)""", s)
                key, sep, value = match.groups() if match else ("", "", "")
                if not sep:
                    raise ValueError("unsupported YAML")
                key, value = key.strip(" \"'"), value.strip()
            if not value and not seq and i < len(rows) and rows[i][0] == depth and sequence(i):
                value, i = block(i, depth, True)
            elif not value and i < len(rows) and rows[i][0] > depth:
                value, i = block(i, rows[i][0])
            else:
                value = scalar(value)
            if seq:
                out.append(value)
            else:
                out[key] = value
        return out, i

    if not rows:
        return {}
    result, end = block(0, rows[0][0])
    if end != len(rows):
        raise ValueError("YAML indentation")
    return result


def identifiers(text, meta):
    front = re.split(
        r"(?im)(?:^|\f)\s*(?:\d+\.?\s*)?(?:[# ]*(?:references\b|参考文献|bibliography\b|works cited))", text
    )[0]
    for field, pattern in [
        ("doi", r"\b(10\.\d{4,9}/[-._;()/:A-Z0-9]+)"),
        ("arxiv", r"\barxiv\s*:?\s*(\d{4}\.\d{4,5}(?:v\d+)?|[a-z.-]+/\d{7}(?:v\d+)?)"),
    ]:
        hit = re.search(pattern, front, re.I)
        if hit and not meta.get(field):
            meta[field] = hit[1].rstrip(".,;)")


def local(tag):
    return tag.split("}")[-1]


def xmlmeta(root):
    meta = {}
    for el in root.iter():
        key = local(el.tag).lower()
        key = {
            "creator": "author",
            "creators": "author",
            "date": "date",
            "creationdate": "created",
            "publicationyear": "year",
            "identifier": "identifier",
            "subject": "subject",
        }.get(key, key)
        if key in (
            "title",
            "author",
            "year",
            "doi",
            "created",
            "date",
            "subject",
            "identifier",
            "keywords",
            "publisher",
        ):
            value = " ".join(" ".join(el.itertext()).split())
            if value:
                meta.setdefault(key, value)
    identifiers(meta.get("identifier") or "", meta)
    return meta


def pdfstr(b):
    if not isinstance(b, bytes):
        return str(b or "")
    if b.startswith((b"\xfe\xff", b"\xff\xfe")):
        return b.decode("utf-16", "replace")
    try:
        return b.decode()
    except UnicodeError:
        return b.decode("cp1252", "replace")


LEX = re.compile(rb"%[^\r\n]*|<<|>>|<[a-fA-F0-9\s]*>|\[|\]|\(|/?[^\s<>\[\]()%/]+")
REF = re.compile(rb"(\d+)\s+\d+\s+R\b")


def pdf_tokens(data):
    i = 0
    while True:
        m = LEX.search(data, i)
        if not m:
            return
        t, i = m[0], m.end()
        if t.startswith(b"%"):
            continue
        if t == b"(":
            depth, buf = 1, bytearray()
            while i < len(data) and depth:
                c = data[i : i + 1]
                i += 1
                if c == b"\\":
                    octal = re.match(rb"[0-7]{1,3}", data[i : i + 3])
                    if octal:
                        buf.append(int(octal[0], 8) % 256)
                        i += len(octal[0])
                        continue
                    c = data[i : i + 1]
                    i += 1
                    if c in (b"\r", b"\n"):
                        i += int(c == b"\r" and data[i : i + 1] == b"\n")
                        continue
                    c = {b"n": b"\n", b"r": b"\r", b"t": b"\t", b"b": b"\b", b"f": b"\f"}.get(c, c)
                else:
                    depth += (c == b"(") - (c == b")")
                if depth:
                    buf.extend(c)
            yield bytes(buf)
        elif t.startswith(b"<") and t != b"<<":
            h = b"".join(t[1:-1].split())
            yield bytes.fromhex((h + b"0" * (len(h) % 2)).decode())
        elif re.fullmatch(rb"[+-]?(?:\d+\.?\d*|\.\d+)", t):
            ref = REF.match(data, m.start())
            if ref:
                yield (int(t),)
                i = ref.end()
            else:
                yield float(t) if b"." in t else int(t)
        else:
            yield t.decode("latin1")


def values(stream):
    for t in stream:
        if t in ("]", ">>"):
            return
        if t in ("[", "<<"):
            a = list(values(stream))
            yield a if t == "[" else dict(zip(a[::2], a[1::2]))
        else:
            yield t


def pdf_lines(stream, maps):
    x = y = ox = oy = leading = 0
    sx = sy = 1
    size, font, stack, spans = 12, "", [], []
    ctm = (1, 0, 0, 1, 0, 0)
    saved = []

    def point(x, y):
        a, b, c, d, e, f = ctm
        return a * x + c * y + e, b * x + d * y + f

    for op in values(pdf_tokens(stream)):
        if not isinstance(op, str) or op.startswith("/"):
            stack.append(op)
            continue
        args, stack = stack, []
        if op == "q":
            saved.append(ctm)
        elif op == "Q" and saved:
            ctm = saved.pop()
        elif op == "cm" and len(args) >= 6:
            a, b, c, d, e, f = args[-6:]
            A, B, C, D, _, _ = ctm
            ctm = (a * A + b * C, a * B + b * D, c * A + d * C, c * B + d * D, *point(e, f))
        elif op == "BT":
            x = y = ox = oy = 0
            sx = sy = 1
        elif op == "Tf":
            font, size = args[-2:]
        elif op == "Tm":
            sx, sy = args[-6], args[-3]
            x, y = ox, oy = args[-2:]
        elif op in ("Td", "TD"):
            if op == "TD":
                leading = -args[-1]
            x = ox = ox + sx * args[-2]
            y = oy = oy + sy * args[-1]
        elif op == "TL":
            leading = args[-1]
        elif op in ("T*", "'", '"', "Tj", "TJ"):
            if op in ("T*", "'", '"'):
                x = ox
                y = oy = oy - sy * leading
            if op == "T*":
                continue
            cmap = maps.get(font, {})

            def decode(raw):
                if not cmap:
                    return pdfstr(raw)
                n = len(next(iter(cmap)))
                return "".join(cmap.get(raw[i : i + n], "�") for i in range(0, len(raw), n))

            s = "".join(
                decode(v) if isinstance(v, bytes) else (" " if v < -120 else "")
                for v in (args[-1] if op == "TJ" else [args[-1]])
            )
            width = sx * size * sum(1 if ord(c) > 255 else 0.5 for c in s)
            X, Y = point(x, y)
            if s.strip():
                spans.append((X, Y, s, abs(point(x + width, y)[0] - X), abs(sy * size * ctm[3])))
            x += width
    return spans


def ordered(spans, width):
    rows = sorted(spans, key=lambda s: (-round(s[1], 1), s[0]))
    left = [s for s in rows if s[0] < width * 0.45 and s[0] + s[3] <= width * 0.54]
    right = [s for s in rows if s[0] >= width * 0.48]
    if min(len(left), len(right)) >= 2 and max(min(s[1] for s in col) for col in (left, right)) <= min(
        max(s[1] for s in col) for col in (left, right)
    ):
        top = max(s[1] for s in right)
        return (
            [s for s in rows if s[1] > top]
            + [s for s in left if s[1] <= top]
            + [s for s in right]
            + [s for s in rows if s not in left + right and s[1] <= top]
        ), True
    return rows, False


def cmap_for(data):
    out = {}
    for kind, block in re.findall(rb"beginbf(char|range)(.*?)endbf\1", data, re.S):
        entries = values(pdf_tokens(block))
        for first in entries:
            last = first if kind == b"char" else next(entries)
            dest = next(entries)
            start = int.from_bytes(first, "big")
            count = min(65536, int.from_bytes(last, "big") - start + 1)
            for j in range(count):
                key = (start + j).to_bytes(len(first), "big")
                if isinstance(dest, list):
                    value = dest[j]
                else:
                    value = (int.from_bytes(dest, "big") + j).to_bytes(len(dest), "big")
                out[key] = value.decode("utf-16-be", "replace")
    return out


def parse_pdf(data, path, stdlib):
    if b"%PDF-" not in data[:1024] or b"%%EOF" not in data[-2048:]:
        raise ValueError("truncated_pdf")
    objects, streams, issues = {}, {}, []

    def resolve(obj):
        return objects.get(obj[0]) if isinstance(obj, tuple) else obj

    def dictionary(ref):
        obj = resolve(ref)
        return obj if isinstance(obj, dict) else {}

    def numbers(ref):
        seq = resolve(ref)
        if not isinstance(seq, list):
            return []
        try:
            vals = [float(resolve(v)) for v in seq]
            return [int(v) if v.is_integer() else v for v in vals] if all(map(math.isfinite, vals)) else []
        except (TypeError, ValueError, OverflowError):
            return []

    for m in re.finditer(rb"(?s)(\d+)\s+\d+\s+obj\b(.*?)endobj", data):
        num = int(m[1])
        parts = re.split(rb"\bstream\r?\n|\bstream\r", m[2], 1)
        obj = next(values(pdf_tokens(parts[0])), None)
        objects[num] = obj
        if len(parts) > 1:
            raw = parts[1].rsplit(b"endstream", 1)[0]
            filters = obj.get("/Filter") or [] if isinstance(obj, dict) else []
            if isinstance(filters, str):
                filters = [filters]
            if isinstance(obj, dict) and obj.get("/Subtype") == "/Image":
                continue
            try:
                for filt in filters:
                    if filt in ("/ASCII85Decode", "/A85"):
                        raw = raw.strip()
                        if raw.endswith(b"~>") and not raw.startswith(b"<~"):
                            raw = b"<~" + raw
                        raw = base64.a85decode(raw, adobe=True)
                    elif filt in ("/ASCIIHexDecode", "/AHx"):
                        raw = bytes.fromhex(raw.strip().rstrip(b">").decode("ascii"))
                    elif filt in ("/FlateDecode", "/Fl"):
                        raw = zlib.decompress(raw)
                    else:
                        raise ValueError("unsupported PDF filter")
            except (ValueError, zlib.error):
                issues.append("stream_decode_error")
                continue
            streams[num] = raw
            if isinstance(obj, dict) and obj.get("/Type") == "/ObjStm":
                try:
                    first = int(obj["/First"])
                    idx = list(map(int, raw[:first].split()))
                    if not 0 < first < len(raw) or not idx or len(idx) % 2:
                        raise ValueError("invalid index")
                    for k, off in zip(idx[::2], idx[1::2]):
                        if not 0 <= off < len(raw) - first:
                            raise ValueError("invalid offset")
                        objects[k] = next(values(pdf_tokens(raw[first + off :])))
                except (KeyError, ValueError, TypeError, OverflowError, StopIteration, RecursionError):
                    issues.append("invalid_object_stream")
    meta, marks, pages, columns = {}, [], [], []
    xmp = {}
    for k, d in objects.items():
        if not isinstance(d, dict):
            continue
        if d.get("/Type") == "/Metadata" and k in streams:
            try:
                xmp.update(xmlmeta(ET.fromstring(streams[k])))
            except ET.ParseError:
                issues.append("invalid_xmp")
    for i in re.findall(rb"/Info\s+(\d+)\s+\d+\s+R", data):
        d = dictionary((int(i),))
        for key in ["Title", "Author", "Subject", "Keywords", "CreationDate", "DOI", "ModDate"]:
            if d.get("/" + key):
                meta[key.lower()] = pdfstr(resolve(d["/" + key]))
    identifiers(" ".join(map(str, meta.values())), meta)
    if xmp:
        meta["xmp"] = xmp
        for k, v in xmp.items():
            meta.setdefault(k, v)
    identifiers(str(xmp), meta)
    tree, seen = [], set()

    def descend(node, inherited):
        d = resolve(node)
        if not isinstance(d, dict) or id(d) in seen:
            return
        seen.add(id(d))
        params = {**inherited, **{k: d[k] for k in ["/MediaBox", "/Resources", "/Rotate"] if k in d}}
        if d.get("/Type") == "/Page":
            tree.append({**params, **d})
        for child in resolve(d.get("/Kids")) or []:
            descend(child, params)

    for d in objects.values():
        if isinstance(d, dict) and d.get("/Type") == "/Catalog":
            descend(d.get("/Pages"), {})
    if not tree:
        tree = [d for d in objects.values() if isinstance(d, dict) and d.get("/Type") == "/Page"]
        issues.append("page_order_unverified")
    if not tree:
        raise ValueError("no_page_tree")
    has_content = False
    for p, d in enumerate(tree, 1):
        media = numbers(d.get("/MediaBox"))
        if len(media) != 4:
            media = [0, 0, 612, 792]
        contents = d.get("/Contents")
        refs = resolve(contents) if isinstance(resolve(contents), list) else [contents]
        spans, maps = [], {}
        resources = dictionary(d.get("/Resources"))
        for name, ref in dictionary(resources.get("/Font")).items():
            font = dictionary(ref)
            to = font.get("/ToUnicode")
            if isinstance(to, tuple):
                try:
                    maps[name] = cmap_for(streams[to[0]])
                except Exception:
                    issues.append("unsupported_cmap")
            elif font.get("/Subtype") == "/Type0":
                issues.append("missing_cmap")
        for ref in refs:
            if isinstance(ref, tuple):
                try:
                    has_content |= bool(streams[ref[0]].strip())
                    spans.extend(pdf_lines(streams[ref[0]], maps))
                except Exception:
                    issues.append("unsupported_page_stream")
        rows, two = ordered(spans, media[2] - media[0])
        if two:
            columns.append(p)
        pages.append("\n".join(s[2] for s in rows))
        for ref in resolve(d.get("/Annots")) or []:
            rect = numbers(dictionary(ref).get("/Rect"))
            if len(rect) == 4:
                x, y, u, v = rect
                marks.append({"rect": [min(x, u), min(y, v), max(x, u), max(y, v)]})
    backend = "stdlib"
    identifiers("\n".join(pages[:2]), meta)
    return dict(
        text="\f".join(pages),
        annotations=marks,
        metadata=meta,
        issues=sorted(set(issues)),
        two_column_pages=columns,
        backend=backend,
        empty_pages=[i for i, s in enumerate(pages, 1) if not s.strip()],
    )


def bib_entries(text):
    for m in re.finditer(r"(?im)@\s*(\w+)\s*[{(]\s*([^,\s]+)\s*,", text):
        if m[1].lower() in ("comment", "preamble", "string"):
            continue
        pos = m.end()
        row = dict(entrytype=m[1], citekey=m[2])
        while True:
            key = re.match(r"\s*,?\s*([\w:-]+)\s*=\s*", text[pos:])
            if not key:
                break
            pos += key.end()
            if pos >= len(text):
                break
            start = pos
            if text[pos] in '{"':
                opener = text[pos]
                pos += 1
                depth = 1
                while depth and pos < len(text):
                    c = text[pos]
                    if c == "\\":
                        pos += 1
                    elif opener == '"':
                        depth -= c == '"'
                    else:
                        depth += (c == "{") - (c == "}")
                    pos += 1
                if depth:
                    next_at = re.search(r"\n\s*@\w+\s*[{(]", text[start + 1 :])
                    end_pos = (start + 1 + next_at.start()) if next_at else len(text)
                    value = text[start + 1 : end_pos].strip()
                    row[key[1].lower()] = value
                    break
                value = text[start + 1 : pos - 1]
            else:
                while pos < len(text) and text[pos] not in ",})\n":
                    pos += 1
                value = text[start:pos].strip()
            row[key[1].lower()] = value
        yield row


def prose_lines(text):
    fence = ""
    for line in text.splitlines():
        if fence:
            if line.strip().startswith(fence) and not line.strip().rstrip(fence[0]):
                fence = ""
            yield ""
            continue
        start = re.match(r"^\s*(`{3,}|~{3,})", line)
        if start:
            fence = start[1]
        yield "" if fence else line


def ris_records(text):
    key_map = {
        "AB": "abstract",
        "TI": "title",
        "T1": "title",
        "AU": "authors",
        "A1": "authors",
        "PY": "year",
        "Y1": "year",
        "JO": "venue",
        "JF": "venue",
        "T2": "venue",
        "DO": "doi",
        "L1": "file",
        "ID": "alias",
    }
    record = {}
    last_key = ""
    for line in text.splitlines():
        match = re.match(r"([A-Z0-9]{2})\s+-\s*(.*)", line)
        if not match:
            if last_key and line.strip() and last_key != "authors" and last_key in record:
                record[last_key] = record[last_key] + " " + line.strip()
            continue
        tag, value = match.groups()
        if tag in ("TY", "ER"):
            if record:
                yield str(record.get("alias") or ""), record
            record = {}
            last_key = ""
        elif tag in key_map:
            key = key_map[tag]
            last_key = key
            if key == "authors":
                record.setdefault(key, []).append(value)
            else:
                record.setdefault(key, value)
        else:
            last_key = ""
    if record:
        yield str(record.get("alias") or ""), record


def tagged_records(text, ext):
    if ext == ".enw":
        pattern = r"^%(\S)\s+(.+)"
        mapping = {
            "X": "abstract",
            "T": "title",
            "A": "authors",
            "D": "year",
            "J": "venue",
            "R": "doi",
            "K": "keywords",
            ">": "file",
            "F": "alias",
        }
    else:
        pattern = r"^([A-Z0-9]{2,4})\s*-\s*(.+)"
        mapping = {
            "PMID": "alias",
            "AB": "abstract",
            "TI": "title",
            "AU": "authors",
            "FAU": "full_authors",
            "DP": "year",
            "JT": "venue",
            "AID": "doi",
            "LID": "doi",
            "OT": "keywords",
        }
    record = {}
    last_name = ""
    for line in [*text.splitlines(), ""]:
        match = re.match(pattern, line)
        if not line.strip() or match and match[1] in ("0", "PMID"):
            if record:
                if "full_authors" in record:
                    record["authors"] = record.pop("full_authors")
                yield str(record.get("alias") or ""), record
                record = {}
                last_name = ""
        if match and match[1] in mapping:
            name, value = mapping[match[1]], match[2]
            last_name = name
            if name in ("authors", "full_authors", "keywords"):
                record.setdefault(name, []).append(value)
            elif name != "doi" or re.search(r"10\.\d{4,9}/", value):
                record.setdefault(name, value)
        elif match:
            last_name = ""
        elif last_name and line[:1].isspace() and line.strip() and last_name in record and isinstance(record[last_name], str):
            record[last_name] = record[last_name] + " " + line.strip()


def normalize(s, join=False):
    s = unicodedata.normalize("NFKC", s).replace("\u00ad", "")
    s = re.sub("[‐‑‒–—―−]", "-", s)
    s = s.translate(str.maketrans("‘’“”", "''\"\""))
    if join:
        s = re.sub(r"(?<=\w)-[ \t]*\n\s*(?=\w)", "", s)
    return re.sub(r"\s+", " ", re.sub(r"-\s*\n\s*", "-", s)).strip()


TYPES = {
    "array": list,
    "object": dict,
    "string": str,
    "integer": int,
    "number": (float, int),
    "boolean": bool,
    "null": type(None),
}
ANNOTATIONS = {
    "type",
    "description",
    "title",
    "nullable",
    "required",
    "properties",
    "additionalProperties",
    "items",
    "enum",
    "const",
    "default",
    "examples",
    "$schema",
    "$id",
    "minItems",
    "minLength",
    "minimum",
    "maximum",
}
ANNOTATIONS.update(_cs.KEYS)
WRAPS = (
    "schema json_schema result_schema output_schema result_json response_schema result_json_schema".split()
)


def obj(v):
    return v if isinstance(v, dict) else {}


def arr(v):
    return v if isinstance(v, list) else []


def string(v):
    return v.strip() if isinstance(v, str) else ""


def unique(values):
    return list(dict.fromkeys(values))


def signature(value):
    return digest(json.dumps(value, sort_keys=True, ensure_ascii=False, default=str).encode())


def lines(rows):
    return "".join(json.dumps(x, ensure_ascii=False, default=str) + "\n" for x in rows)


def readlines(path):
    text = Path(path).read_text("utf-8-sig").strip()
    if not text:
        return []
    if text.startswith("["):
        rows = json.loads(text)
        return rows if isinstance(rows, list) else [rows]
    return [json.loads(x) for x in text.split("\n") if x.strip()]


def chunks_path(w):
    w = Path(w)
    p = w / "chunks.json"
    return p if p.is_file() else w / "chunks.jsonl"


def trace_path(w):
    w = Path(w)
    p = w / "tool_trace.json"
    return p if p.is_file() else w / "tool_trace.jsonl"


def csv_text(rows, keys):
    out = io.StringIO()
    w = csv.writer(out, lineterminator="\n")
    w.writerow(keys)
    for row in rows:
        w.writerow(
            [
                (
                    json.dumps(row[k], ensure_ascii=False)
                    if isinstance(row.get(k), (list, dict))
                    else row.get(k)
                )
                for k in keys
            ]
        )
    return out.getvalue()


class TraceLogger:
    def __init__(self, work):
        self.work = Path(work)
        ensure_dir(self.work)

    def log(self, tool, data, input_sha256, params=None, status="ok", **more):
        h = digest(data) if isinstance(data, bytes) else signature(data)
        row = dict(
            tool=tool,
            params=params or {},
            argv=sys.argv,
            output_sha256=h,
            status=status,
            sha256=h,
            input_sha256=input_sha256,
            replay_cmd=shlex.join(["python3", "-B", *sys.argv]),
            time=time.time(),
            **more,
        )
        path = self.work / "tool_trace.json"
        legacy = self.work / "tool_trace.jsonl"
        with (self.work / ".trace.lock").open("a+b") as lock:
            if os.name == "posix":
                import fcntl

                fcntl.flock(lock, fcntl.LOCK_EX)
            if path.is_file():
                history = readlines(path)
            elif legacy.is_file():
                history = readlines(legacy)
            else:
                history = []
            history.append(json.loads(json.dumps(row, ensure_ascii=False, default=str)))
            write(path, history)
        return row


def decode_text(data):
    candidates = ["utf-8-sig"]
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        candidates.append("utf-16")
    for enc in candidates + ["gb18030", "cp1252"]:
        try:
            text = data.decode(enc)
        except UnicodeError:
            continue
        notes = [] if enc == "utf-8-sig" else ["decoded_as:" + enc]
        if "\0" in text:
            notes.append("nul_bytes")
        return text, enc, notes
    return data.decode("cp1252", "replace"), "cp1252", ["undecodable_bytes"]


PDF_BACKENDS = {
    "fitz": """import fitz
doc=fitz.open(p)
if doc.needs_pass and not doc.authenticate(''): raise ValueError('locked')
pages=[x.get_text('text') for x in doc]""",
    "pdftotext": None,
    "pypdf": """from pypdf import PdfReader
doc=PdfReader(p)
if doc.is_encrypted and not doc.decrypt(''): raise ValueError('locked')
pages=[x.extract_text() or '' for x in doc.pages]""",
    "pdfminer": "from pdfminer.high_level import extract_text\npages=extract_text(p).split('\\f')",
    "pdfplumber": "import pdfplumber\npages=[x.extract_text() or '' for x in pdfplumber.open(p,password='').pages]",
}


BAD_GLYPH = re.compile(r"�|\(cid:\d+\)")
UNSAFE_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f]")
MIN_READABLE = 20


def clean(s):
    return any(c.isalnum() for c in s) and not (BAD_GLYPH.search(s) or UNSAFE_CONTROL.search(s))


def extract_pdf(path, stdlib_only=False):
    path = Path(path).resolve()
    raw = path.read_bytes()
    locked = bool(re.search(rb"/Encrypt\s+(?:\d+\s+\d+\s+R\b|<<)", raw))
    images = len(re.findall(rb"/Subtype\s*/Image\b", raw))
    issues = []
    attempts = []
    text = ""
    engine = "none"
    base = {}
    best_fallback = None

    def consider(out, name):
        nonlocal text, engine, best_fallback
        # Only external readers can decrypt a PDF with an empty user password.
        if locked and name == "stdlib":
            return False
        if clean(out):
            text, engine = out, name
            return True
        readable, lost = BAD_GLYPH.subn("", out)
        count = sum(c.isalnum() for c in readable)
        if count >= MIN_READABLE and lost * 10 < count + lost:
            score = (count, -lost)
            if best_fallback is None or score > best_fallback[0]:
                best_fallback = score, name, UNSAFE_CONTROL.sub("", out)
        return False

    if b"%%EOF" not in raw[-2048:] or b"%PDF-" not in raw[:1024]:
        issues.append("truncated_pdf")
    else:
        if not stdlib_only:
            for name, script in PDF_BACKENDS.items():
                cmd = ["pdftotext", "-enc", "UTF-8", str(path), "-"]
                if script:
                    cmd = [
                        sys.executable,
                        "-B",
                        "-c",
                        "import sys\np=sys.argv[1]\n"
                        + script
                        + "\nsys.stdout.buffer.write('\\f'.join(pages).encode())",
                        str(path),
                    ]
                attempts.append(name)
                try:
                    out = subprocess.run(cmd, capture_output=True, check=True, timeout=30).stdout.decode(
                        "utf8", errors="replace"
                    )
                    if consider(out, name):
                        break
                except (subprocess.SubprocessError, OSError):
                    pass
        try:
            base = parse_pdf(raw, path, True)
            issues.extend(base["issues"])
            if not text and not locked:
                attempts.append("stdlib")
                consider(base["text"], "stdlib")
        except Exception as exc:
            issues.append("stdlib:" + str(exc)[:120])
    status = "ok"
    if not text and best_fallback:
        _, engine, text = best_fallback
        issues.append("partial_glyph_loss")
    elif not text and (locked or "truncated_pdf" in issues or not images):
        status = "corrupt_or_encrypted"
    elif images and sum(c.isalnum() for c in text) < min(MIN_READABLE, max(8, images * 3)):
        status = "unextractable_scan_layer"
    # Stream exporters terminate pages. Page-list backends only join them.
    if engine in ("pdftotext", "pdfminer"):
        text = text.rstrip("\r\n \t")
        n = text.count("\f") + 1
        real_blank = n in (base.get("empty_pages") or []) and n == base["text"].count("\f") + 1
        if not real_blank:
            text = text.removesuffix("\f")
    pages = [(i, p.splitlines()) for i, p in enumerate(text.split("\f"), 1)] if status == "ok" else []
    meta = base.get("metadata") or {}
    identifiers("\n".join("\n".join(ls) for _, ls in pages[:2]), meta)
    if status == "ok" and any(not any(s.strip() for s in ls) for _, ls in pages):
        issues.append("empty_pdf_page")
    return dict(
        pages=pages,
        metadata=meta,
        status=status,
        extractor=engine,
        issues=issues,
        encrypted=locked,
        attempts=attempts,
        two_column_pages=base.get("two_column_pages") or [],
        annotations=base.get("annotations") or [],
    )


class Article(HTMLParser):
    def __init__(self):
        super().__init__()
        self.skip = 0
        self.items = []

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.skip += 1
        if tag in ("p", "li", "tr", "br", "h1", "h2", "h3", "div"):
            self.items.append("\n\n")
        if tag in ("td", "th"):
            self.items.append(" ")

    def handle_endtag(self, tag):
        if tag in ("script", "style"):
            self.skip = max(0, self.skip - 1)

    def handle_data(self, data):
        if not self.skip:
            self.items.append(data)


def quote_in_text(quote, text):
    if not string(quote) or not string(text):
        return False

    def form(s):
        return normalize(re.sub(r"(?<=\w)[-‐‑]\s*\n\s*(?=\w)", "\ue000", s))

    hay = form(text)
    for join in (False, True):
        parts = [p.strip() for p in re.split(r"\.{3,}", normalize(quote, join))]
        if len(parts) > 1 and any(
            len(re.findall("[A-Za-z]", p)) < 8 and len(re.findall("[\u3400-\u9fff]", p)) < 4 for p in parts
        ):
            continue
        pos = 0
        for part in parts:
            if not part:
                break
            if "\ue000" in hay or part[0].isdigit() or part[-1].isdigit():
                pattern = "\ue000?".join("[-\ue000]" if c == "-" else re.escape(c) for c in part)
                if part[0].isdigit():
                    pattern = r"(?<![\d.])" + pattern
                if part[-1].isdigit():
                    pattern = pattern + r"(?!\d|\.\d)"
                m = re.search(pattern, hay[pos:])
                if not m:
                    break
                pos += m.end()
            else:
                index = hay.find(part, pos)
                if index < 0:
                    break
                pos = index + len(part)
        else:
            return True
    return False


ANCHOR = re.compile(r"(?<![A-Za-z0-9_])[A-Za-z0-9_.-]+:p\d+:l\d+(?![A-Za-z0-9_])")


def compact(text):
    def cap(line):
        found = list(ANCHOR.finditer(line))
        if len(found) <= 12:
            return line
        rest = ANCHOR.sub("", line[found[12].start() :])
        return (
            line[: found[12].start()].rstrip(" ,|–-") + f"…(+{len(found) - 12})" + rest.strip(" ,|–-")
        )

    return "\n".join(cap(line) for line in text.split("\n"))


BODY_HEADING = re.compile(
    r"[#*\s]*(?P<number>(?:\d+(?:\.\d+)*|[IVXLCDM]+|第?[零〇一二三四五六七八九十百\d]+[章节篇]?)"
    r"(?:[.、．)）:：-]\s*|\s+|(?=[\u4e00-\u9fff])))?"
    r"(?:(?:(?P<intro>Introduction|Intro|Background|引言|绪论|前言|背景)"
    r"|(?P<methods>(?:(?:Materials?|Patients?|Subjects?)\s+(?:and|&)\s+)?Methods?|Methodology|"
    r"Methods?\s+(?:and|&)\s+Materials?|Study Design|Experimental (?:Setup|Design)|"
    r"(?:研究|实验|材料与|对象与|资料与)?方法|研究设计)"
    r"|(?P<results>Results?(?: and Discussion)?|Findings|(?:Empirical )?Evaluation|"
    r"(?:研究|实验与?|试验)?结果(?:与讨论)?)"
    r"|(?P<discussion>Discussion(?: and Conclusions?)?|Conclusions?(?: and Future Work)?|讨论|结论))"
    r"(?:\s*[:：–—-]\s*\S.{0,119})?"
    r"|(?P<appendix>Appendix|Supplementary|Supporting Information|Extended Data|Tables|Figures|附录|补充材料)"
    r"(?:\s*(?:[A-Z]\d*|\d+|Materials?|Information|Methods|Tables|Figures))?(?:\s*[:：–—-].*)?"
    r"|(?P<full>Full Text|正文))[\s*#:：]*",
    re.I,
)


ABSTRACT_LABEL = re.compile(r"^[#*\s]*(?:abstract|摘要|AB\s+-)(?:\s|[:：*]|$)", re.I)
SUMMARY_FIELD = re.compile(
    r"^[#*\s]*(?:(?P<opening>background|objectives?|背景|目的)|methods?|results?|conclusions?|"
    r"方法|结果|结论)\s*[:：]",
    re.I,
)


def _section_prose(lines, heading):
    """Allow a paragraph to wrap over several PDF lines, stopping at the next field."""
    size = 0
    for i in range(heading + 1, len(lines)):
        text = lines[i]["text"].strip()
        if (
            lines[i]["in_references"]
            or ABSTRACT_LABEL.match(text)
            or SUMMARY_FIELD.match(text)
            or BODY_HEADING.fullmatch(text)
        ):
            break
        size += len(text)
        if size >= 120:
            return True
    return False


def body_structure(lines):
    """Return evidence boundary, inferred full text and confidence to override a label."""
    sections = []
    abstract = False
    structured = False
    for i, line in enumerate(lines):
        if line["in_references"]:
            continue
        text = line["text"].strip()
        if ABSTRACT_LABEL.match(text):
            abstract = True
            structured = False
            continue
        # Background/Objectives followed by labelled fields is a structured
        # summary even when each field wraps onto many PDF lines.
        field = SUMMARY_FIELD.match(text)
        if field and ((abstract and structured) or (field["opening"] and (abstract or not sections))):
            abstract = True
            structured = True
            continue
        match = BODY_HEADING.fullmatch(text)
        if not match:
            continue
        numbered = bool(match["number"])
        kind = match.lastgroup
        if (
            abstract
            and not numbered
            and kind != "full"
            and not (kind == "intro" and match[kind].lower() in ("introduction", "引言") and not field)
        ):
            continue
        if not numbered and kind in ("intro", "methods", "results", "discussion"):
            tail = text[match.end(kind) :].strip("*# ")
            # Bare labels may have their entire abstract field on the next line.
            if abstract and tail in (":", "："):
                continue
            if tail.strip(":：") and not _section_prose(lines, i):
                continue
        if (
            numbered
            or kind == "full"
            or (kind == "intro" and match[kind].lower() not in ("background", "背景"))
        ):
            abstract = False
        sections.append((i, kind, numbered))

    # Later introductory sections supersede any subheadings inside the abstract.
    start = max((i for i, k, _ in sections if k in ("intro", "full")), default=0)
    core = [(i, k, n) for i, k, n in sections if i >= start and k in ("methods", "results", "discussion")]
    numbered = [i for i, _, n in core if n]
    if len(numbered) >= 2:
        core = [entry for entry in core if entry[0] >= numbered[0]]
    first = next((i for i, k, _ in core if k == "methods"), None)
    # An unrecognised methods section may lie between the intro and the first
    # recognised outcome heading. Include the first line after the intro in R2.
    if first is None:
        if core and any(i == start and k == "intro" for i, k, _ in sections):
            first = start + 1
        else:
            first = next((i for i, _, _ in core), next((i for i, k, _ in sections if k == "full"), None))
    if first is None:
        return next((i for i, k, _ in sections if k == "intro"), None), False, False
    second = next((i for i, k, _ in core if i > first and k in ("results", "discussion")), None)
    if second is None:
        return first, False, False

    # Count actual section content, excluding the abstract, headings and bibliography.
    headings = {i for i, _, _ in sections}
    content = [
        (i, x["text"].strip())
        for i, x in enumerate(lines)
        if i >= first and i not in headings and not x["in_references"]
    ]
    if not any(i < second for i, _ in content) or not any(i > second for i, _ in content):
        return first, False, False
    size = sum(len(text) for _, text in content)
    substantial = size >= 1600 or sum(len(text) >= 25 for _, text in content) >= 30
    numbered_body = len(numbered) >= 2
    introduction = any(k in ("intro", "full") for _, k, _ in sections) and not abstract
    inferred = substantial or numbered_body or (introduction and size >= 500)
    return first, inferred, substantial


def unwrap_contract(raw):
    def decode(x):
        if isinstance(x, str):
            try:
                return json.loads(x)
            except ValueError:
                pass
        return x

    def structured(x):
        x = decode(x)
        return isinstance(x, dict) and (
            bool(
                set(x)
                & {
                    "type",
                    "properties",
                    "fields",
                    "required",
                    "required_fields",
                    "anyOf",
                    "oneOf",
                    "$ref",
                    "$schema",
                    "allOf",
                    "$defs",
                    "definitions",
                    "enum",
                    "const",
                    "additionalProperties",
                }
            )
            or any(structured(x.get(k)) for k in WRAPS)
        )

    def unwrap(x):
        if not isinstance(x, dict) or "properties" in x:
            return x
        for k in WRAPS:
            if structured(x.get(k)):
                inner = unwrap(decode(x[k]))
                if not isinstance(inner, dict):
                    return inner
                outer = {
                    j: x[j]
                    for j in ("required", "additionalProperties", "$defs", "definitions")
                    if j in x
                }
                merged = {**outer, **inner}
                for j in ("$defs", "definitions"):
                    if j in outer and j in inner:
                        merged[j] = {**obj(outer[j]), **obj(inner[j])}
                if "required" in outer and "required" in inner:
                    merged["required"] = unique(arr(outer["required"]) + arr(inner["required"]))
                if "additionalProperties" in outer and "additionalProperties" in inner:
                    merged["additionalProperties"] = (
                        False
                        if outer["additionalProperties"] is False or inner["additionalProperties"] is False
                        else inner["additionalProperties"]
                    )
                return merged
        return x

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except ValueError:
            raw = {"text_spec": raw}
    return unwrap(raw)


def discover_output_contract(case_obj, notes=None):
    notes = [] if notes is None else notes
    raw = unwrap_contract(obj(case_obj).get("output_contract"))
    if isinstance(raw, bool):
        return raw
    if not raw or obj(raw).get("text_spec") or isinstance(raw, str):
        notes.append("text_spec: " + str(raw) if raw else "fallback contract")
        return load(ROOT / "schemas/result_fallback.schema.json")
    if isinstance(raw, list):
        raw = {"fields": raw}
    raw = obj(raw).copy()
    if raw.get("required_fields"):
        raw.setdefault(
            "required",
            [
                k if isinstance(k, str) else obj(k).get("name") or obj(k).get("key")
                for k in raw["required_fields"]
            ],
        )
    fields = raw.pop("fields", None) or raw.pop("required_fields", None)
    if isinstance(fields, list):
        fields = {
            v if isinstance(v, str) else string(obj(v).get("name") or obj(v).get("key")): obj(v)
            for v in fields
        }
        fields.pop("", None)
    if isinstance(fields, dict):
        raw["properties"] = fields
    if not set(raw) & ANNOTATIONS:
        raw["properties"] = {k: raw.pop(k) for k in list(raw) if k not in ANNOTATIONS}

    def shape(v):
        if isinstance(v, str) and v in TYPES:
            return {"type": v}
        if isinstance(v, bool):
            return v
        if not isinstance(v, dict):
            notes.append("descriptive field: " + str(v))
            return {}
        out = v.copy()
        for k in v.keys() - ANNOTATIONS:
            notes.append("unverified annotation: " + k)
        for k in ("properties", "$defs", "definitions"):
            if k in v:
                out[k] = {name: shape(val) for name, val in obj(v[k]).items()}
        if "items" in v:
            out["items"] = shape(v["items"])
        for k in ("anyOf", "oneOf", "allOf", "prefixItems"):
            if k in v:
                out[k] = list(map(shape, arr(v[k])))
        for k in ("additionalProperties", "unevaluatedProperties", "unevaluatedItems", "not", "if", "then", "else", "contains", "propertyNames"):
            if k in v and isinstance(v[k], (dict, bool, str)):
                out[k] = shape(v[k])
        for k in ("patternProperties", "dependentSchemas"):
            if k in v:
                out[k] = {name: shape(val) for name, val in obj(v[k]).items()}
        return out

    return shape(raw)


def resolve_spec(s, root):
    seen = set()
    while isinstance(s, dict) and "$ref" in s:
        ref = s["$ref"]
        dest = root
        if not string(ref).startswith("#/") or ref in seen:
            raise ValueError("unsupported reference " + str(ref))
        seen.add(ref)
        for key in ref[2:].split("/"):
            key = key.replace("~1", "/").replace("~0", "~")
            dest = dest[int(key)] if isinstance(dest, list) else dest[key]
        if not isinstance(dest, dict):
            return dest
        siblings = {k: v for k, v in s.items() if k != "$ref"}
        if "required" in dest and "required" in siblings:
            siblings["required"] = unique(arr(dest["required"]) + arr(siblings["required"]))
        s = {**dest, **siblings}
    return s


def validate_against_contract(value, contract, notes=None):
    notes_sink = [] if notes is None else notes
    try:
        details = _cs.validate_against_contract(value, contract, notes_sink, return_details=True)
    except (ValueError, KeyError, IndexError, TypeError, re.error, RecursionError) as exc:
        return ["contract: " + str(exc)]
    out = []
    for item in details:
        msg = item["message"]
        if item.get("code") == "SCHEMA_BOUNDS":
            hint = item.get("fix_hint", "")
            if "[None, " in hint:
                msg += " maxItems/maxLength/maximum"
            else:
                msg += " minItems/minLength/minimum"
        out.append(msg)
    return out


def merge_specs(base, extra):
    out = dict(base)
    for k, v in extra.items():
        if k == "properties":
            out[k] = {**obj(out.get(k)), **obj(v)}
        elif k == "required":
            out[k] = unique(arr(out.get(k)) + arr(v))
        elif k in ("additionalProperties", "unevaluatedProperties"):
            out[k] = False if out.get(k) is False or v is False else v
        else:
            out[k] = v
    return out


def flatten_schema(spec, root, active=frozenset()):
    if not isinstance(spec, dict):
        return spec
    ref = spec.get("$ref")
    if isinstance(ref, str) and ref in active:
        return {k: v for k, v in spec.items() if k not in ("allOf", "anyOf", "oneOf", "$ref")}
    try:
        resolved = resolve_spec(spec, root)
    except (ValueError, KeyError, IndexError, TypeError):
        resolved = spec
    if not isinstance(resolved, dict):
        return resolved
    nxt = active | {ref} if isinstance(ref, str) else active
    out = dict(resolved)
    for kind in ("allOf", "anyOf", "oneOf"):
        if kind not in resolved:
            continue
        subs = [flatten_schema(sub, root, nxt) for sub in arr(resolved[kind])]
        if kind != "allOf":
            out[kind] = subs
            continue
        out.pop(kind, None)
        for sub in subs:
            if isinstance(sub, dict):
                out = merge_specs(out, sub)
            elif sub is False:
                out["allOf"] = [False]
    return out


def properties(contract):
    out = {}
    seen = set()

    def collect(node):
        if not isinstance(node, dict) or id(node) in seen:
            return
        seen.add(id(node))
        try:
            for group in _cs.schema_choices(node, contract):
                for s in group:
                    out.update(obj(s.get("properties")))
                    for key in ("if", "then", "else"):
                        if isinstance(s.get(key), dict):
                            collect(s[key])
                    for dsub in obj(s.get("dependentSchemas")).values():
                        if isinstance(dsub, dict):
                            collect(dsub)
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            try:
                out.update(obj(obj(flatten_schema(node, contract)).get("properties")))
            except (ValueError, KeyError, IndexError, TypeError, RecursionError):
                pass

    collect(contract)
    return out


def closed(contract):
    try:
        return any(
            s.get("additionalProperties") is False or s.get("unevaluatedProperties") is False
            for group in _cs.schema_choices(contract, contract)
            for s in group
        )
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        try:
            flat = obj(flatten_schema(contract, contract))
            return flat.get("additionalProperties") is False or flat.get("unevaluatedProperties") is False
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            return False


def field(contract, k):
    try:
        specs = list(_cs.property_specs(contract, k))
        if specs:
            merged = {}
            for sp in specs:
                sp = flatten_schema(sp, contract) if isinstance(sp, dict) else sp
                if isinstance(sp, dict):
                    merged = merge_specs(merged, sp)
            if merged:
                return merged
        return obj(flatten_schema(properties(contract).get(k), contract))
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        return {}


def set_status_alias(out, contract, partial=False):
    state = None
    try:
        state = status_of(contract, not partial)
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        state = None
    if state is not None:
        out["status"] = state
        return
    if closed(contract) and "status" not in properties(contract):
        out.pop("status", None)
        return
    spec = field(contract, "status")
    choices = arr(spec.get("enum")) or ([spec["const"]] if "const" in spec else [])
    for sub in arr(spec.get("anyOf")) + arr(spec.get("oneOf")):
        choices = choices + arr(obj(sub).get("enum")) + ([sub["const"]] if "const" in obj(sub) else [])
    aliases = (
        (
            "partial",
            "incomplete",
            "degraded",
            "warning",
            "needs_review",
            "pending",
            "blocked",
            "failed",
            "error",
        )
        if partial
        else ("complete", "completed", "ok", "success", "done")
    )
    for a in aliases:
        for v in choices:
            if string(v).lower() == a:
                out["status"] = v
                return
    out["status"] = aliases[0]


def nullable_spec(spec):
    spec = obj(spec)
    return bool(
        spec.get("nullable")
        or spec.get("type") == "null"
        or "null" in arr(spec.get("type"))
        or any(
            obj(x).get("type") == "null" or obj(x).get("nullable")
            for x in arr(spec.get("anyOf")) + arr(spec.get("oneOf"))
        )
    )


def coerce_value(value, spec, root):
    spec = flatten_schema(spec, root) if isinstance(spec, dict) else spec
    if not isinstance(spec, dict):
        return value
    if isinstance(value, dict) and (
        spec.get("additionalProperties") is False or arr(spec.get("required"))
    ):
        props = obj(spec.get("properties"))
        out = {
            k: coerce_value(v, props.get(k, True), root)
            for k, v in value.items()
            if k in props or spec.get("additionalProperties") is not False
        }
        for k in arr(spec.get("required")):
            if k not in out and nullable_spec(flatten_schema(props.get(k), root)):
                out[k] = None
        return out
    if isinstance(value, list) and "items" in spec:
        return [coerce_value(v, spec["items"], root) for v in value]
    return value


def project_to_contract(contract, base, extra, overrides, notes):
    data = {**base, **obj(extra)}

    def project(v):
        if isinstance(v, str) and v.startswith("$."):
            x = data
            for key in v[2:].split("."):
                if isinstance(x, list) and key.isdigit() and int(key) < len(x):
                    x = x[int(key)]
                elif key in obj(x):
                    x = x[key]
                else:
                    notes.append("missing projection " + v)
                    return None
            return copy.deepcopy(x)
        if isinstance(v, list):
            return [project(x) for x in v]
        if isinstance(v, dict):
            return {k: project(x) for k, x in v.items()}
        return v

    out = copy.deepcopy(base) if not closed(contract) else {}
    for k in properties(contract):
        if k in data and data[k] is not None:
            out[k] = copy.deepcopy(data[k])
    if "summary" in out:
        spec = field(contract, "summary")
        types = [spec.get("type")] + [
            obj(t).get("type") for t in arr(spec.get("anyOf")) + arr(spec.get("oneOf"))
        ]
        types = [k for t in types for k in (t if isinstance(t, list) else [t])]
        if "string" in types and not isinstance(out["summary"], str):
            out["summary"] = json.dumps(out["summary"], ensure_ascii=False)
        elif "array" in types and not isinstance(out["summary"], list):
            item = obj(spec.get("items")).get("type")
            out["summary"] = [
                json.dumps(out["summary"], ensure_ascii=False) if item == "string" else out["summary"]
            ]
        elif "object" in types and not isinstance(out["summary"], dict):
            out["summary"] = {"text": out["summary"]}
    try:
        required = arr(obj(flatten_schema(contract, contract)).get("required"))
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        # Preserve the partial result. Contract validation reports the bad reference.
        required = arr(contract.get("required"))
    for key in required:
        spec = field(contract, key)
        if key not in out and (
            spec.get("nullable")
            or spec.get("type") == "null"
            or "null" in arr(spec.get("type"))
            or any(obj(x).get("type") == "null" for x in arr(spec.get("anyOf")) + arr(spec.get("oneOf")))
        ):
            out[key] = None
    for k, v in project(obj(overrides)).items():
        if v is not None or k in required:
            out[k] = v
    for k in list(out):
        if k in properties(contract):
            out[k] = coerce_value(out[k], field(contract, k), contract)
    set_status_alias(out, contract)
    try:
        out = prune_closed(out, contract, contract)
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        pass
    return out


import argparse

TAX = load(ROOT / "config/assessment_taxonomy.yaml")
RULE = load(ROOT / "config/retrieval_and_audit_rules.yaml")
DIMS = TAX["comparison"]
STAGES = [
    "topic_digest",
    "topic_protocol",
    "prior_work_auditor",
    "novelty_and_feasibility_auditor",
    "contract_compiler",
]


def leaves_references(title, line):
    if len(title) > 80 or re.search(
        r"[.。!?]$|https?://|www\.|doi|10\.\d{4,9}/|(?:19|20)\d{2}|\b(?:press|publisher\w*|springer|elsevier|wiley|proceedings|journal|vol|pp?|pages?|eds?|et al|review)\b|出版社|综述|第.+页|\d+\s*[-–—]\s*\d+",
        title,
        re.I,
    ):
        return False
    return bool(
        re.match(
            r"^(?:#|\d|[IVXLCDM]+[. ]|第|Appendix|Supplementary|Supporting Information|Extended Data|附录|补充材料)",
            line.strip(),
            re.I,
        )
    )


def segments(sid, text):
    refs = False
    for p, page in enumerate(text.split("\f"), 1):
        for i, line in enumerate(page.split("\n"), 1):
            t = line.strip()
            if not t:
                continue
            if re.fullmatch(
                r"[#*\s\d.IVX-]*(?:references(?:\s+and\s+notes)?|bibliography|works cited|literature cited|参考文献(?:与注释)?|引用文献)[#*\s:：]*",
                t,
                re.I,
            ):
                refs = True
            elif refs and BODY_HEADING.fullmatch(t) and leaves_references(t, line):
                refs = False
            yield dict(anchor=f"{sid}:p{p}:l{i}", text=line, in_references=refs)


def compact_anchors(anchors, max_n=12):
    return ", ".join(anchors[:max_n]) + (f"…(+{len(anchors)-max_n})" if len(anchors) > max_n else "")


def docs(d, key):
    return [obj(x) for x in arr(obj(d).get(key))]


def strings(d, key):
    return [string(x) for x in arr(obj(d).get(key))]


def overclaim(v):
    if isinstance(v, dict):
        return any(overclaim(x) for k, x in v.items() if not k.endswith("quote"))
    if isinstance(v, list):
        return any(map(overclaim, v))
    text = string(v)
    start = 0
    for m in re.finditer(RULE["absolute"], text, re.I):
        if not re.search(RULE["negation"], text[start : m.start()], re.I):
            return True
        start = m.end()
    return False


class Check:
    def __init__(self, w, name, data):
        self.name = name
        self.acc = ErrorAccumulator(name)
        try:
            details = _cs.validate_against_contract(
                data, load(ROOT / "schemas" / f"{name}.schema.json"), [], return_details=True
            )
        except (ValueError, KeyError, IndexError, TypeError, re.error, RecursionError) as exc:
            details = [dict(code="CONTRACT_ERROR", path="$", message="contract: " + str(exc), fix_hint="按 schema 修复字段。")]
        self.errors = []
        for item in details:
            msg = item["message"]
            if item.get("code") == "SCHEMA_BOUNDS":
                msg += " maxItems/maxLength/maximum" if "[None, " in item.get("fix_hint", "") else " minItems/minLength/minimum"
            self.errors.append(msg)
            self.acc.add(item.get("code", "SCHEMA_ERROR"), msg, path=item.get("path", "$"), fix_hint=item.get("fix_hint", ""))
        self.d = load(w / "topic_digest.json")
        self.rows = readlines(chunks_path(w))
        self.index = {r["anchor"]: i for i, r in enumerate(self.rows)}
        self.records = {r["record_id"]: r for r in self.d["records"]}
        self.verified = []

    def need(self, ok, msg, *, code="VALIDATION_ERROR", path="$", fix_hint=""):
        if not ok:
            self.errors.append(msg)
            self.acc.add(code, msg, path=path, fix_hint=fix_hint or f"修复 {msg} 后重跑 {self.name}。")

    def ids(self, rows, key):
        vals = [string(r.get(key)) for r in rows]
        self.need(
            len(set(vals)) == len(vals) and "" not in vals,
            "invalid or duplicate " + key,
            code="DUPLICATE_OR_EMPTY_ID",
            path=f"$.{key}",
            fix_hint=f"确保每条记录的 {key} 非空且唯一。",
        )
        return set(vals)

    def cite(self, c, rid="", prefix="", role=""):
        a = string(c.get(prefix + "anchor"))
        end = string(c.get(prefix + "end_anchor")) or a
        start = self.index.get(a)
        stop = self.index.get(end)
        if start is None or stop is None or stop < start:
            self.need(
                False,
                "bad anchor " + a + ".." + end,
                code="BAD_ANCHOR",
                path="$",
                fix_hint="锚点须来自 chunks.json 的有效行编号，且 end_anchor >= anchor。",
            )
            return ""
        rows = self.rows[start : stop + 1]
        r = rows[0]
        if any(x["in_references"] for x in rows):
            self.need(
                False,
                "unverified " + prefix + a + " in_references",
                code="UNVERIFIED_QUOTE",
                path="$",
                fix_hint="禁止引用参考文献区（in_references=true），须改用正文非参考区行锚点。",
            )
            return ""
        if not all(x["record_id"] == r["record_id"] for x in rows):
            self.need(
                False,
                "unverified " + prefix + a + " cross_record",
                code="UNVERIFIED_QUOTE",
                path="$",
                fix_hint="anchor..end_anchor 须属于同一条记录。",
            )
            return ""
        if r["source_role"] == "input_fixture" or (role and role != r["source_role"]):
            self.need(
                False,
                f"unverified {prefix}{a} source_role={r['source_role']}",
                code="UNVERIFIED_QUOTE",
                path="$",
                fix_hint=f"锚点记录角色不匹配（got {r['source_role']}, need {role or 'non-fixture'}）。",
            )
            return ""
        if rid and rid != r["record_id"]:
            self.need(
                False,
                f"unverified {prefix}{a} record_id={r['record_id']}!={rid}",
                code="UNVERIFIED_QUOTE",
                path="$",
                fix_hint=f"锚点 {a} 属于 {r['record_id']}，应引用 {rid} 的锚点。",
            )
            return ""
        if prefix + "source_id" in c and c[prefix + "source_id"] != r["source_id"]:
            self.need(
                False,
                f"source_id mismatch {prefix}{a}: got {c.get(prefix + 'source_id')!r}, expected {r['source_id']!r}",
                code="SOURCE_ID_MISMATCH",
                path="$",
                fix_hint=f"{prefix}source_id 须填 {r['source_id']!r}（source_id，勿填 record_id={r['record_id']!r}）。",
            )
            return ""
        quote = string(c.get(prefix + "quote"))
        if not quote_in_text(quote, "\n".join(x["text"] for x in rows)):
            self.need(
                False,
                "unverified " + prefix + a + " " + quote[:60],
                code="UNVERIFIED_QUOTE",
                path="$",
                fix_hint="quote 须逐字出自对应记录的非参考区正文锚点区间。",
            )
            return ""
        self.verified.extend([a, end])
        return r["record_id"]


def cli(main, flags):
    p = argparse.ArgumentParser()
    p.add_argument("--work", type=Path, required=True)
    for k in flags.split():
        p.add_argument("--" + k, type=Path, required=True)
    return p


def run(main, p):
    args = p.parse_args()
    try:
        result = main(args)
    except Exception as e:
        print(type(e).__name__, str(e)[:800], file=sys.stderr)
        return 2
    return result or 0


def stage(w, tool, payload, out, name, path, summary=False, max_chars=3200, offset=0, limit=20):
    errors = out["blocking_issues"]
    err_path = w / (name + "_errors.json")
    if not errors:
        write(w / (name + ".input.json"), payload)
        write(w / (name + ".origin.json"), dict(path=str(Path(path).resolve()), sha256=signature(payload)))
        err_path.unlink(missing_ok=True)
    else:
        details = out.get("error_details") or [
            dict(code="STAGE_BLOCKED", path="$", message=str(e), fix_hint=f"修复 {e} 后重跑 {tool}。", severity="error")
            for e in errors
        ]
        hints = unique([d.get("fix_hint", "") for d in details if d.get("fix_hint")])
        write(err_path, dict(stage=tool, error_count=len(details), blocking_issues=errors, error_details=details, fix_hints=hints))
        out = dict(out, error_details=details, fix_hints=hints)
    write(w / (name + ".json" if not errors else name + ".rejected.json"), out)
    TraceLogger(w).log(tool, out, signature(payload), status="blocked" if errors else "ok")
    if errors:
        view = dict(
            status="blocked",
            blocking_count=len(errors),
            blocking_issues=errors[offset : offset + limit],
            fix_hints=out.get("fix_hints", [])[:5],
        )
    else:
        view = dict(accepted=name, criteria_sha256=out.get("criteria_sha256"))
        if summary:
            view.update({k: out[k] for k in ("criteria_version", "funnel", "kappa") if k in out})
    full = str(w / (name + ".json" if not errors else name + ".rejected.json"))
    print(bounded_json(view, max_chars=min(max_chars, HARD_MAX_CHARS) if max_chars > 0 else HARD_MAX_CHARS, trim_list_keys=("blocking_issues",), full_path_hint=full))
    return 2 if errors else 0


def _schema_required_keys(schema):
    try:
        return set(arr(obj(flatten_schema(schema, schema)).get("required")))
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        return set(arr(obj(schema).get("required")))


def downgrade(result, errors, schema):
    def build(errs, note_cap=0):
        out = copy.deepcopy(result)
        set_status_alias(out, schema, True)
        note = "blocking_issues " + " | ".join(errs)
        if note_cap > 0 and len(note) > note_cap:
            note = note[: max(16, note_cap - 1)].rstrip() + "…"
        for key in ("uncertainty", "change_records"):
            if not closed(schema) or key in properties(schema):
                if isinstance(out.get(key), dict):
                    out[key]["blocking_issues"] = list(errs)
                elif isinstance(out.get(key), str):
                    out[key] += "\n" + note
                else:
                    out[key] = arr(out.get(key)) + [note]
        try:
            out = prune_closed(out, schema, schema)
        except (ValueError, KeyError, IndexError, TypeError, RecursionError):
            pass
        return out

    out = build(errors)
    if len(dump(out).encode("utf8")) > 72000:
        capped_errs = [string(e)[:120] for e in arr(errors)[:5]]
        for cap in (240, 120, 48):
            cand = build(capped_errs, cap)
            if len(dump(cand).encode("utf8")) <= 72000:
                return cand
        cand = build(capped_errs, 48)
        for trim_k in ("local_results", "records", "sources", "screening", "prior_work_comparisons", "claims"):
            while isinstance(cand.get(trim_k), list) and len(cand[trim_k]) > 4 and len(dump(cand).encode("utf8")) > 72000:
                cand[trim_k].pop()
        for trim_k in ("sources", "screening", "prior_work_comparisons", "claims", "records"):
            while isinstance(cand.get(trim_k), list) and len(cand[trim_k]) > 1 and len(dump(cand).encode("utf8")) > 72000:
                cand[trim_k].pop()
        return cand
    return out


PLACEHOLDER_RE = re.compile(
    r"(?:(?-i:\b(?:TODO|TBD)\b)"
    r"|(?i:\b(?:tbd|placeholder)\b)"
    r"|^\s*(?:to\s+do|tbd|placeholder|待填|占位符|请填写|请替换|替换为规范\s*ID|\[(?:Sxx|Rxx|Pxx|Cxx)\b[^\]]*\])\s*$"
    r"|(?:待填|占位符|请填写|请替换|替换为规范\s*ID|\[Sxx:[^\]]+\]))"
)


def has_placeholder(value, path="", skip_keys=("source_id", "record_id")):
    if isinstance(value, dict):
        for k, v in value.items():
            if k.startswith("_") or k in skip_keys:
                continue
            hit = has_placeholder(v, (path + "." if path else "") + str(k), skip_keys)
            if hit:
                return hit
    elif isinstance(value, list):
        for i, v in enumerate(value):
            hit = has_placeholder(v, f"{path}[{i}]", skip_keys)
            if hit:
                return hit
    elif isinstance(value, str):
        m = PLACEHOLDER_RE.search(value)
        if m:
            return (path or "$", m.group(0))
    return None


def bounded_json(data, max_chars=3500, trim_list_keys=(), full_path_hint=""):
    def ser(v):
        return json.dumps(v, ensure_ascii=False, default=str)

    text = ser(data)
    if max_chars <= 0 or len(text) <= max_chars:
        return text
    if isinstance(data, dict):
        work = copy.deepcopy(data)
        truncated_keys = []
        list_keys = [k for k, v in work.items() if isinstance(v, list) and k != "truncated_keys"]
        ordered = [k for k in trim_list_keys if k in list_keys] + sorted(
            (k for k in list_keys if k not in trim_list_keys),
            key=lambda k: (len(ser(work[k])), str(k)),
            reverse=True,
        )
        work["truncated"] = True
        work["truncated_keys"] = truncated_keys
        if full_path_hint:
            work["full_output"] = full_path_hint
        for k in ordered:
            while work.get(k) and len(ser(work)) > max_chars:
                work[k].pop()
                if k not in truncated_keys:
                    truncated_keys.append(k)
            if len(ser(work)) <= max_chars:
                break
        if len(ser(work)) > max_chars:
            str_keys = sorted(
                (
                    k
                    for k, v in work.items()
                    if isinstance(v, str)
                    and k not in ("status", "case_id", "criteria_sha256", "full_output")
                ),
                key=lambda k: (len(work[k]), str(k)),
                reverse=True,
            )
            for k in str_keys:
                if len(ser(work)) <= max_chars:
                    break
                excess = len(ser(work)) - max_chars
                candidate = work[k][: max(0, len(work[k]) - excess - 12)] + "…[truncated]"
                if len(candidate) < len(work[k]):
                    work[k] = candidate
        if len(ser(work)) <= max_chars:
            return ser(work)
    fallback = ser({"truncated": True, "full_output": full_path_hint})
    return fallback if len(fallback) <= max_chars else ser({"truncated": True})


def write_partial_diagnostics(work, payload):
    write(Path(work) / "partial_diagnostics.json", payload)


def result_is_rich(path):
    try:
        out = load(path)
    except (OSError, ValueError):
        return False
    if not isinstance(out, dict):
        return False
    if string(out.get("status")).lower() in ("complete", "completed", "ok", "success", "done"):
        return True
    if any(
        arr(out.get(k))
        for k in (
            "claims",
            "testable_questions",
            "prior_work_comparisons",
            "novelty_claims",
            "screening",
            "feasibility_preconditions",
        )
    ):
        return True

    def meaningful(v):
        if isinstance(v, str):
            t = v.strip().rstrip("。")
            return bool(t) and t != "盘点中，未完成评估"
        if isinstance(v, dict):
            return any(meaningful(x) for x in v.values())
        if isinstance(v, list):
            return any(meaningful(x) for x in v)
        return v is not None and v is not False and v != 0

    return meaningful(out.get("summary"))


def schema_valid_partial(cid, contract, sources=(), uncertainty=(), change_records=(), existing=None, pending=None):
    pending = [] if pending is None else pending

    def fill(spec, path):
        spec = flatten_schema(spec, contract) if isinstance(spec, dict) else spec
        if spec is False:
            return None
        spec = obj(spec)
        if nullable_spec(spec):
            return None
        if "const" in spec:
            return spec["const"]
        if arr(spec.get("enum")):
            return arr(spec["enum"])[0]
        types = spec.get("type")
        if isinstance(types, list):
            types = next((t for t in types if t != "null"), "string")
        if types == "object" or "properties" in spec or arr(spec.get("required")):
            props = obj(spec.get("properties"))
            return {k: fill(props.get(k, True), path + "." + str(k)) for k in arr(spec.get("required"))}
        if types == "array":
            bound = spec.get("minItems")
            if isinstance(bound, int) and not isinstance(bound, bool) and bound > 0:
                pending.append(path)
            return []
        if types in ("integer", "number"):
            return 0
        if types == "boolean":
            return False
        text = "盘点中，未完成评估"
        bound = spec.get("minLength")
        if isinstance(bound, int) and not isinstance(bound, bool) and bound > len(text):
            text += "。" * (bound - len(text))
        return text

    props = properties(contract)
    out = {}
    if isinstance(existing, dict):
        for k, v in existing.items():
            if k in props or not closed(contract):
                out[k] = copy.deepcopy(v)
    base = dict(
        case_id=cid,
        sources=list(sources),
        uncertainty=list(uncertainty),
        change_records=list(change_records),
    )
    for k, v in base.items():
        if v is not None and (k in props or not closed(contract)):
            out.setdefault(k, v)
    try:
        required = arr(obj(flatten_schema(contract, contract)).get("required"))
    except (ValueError, KeyError, IndexError, TypeError, RecursionError):
        required = arr(obj(contract).get("required"))
    for k in required:
        if k not in out:
            out[k] = fill(props.get(k, True), "$." + str(k))
    set_status_alias(out, contract, partial=True)
    return out


def normalize_skeleton_input(data, stage_name, extra_ctx=None):
    data = copy.deepcopy(data)
    try:
        schema = load(ROOT / "schemas" / f"{stage_name}.schema.json")
    except (OSError, ValueError):
        schema = {}

    def strip(v, spec):
        spec = flatten_schema(spec, schema) if isinstance(spec, dict) else spec
        if isinstance(v, dict):
            req = set(arr(obj(spec).get("required")))
            props = obj(obj(spec).get("properties"))
            out = {}
            for k, val in v.items():
                if str(k).startswith("_"):
                    continue
                sub = props.get(k, True)
                val = strip(val, sub)
                declared_optional = k in props and k not in req
                if declared_optional and (val == "" or (k == "fixture_ids" and val == [])):
                    continue
                out[k] = val
            return out
        if isinstance(v, list):
            items = obj(spec).get("items")
            return [strip(x, items) for x in v]
        return v

    data = strip(data, schema)
    if stage_name == "prior_work_matrix" and isinstance(data, dict):
        keep = {
            string(s.get("record_id"))
            for s in docs(data, "screening")
            if s.get("r2") == "include" or s.get("boundary_comparison")
        }
        rows = []
        for r in docs(data, "prior_work_comparisons"):
            rid = string(r.get("record_id"))
            cells = [obj(r.get(dim)) for dim in DIMS]
            empty = all(
                not any(string(cell.get(k)) for k in ("value", "reported_status", "anchor", "quote"))
                for cell in cells
            )
            empty = empty and not string(r.get("evidence_polarity"))
            empty = empty and not any(
                string(obj(r.get("polarity_rationale")).get(k)) for k in ("reason", "anchor", "quote")
            )
            if rid in keep or not empty:
                rows.append(r)
        data["prior_work_comparisons"] = rows
    return data


BRIEF_LIMIT = 1100


def render_brief(head, details, tail, max_chars=BRIEF_LIMIT, max_tokens=BRIEF_MAX_TOKENS):
    head = [l for l in head if l]
    tail = [l for l in tail if l]
    details = [l for l in details if l]

    def fits(rows):
        txt = "\n".join(rows)
        return len(txt) <= max_chars and estimate_tokens(txt) <= max_tokens

    while not fits(head + tail) and tail:
        note = tail[0]
        if len(note) > 28 and not note.startswith("产物:"):
            tail = [note[: max(12, len(note) - 24)].rstrip() + "…", *tail[1:]]
        elif len(tail) > 1:
            tail = tail[1:]
        else:
            break
    mid = []
    for line in details:
        if fits(head + mid + [line] + tail):
            mid.append(line)
    out = "\n".join(head + mid + tail)
    if not fits([out]):
        while len(out) > max_chars or estimate_tokens(out) > max_tokens:
            out = out[:-12].rstrip()
            if not out:
                break
    return out


# --- S18-ported prose numeric & multi-citation non-implication verification ---
_PROSE_LABELS = {
    "total": "总候选|待筛总计|总计候选|total_records|total",
    "r1_excluded": "r1排除|初筛排除|r1_excluded",
    "r2_screened": "r2筛|复筛|r2_screened",
    "r2_excluded": "r2排除|复筛排除|r2_excluded",
    "included": "纳入(?:文献|研究|篇数)?|included",
    "excluded": "排除(?:文献|研究|篇数)?|excluded",
    "comparisons": "逐格对比|比较文献|prior_work_comparisons",
    "contradictory": "反例|相反证据|contradictory_evidence",
    "novelty_claims": "创新点|创新声明|novelty_claims",
    "preconditions": "原子前提|前提条件|feasibility_preconditions",
    "pending_gates": "待验前提|待验证门禁|pending_verification_gates",
    "blocking_preconditions": "关键阻碍|阻塞前提|blocking_precondition_ids",
    "claims": "判断依据|claims",
    "conflicts": "冲突|conflicts",
    "gaps": "研究空白|gaps",
    "unassessable": "不可评|unassessable",
}
_LOCAL_SUBJECT_RE = re.compile(
    r"(?<![A-Z0-9_])(?:R\d+|S\d+|NOV\d+|TQ\d+|DB\d+|P\d+|Q\d+|CW\d+|RoB\s*2|AMSTAR[- ]?2|PICO|PCC)(?![A-Z0-9_])",
    re.I,
)
_LOCAL_PROSE_KEYS = {"novelty_claims", "preconditions", "pending_gates", "claims", "conflicts", "gaps"}
_PROSE_CACHE = None
_HAS_DIGIT_PROSE = re.compile(r"\d")
_PROSE_LABEL_KEYS = list(_PROSE_LABELS)
_SKIP_PROSE_KEYS = frozenset(
    {
        "source_id",
        "record_id",
        "anchor",
        "end_anchor",
        "quote",
        "proposal_quote",
        "prior_similarity_quote",
        "prior_delta_quote",
        "proposal_delta_quote",
        "original_topic",
        "query_string",
        "time_window",
        "criteria_version",
        "criteria_sha256",
        "protocol_sha256",
        "prior_work_audit_sha256",
        "digest_sha256",
        "advisory_issues",
        "text_spec",
        "path",
        "sha256",
    }
)


def _prose_init():
    global _PROSE_CACHE
    if _PROSE_CACHE is None:
        name_parts = []
        for idx, (key, label) in enumerate(_PROSE_LABELS.items()):
            name_parts.append(f"(?P<k_{idx}>(?i:{key})|{label})")
        names = "|".join(name_parts)
        scientific = (
            r"(?im)^[ \t]*\d+\.[ \t]+|"
            r"10\.\d{4,9}/[^\s，。；]+|"
            r"(?:arxiv|pmc(?:id)?|pmid|http)\s*[:#]?\s*[\d.]+(?:v\d+)?|"
            r"(?:\bv|RoB[- ]?|AMSTAR-|ARRIVE |UTF-|SHA-|Python\s+|(?:Section|Page|Table|Step|Domain|Figure|Item)\s+)\d+(?:\.\d+)*|"
            r"(?:未知项|条款|条目|规则|步骤|阶段|维度|表|图|图表)\s*\d+(?=\s*[:：])|"
            r"第\s*\d+\s*[章节页步项]|(?:页|表|图)\s*\d+|"
            r"(?<![a-z_])(?:n|hr|rr|or|p|alpha|α|I2|AUC|SMD|MD|SD|IQR|kappa|κ|P\s*值)\s*[<>=≤≥:≈]+\s*(?:\d*\.)?\d+(?:[eE][-+]?\d+)?%?|"
            r"\d+(?:\.\d+)?\s*(?:[eE][-+]?\d+|[×x]\s*10(?:\^-?\d+|[⁻⁺]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+))|"
            r"(?:\d*\.)?\d+\s*[%％]|"
            r"\d+\.\d+|(?<!\d)\.\d+|"
            r"\d+\s*[/∶:]\s*\d+|"
            r"\d+(?:\.\d+)?\s*(?:(?:K|dB|Hz|kHz|MHz|GHz|ms|kg|mg/L|mmol/L|mmol/g|nM|uM|μM|mM|nm|μm|kPa|MPa|mV|V|mW|W|hrs?|h|days?|weeks?|months?|hours?|min|s)\b|"
            r"°C|℃|度|类|天|小时|个月|年|月|周|分钟|毫秒|倍|轮|次|期|个?(?:维度|状态|领域|页面|章节|库)|[名例位](?:患者|受试者|参与者)?|(?:患者|受试者|参与者))|"
            r"\d+\s*(?:dimensions?|states?|domains?|years?|months?|pages?|sections?|patients?|participants?|items?|slots?|clauses?)\b"
        )
        _PROSE_CACHE = (
            re.compile(r"(?<!\d)(\d{4})[-年/](\d{1,2})(?:[-月/](\d{1,2})日?|月)?(?!\d)"),
            re.compile(r"(?i)(?<!\d)(?:19|20)\d{2}\s*(?:[-–—至]|vs\.?)\s*(?:19|20)\d{2}(?!\d)"),
            re.compile(scientific),
            re.compile(r"(?<=[;；])[ \t]*\d{1,3}\.[ \t]+"),
            re.compile(r"(?:^|(?<=[;；\s]))\d{1,2}\)[ \t]+", flags=re.M),
            re.compile(r"(?<![A-Za-z0-9_])(?:OR|RR|HR)[ \t]+(?:\d+(?:\.\d+)?|\.\d+)(?![\d.])"),
            re.compile(r"(?i)(?<![A-Za-z0-9_])(?:R|S|W|O|Q|P|C|F|G|CF|NOV|TQ|DB|CW|I|E)\d+(?![A-Za-z0-9_])"),
            re.compile(r"(?<![A-Za-z0-9_])[A-Za-z]{2,}(?:(?:-[A-Za-z0-9]+)*-\d+[A-Za-z0-9_-]*|\d+[A-Za-z0-9_-]*)(?![A-Za-z0-9_])"),
            re.compile(r"[。；;.!?！？\n]"),
            re.compile(r"全局|总体|整体|全部|总计|汇总|合计|总数|总量|overall|global|total|_count", re.I),
            re.compile(r"(?i)(?:不可评|unassessable)[ \t]*(\d+)[ \t]*项?"),
            re.compile(r"(?<!\d)(?:19|20)\d{2}[a-z]?(?!\d)"),
            re.compile(r"(?i)\d+\s*(?:studies\b|trials?\b|records?\b|papers?\b|[项个篇条](?:研究|试验|记录|文献|论文|样本|来源))"),
            re.compile(r"\d+"),
            re.compile(rf"(?:{names})[总一共数量计为有:：=是了 \t]*(?P<val>\d+)"),
            re.compile(rf"(?P<val>\d+)[ \t]*(?:篇|条|个|项|份|(?i:studies|trials?))?[ \t]*(?:{names})"),
        )
    return _PROSE_CACHE


def extract_verified_numbers(rows, extra_texts=()):
    nums = set()
    for row in rows:
        txt = row.get("text", "") if isinstance(row, dict) else str(row)
        nums.update(re.findall(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?(?![A-Za-z0-9_.])", txt))
    for txt in extra_texts:
        if isinstance(txt, str):
            nums.update(re.findall(r"(?<![A-Za-z0-9_.])\d+(?:\.\d+)?(?![A-Za-z0-9_.])", txt))
    return nums


def without_quotes(text, quotes):
    for q in quotes:
        if q and not q.strip().isdigit():
            pattern = (r"(?<!\d)" if q[0].isdigit() else "") + re.escape(q)
            text = re.sub(pattern + (r"(?!\d)" if q[-1].isdigit() else ""), " ", text)
    return text


def verify_prose_numbers(text, counts, quotes=(), verified=(), *, _prestripped=None):
    if _prestripped is None:
        if not isinstance(text, str) or not _HAS_DIGIT_PROSE.search(text):
            return []
        text = without_quotes(text, quotes)
    else:
        text = _prestripped
        if not _HAS_DIGIT_PROSE.search(text):
            return []
    text = ANCHOR.sub(" ", text)
    if not _HAS_DIGIT_PROSE.search(text):
        return []
    (
        _date_re, _yrange_re, _sci_re, _semi_re, _paren_re, _ratio_re,
        _id_re, _alnum_re, _split_re, _glob_re, _unass_re,
        _year_re, _unit_re, _dig_re, _fwd_re, _rev_re,
    ) = _prose_init()
    import datetime

    errors = []

    def check_date(m):
        if m[3] is None and "/" in m[0]:
            y1, m2 = int(m[1]), int(m[2])
            if 1900 <= y1 <= 2099 and m2 == (y1 + 1) % 100:
                return " "
        try:
            datetime.date(int(m[1]), int(m[2]), int(m[3] or 1))
            return " "
        except ValueError:
            errors.append("invalid date " + m[0])
            return " "

    text = _date_re.sub(check_date, text)
    text = _yrange_re.sub(" ", text)
    text = _LOCAL_SUBJECT_RE.sub(" \ue000 ", text.replace("\ue000", " "))
    text = _sci_re.sub(" ", text)
    text = _semi_re.sub(" ", text)
    text = _paren_re.sub(" ", text)
    text = _ratio_re.sub(" ", text)
    text = _id_re.sub(" ", text)
    text = _alnum_re.sub(" ", text)

    def check_lbl(m):
        g = m.lastgroup
        if not g or g[0] != "k":
            g = next(k for k, v in m.groupdict().items() if v is not None and k[0] == "k")
        idx = int(g[2:])
        key = _PROSE_LABEL_KEYS[idx]
        prefix = _split_re.split(text[: m.start()])[-1]
        _, subject, tail = prefix.rpartition("\ue000")
        prior_subj = bool(subject) or bool(re.search(r"(?:该综述|该研究|原研究|前作|该文献|prior\s+study)", prefix, re.I))
        if prior_subj and not _glob_re.search(tail + m[0]) and (key in _LOCAL_PROSE_KEYS or key in ("included", "total", "comparisons")):
            return " "
        if key in counts and int(m["val"]) != counts[key]:
            errors.append(m[0])
        elif key not in counts and int(m["val"]) not in verified:
            errors.append(m[0])
        return " "

    text = _fwd_re.sub(check_lbl, text)
    text = _rev_re.sub(check_lbl, text)

    def unassessable(m):
        val = int(m[1])
        allowed_u = {
            counts.get("unassessable", 0),
            counts.get("r1_excluded", 0) + counts.get("r2_excluded", 0),
        }
        if val not in allowed_u:
            errors.append(m[0])
        return " "

    text = _unass_re.sub(unassessable, text)
    text = _year_re.sub(" ", text)
    text = _unit_re.sub(" ", text)
    quoted = {q.strip() for q in quotes if q and q.strip().isdigit()}
    for n in _dig_re.findall(text):
        if n not in verified and n not in quoted:
            errors.append("unverified number " + n)
    return errors


def verify_prose_tree(value, counts, quotes=(), verified=(), key=""):
    if key in _SKIP_PROSE_KEYS or key.endswith("_quote"):
        return []
    errs = []
    if isinstance(value, dict):
        for k, v in value.items():
            errs.extend(verify_prose_tree(v, counts, quotes, verified, k))
    elif isinstance(value, list):
        for x in value:
            errs.extend(verify_prose_tree(x, counts, quotes, verified, key))
    elif isinstance(value, str):
        errs.extend(verify_prose_numbers(value, counts, quotes, verified))
    return errs


def audit_multi_citation_claim(claim, check_obj, counts, extra_verified=()):
    """Verify each citation independently (no cross-record guilt by association) and check claim prose numbers."""
    cid = string(obj(claim).get("claim_id"))
    refs = docs(claim, "citations")
    cited_rids = set()
    claim_quotes = []
    claim_rows = []
    for ref in refs:
        rid = check_obj.cite(ref)
        if rid:
            cited_rids.add(rid)
        if string(ref.get("quote")):
            claim_quotes.append(string(ref.get("quote")))
        a = string(ref.get("anchor"))
        end = string(ref.get("end_anchor")) or a
        if a in check_obj.index and end in check_obj.index and check_obj.index[a] <= check_obj.index[end]:
            claim_rows.extend(check_obj.rows[check_obj.index[a] : check_obj.index[end] + 1])
    # Numbers from any valid cited record of this claim stay isolated to this claim.
    # Co-citing an abstract_only/metadata_only record never invalidates a valid fulltext citation.
    scoped_verified = extract_verified_numbers(claim_rows, [ *claim_quotes, *extra_verified ])
    prose_errs = verify_prose_numbers(string(claim.get("text")), counts, quotes=claim_quotes, verified=scoped_verified)
    for err in prose_errs:
        check_obj.need(
            False,
            f"{cid} prose number {err}",
            code="PROSE_NUMBER_UNVERIFIED",
            path=f"$.claims[{cid}].text",
            fix_hint="将原文数字放入引句 quote 或与汇总统计一致；禁止伪造总数或无来源数字。",
        )
    return cited_rids

"""Zero-RAM streaming Office document importer for native Docs.

Converts OpenXML (.docx, .xlsx, .pptx) and OpenDocument (.odt, .ods, .odp) archives
into native Kiboto Docs formats (.kdoc.md, .ksheet.json v2, .kdeck.md) using only
the Python standard library (zero new dependencies, zero subprocess spawns).

Security & memory invariants:
- Hard input cap (25 MiB compressed) and ZIP entry cap (500 entries).
- Streaming _BoundedMemberStream enforces 16 MiB per-member cap, 48 MiB per-archive
  uncompressed budget, and 100x compression ratio guard during read(), aborting zip bombs
  immediately without buffering into RAM.
- Streaming _safe_iterparse drives xml.parsers.expat directly into ET.TreeBuilder with
  StartDoctypeDeclHandler / EntityDeclHandler / ExternalEntityRefHandler raising immediately,
  blocking XXE and Billion Laughs attacks without external XML libraries.
- Every paragraph, table, row, shared string, and slide calls elem.clear() (and detaches
  from its parent) immediately after extraction so RAM remains constant.
"""

from __future__ import annotations

import errno
import os
import posixpath
import re
import stat
import xml.etree.ElementTree as ET
import xml.parsers.expat as expat
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import IO, Any

from fastapi import HTTPException

from backend.auth import AuthenticatedPrincipal
from backend.errors import ApiError
from backend.ignored_errors import ignored
from backend.services import docs_suite as svc
from backend.services.standby_paths import asleep_by_words, raise_drive_asleep

MAX_OFFICE_INPUT_BYTES = 25 * 1024 * 1024  # 25 MiB compressed archive ceiling
MAX_ZIP_ENTRIES = 500
MAX_MEMBER_UNCOMPRESSED = 16 * 1024 * 1024  # 16 MiB per XML member
MAX_ARCHIVE_UNCOMPRESSED = 48 * 1024 * 1024  # 48 MiB total decompressed budget
MAX_COMPRESSION_RATIO = 100
_RATIO_CHECK_FLOOR_BYTES = 65_536  # 64 KiB floor before ratio check fires

MAX_SHARED_STRINGS = 100_000
MAX_SHARED_STRING_CHARS = 8_000_000
_DOC_BYTE_BUDGET = svc.MAX_DOC_BYTES - 512

_CELL_REF_RE = re.compile(r"^([A-Za-z]{1,3})(\d+)$")
_SAFE_URL_RE = re.compile(r"^https?://[^\s\x00-\x1f\x7f<>\"`]+$", re.IGNORECASE)
_HEADING_STYLE_RE = re.compile(r"^(?:heading|titre|überschrift|encabezado|título|标题)\s*([1-6])$", re.IGNORECASE)
_ODF_CELL_RANGE_RE = re.compile(r"\[\.([A-Za-z]{1,3}\d+):\.([A-Za-z]{1,3}\d+)\]")
_ODF_CELL_SINGLE_RE = re.compile(r"\[\.([A-Za-z]{1,3}\d+)\]")
_ORDERED_NUM_FMTS = frozenset(
    {"decimal", "lowerletter", "upperletter", "lowerroman", "upperroman", "decimalzero", "ordinal"}
)
_MEDIA_PREFIXES = ("word/media/", "xl/media/", "ppt/media/", "pictures/")


class OfficeImportError(Exception):
    """Domain error raised when an Office archive is malformed, unsafe, or unsupported."""

    def __init__(self, detail: str, *, status_code: int = 400, code: str = "office_import_failed") -> None:
        super().__init__(detail)
        self.detail = detail
        self.status_code = status_code
        self.code = code


@dataclass
class OfficeImportResult:
    kind: svc.DocKind
    content: str
    warnings: list[str] = field(default_factory=list)
    stats: dict[str, Any] = field(default_factory=dict)


class _ArchiveBudget:
    """Shared decompressed byte budget across all members read from one ZIP archive."""

    def __init__(self, cap: int = MAX_ARCHIVE_UNCOMPRESSED, *, archive_size: int | None = None) -> None:
        self.cap = cap
        self.used = 0
        self.archive_size = max(0, int(archive_size)) if archive_size is not None else None

    def consume(self, n: int) -> None:
        self.used += n
        if self.used > self.cap:
            raise OfficeImportError(
                "Office archive exceeds maximum safe uncompressed size.",
                status_code=413,
                code="office_zip_bomb",
            )


class _BoundedMemberStream:
    """Streaming wrapper over ZipFile.open() that aborts zip bombs on the fly."""

    def __init__(
        self,
        raw_stream: IO[bytes],
        *,
        compress_size: int,
        declared_size: int,
        archive_budget: _ArchiveBudget,
        member_cap: int = MAX_MEMBER_UNCOMPRESSED,
        max_ratio: int = MAX_COMPRESSION_RATIO,
    ) -> None:
        self._raw = raw_stream
        raw_comp = max(0, int(compress_size))
        if archive_budget.archive_size is not None:
            raw_comp = min(raw_comp, archive_budget.archive_size)
        self._compress_size = raw_comp
        self._budget = archive_budget
        self._member_cap = member_cap
        self._max_ratio = max_ratio
        self._read_bytes = 0
        if declared_size > member_cap:
            self.close()
            raise OfficeImportError(
                "Office archive member exceeds maximum uncompressed size.",
                status_code=413,
                code="office_zip_bomb",
            )
        if declared_size > (archive_budget.cap - archive_budget.used):
            self.close()
            raise OfficeImportError(
                "Office archive exceeds maximum safe uncompressed size.",
                status_code=413,
                code="office_zip_bomb",
            )
        self._check_ratio(declared_size)

    def _check_ratio(self, uncompressed_bytes: int) -> None:
        if uncompressed_bytes <= _RATIO_CHECK_FLOOR_BYTES:
            return
        if self._compress_size == 0 or (uncompressed_bytes / self._compress_size) > self._max_ratio:
            self.close()
            raise OfficeImportError(
                "Office archive compression ratio exceeds safe limit.",
                status_code=413,
                code="office_zip_bomb",
            )

    def read(self, size: int = 16384) -> bytes:
        want = 16384 if size is None or size <= 0 else min(size, 65536)
        chunk = self._raw.read(want)
        if not chunk:
            return b""
        self._read_bytes += len(chunk)
        if self._read_bytes > self._member_cap:
            self.close()
            raise OfficeImportError(
                "Office archive member exceeds maximum uncompressed size.",
                status_code=413,
                code="office_zip_bomb",
            )
        self._budget.consume(len(chunk))
        self._check_ratio(self._read_bytes)
        return chunk

    def close(self) -> None:
        try:
            self._raw.close()
        except OSError:
            ignored("docs_office_import.stream.close")

    def __enter__(self) -> _BoundedMemberStream:
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.close()


def _forbid_dtd(*_args: Any, **_kwargs: Any) -> None:
    raise OfficeImportError("XML DTD/entities are not allowed.", status_code=400, code="office_xxe_blocked")


def _forbid_external_entity(*_args: Any, **_kwargs: Any) -> int:
    _forbid_dtd()
    return 0


def _fix_expat_name(name: str) -> str:
    return "{" + name if "}" in name else name


def _safe_iterparse(
    stream: _BoundedMemberStream | IO[bytes],
    events: tuple[str, ...] = ("end",),
) -> Iterator[tuple[str, ET.Element]]:
    """Streams XML events with expat DTD/entity handlers disabled (XXE & Billion-Laughs immune)."""
    want = set(events)
    builder = ET.TreeBuilder()
    pending: list[tuple[str, ET.Element]] = []

    def _on_start(tag: str, attrs: dict[str, str]) -> None:
        fixed_tag = _fix_expat_name(tag)
        fixed_attrs = {_fix_expat_name(k): v for k, v in attrs.items()}
        elem = builder.start(fixed_tag, fixed_attrs)
        if "start" in want:
            pending.append(("start", elem))

    def _on_end(tag: str) -> None:
        elem = builder.end(_fix_expat_name(tag))
        if "end" in want:
            pending.append(("end", elem))

    parser = expat.ParserCreate(namespace_separator="}")
    parser.buffer_text = True
    parser.StartElementHandler = _on_start
    parser.EndElementHandler = _on_end
    parser.CharacterDataHandler = builder.data
    parser.StartDoctypeDeclHandler = _forbid_dtd
    parser.EntityDeclHandler = _forbid_dtd
    parser.UnparsedEntityDeclHandler = _forbid_dtd
    parser.NotationDeclHandler = _forbid_dtd
    parser.ExternalEntityRefHandler = _forbid_external_entity

    try:
        while True:
            chunk = stream.read(16384)
            if not chunk:
                parser.Parse(b"", True)
                break
            parser.Parse(chunk, False)
            if pending:
                batch = pending
                pending = []
                yield from batch
        if pending:
            yield from pending
    except OfficeImportError:
        raise
    except (expat.ExpatError, ET.ParseError, ValueError) as exc:
        raise OfficeImportError(
            f"Invalid XML in Office document: {exc}",
            status_code=400,
            code="office_corrupt",
        ) from None


def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _attr(elem: ET.Element, local_name: str, default: str = "") -> str:
    val = elem.attrib.get(local_name)
    if val is not None:
        return val
    suffix = "}" + local_name
    for k, v in elem.attrib.items():
        if k.endswith(suffix):
            return v
    return default


def _detach(parent: ET.Element | None, child: ET.Element) -> None:
    child.clear()
    if parent is not None:
        try:
            parent.remove(child)
        except ValueError:
            ignored("docs_office_import.detach")


def _safe_url(url: str) -> str:
    cleaned = str(url or "").strip()
    if not cleaned or not _SAFE_URL_RE.match(cleaned):
        return ""
    return cleaned


def _wrap_inline(text: str, *, bold: bool = False, italic: bool = False, strike: bool = False) -> str:
    if not text or not text.strip():
        return text
    lead = len(text) - len(text.lstrip())
    trail = len(text) - len(text.rstrip())
    prefix = text[:lead]
    suffix = text[len(text) - trail :] if trail else ""
    core = text[lead : len(text) - trail] if trail else text[lead:]
    if strike:
        core = f"~~{core}~~"
    if bold and italic:
        core = f"***{core}***"
    elif bold:
        core = f"**{core}**"
    elif italic:
        core = f"*{core}*"
    return f"{prefix}{core}{suffix}"


def _escape_md_cell(text: str) -> str:
    cleaned = re.sub(r"\s*\n\s*", "<br>", text.strip())
    return cleaned.replace("|", "\\|")


def _format_gfm_table(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    col_count = max((len(r) for r in rows), default=0)
    if col_count == 0:
        return ""
    norm = [([_escape_md_cell(c) for c in r] + [""] * (col_count - len(r))) for r in rows]
    lines = [
        "| " + " | ".join(norm[0]) + " |",
        "| " + " | ".join("---" for _ in range(col_count)) + " |",
    ]
    for row in norm[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)


class _BoundedTextBuffer:
    """Appends Markdown blocks up to MAX_DOC_BYTES, flagging truncation cleanly."""

    def __init__(self, max_bytes: int = _DOC_BYTE_BUDGET) -> None:
        self._max_bytes = max_bytes
        self._parts: list[str] = []
        self._used_bytes = 0
        self.truncated = False

    def append(self, block: str, sep: str = "\n\n") -> bool:
        if not block or self.truncated:
            return not self.truncated
        prefix = sep if self._parts else ""
        piece = prefix + block
        encoded = piece.encode("utf-8")
        if self._used_bytes + len(encoded) <= self._max_bytes:
            self._parts.append(piece)
            self._used_bytes += len(encoded)
            return True
        remaining = self._max_bytes - self._used_bytes
        if remaining > 32:
            clipped = encoded[:remaining].decode("utf-8", errors="ignore").rstrip()
            if clipped:
                self._parts.append(clipped)
                self._used_bytes += len(clipped.encode("utf-8"))
        self.truncated = True
        return False

    def value(self) -> str:
        text = "".join(self._parts).strip("\n")
        return (text + "\n") if text else ""


def _resolve_zip_rel(base_dir: str, target: str) -> str:
    raw = str(target or "").strip().replace("\\", "/")
    if not raw or raw.startswith(("http://", "https://", "mailto:")):
        return ""
    joined = raw.lstrip("/") if raw.startswith("/") else posixpath.join(base_dir, raw)
    norm = posixpath.normpath(joined)
    if norm.startswith("..") or norm == ".":
        return ""
    return norm


def _open_zip_member(
    zf: zipfile.ZipFile,
    name: str,
    budget: _ArchiveBudget,
    *,
    member_cap: int = MAX_MEMBER_UNCOMPRESSED,
    max_ratio: int = MAX_COMPRESSION_RATIO,
) -> _BoundedMemberStream | None:
    try:
        info = zf.getinfo(name)
    except KeyError:
        return None
    if info.flag_bits & 0x1:
        raise OfficeImportError("Encrypted Office files cannot be imported.", status_code=400, code="office_encrypted")
    try:
        raw = zf.open(info, "r")
    except (zipfile.BadZipFile, RuntimeError, OSError) as exc:
        raise OfficeImportError(
            f"Could not read archive entry {name}: {exc}",
            status_code=400,
            code="office_corrupt",
        ) from None
    return _BoundedMemberStream(
        raw,
        compress_size=info.compress_size,
        declared_size=info.file_size,
        archive_budget=budget,
        member_cap=member_cap,
        max_ratio=max_ratio,
    )


def _validate_zip_archive(zf: zipfile.ZipFile) -> int:
    """Checks entry count and encryption; returns count of embedded media files."""
    infos = zf.infolist()
    if len(infos) > MAX_ZIP_ENTRIES:
        raise OfficeImportError(
            f"Office archive exceeds maximum of {MAX_ZIP_ENTRIES} entries.",
            status_code=413,
            code="office_too_many_entries",
        )
    media_count = 0
    for info in infos:
        if info.flag_bits & 0x1:
            raise OfficeImportError(
                "Encrypted Office files cannot be imported.",
                status_code=400,
                code="office_encrypted",
            )
        norm_member = info.filename.replace("\\", "/")
        if norm_member.startswith("/") or ".." in norm_member.split("/"):
            raise OfficeImportError(
                "Office archive contains an unsafe member path.",
                status_code=400,
                code="office_unsafe_path",
            )
        low = norm_member.lower()
        if not info.is_dir() and low.startswith(_MEDIA_PREFIXES):
            media_count += 1
    return media_count


def _parse_ooxml_rels(
    zf: zipfile.ZipFile,
    rels_path: str,
    budget: _ArchiveBudget,
) -> dict[str, tuple[str, str, str]]:
    """Returns rId -> (target, rel_type, target_mode)."""
    stream = _open_zip_member(zf, rels_path, budget)
    if stream is None:
        return {}
    out: dict[str, tuple[str, str, str]] = {}
    with stream:
        for _ev, elem in _safe_iterparse(stream, ("end",)):
            if _local(elem.tag) == "Relationship":
                rid = elem.attrib.get("Id", "")
                if rid:
                    out[rid] = (
                        elem.attrib.get("Target", ""),
                        elem.attrib.get("Type", ""),
                        elem.attrib.get("TargetMode", ""),
                    )
                elem.clear()
    return out


# ---------------------------------------------------------------------------
# .docx -> .kdoc.md
# ---------------------------------------------------------------------------


def _ooxml_bool_prop(rpr: ET.Element | None, prop_name: str) -> bool:
    if rpr is None:
        return False
    for child in rpr:
        if _local(child.tag) == prop_name:
            val = _attr(child, "val", "1").strip().lower()
            return val not in ("0", "false", "none", "off")
    return False


def _docx_parse_numbering(zf: zipfile.ZipFile, budget: _ArchiveBudget) -> dict[str, dict[int, bool]]:
    """Maps numId -> {ilvl: is_ordered}."""
    stream = _open_zip_member(zf, "word/numbering.xml", budget)
    if stream is None:
        return {}
    abstract_levels: dict[str, dict[int, bool]] = {}
    num_to_abstract: dict[str, str] = {}
    with stream:
        for _ev, elem in _safe_iterparse(stream, ("end",)):
            tag = _local(elem.tag)
            if tag == "abstractNum":
                abs_id = _attr(elem, "abstractNumId")
                if abs_id:
                    lvls: dict[int, bool] = {}
                    for child in elem:
                        if _local(child.tag) == "lvl":
                            try:
                                ilvl = int(_attr(child, "ilvl", "0"))
                            except ValueError:
                                ilvl = 0
                            num_fmt = ""
                            for sub in child:
                                if _local(sub.tag) == "numFmt":
                                    num_fmt = _attr(sub, "val").lower()
                                    break
                            lvls[ilvl] = num_fmt in _ORDERED_NUM_FMTS
                    abstract_levels[abs_id] = lvls
                elem.clear()
            elif tag == "num":
                num_id = _attr(elem, "numId")
                for child in elem:
                    if _local(child.tag) == "abstractNumId":
                        abs_ref = _attr(child, "val")
                        if num_id and abs_ref:
                            num_to_abstract[num_id] = abs_ref
                        break
                elem.clear()
    return {num_id: abstract_levels.get(abs_id, {}) for num_id, abs_id in num_to_abstract.items()}


def _docx_heading_from_name(style_name: str) -> int:
    cleaned = str(style_name or "").strip()
    if not cleaned:
        return 0
    low = cleaned.lower()
    if low == "title":
        return 1
    if low == "subtitle":
        return 2
    m = _HEADING_STYLE_RE.match(cleaned)
    if m:
        return int(m.group(1))
    return 0


def _docx_parse_styles(zf: zipfile.ZipFile, budget: _ArchiveBudget) -> dict[str, int]:
    """Maps styleId -> heading level (1..6) from style name or outlineLvl."""
    stream = _open_zip_member(zf, "word/styles.xml", budget)
    if stream is None:
        return {}
    headings: dict[str, int] = {}
    with stream:
        for _ev, elem in _safe_iterparse(stream, ("end",)):
            if _local(elem.tag) == "style":
                sid = _attr(elem, "styleId")
                if sid:
                    level = _docx_heading_from_name(sid)
                    for child in elem:
                        ctag = _local(child.tag)
                        if ctag == "name" and not level:
                            level = _docx_heading_from_name(_attr(child, "val"))
                        elif ctag == "pPr" and not level:
                            for sub in child:
                                if _local(sub.tag) == "outlineLvl":
                                    try:
                                        lvl = int(_attr(sub, "val")) + 1
                                        if 1 <= lvl <= 6:
                                            level = lvl
                                    except ValueError:
                                        ignored("docs_office_import.docx.outline_lvl")
                    if level:
                        headings[sid.lower()] = level
                elem.clear()
    return headings


def _docx_render_run(run_elem: ET.Element, *, in_table: bool = False) -> tuple[str, int]:
    rpr: ET.Element | None = None
    parts: list[str] = []
    media = 0
    for child in run_elem:
        tag = _local(child.tag)
        if tag == "rPr":
            rpr = child
        elif tag == "t":
            if child.text:
                parts.append(child.text)
        elif tag == "tab":
            parts.append("    " if not in_table else " ")
        elif tag in ("br", "cr"):
            parts.append("<br>" if in_table else "\n")
        elif tag in ("drawing", "pict", "object"):
            media += 1
    text = "".join(parts)
    if not text:
        return "", media
    bold = _ooxml_bool_prop(rpr, "b")
    italic = _ooxml_bool_prop(rpr, "i")
    strike = _ooxml_bool_prop(rpr, "strike") or _ooxml_bool_prop(rpr, "dstrike")
    return _wrap_inline(text, bold=bold, italic=italic, strike=strike), media


def _docx_render_paragraph(
    p_elem: ET.Element,
    *,
    hyperlinks: dict[str, str],
    numbering: dict[str, dict[int, bool]],
    style_headings: dict[str, int],
    in_table: bool = False,
) -> tuple[str, bool, int]:
    """Returns (markdown_line, is_list_item, omitted_media_count)."""
    heading_lvl = 0
    num_id = ""
    ilvl = 0
    parts: list[str] = []
    media = 0

    for child in p_elem:
        tag = _local(child.tag)
        if tag == "pPr":
            for sub in child:
                stag = _local(sub.tag)
                if stag == "pStyle":
                    sid = _attr(sub, "val").strip()
                    heading_lvl = style_headings.get(sid.lower(), 0) or _docx_heading_from_name(sid)
                elif stag == "outlineLvl" and not heading_lvl:
                    try:
                        lvl = int(_attr(sub, "val")) + 1
                        if 1 <= lvl <= 6:
                            heading_lvl = lvl
                    except ValueError:
                        ignored("docs_office_import.docx.p_outline")
                elif stag == "numPr":
                    for nsub in sub:
                        ntag = _local(nsub.tag)
                        if ntag == "numId":
                            num_id = _attr(nsub, "val")
                        elif ntag == "ilvl":
                            try:
                                ilvl = max(0, min(int(_attr(nsub, "val", "0")), 4))
                            except ValueError:
                                ilvl = 0
        elif tag == "r":
            txt, m = _docx_render_run(child, in_table=in_table)
            media += m
            if txt:
                parts.append(txt)
        elif tag == "hyperlink":
            rid = _attr(child, "id")
            url = hyperlinks.get(rid, "")
            link_parts: list[str] = []
            for sub in child:
                if _local(sub.tag) == "r":
                    txt, m = _docx_render_run(sub, in_table=in_table)
                    media += m
                    if txt:
                        link_parts.append(txt)
            label = "".join(link_parts).strip()
            if label and url:
                safe_label = label.replace("]", "\\]")
                parts.append(f"[{safe_label}]({url})")
            elif label:
                parts.append(label)

    text = "".join(parts).strip()
    if not text:
        return "", False, media
    if in_table:
        return text, False, media
    if heading_lvl:
        return f"{'#' * heading_lvl} {text}", False, media
    if num_id and num_id != "0":
        is_ordered = numbering.get(num_id, {}).get(ilvl, False)
        indent = "  " * ilvl
        marker = "1. " if is_ordered else "- "
        return f"{indent}{marker}{text}", True, media
    return text, False, media


def _convert_docx(zf: zipfile.ZipFile, budget: _ArchiveBudget, media_files: int) -> OfficeImportResult:
    doc_stream = _open_zip_member(zf, "word/document.xml", budget)
    if doc_stream is None:
        raise OfficeImportError("DOCX archive is missing word/document.xml.", status_code=400, code="office_corrupt")

    rels = _parse_ooxml_rels(zf, "word/_rels/document.xml.rels", budget)
    hyperlinks = {
        rid: safe
        for rid, (target, rtype, _mode) in rels.items()
        if "hyperlink" in rtype.lower() and (safe := _safe_url(target))
    }
    numbering = _docx_parse_numbering(zf, budget)
    style_headings = _docx_parse_styles(zf, budget)

    buf = _BoundedTextBuffer()
    warnings: list[str] = []
    paragraphs = 0
    tables = 0
    inline_media = 0
    table_depth = 0
    body_el: ET.Element | None = None
    prev_was_list = False

    with doc_stream:
        for ev, elem in _safe_iterparse(doc_stream, ("start", "end")):
            tag = _local(elem.tag)
            if ev == "start":
                if tag == "body" and body_el is None:
                    body_el = elem
                elif tag == "tbl":
                    table_depth += 1
                continue

            if tag == "tbl":
                table_depth = max(0, table_depth - 1)
                if table_depth == 0:
                    rows: list[list[str]] = []
                    for tr in elem:
                        if _local(tr.tag) != "tr":
                            continue
                        row_cells: list[str] = []
                        for tc in tr:
                            if _local(tc.tag) != "tc":
                                continue
                            cell_lines: list[str] = []
                            for sub in tc:
                                if _local(sub.tag) == "p":
                                    line, _is_l, m = _docx_render_paragraph(
                                        sub,
                                        hyperlinks=hyperlinks,
                                        numbering=numbering,
                                        style_headings=style_headings,
                                        in_table=True,
                                    )
                                    inline_media += m
                                    if line:
                                        cell_lines.append(line)
                            row_cells.append("<br>".join(cell_lines))
                        if row_cells:
                            rows.append(row_cells)
                    if rows:
                        tables += 1
                        prev_was_list = False
                        buf.append(_format_gfm_table(rows))
                    _detach(body_el, elem)
                    if buf.truncated:
                        break
            elif tag == "p" and table_depth == 0:
                line, is_list, m = _docx_render_paragraph(
                    elem,
                    hyperlinks=hyperlinks,
                    numbering=numbering,
                    style_headings=style_headings,
                )
                inline_media += m
                if line:
                    paragraphs += 1
                    sep = "\n" if (is_list and prev_was_list) else "\n\n"
                    buf.append(line, sep=sep)
                    prev_was_list = is_list
                _detach(body_el, elem)
                if buf.truncated:
                    break

    omitted_media = max(media_files, inline_media)
    if omitted_media > 0:
        warnings.append(f"Embedded media ({omitted_media}) was omitted during import.")
    if buf.truncated:
        warnings.append("Document was truncated to fit the 2 MB native Docs limit.")

    return OfficeImportResult(
        kind="doc",
        content=buf.value(),
        warnings=warnings,
        stats={
            "source_format": "docx",
            "paragraphs": paragraphs,
            "tables": tables,
            "omitted_media": omitted_media,
        },
    )


# ---------------------------------------------------------------------------
# .xlsx -> .ksheet.json v2
# ---------------------------------------------------------------------------


def _col_letters_to_index(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - ord("A") + 1)
    return idx - 1


def _parse_cell_ref(ref: str) -> tuple[int, int] | None:
    m = _CELL_REF_RE.match(str(ref or "").strip())
    if not m:
        return None
    col = _col_letters_to_index(m.group(1))
    row = int(m.group(2)) - 1
    if row < 0 or col < 0:
        return None
    return row, col


def _xlsx_parse_shared_strings(
    zf: zipfile.ZipFile,
    budget: _ArchiveBudget,
    warnings: list[str],
) -> list[str]:
    stream = _open_zip_member(zf, "xl/sharedStrings.xml", budget)
    if stream is None:
        return []
    strings: list[str] = []
    total_chars = 0
    sst_el: ET.Element | None = None
    with stream:
        for ev, elem in _safe_iterparse(stream, ("start", "end")):
            tag = _local(elem.tag)
            if ev == "start":
                if tag == "sst" and sst_el is None:
                    sst_el = elem
                continue
            if tag == "si":
                if len(strings) >= MAX_SHARED_STRINGS or total_chars >= MAX_SHARED_STRING_CHARS:
                    warnings.append("Shared string table exceeded limit; remaining strings were truncated.")
                    _detach(sst_el, elem)
                    break
                text = "".join(t.text or "" for t in elem.iter() if _local(t.tag) == "t")
                strings.append(text)
                total_chars += len(text)
                _detach(sst_el, elem)
    return strings


def _classify_excel_numfmt(fmt_id: int, custom_fmts: dict[int, str]) -> svc.CellNumFormat | None:
    if fmt_id in (9, 10):
        return "percent"
    if fmt_id in (5, 6, 7, 8, 41, 42, 43, 44):
        return "currency"
    if fmt_id in (2, 4):
        return "fixed2"
    code = custom_fmts.get(fmt_id, "")
    if code:
        cleaned = re.sub(r'"[^"]*"', "", code)
        if "%" in cleaned:
            return "percent"
        if any(sym in code for sym in ("$", "€", "£", "¥", "¤")):
            return "currency"
        if "0.00" in cleaned:
            return "fixed2"
    return None


def _xlsx_parse_styles(zf: zipfile.ZipFile, budget: _ArchiveBudget) -> list[dict[str, Any]]:
    """Parses xl/styles.xml into xf_index -> native cell format dict."""
    stream = _open_zip_member(zf, "xl/styles.xml", budget)
    if stream is None:
        return []
    custom_fmts: dict[int, str] = {}
    bold_fonts: list[bool] = []
    xf_styles: list[dict[str, Any]] = []
    in_cell_xfs = False
    with stream:
        for ev, elem in _safe_iterparse(stream, ("start", "end")):
            tag = _local(elem.tag)
            if ev == "start":
                if tag == "cellXfs":
                    in_cell_xfs = True
                continue
            if tag == "cellXfs":
                in_cell_xfs = False
                elem.clear()
            elif tag == "numFmt":
                try:
                    fid = int(elem.attrib.get("numFmtId", "-1"))
                    if fid >= 0:
                        custom_fmts[fid] = elem.attrib.get("formatCode", "")
                except ValueError:
                    ignored("docs_office_import.xlsx.numfmt")
                elem.clear()
            elif tag == "font":
                is_bold = any(
                    _local(sub.tag) == "b" and _attr(sub, "val", "1").lower() not in ("0", "false") for sub in elem
                )
                bold_fonts.append(is_bold)
                elem.clear()
            elif tag == "xf" and in_cell_xfs:
                entry: dict[str, Any] = {}
                try:
                    font_id = int(elem.attrib.get("fontId", "-1"))
                    if 0 <= font_id < len(bold_fonts) and bold_fonts[font_id]:
                        entry["bold"] = True
                except ValueError:
                    ignored("docs_office_import.xlsx.font_id")
                try:
                    num_id = int(elem.attrib.get("numFmtId", "0"))
                    num_fmt = _classify_excel_numfmt(num_id, custom_fmts)
                    if num_fmt is not None:
                        entry["num"] = num_fmt
                except ValueError:
                    ignored("docs_office_import.xlsx.numfmt_id")
                for sub in elem:
                    if _local(sub.tag) == "alignment":
                        horiz = sub.attrib.get("horizontal", "").lower()
                        if horiz in ("left", "center", "right"):
                            entry["align"] = horiz
                        break
                xf_styles.append(entry)
                elem.clear()
    return xf_styles


def _xlsx_workbook_sheets(
    zf: zipfile.ZipFile,
    budget: _ArchiveBudget,
) -> list[tuple[str, str]]:
    rels = _parse_ooxml_rels(zf, "xl/_rels/workbook.xml.rels", budget)
    stream = _open_zip_member(zf, "xl/workbook.xml", budget)
    sheets: list[tuple[str, str]] = []
    if stream is not None:
        with stream:
            for _ev, elem in _safe_iterparse(stream, ("end",)):
                if _local(elem.tag) == "sheet":
                    name = elem.attrib.get("name") or f"Sheet {len(sheets) + 1}"
                    rid = _attr(elem, "id")
                    target = ""
                    if rid and rid in rels:
                        target = _resolve_zip_rel("xl", rels[rid][0])
                    if target:
                        sheets.append((name, target))
                    elem.clear()
    if not sheets:
        for member in sorted(n for n in zf.namelist() if re.match(r"^xl/worksheets/sheet\d+\.xml$", n, re.IGNORECASE)):
            sheets.append((f"Sheet {len(sheets) + 1}", member))
    return sheets


def _trim_sheets_to_doc_limit(
    sheets_out: list[dict[str, Any]],
    warnings: list[str],
) -> str:
    """Serializes multi-sheet workbook to v2 .ksheet.json, trimming rows if needed to fit MAX_DOC_BYTES."""
    serialized = svc.serialize_sheet([], "import.ksheet.json", sheets=sheets_out, active_sheet=0)
    if len(serialized.encode("utf-8")) <= svc.MAX_DOC_BYTES:
        return serialized
    trimmed = False
    while len(serialized.encode("utf-8")) > svc.MAX_DOC_BYTES:
        largest = max(sheets_out, key=lambda s: len(s["rows"]))
        cur_rows = len(largest["rows"])
        if cur_rows <= 1:
            break
        keep = max(1, cur_rows // 2)
        largest["rows"] = largest["rows"][:keep]
        largest["formats"] = {k: v for k, v in largest["formats"].items() if int(k.split(":", 1)[0]) < keep}
        trimmed = True
        serialized = svc.serialize_sheet([], "import.ksheet.json", sheets=sheets_out, active_sheet=0)
    if trimmed:
        warnings.append("Spreadsheet rows were trimmed to fit the 2 MB native Docs limit.")
    return serialized


def _materialize_sparse_sheet(
    name: str,
    sparse: dict[int, dict[int, str]],
    formats: dict[str, dict[str, Any]],
    *,
    remaining_cells: int,
    warnings: list[str],
) -> tuple[dict[str, Any] | None, int]:
    if remaining_cells < 1:
        warnings.append(f'Sheet "{name}" was skipped (cell limit reached).')
        return None, 0
    if not sparse:
        empty_cols = min(svc.DEFAULT_SHEET_COLS, remaining_cells)
        empty_row_count = min(svc.DEFAULT_SHEET_ROWS, max(1, remaining_cells // empty_cols))
        empty_rows = [["" for _ in range(empty_cols)] for _ in range(empty_row_count)]
        return {"name": name, "rows": empty_rows, "freeze_header": False, "formats": {}}, empty_row_count * empty_cols

    max_row = min(max(sparse.keys()), svc.MAX_SHEET_ROWS - 1)
    max_col = min(max((max(cols.keys()) for cols in sparse.values() if cols), default=0), svc.MAX_SHEET_COLS - 1)
    row_count = max_row + 1
    col_count = max_col + 1
    if remaining_cells < col_count:
        warnings.append(f'Sheet "{name}" was skipped (cell limit reached).')
        return None, 0
    if row_count * col_count > remaining_cells:
        allowed_rows = remaining_cells // col_count
        if allowed_rows < row_count:
            row_count = allowed_rows
            warnings.append(f'Sheet "{name}" was truncated to stay within the {svc.MAX_TOTAL_SHEET_CELLS} cell limit.')

    rows: list[list[str]] = []
    for r in range(row_count):
        row_map = sparse.get(r)
        if row_map:
            rows.append([row_map.get(c, "") for c in range(col_count)])
        else:
            rows.append([""] * col_count)

    kept_formats = {
        k: v for k, v in formats.items() if int(k.split(":", 1)[0]) < row_count and int(k.split(":", 1)[1]) < col_count
    }
    return (
        {
            "name": name,
            "rows": rows,
            "freeze_header": False,
            "formats": kept_formats,
        },
        row_count * col_count,
    )


def _xlsx_parse_worksheet(
    stream: _BoundedMemberStream,
    shared_strings: list[str],
    xf_styles: list[dict[str, Any]],
) -> tuple[dict[int, dict[int, str]], dict[str, dict[str, Any]], int, bool, bool]:
    sparse: dict[int, dict[int, str]] = {}
    formats: dict[str, dict[str, Any]] = {}
    sheet_data_el: ET.Element | None = None
    next_row_idx = 0
    non_empty = 0
    row_truncated = False
    col_truncated = False

    with stream:
        for ev, elem in _safe_iterparse(stream, ("start", "end")):
            tag = _local(elem.tag)
            if ev == "start":
                if tag == "sheetData" and sheet_data_el is None:
                    sheet_data_el = elem
                continue
            if tag != "row":
                continue

            raw_r = elem.attrib.get("r", "")
            row_idx = max(0, int(raw_r) - 1) if raw_r.isdigit() else next_row_idx
            next_row_idx = row_idx + 1
            if row_idx >= svc.MAX_SHEET_ROWS:
                row_truncated = True
                _detach(sheet_data_el, elem)
                continue

            next_col_idx = 0
            for c_el in elem:
                if _local(c_el.tag) != "c":
                    continue
                parsed_ref = _parse_cell_ref(c_el.attrib.get("r", ""))
                c_row, col_idx = parsed_ref if parsed_ref is not None else (row_idx, next_col_idx)
                next_col_idx = col_idx + 1
                if c_row >= svc.MAX_SHEET_ROWS:
                    row_truncated = True
                    continue
                if col_idx >= svc.MAX_SHEET_COLS:
                    col_truncated = True
                    continue

                cell_type = c_el.attrib.get("t", "")
                formula_text = ""
                raw_val: str | None = None
                inline_text = ""
                for sub in c_el:
                    stag = _local(sub.tag)
                    if stag == "f" and sub.text:
                        formula_text = sub.text.strip()
                    elif stag == "v":
                        raw_val = sub.text
                    elif stag == "is":
                        inline_text = "".join(t.text or "" for t in sub.iter() if _local(t.tag) == "t")

                value = ""
                if formula_text:
                    value = formula_text if formula_text.startswith("=") else f"={formula_text}"
                elif cell_type == "s":
                    if raw_val is not None and raw_val.isdigit():
                        sidx = int(raw_val)
                        if 0 <= sidx < len(shared_strings):
                            value = shared_strings[sidx]
                elif cell_type == "inlineStr":
                    value = inline_text
                elif cell_type == "b":
                    value = "TRUE" if raw_val == "1" else "FALSE"
                elif raw_val is not None:
                    value = raw_val

                style_raw = c_el.attrib.get("s", "")
                if style_raw.isdigit():
                    s_idx = int(style_raw)
                    if 0 <= s_idx < len(xf_styles) and xf_styles[s_idx]:
                        formats[f"{c_row}:{col_idx}"] = dict(xf_styles[s_idx])

                if value != "":
                    sparse.setdefault(c_row, {})[col_idx] = value
                    non_empty += 1

            _detach(sheet_data_el, elem)

    return sparse, formats, non_empty, row_truncated, col_truncated


def _convert_xlsx(zf: zipfile.ZipFile, budget: _ArchiveBudget, media_files: int) -> OfficeImportResult:
    warnings: list[str] = []
    sheet_targets = _xlsx_workbook_sheets(zf, budget)
    if not sheet_targets:
        raise OfficeImportError("XLSX archive contains no worksheets.", status_code=400, code="office_corrupt")

    if len(sheet_targets) > svc.MAX_SHEETS_PER_BOOK:
        warnings.append(
            f"Workbook had {len(sheet_targets)} sheets; only the first {svc.MAX_SHEETS_PER_BOOK} were imported."
        )
        sheet_targets = sheet_targets[: svc.MAX_SHEETS_PER_BOOK]

    shared_strings = _xlsx_parse_shared_strings(zf, budget, warnings)
    xf_styles = _xlsx_parse_styles(zf, budget)

    sheets_out: list[dict[str, Any]] = []
    total_cells_used = 0
    total_non_empty = 0
    row_truncated = False
    col_truncated = False

    for sheet_name, member_path in sheet_targets:
        remaining = svc.MAX_TOTAL_SHEET_CELLS - total_cells_used
        if remaining < 1:
            warnings.append(f'Remaining sheets starting at "{sheet_name}" were skipped (cell limit reached).')
            break
        stream = _open_zip_member(zf, member_path, budget)
        if stream is None:
            continue

        sparse, formats, non_empty, r_trunc, c_trunc = _xlsx_parse_worksheet(stream, shared_strings, xf_styles)
        total_non_empty += non_empty
        row_truncated = row_truncated or r_trunc
        col_truncated = col_truncated or c_trunc

        sheet_tab, cells_used = _materialize_sparse_sheet(
            sheet_name,
            sparse,
            formats,
            remaining_cells=remaining,
            warnings=warnings,
        )
        if sheet_tab is None:
            break
        sheets_out.append(sheet_tab)
        total_cells_used += cells_used

    if not sheets_out:
        sheets_out.append(
            {
                "name": "Sheet 1",
                "rows": [["" for _ in range(svc.DEFAULT_SHEET_COLS)] for _ in range(svc.DEFAULT_SHEET_ROWS)],
                "freeze_header": False,
                "formats": {},
            }
        )

    if row_truncated:
        warnings.append(f"Rows beyond the {svc.MAX_SHEET_ROWS}-row limit were omitted.")
    if col_truncated:
        warnings.append(f"Columns beyond the {svc.MAX_SHEET_COLS}-column limit were omitted.")
    if media_files > 0:
        warnings.append(f"Embedded media ({media_files}) was omitted during import.")

    content = _trim_sheets_to_doc_limit(sheets_out, warnings)
    total_rows = sum(len(s["rows"]) for s in sheets_out)
    return OfficeImportResult(
        kind="sheet",
        content=content,
        warnings=warnings,
        stats={
            "source_format": "xlsx",
            "sheets": len(sheets_out),
            "rows": total_rows,
            "cells": total_non_empty,
            "omitted_media": media_files,
        },
    )


# ---------------------------------------------------------------------------
# .pptx -> .kdeck.md
# ---------------------------------------------------------------------------


def _pptx_slide_targets(zf: zipfile.ZipFile, budget: _ArchiveBudget) -> list[str]:
    rels = _parse_ooxml_rels(zf, "ppt/_rels/presentation.xml.rels", budget)
    stream = _open_zip_member(zf, "ppt/presentation.xml", budget)
    targets: list[str] = []
    if stream is not None:
        with stream:
            for _ev, elem in _safe_iterparse(stream, ("end",)):
                if _local(elem.tag) == "sldId":
                    rid = _attr(elem, "id")
                    if rid and rid in rels:
                        path = _resolve_zip_rel("ppt", rels[rid][0])
                        if path:
                            targets.append(path)
                    elem.clear()
    if not targets:
        slide_names = [n for n in zf.namelist() if re.match(r"^ppt/slides/slide(\d+)\.xml$", n, re.IGNORECASE)]
        slide_names.sort(key=lambda n: int(re.search(r"(\d+)\.xml$", n).group(1)))  # type: ignore[union-attr]
        targets = slide_names
    return targets


def _pptx_render_paragraph(p_elem: ET.Element) -> tuple[str, int]:
    """Returns (formatted_text, bullet_level)."""
    lvl = 0
    parts: list[str] = []
    for child in p_elem:
        tag = _local(child.tag)
        if tag == "pPr":
            raw_lvl = child.attrib.get("lvl", "0")
            if raw_lvl.isdigit():
                lvl = min(int(raw_lvl), 4)
        elif tag == "r":
            rpr: ET.Element | None = None
            text_parts: list[str] = []
            for sub in child:
                stag = _local(sub.tag)
                if stag == "rPr":
                    rpr = sub
                elif stag == "t" and sub.text:
                    text_parts.append(sub.text)
            txt = "".join(text_parts)
            if txt:
                bold = bool(rpr is not None and rpr.attrib.get("b", "0") in ("1", "true"))
                italic = bool(rpr is not None and rpr.attrib.get("i", "0") in ("1", "true"))
                strike = bool(rpr is not None and rpr.attrib.get("strike", "noStrike") not in ("", "noStrike"))
                parts.append(_wrap_inline(txt, bold=bold, italic=italic, strike=strike))
        elif tag == "br":
            parts.append("\n")
        elif tag == "fld":
            for sub in child:
                if _local(sub.tag) == "t" and sub.text:
                    parts.append(sub.text)
    return "".join(parts).strip(), lvl


def _pptx_extract_notes(zf: zipfile.ZipFile, slide_path: str, budget: _ArchiveBudget) -> str:
    base = posixpath.basename(slide_path)
    rels_path = posixpath.join(posixpath.dirname(slide_path), "_rels", f"{base}.rels")
    rels = _parse_ooxml_rels(zf, rels_path, budget)
    notes_target = ""
    for _rid, (target, rtype, _mode) in rels.items():
        if "notesslide" in rtype.lower():
            notes_target = _resolve_zip_rel(posixpath.dirname(slide_path), target)
            break
    if not notes_target:
        return ""
    stream = _open_zip_member(zf, notes_target, budget)
    if stream is None:
        return ""
    lines: list[str] = []
    with stream:
        for _ev, elem in _safe_iterparse(stream, ("end",)):
            if _local(elem.tag) == "sp":
                ph_type = ""
                for sub in elem.iter():
                    if _local(sub.tag) == "ph":
                        ph_type = sub.attrib.get("type", "").lower()
                        break
                if ph_type != "sldnum":
                    for sub in elem.iter():
                        if _local(sub.tag) == "p":
                            txt, _lvl = _pptx_render_paragraph(sub)
                            if txt:
                                lines.append(txt)
                elem.clear()
    return "\n".join(lines).strip()


def _convert_pptx(zf: zipfile.ZipFile, budget: _ArchiveBudget, media_files: int) -> OfficeImportResult:
    warnings: list[str] = []
    targets = _pptx_slide_targets(zf, budget)
    if not targets:
        raise OfficeImportError("PPTX archive contains no slides.", status_code=400, code="office_corrupt")
    if len(targets) > svc.MAX_SLIDES:
        warnings.append(f"Presentation had {len(targets)} slides; only the first {svc.MAX_SLIDES} were imported.")
        targets = targets[: svc.MAX_SLIDES]

    buf = _BoundedTextBuffer()
    slides_imported = 0

    for idx, slide_path in enumerate(targets):
        stream = _open_zip_member(zf, slide_path, budget)
        if stream is None:
            continue
        slide_blocks: list[str] = []
        title_heading = "#" if idx == 0 else "##"
        has_title = False
        sp_tree: ET.Element | None = None

        with stream:
            for ev, elem in _safe_iterparse(stream, ("start", "end")):
                tag = _local(elem.tag)
                if ev == "start":
                    if tag == "spTree" and sp_tree is None:
                        sp_tree = elem
                    continue
                if tag == "sp":
                    ph_type = ""
                    for sub in elem.iter():
                        if _local(sub.tag) == "ph":
                            ph_type = sub.attrib.get("type", "").lower()
                            break
                    if ph_type not in ("sldnum", "dt", "ftr", "hdr"):
                        is_title = ph_type in ("title", "ctrtitle")
                        is_sub = ph_type == "subtitle"
                        para_lines: list[str] = []
                        for sub in elem.iter():
                            if _local(sub.tag) == "p":
                                txt, lvl = _pptx_render_paragraph(sub)
                                if not txt:
                                    continue
                                if is_title and not has_title:
                                    para_lines.append(f"{title_heading} {txt}")
                                    has_title = True
                                elif is_sub:
                                    para_lines.append(txt)
                                else:
                                    indent = "  " * lvl
                                    para_lines.append(f"{indent}- {txt}")
                        if para_lines:
                            slide_blocks.append("\n".join(para_lines))
                    _detach(sp_tree, elem)
                elif tag == "graphicFrame":
                    for tbl in elem.iter():
                        if _local(tbl.tag) != "tbl":
                            continue
                        rows: list[list[str]] = []
                        for tr in tbl:
                            if _local(tr.tag) != "tr":
                                continue
                            cells: list[str] = []
                            for tc in tr:
                                if _local(tc.tag) != "tc":
                                    continue
                                cell_parts: list[str] = []
                                for p_el in tc.iter():
                                    if _local(p_el.tag) == "p":
                                        txt, _lvl = _pptx_render_paragraph(p_el)
                                        if txt:
                                            cell_parts.append(txt)
                                cells.append("<br>".join(cell_parts))
                            if cells:
                                rows.append(cells)
                        if rows:
                            slide_blocks.append(_format_gfm_table(rows))
                    _detach(sp_tree, elem)

        notes = _pptx_extract_notes(zf, slide_path, budget)
        slide_md = "\n\n".join(slide_blocks).strip() or f"{title_heading} Slide {idx + 1}"
        if notes:
            slide_md = f"{slide_md}\n\n???\n{notes}"

        if not buf.append(slide_md, sep="\n\n---\n\n"):
            break
        slides_imported += 1

    if media_files > 0:
        warnings.append(f"Embedded media ({media_files}) was omitted during import.")
    if buf.truncated:
        warnings.append("Presentation was truncated to fit the 2 MB native Docs limit.")

    return OfficeImportResult(
        kind="deck",
        content=buf.value(),
        warnings=warnings,
        stats={
            "source_format": "pptx",
            "slides": slides_imported,
            "omitted_media": media_files,
        },
    )


# ---------------------------------------------------------------------------
# OpenDocument (.odt, .ods, .odp)
# ---------------------------------------------------------------------------


def _odf_parse_style_props(style_elem: ET.Element) -> dict[str, Any]:
    props: dict[str, Any] = {}
    for sub in style_elem:
        stag = _local(sub.tag)
        if stag == "text-properties":
            if _attr(sub, "font-weight").lower() in ("bold", "700", "800", "900"):
                props["bold"] = True
            if _attr(sub, "font-style").lower() in ("italic", "oblique"):
                props["italic"] = True
            strike = _attr(sub, "text-line-through-style").lower()
            if strike and strike != "none":
                props["strike"] = True
        elif stag == "paragraph-properties":
            align = _attr(sub, "text-align").lower()
            if align in ("left", "start"):
                props["align"] = "left"
            elif align == "center":
                props["align"] = "center"
            elif align in ("right", "end"):
                props["align"] = "right"
    return props


def _odf_render_inline(elem: ET.Element, styles: dict[str, dict[str, Any]], *, in_table: bool = False) -> str:
    parts: list[str] = []
    if elem.text:
        parts.append(elem.text)
    for child in elem:
        tag = _local(child.tag)
        if tag == "s":
            raw_c = _attr(child, "c", "1")
            count = min(int(raw_c), 32) if raw_c.isdigit() else 1
            parts.append(" " * count)
        elif tag == "tab":
            parts.append("    " if not in_table else " ")
        elif tag == "line-break":
            parts.append("<br>" if in_table else "\n")
        elif tag == "span":
            inner = _odf_render_inline(child, styles, in_table=in_table)
            st = styles.get(_attr(child, "style-name"), {})
            parts.append(
                _wrap_inline(
                    inner,
                    bold=bool(st.get("bold")),
                    italic=bool(st.get("italic")),
                    strike=bool(st.get("strike")),
                )
            )
        elif tag == "a":
            inner = _odf_render_inline(child, styles, in_table=in_table).strip()
            url = _safe_url(_attr(child, "href"))
            if inner and url:
                safe_inner = inner.replace("]", "\\]")
                parts.append(f"[{safe_inner}]({url})")
            elif inner:
                parts.append(inner)
        else:
            parts.append(_odf_render_inline(child, styles, in_table=in_table))
        if child.tail:
            parts.append(child.tail)
    return "".join(parts)


def _odf_render_list(
    list_elem: ET.Element,
    styles: dict[str, dict[str, Any]],
    ordered_styles: set[str],
    level: int = 0,
) -> list[str]:
    lines: list[str] = []
    is_ordered = _attr(list_elem, "style-name") in ordered_styles
    marker = "1. " if is_ordered else "- "
    indent = "  " * min(level, 4)
    for item in list_elem:
        if _local(item.tag) != "list-item":
            continue
        for sub in item:
            stag = _local(sub.tag)
            if stag in ("p", "h"):
                txt = _odf_render_inline(sub, styles).strip()
                if txt:
                    lines.append(f"{indent}{marker}{txt}")
            elif stag == "list":
                lines.extend(_odf_render_list(sub, styles, ordered_styles, level + 1))
    return lines


def _odf_render_table(table_elem: ET.Element, styles: dict[str, dict[str, Any]]) -> str:
    rows: list[list[str]] = []
    for child in table_elem.iter():
        if _local(child.tag) != "table-row":
            continue
        cells: list[str] = []
        for tc in child:
            if _local(tc.tag) != "table-cell":
                continue
            cell_lines = [
                _odf_render_inline(p, styles, in_table=True).strip() for p in tc if _local(p.tag) in ("p", "h")
            ]
            cell_txt = "<br>".join(line for line in cell_lines if line)
            rep_raw = _attr(tc, "number-columns-repeated", "1")
            rep = min(int(rep_raw), 20) if rep_raw.isdigit() else 1
            if not cell_txt and rep > 1:
                continue
            cells.extend([cell_txt] * rep)
        if cells:
            rows.append(cells)
    return _format_gfm_table(rows)


def _convert_odt(zf: zipfile.ZipFile, budget: _ArchiveBudget, media_files: int) -> OfficeImportResult:
    stream = _open_zip_member(zf, "content.xml", budget)
    if stream is None:
        raise OfficeImportError("ODT archive is missing content.xml.", status_code=400, code="office_corrupt")

    styles: dict[str, dict[str, Any]] = {}
    ordered_list_styles: set[str] = set()
    buf = _BoundedTextBuffer()
    warnings: list[str] = []
    paragraphs = 0
    tables = 0
    body_text_el: ET.Element | None = None
    in_body = False
    nested_depth = 0

    with stream:
        for ev, elem in _safe_iterparse(stream, ("start", "end")):
            tag = _local(elem.tag)
            if ev == "start":
                if tag == "text" and body_text_el is None:
                    body_text_el = elem
                    in_body = True
                elif in_body and tag in ("list", "table"):
                    nested_depth += 1
                continue

            if tag == "style" and not in_body:
                sname = _attr(elem, "name")
                if sname:
                    styles[sname] = _odf_parse_style_props(elem)
                elem.clear()
            elif tag == "list-style" and not in_body:
                sname = _attr(elem, "name")
                if sname and any(_local(sub.tag) == "list-level-style-number" for sub in elem):
                    ordered_list_styles.add(sname)
                elem.clear()
            elif tag == "text" and elem is body_text_el:
                in_body = False
            elif in_body:
                if tag in ("list", "table"):
                    nested_depth = max(0, nested_depth - 1)
                    if nested_depth == 0:
                        if tag == "list":
                            lines = _odf_render_list(elem, styles, ordered_list_styles)
                            if lines:
                                paragraphs += len(lines)
                                buf.append("\n".join(lines))
                        else:
                            md_tbl = _odf_render_table(elem, styles)
                            if md_tbl:
                                tables += 1
                                buf.append(md_tbl)
                        _detach(body_text_el, elem)
                        if buf.truncated:
                            break
                elif nested_depth == 0 and tag in ("h", "p"):
                    txt = _odf_render_inline(elem, styles).strip()
                    if txt:
                        paragraphs += 1
                        if tag == "h":
                            raw_lvl = _attr(elem, "outline-level", "1")
                            lvl = max(1, min(int(raw_lvl), 6)) if raw_lvl.isdigit() else 1
                            buf.append(f"{'#' * lvl} {txt}")
                        else:
                            buf.append(txt)
                    _detach(body_text_el, elem)
                    if buf.truncated:
                        break

    if media_files > 0:
        warnings.append(f"Embedded media ({media_files}) was omitted during import.")
    if buf.truncated:
        warnings.append("Document was truncated to fit the 2 MB native Docs limit.")

    return OfficeImportResult(
        kind="doc",
        content=buf.value(),
        warnings=warnings,
        stats={
            "source_format": "odt",
            "paragraphs": paragraphs,
            "tables": tables,
            "omitted_media": media_files,
        },
    )


def _translate_odf_formula(raw_formula: str) -> str:
    f = str(raw_formula or "").strip()
    if not f:
        return ""
    for prefix in ("of:", "oooc:", "msoxl:"):
        if f.lower().startswith(prefix):
            f = f[len(prefix) :].strip()
            break
    f = _ODF_CELL_RANGE_RE.sub(r"\1:\2", f)
    f = _ODF_CELL_SINGLE_RE.sub(r"\1", f)
    f = f.replace(";", ",")
    return f if f.startswith("=") else f"={f}"


def _ods_parse_row(
    row_elem: ET.Element,
    styles: dict[str, dict[str, Any]],
) -> tuple[dict[int, str], dict[int, dict[str, Any]], bool]:
    row_values: dict[int, str] = {}
    row_fmts: dict[int, dict[str, Any]] = {}
    col_idx = 0
    col_truncated = False

    for tc in row_elem:
        tctag = _local(tc.tag)
        if tctag not in ("table-cell", "covered-table-cell"):
            continue
        rep_cols_raw = _attr(tc, "number-columns-repeated", "1")
        rep_cols = int(rep_cols_raw) if rep_cols_raw.isdigit() else 1
        if col_idx >= svc.MAX_SHEET_COLS:
            if tctag == "table-cell" and (_attr(tc, "formula") or _attr(tc, "value") or list(tc)):
                col_truncated = True
            continue

        val = ""
        cell_fmt: dict[str, Any] = {}
        if tctag == "table-cell":
            formula = _attr(tc, "formula")
            val_type = _attr(tc, "value-type").lower()
            if formula:
                val = _translate_odf_formula(formula)
            elif val_type in ("float", "currency", "percentage"):
                val = _attr(tc, "value") or "".join(p.text or "" for p in tc if _local(p.tag) == "p").strip()
                if val_type == "currency":
                    cell_fmt["num"] = "currency"
                elif val_type == "percentage":
                    cell_fmt["num"] = "percent"
            elif val_type == "boolean":
                bval = _attr(tc, "boolean-value").lower()
                val = "TRUE" if bval == "true" else "FALSE"
            else:
                p_texts = ["".join(p.itertext()).strip() for p in tc if _local(p.tag) == "p"]
                val = "\n".join(p for p in p_texts if p)

            st = styles.get(_attr(tc, "style-name"), {})
            if st.get("bold"):
                cell_fmt["bold"] = True
            if st.get("align") in ("left", "center", "right"):
                cell_fmt["align"] = st["align"]

        if val == "" and not cell_fmt:
            col_idx += min(rep_cols, svc.MAX_SHEET_COLS - col_idx + 1)
            continue

        actual_rep = min(rep_cols, svc.MAX_SHEET_COLS - col_idx)
        if rep_cols > actual_rep:
            col_truncated = True
        for offset in range(actual_rep):
            cpos = col_idx + offset
            if val != "":
                row_values[cpos] = val
            if cell_fmt:
                row_fmts[cpos] = dict(cell_fmt)
        col_idx += actual_rep

    return row_values, row_fmts, col_truncated


def _convert_ods(zf: zipfile.ZipFile, budget: _ArchiveBudget, media_files: int) -> OfficeImportResult:
    stream = _open_zip_member(zf, "content.xml", budget)
    if stream is None:
        raise OfficeImportError("ODS archive is missing content.xml.", status_code=400, code="office_corrupt")

    styles: dict[str, dict[str, Any]] = {}
    warnings: list[str] = []
    sheets_out: list[dict[str, Any]] = []
    total_cells_used = 0
    total_non_empty = 0
    row_truncated = False
    col_truncated = False
    sheet_cap_hit = False

    in_spreadsheet = False
    cur_table_el: ET.Element | None = None
    cur_sheet_name = ""
    cur_sparse: dict[int, dict[int, str]] = {}
    cur_formats: dict[str, dict[str, Any]] = {}
    cur_row_idx = 0
    skip_current_sheet = False

    with stream:
        for ev, elem in _safe_iterparse(stream, ("start", "end")):
            tag = _local(elem.tag)
            if ev == "start":
                if tag == "spreadsheet":
                    in_spreadsheet = True
                elif in_spreadsheet and tag == "table":
                    if len(sheets_out) >= svc.MAX_SHEETS_PER_BOOK:
                        sheet_cap_hit = True
                        skip_current_sheet = True
                    elif total_cells_used >= svc.MAX_TOTAL_SHEET_CELLS:
                        skip_current_sheet = True
                    else:
                        skip_current_sheet = False
                        cur_table_el = elem
                        cur_sheet_name = _attr(elem, "name") or f"Sheet {len(sheets_out) + 1}"
                        cur_sparse = {}
                        cur_formats = {}
                        cur_row_idx = 0
                continue

            if tag == "style" and not in_spreadsheet:
                sname = _attr(elem, "name")
                if sname:
                    styles[sname] = _odf_parse_style_props(elem)
                elem.clear()
            elif tag == "spreadsheet":
                in_spreadsheet = False
            elif in_spreadsheet and tag == "table-row":
                if skip_current_sheet or cur_table_el is None:
                    _detach(cur_table_el, elem)
                    continue
                rep_rows_raw = _attr(elem, "number-rows-repeated", "1")
                rep_rows = int(rep_rows_raw) if rep_rows_raw.isdigit() else 1
                row_values, row_fmts, c_trunc = _ods_parse_row(elem, styles)
                col_truncated = col_truncated or c_trunc

                if not row_values and not row_fmts:
                    cur_row_idx += min(rep_rows, svc.MAX_SHEET_ROWS)
                    _detach(cur_table_el, elem)
                    continue

                max_add = max(0, svc.MAX_SHEET_ROWS - cur_row_idx)
                actual_rows = min(rep_rows, max_add)
                if rep_rows > actual_rows:
                    row_truncated = True
                for r_off in range(actual_rows):
                    rpos = cur_row_idx + r_off
                    if row_values:
                        cur_sparse[rpos] = dict(row_values)
                        total_non_empty += len(row_values)
                    for cpos, cf in row_fmts.items():
                        cur_formats[f"{rpos}:{cpos}"] = dict(cf)
                cur_row_idx += actual_rows
                _detach(cur_table_el, elem)
            elif in_spreadsheet and tag == "table":
                if not skip_current_sheet:
                    remaining = svc.MAX_TOTAL_SHEET_CELLS - total_cells_used
                    sheet_tab, cells_used = _materialize_sparse_sheet(
                        cur_sheet_name,
                        cur_sparse,
                        cur_formats,
                        remaining_cells=remaining,
                        warnings=warnings,
                    )
                    if sheet_tab is not None:
                        sheets_out.append(sheet_tab)
                        total_cells_used += cells_used
                cur_table_el = None
                elem.clear()

    if not sheets_out:
        raise OfficeImportError("ODS archive contains no spreadsheets.", status_code=400, code="office_corrupt")

    if sheet_cap_hit:
        warnings.append(f"Only the first {svc.MAX_SHEETS_PER_BOOK} sheets were imported.")
    if row_truncated:
        warnings.append(f"Rows beyond the {svc.MAX_SHEET_ROWS}-row limit were omitted.")
    if col_truncated:
        warnings.append(f"Columns beyond the {svc.MAX_SHEET_COLS}-column limit were omitted.")
    if media_files > 0:
        warnings.append(f"Embedded media ({media_files}) was omitted during import.")

    content = _trim_sheets_to_doc_limit(sheets_out, warnings)
    total_rows = sum(len(s["rows"]) for s in sheets_out)
    return OfficeImportResult(
        kind="sheet",
        content=content,
        warnings=warnings,
        stats={
            "source_format": "ods",
            "sheets": len(sheets_out),
            "rows": total_rows,
            "cells": total_non_empty,
            "omitted_media": media_files,
        },
    )


def _convert_odp(zf: zipfile.ZipFile, budget: _ArchiveBudget, media_files: int) -> OfficeImportResult:
    stream = _open_zip_member(zf, "content.xml", budget)
    if stream is None:
        raise OfficeImportError("ODP archive is missing content.xml.", status_code=400, code="office_corrupt")

    styles: dict[str, dict[str, Any]] = {}
    ordered_list_styles: set[str] = set()
    warnings: list[str] = []
    buf = _BoundedTextBuffer()
    slides_imported = 0
    slide_cap_hit = False
    pres_el: ET.Element | None = None
    in_pres = False

    with stream:
        for ev, elem in _safe_iterparse(stream, ("start", "end")):
            tag = _local(elem.tag)
            if ev == "start":
                if tag == "presentation" and pres_el is None:
                    pres_el = elem
                    in_pres = True
                continue

            if tag == "style" and not in_pres:
                sname = _attr(elem, "name")
                if sname:
                    styles[sname] = _odf_parse_style_props(elem)
                elem.clear()
            elif tag == "list-style" and not in_pres:
                sname = _attr(elem, "name")
                if sname and any(_local(sub.tag) == "list-level-style-number" for sub in elem):
                    ordered_list_styles.add(sname)
                elem.clear()
            elif tag == "presentation" and elem is pres_el:
                in_pres = False
            elif in_pres and tag == "page":
                if slides_imported >= svc.MAX_SLIDES:
                    slide_cap_hit = True
                    _detach(pres_el, elem)
                    continue

                title_heading = "#" if slides_imported == 0 else "##"
                has_title = False
                blocks: list[str] = []
                notes_lines: list[str] = []

                for child in elem:
                    ctag = _local(child.tag)
                    if ctag == "notes":
                        for nframe in child:
                            if _local(nframe.tag) != "frame":
                                continue
                            if _attr(nframe, "class").lower() in ("page-number", "date-time", "footer", "header"):
                                continue
                            for sub in nframe.iter():
                                if _local(sub.tag) == "p":
                                    txt = _odf_render_inline(sub, styles).strip()
                                    if txt:
                                        notes_lines.append(txt)
                    elif ctag == "frame":
                        pcls = _attr(child, "class").lower()
                        if pcls in ("page-number", "date-time", "footer", "header"):
                            continue
                        for sub in child:
                            stag = _local(sub.tag)
                            if stag == "text-box":
                                frame_lines: list[str] = []
                                for item in sub:
                                    itag = _local(item.tag)
                                    if itag in ("p", "h"):
                                        txt = _odf_render_inline(item, styles).strip()
                                        if not txt:
                                            continue
                                        if pcls == "title" and not has_title:
                                            frame_lines.append(f"{title_heading} {txt}")
                                            has_title = True
                                        elif pcls == "subtitle":
                                            frame_lines.append(txt)
                                        else:
                                            frame_lines.append(f"- {txt}")
                                    elif itag == "list":
                                        frame_lines.extend(_odf_render_list(item, styles, ordered_list_styles))
                                if frame_lines:
                                    blocks.append("\n".join(frame_lines))
                            elif stag == "table":
                                md_tbl = _odf_render_table(sub, styles)
                                if md_tbl:
                                    blocks.append(md_tbl)

                slide_md = "\n\n".join(blocks).strip() or f"{title_heading} Slide {slides_imported + 1}"
                if notes_lines:
                    slide_md = f"{slide_md}\n\n???\n" + "\n".join(notes_lines)

                _detach(pres_el, elem)
                if not buf.append(slide_md, sep="\n\n---\n\n"):
                    break
                slides_imported += 1

    if slides_imported == 0:
        raise OfficeImportError("ODP archive contains no slides.", status_code=400, code="office_corrupt")

    if slide_cap_hit:
        warnings.append(f"Only the first {svc.MAX_SLIDES} slides were imported.")
    if media_files > 0:
        warnings.append(f"Embedded media ({media_files}) was omitted during import.")
    if buf.truncated:
        warnings.append("Presentation was truncated to fit the 2 MB native Docs limit.")

    return OfficeImportResult(
        kind="deck",
        content=buf.value(),
        warnings=warnings,
        stats={
            "source_format": "odp",
            "slides": slides_imported,
            "omitted_media": media_files,
        },
    )


# ---------------------------------------------------------------------------
# Public conversion & share-import entrypoints
# ---------------------------------------------------------------------------


def convert_office_stream(fileobj: IO[bytes], source_name: str) -> OfficeImportResult:
    """Converts a seekable binary Office archive stream into native Docs content."""
    ext = svc.office_ext_of(source_name)
    if not ext:
        raise OfficeImportError("Unsupported Office file type.", status_code=415, code="unsupported_office_type")

    archive_size: int | None = None
    try:
        fileobj.seek(0, os.SEEK_END)
        archive_size = fileobj.tell()
        fileobj.seek(0)
    except (OSError, ValueError):
        ignored("docs_office_import.stream.size")
    if archive_size is not None and archive_size > MAX_OFFICE_INPUT_BYTES:
        raise OfficeImportError(
            "Office file exceeds the 25 MB import limit.",
            status_code=413,
            code="file_too_large",
        )

    try:
        zf = zipfile.ZipFile(fileobj, "r")
    except (zipfile.BadZipFile, OSError, ValueError) as exc:
        raise OfficeImportError(
            f"File is not a valid Office archive: {exc}",
            status_code=400,
            code="office_corrupt",
        ) from None

    with zf:
        media_files = _validate_zip_archive(zf)
        budget = _ArchiveBudget(MAX_ARCHIVE_UNCOMPRESSED, archive_size=archive_size)
        if ext == ".docx":
            return _convert_docx(zf, budget, media_files)
        if ext == ".xlsx":
            return _convert_xlsx(zf, budget, media_files)
        if ext == ".pptx":
            return _convert_pptx(zf, budget, media_files)
        if ext == ".odt":
            return _convert_odt(zf, budget, media_files)
        if ext == ".ods":
            return _convert_ods(zf, budget, media_files)
        return _convert_odp(zf, budget, media_files)


def convert_office_file(file_path: str, source_name: str) -> OfficeImportResult:
    """Converts a local Office archive file path into native Docs content."""
    with open(file_path, "rb") as fh:
        return convert_office_stream(fh, source_name)


def _write_imported_doc(
    result: OfficeImportResult,
    parent: str,
    target: str,
    final_name: str,
    principal: AuthenticatedPrincipal,
    *,
    overwrite: bool,
) -> tuple[dict[str, Any], bool]:
    raw = svc._encode_utf8(result.content)
    if result.kind == "sheet":
        svc.parse_sheet(result.content, final_name)
    existed = os.path.exists(target)
    if existed and not overwrite:
        raise ApiError(409, "A file with that name already exists.", "docs_exists")
    before_st = os.lstat(target) if existed else None
    try:
        st = svc._atomic_write(parent, target, raw, 0o600, before_st, noclobber=not overwrite)
    except OSError as exc:
        raise svc._map_write_os_error(exc, "import", final_name) from None
    svc._observe_write(target, principal)
    svc.record_recent(principal, path=target, name=final_name, kind=result.kind, size=st.st_size)
    versions_count = svc._versions_count(target)
    payload = svc._build_doc_payload(
        target,
        final_name,
        result.kind,
        result.content,
        st,
        writable=True,
        versions_count=versions_count,
    )
    return payload, existed


def import_office_from_file(
    temp_file_path: str,
    source_name: str,
    folder: str,
    principal: AuthenticatedPrincipal,
    *,
    target_name: str | None = None,
    overwrite: bool = False,
) -> tuple[dict[str, Any], bool, list[str], dict[str, Any]]:
    """Converts an uploaded Office temp file and atomically saves it into a share folder."""
    if not svc.is_office_import_name(source_name):
        raise ApiError(415, "Unsupported Office file type.", "unsupported_office_type")
    folder_clean = str(folder or "").strip()
    if not folder_clean or "\x00" in folder_clean:
        raise HTTPException(status_code=400, detail="Destination folder is required.")
    svc._maybe_ensure_default_documents(folder_clean, principal)
    final_filename, _kind = svc.office_target_filename(source_name, target_name)
    parent, target, verified_name = svc.resolve_doc_path(
        os.path.join(folder_clean, final_filename),
        principal,
        write=True,
    )
    if not overwrite and os.path.exists(target):
        raise ApiError(409, "A file with that name already exists.", "docs_exists")

    try:
        result = convert_office_file(temp_file_path, source_name)
    except OfficeImportError as exc:
        raise ApiError(exc.status_code, exc.detail, exc.code) from None

    payload, existed = _write_imported_doc(result, parent, target, verified_name, principal, overwrite=overwrite)
    return payload, existed, result.warnings, result.stats


def import_office_from_path(
    source_path: str,
    principal: AuthenticatedPrincipal,
    *,
    target_folder: str | None = None,
    target_name: str | None = None,
    overwrite: bool = False,
    no_wake: bool = False,
) -> tuple[dict[str, Any], bool, str, list[str], dict[str, Any]]:
    """Streams an Office file from a share path into a new native Docs file beside it (original untouched)."""
    if no_wake and asleep_by_words(source_path):
        raise_drive_asleep(source_path)
    dest_req = str(target_folder or "").strip()
    if dest_req and no_wake and asleep_by_words(dest_req):
        raise_drive_asleep(dest_req)

    src_parent, src_target, src_name = svc.resolve_doc_path(source_path, principal, write=False)
    if not svc.is_office_import_name(src_name):
        raise ApiError(415, "Unsupported Office file type.", "unsupported_office_type")

    dest_folder = dest_req or src_parent
    if "\x00" in dest_folder:
        raise HTTPException(status_code=400, detail="Invalid destination folder.")
    if dest_req:
        svc._maybe_ensure_default_documents(dest_folder, principal)

    final_filename, _kind = svc.office_target_filename(src_name, target_name)
    dst_parent, dst_target, verified_name = svc.resolve_doc_path(
        os.path.join(dest_folder, final_filename),
        principal,
        write=True,
    )
    if not overwrite and os.path.exists(dst_target):
        raise ApiError(409, "A file with that name already exists.", "docs_exists")

    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
    try:
        fd = os.open(src_target, flags)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise HTTPException(status_code=403, detail="Symbolic links cannot be opened in Docs.") from None
        if exc.errno in (errno.EACCES, errno.EPERM):
            raise HTTPException(status_code=403, detail="Permission denied.") from None
        if exc.errno == errno.ENXIO:
            raise ApiError(400, "Only regular files can be imported in Docs.", "not_a_file") from None
        raise HTTPException(status_code=404, detail="Source document does not exist.") from None

    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            os.close(fd)
            raise ApiError(400, "Only regular files can be imported in Docs.", "not_a_file")
        if st.st_size > MAX_OFFICE_INPUT_BYTES:
            os.close(fd)
            raise ApiError(413, "Office file exceeds the 25 MB import limit.", "file_too_large")
    except (ApiError, HTTPException):
        raise
    except OSError as exc:
        os.close(fd)
        raise HTTPException(status_code=500, detail=f"Unable to read source file: {exc}") from None

    with os.fdopen(fd, "rb") as fh:
        try:
            result = convert_office_stream(fh, src_name)
        except OfficeImportError as exc:
            raise ApiError(exc.status_code, exc.detail, exc.code) from None

    payload, existed = _write_imported_doc(
        result, dst_parent, dst_target, verified_name, principal, overwrite=overwrite
    )
    return payload, existed, src_target, result.warnings, result.stats

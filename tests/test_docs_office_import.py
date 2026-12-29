"""Tests for zero-RAM streaming Office import (backend.services.docs_office_import & docs_app API)."""

from __future__ import annotations

import io
import json
import os
import zipfile
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api import docs_app as api
from backend.auth import AuthenticatedPrincipal, get_current_principal
from backend.errors import register_error_handlers
from backend.services import docs_office_import as imp
from backend.services import docs_suite as svc


def _zip_bytes(entries: dict[str, str | bytes], *, compress: int = zipfile.ZIP_DEFLATED) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=compress) as zf:
        for name, data in entries.items():
            raw = data.encode("utf-8") if isinstance(data, str) else data
            zf.writestr(name, raw)
    return buf.getvalue()


def _make_sample_docx(*, with_media: bool = False) -> bytes:
    doc_xml = """<?xml version="1.0" encoding="UTF-8" standalone="yes"?>
<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"
            xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <w:body>
    <w:p>
      <w:pPr><w:pStyle w:val="Heading1"/></w:pPr>
      <w:r><w:t>Quarterly Report</w:t></w:r>
    </w:p>
    <w:p>
      <w:pPr><w:pStyle w:val="CustomSub"/></w:pPr>
      <w:r><w:t>Executive Summary</w:t></w:r>
    </w:p>
    <w:p>
      <w:r><w:t>Plain </w:t></w:r>
      <w:r><w:rPr><w:b/></w:rPr><w:t>bold</w:t></w:r>
      <w:r><w:t> and </w:t></w:r>
      <w:r><w:rPr><w:i/></w:rPr><w:t>italic</w:t></w:r>
      <w:r><w:t> and </w:t></w:r>
      <w:r><w:rPr><w:strike/></w:rPr><w:t>old</w:t></w:r>
      <w:r><w:t> </w:t></w:r>
      <w:hyperlink r:id="rId1"><w:r><w:t>Kiboto Site</w:t></w:r></w:hyperlink>
      <w:r><w:t> </w:t></w:r>
      <w:hyperlink r:id="rId2"><w:r><w:t>UnsafeLink</w:t></w:r></w:hyperlink>
      <w:r><w:tab/><w:t>tabbed</w:t><w:br/><w:t>next</w:t></w:r>
    </w:p>
    <w:p>
      <w:pPr><w:numPr><w:ilvl w:val="0"/><w:numId w:val="1"/></w:numPr></w:pPr>
      <w:r><w:t>Bullet item</w:t></w:r>
    </w:p>
    <w:p>
      <w:pPr><w:numPr><w:ilvl w:val="1"/><w:numId w:val="2"/></w:numPr></w:pPr>
      <w:r><w:t>Numbered step</w:t></w:r>
    </w:p>
    <w:tbl>
      <w:tr>
        <w:tc><w:p><w:r><w:t>Metric</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>Value | Note</w:t></w:r></w:p></w:tc>
      </w:tr>
      <w:tr>
        <w:tc><w:p><w:r><w:t>Uptime</w:t></w:r></w:p></w:tc>
        <w:tc><w:p><w:r><w:t>99.9%</w:t></w:r></w:p></w:tc>
      </w:tr>
    </w:tbl>
  </w:body>
</w:document>"""
    rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="https://example.org/docs" TargetMode="External"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink" Target="javascript:alert(1)" TargetMode="External"/>
</Relationships>"""
    numbering_xml = """<?xml version="1.0" encoding="UTF-8"?>
<w:numbering xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:abstractNum w:abstractNumId="10">
    <w:lvl w:ilvl="0"><w:numFmt w:val="bullet"/></w:lvl>
  </w:abstractNum>
  <w:abstractNum w:abstractNumId="20">
    <w:lvl w:ilvl="1"><w:numFmt w:val="decimal"/></w:lvl>
  </w:abstractNum>
  <w:num w:numId="1"><w:abstractNumId w:val="10"/></w:num>
  <w:num w:numId="2"><w:abstractNumId w:val="20"/></w:num>
</w:numbering>"""
    styles_xml = """<?xml version="1.0" encoding="UTF-8"?>
<w:styles xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
  <w:style w:styleId="CustomSub">
    <w:name w:val="heading 2"/>
  </w:style>
</w:styles>"""
    entries: dict[str, str | bytes] = {
        "word/document.xml": doc_xml,
        "word/_rels/document.xml.rels": rels_xml,
        "word/numbering.xml": numbering_xml,
        "word/styles.xml": styles_xml,
    }
    if with_media:
        entries["word/media/image1.png"] = b"\x89PNG\r\n\x1a\n"
    return _zip_bytes(entries)


def _make_sample_xlsx() -> bytes:
    workbook_xml = """<?xml version="1.0" encoding="UTF-8"?>
<workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
          xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <sheets>
    <sheet name="Budget" sheetId="1" r:id="rId1"/>
    <sheet name="EmptyTab" sheetId="2" r:id="rId2"/>
  </sheets>
</workbook>"""
    rels_xml = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet2.xml"/>
</Relationships>"""
    shared_xml = """<?xml version="1.0" encoding="UTF-8"?>
<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <si><t>Item</t></si>
  <si><t>Cost</t></si>
  <si><t>Hosting</t></si>
</sst>"""
    styles_xml = """<?xml version="1.0" encoding="UTF-8"?>
<styleSheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <numFmts count="1">
    <numFmt numFmtId="164" formatCode="$#,##0.00"/>
  </numFmts>
  <fonts count="2">
    <font/>
    <font><b/></font>
  </fonts>
  <cellXfs count="4">
    <xf fontId="0" numFmtId="0"/>
    <xf fontId="1" numFmtId="0"><alignment horizontal="center"/></xf>
    <xf fontId="0" numFmtId="164"><alignment horizontal="right"/></xf>
    <xf fontId="0" numFmtId="10"/>
  </cellXfs>
</styleSheet>"""
    sheet1_xml = """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
  <sheetData>
    <row r="1">
      <c r="A1" t="s" s="1"><v>0</v></c>
      <c r="B1" t="s" s="1"><v>1</v></c>
      <c r="C1" t="inlineStr"><is><t>Active</t></is></c>
    </row>
    <row r="2">
      <c r="A2" t="s"><v>2</v></c>
      <c r="B2" s="2"><v>45.5</v></c>
      <c r="C2" t="b"><v>1</v></c>
    </row>
    <row r="5">
      <c r="C5" s="3"><f>SUM(B2:B2)</f><v>45.5</v></c>
    </row>
  </sheetData>
</worksheet>"""
    sheet2_xml = """<?xml version="1.0" encoding="UTF-8"?>
<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"><sheetData/></worksheet>"""
    return _zip_bytes(
        {
            "xl/workbook.xml": workbook_xml,
            "xl/_rels/workbook.xml.rels": rels_xml,
            "xl/sharedStrings.xml": shared_xml,
            "xl/styles.xml": styles_xml,
            "xl/worksheets/sheet1.xml": sheet1_xml,
            "xl/worksheets/sheet2.xml": sheet2_xml,
        }
    )


def _make_sample_pptx() -> bytes:
    pres_xml = """<?xml version="1.0" encoding="UTF-8"?>
<p:presentation xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
                xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
  <p:sldIdLst>
    <p:sldId id="256" r:id="rId1"/>
    <p:sldId id="257" r:id="rId2"/>
  </p:sldIdLst>
</p:presentation>"""
    pres_rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide1.xml"/>
  <Relationship Id="rId2" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/slide" Target="slides/slide2.xml"/>
</Relationships>"""
    slide1_xml = """<?xml version="1.0" encoding="UTF-8"?>
<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
       xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <p:cSld><p:spTree>
    <p:sp>
      <p:nvSpPr><p:nvPr><p:ph type="ctrTitle"/></p:nvPr></p:nvSpPr>
      <p:txBody><a:p><a:r><a:t>Launch Deck</a:t></a:r></a:p></p:txBody>
    </p:sp>
    <p:sp>
      <p:nvSpPr><p:nvPr><p:ph type="subTitle"/></p:nvPr></p:nvSpPr>
      <p:txBody><a:p><a:r><a:rPr i="1"/><a:t>Zero RAM import</a:t></a:r></a:p></p:txBody>
    </p:sp>
  </p:spTree></p:cSld>
</p:sld>"""
    slide1_rels = """<?xml version="1.0" encoding="UTF-8"?>
<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/notesSlide" Target="../notesSlides/notesSlide1.xml"/>
</Relationships>"""
    notes1_xml = """<?xml version="1.0" encoding="UTF-8"?>
<p:notes xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
         xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <p:cSld><p:spTree>
    <p:sp>
      <p:nvSpPr><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>
      <p:txBody><a:p><a:r><a:t>Welcome the team.</a:t></a:r></a:p></p:txBody>
    </p:sp>
    <p:sp>
      <p:nvSpPr><p:nvPr><p:ph type="sldNum"/></p:nvPr></p:nvSpPr>
      <p:txBody><a:p><a:r><a:t>1</a:t></a:r></a:p></p:txBody>
    </p:sp>
  </p:spTree></p:cSld>
</p:notes>"""
    slide2_xml = """<?xml version="1.0" encoding="UTF-8"?>
<p:sld xmlns:p="http://schemas.openxmlformats.org/presentationml/2006/main"
       xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main">
  <p:cSld><p:spTree>
    <p:sp>
      <p:nvSpPr><p:nvPr><p:ph type="title"/></p:nvPr></p:nvSpPr>
      <p:txBody><a:p><a:r><a:t>Key Points</a:t></a:r></a:p></p:txBody>
    </p:sp>
    <p:sp>
      <p:nvSpPr><p:nvPr><p:ph type="body"/></p:nvPr></p:nvSpPr>
      <p:txBody>
        <a:p><a:pPr lvl="0"/><a:r><a:rPr b="1"/><a:t>Fast</a:t></a:r></a:p>
        <a:p><a:pPr lvl="1"/><a:r><a:t>Nested bullet</a:t></a:r></a:p>
      </p:txBody>
    </p:sp>
    <p:graphicFrame>
      <a:graphic><a:graphicData><a:tbl>
        <a:tr><a:tc><a:txBody><a:p><a:r><a:t>Col A</a:t></a:r></a:p></a:txBody></a:tc>
              <a:tc><a:txBody><a:p><a:r><a:t>Col B</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
        <a:tr><a:tc><a:txBody><a:p><a:r><a:t>10</a:t></a:r></a:p></a:txBody></a:tc>
              <a:tc><a:txBody><a:p><a:r><a:t>20</a:t></a:r></a:p></a:txBody></a:tc></a:tr>
      </a:tbl></a:graphicData></a:graphic>
    </p:graphicFrame>
  </p:spTree></p:cSld>
</p:sld>"""
    return _zip_bytes(
        {
            "ppt/presentation.xml": pres_xml,
            "ppt/_rels/presentation.xml.rels": pres_rels,
            "ppt/slides/slide1.xml": slide1_xml,
            "ppt/slides/_rels/slide1.xml.rels": slide1_rels,
            "ppt/notesSlides/notesSlide1.xml": notes1_xml,
            "ppt/slides/slide2.xml": slide2_xml,
        }
    )


def _make_sample_odt() -> bytes:
    content_xml = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
    xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
    xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
    xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0"
    xmlns:xlink="http://www.w3.org/1999/xlink">
  <office:automatic-styles>
    <style:style style:name="T1"><style:text-properties fo:font-weight="bold"/></style:style>
    <style:style style:name="T2"><style:text-properties fo:font-style="italic"/></style:style>
    <text:list-style style:name="LNum"><text:list-level-style-number text:level="1"/></text:list-style>
  </office:automatic-styles>
  <office:body>
    <office:text>
      <text:h text:outline-level="1">ODT Heading</text:h>
      <text:p>Hello <text:span text:style-name="T1">world</text:span> <text:span text:style-name="T2">note</text:span> <text:a xlink:href="https://example.org">Docs</text:a><text:s text:c="2"/>end</text:p>
      <text:list text:style-name="LNum">
        <text:list-item><text:p>First step</text:p></text:list-item>
        <text:list-item><text:p>Second step</text:p></text:list-item>
      </text:list>
      <table:table>
        <table:table-row>
          <table:table-cell><text:p>K</text:p></table:table-cell>
          <table:table-cell><text:p>V</text:p></table:table-cell>
        </table:table-row>
        <table:table-row>
          <table:table-cell><text:p>A</text:p></table:table-cell>
          <table:table-cell><text:p>1</text:p></table:table-cell>
        </table:table-row>
      </table:table>
    </office:text>
  </office:body>
</office:document-content>"""
    return _zip_bytes({"content.xml": content_xml})


def _make_sample_ods() -> bytes:
    content_xml = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
    xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0"
    xmlns:style="urn:oasis:names:tc:opendocument:xmlns:style:1.0"
    xmlns:fo="urn:oasis:names:tc:opendocument:xmlns:xsl-fo-compatible:1.0"
    xmlns:table="urn:oasis:names:tc:opendocument:xmlns:table:1.0">
  <office:automatic-styles>
    <style:style style:name="ceBold"><style:text-properties fo:font-weight="bold"/><style:paragraph-properties fo:text-align="center"/></style:style>
  </office:automatic-styles>
  <office:body>
    <office:spreadsheet>
      <table:table table:name="Expenses">
        <table:table-row>
          <table:table-cell table:style-name="ceBold" office:value-type="string"><text:p>Label</text:p></table:table-cell>
          <table:table-cell office:value-type="string"><text:p>Amount</text:p></table:table-cell>
        </table:table-row>
        <table:table-row>
          <table:table-cell office:value-type="string"><text:p>Internet</text:p></table:table-cell>
          <table:table-cell office:value-type="currency" office:value="59.99"><text:p>$59.99</text:p></table:table-cell>
        </table:table-row>
        <table:table-row>
          <table:table-cell office:value-type="string"><text:p>Total</text:p></table:table-cell>
          <table:table-cell table:formula="of:=SUM([.B2:.B2])" office:value-type="float" office:value="59.99"><text:p>59.99</text:p></table:table-cell>
        </table:table-row>
        <table:table-row table:number-rows-repeated="1048570">
          <table:table-cell table:number-columns-repeated="16384"/>
        </table:table-row>
      </table:table>
    </office:spreadsheet>
  </office:body>
</office:document-content>"""
    return _zip_bytes({"content.xml": content_xml})


def _make_sample_odp() -> bytes:
    content_xml = """<?xml version="1.0" encoding="UTF-8"?>
<office:document-content
    xmlns:office="urn:oasis:names:tc:opendocument:xmlns:office:1.0"
    xmlns:draw="urn:oasis:names:tc:opendocument:xmlns:drawing:1.0"
    xmlns:presentation="urn:oasis:names:tc:opendocument:xmlns:presentation:1.0"
    xmlns:text="urn:oasis:names:tc:opendocument:xmlns:text:1.0">
  <office:body>
    <office:presentation>
      <draw:page draw:name="page1">
        <draw:frame presentation:class="title">
          <draw:text-box><text:p>ODP Welcome</text:p></draw:text-box>
        </draw:frame>
        <draw:frame presentation:class="subtitle">
          <draw:text-box><text:p>Clean open deck</text:p></draw:text-box>
        </draw:frame>
        <presentation:notes>
          <draw:frame presentation:class="notes"><draw:text-box><text:p>Say hello.</text:p></draw:text-box></draw:frame>
        </presentation:notes>
      </draw:page>
      <draw:page draw:name="page2">
        <draw:frame presentation:class="title">
          <draw:text-box><text:p>Agenda</text:p></draw:text-box>
        </draw:frame>
        <draw:frame presentation:class="outline">
          <draw:text-box>
            <text:list>
              <text:list-item><text:p>Point one</text:p></text:list-item>
              <text:list-item><text:p>Point two</text:p></text:list-item>
            </text:list>
          </draw:text-box>
        </draw:frame>
      </draw:page>
    </office:presentation>
  </office:body>
</office:document-content>"""
    return _zip_bytes({"content.xml": content_xml})


def _person(
    uid: str = "u-alice",
    *,
    role: str = "share_user",
    scopes: list[str] | None = None,
) -> AuthenticatedPrincipal:
    return AuthenticatedPrincipal(
        {
            "user_id": uid,
            "username": uid,
            "role_id": role,
            "scopes": scopes if scopes is not None else ["shares:read", "shares:user_write"],
        }
    )


@pytest.fixture
def sandbox(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    root = tmp_path / "share"
    root.mkdir()
    recent_file = tmp_path / "data" / "docs_recent.json"
    monkeypatch.setattr(svc, "RECENT_FILE", str(recent_file))
    monkeypatch.setattr(svc, "ALLOWED_BROWSE_ROOTS", [str(root)])
    monkeypatch.setattr(svc, "check_user_path_access", lambda path, p, write=False: True)
    monkeypatch.setattr(svc, "refuse_private_inside", lambda path, p: None)
    monkeypatch.setattr(svc, "refuse_encrypted_mount", lambda path: None)
    monkeypatch.setattr(svc, "refuse_system_folder", lambda path: None)
    monkeypatch.setattr(svc.remote_guard, "require_reachable", lambda path: None)
    monkeypatch.setattr(svc, "_observe_write", lambda *a, **kw: None)
    monkeypatch.setattr(svc, "_observe_rename", lambda *a, **kw: None)
    monkeypatch.setattr(svc.owned, "like_folder", lambda target: True)
    monkeypatch.setattr(svc.owned, "like_before", lambda target, before: None)
    monkeypatch.setattr(svc.file_versions, "list_versions", lambda target: [])
    monkeypatch.setattr(api, "record_activity", lambda *a, **kw: None)
    monkeypatch.setattr(api, "changed", lambda dirs, p: list(dirs))
    return root


def _make_client(principal: AuthenticatedPrincipal) -> TestClient:
    app = FastAPI()
    register_error_handlers(app)
    app.include_router(api.router, prefix="/api")
    app.dependency_overrides[get_current_principal] = lambda: principal
    return TestClient(app)


# ---- Format converter unit tests -------------------------------------------


def test_convert_docx_full_features():
    res = imp.convert_office_stream(io.BytesIO(_make_sample_docx(with_media=True)), "report.docx")
    assert res.kind == "doc"
    assert "# Quarterly Report" in res.content
    assert "## Executive Summary" in res.content
    assert "**bold**" in res.content
    assert "*italic*" in res.content
    assert "~~old~~" in res.content
    assert "[Kiboto Site](https://example.org/docs)" in res.content
    assert "javascript:" not in res.content
    assert "UnsafeLink" in res.content
    assert "- Bullet item" in res.content
    assert "  1. Numbered step" in res.content
    assert "| Metric | Value \\| Note |" in res.content
    assert "| Uptime | 99.9% |" in res.content
    assert any("Embedded media (1)" in w for w in res.warnings)
    assert res.stats["tables"] == 1


def test_convert_xlsx_sparse_formulas_and_styles():
    res = imp.convert_office_stream(io.BytesIO(_make_sample_xlsx()), "budget.xlsx")
    assert res.kind == "sheet"
    data = json.loads(res.content)
    assert data["version"] == 2
    assert len(data["sheets"]) == 2
    budget = data["sheets"][0]
    assert budget["name"] == "Budget"
    assert budget["rows"][0] == ["Item", "Cost", "Active"]
    assert budget["rows"][1] == ["Hosting", "45.5", "TRUE"]
    assert budget["rows"][4][2] == "=SUM(B2:B2)"
    assert budget["formats"]["0:0"] == {"bold": True, "align": "center"}
    assert budget["formats"]["1:1"] == {"num": "currency", "align": "right"}
    assert budget["formats"]["4:2"] == {"num": "percent"}


def test_convert_pptx_slides_tables_and_notes():
    res = imp.convert_office_stream(io.BytesIO(_make_sample_pptx()), "launch.pptx")
    assert res.kind == "deck"
    slides = svc.split_slides(res.content)
    assert len(slides) == 2
    assert "# Launch Deck" in slides[0]
    assert "*Zero RAM import*" in slides[0]
    assert "???\nWelcome the team." in slides[0]
    assert "## Key Points" in slides[1]
    assert "- **Fast**" in slides[1]
    assert "  - Nested bullet" in slides[1]
    assert "| Col A | Col B |" in slides[1]
    assert res.stats["slides"] == 2


def test_convert_odt_ods_odp():
    odt = imp.convert_office_stream(io.BytesIO(_make_sample_odt()), "memo.odt")
    assert odt.kind == "doc"
    assert "# ODT Heading" in odt.content
    assert "**world**" in odt.content
    assert "[Docs](https://example.org)" in odt.content
    assert "1. First step" in odt.content
    assert "| K | V |" in odt.content

    ods = imp.convert_office_stream(io.BytesIO(_make_sample_ods()), "costs.ods")
    assert ods.kind == "sheet"
    ods_data = json.loads(ods.content)
    tab = ods_data["sheets"][0]
    assert tab["name"] == "Expenses"
    assert len(tab["rows"]) == 3  # 1,048,570 trailing empty rows skipped
    assert tab["rows"][1] == ["Internet", "59.99"]
    assert tab["rows"][2][1] == "=SUM(B2:B2)"
    assert tab["formats"]["0:0"] == {"bold": True, "align": "center"}
    assert tab["formats"]["1:1"] == {"num": "currency"}

    odp = imp.convert_office_stream(io.BytesIO(_make_sample_odp()), "slides.odp")
    assert odp.kind == "deck"
    slides = svc.split_slides(odp.content)
    assert len(slides) == 2
    assert "# ODP Welcome" in slides[0]
    assert "???\nSay hello." in slides[0]
    assert "## Agenda" in slides[1]
    assert "- Point one" in slides[1]


# ---- Security & zip-bomb tests ---------------------------------------------


def test_xxe_doctype_and_billion_laughs_rejected():
    xxe_xml = (
        '<?xml version="1.0"?>'
        '<!DOCTYPE foo [<!ENTITY xxe SYSTEM "file:///etc/passwd">]>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        "<w:body><w:p><w:r><w:t>&xxe;</w:t></w:r></w:p></w:body></w:document>"
    )
    raw = _zip_bytes({"word/document.xml": xxe_xml})
    with pytest.raises(imp.OfficeImportError) as exc:
        imp.convert_office_stream(io.BytesIO(raw), "evil.docx")
    assert exc.value.code == "office_xxe_blocked"
    assert exc.value.status_code == 400


def test_zip_bomb_ratio_and_budget_rejected():
    # 512 KiB of spaces compresses to < 1 KiB -> ratio > 500x (> 100x limit)
    huge_payload = (
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>'
        + ("A" * 512_000)
        + "</w:t></w:r></w:p></w:body></w:document>"
    )
    bomb = _zip_bytes({"word/document.xml": huge_payload}, compress=zipfile.ZIP_DEFLATED)
    with pytest.raises(imp.OfficeImportError) as exc:
        imp.convert_office_stream(io.BytesIO(bomb), "bomb.docx")
    assert exc.value.code == "office_zip_bomb"
    assert exc.value.status_code == 413

    # Direct streaming budget enforcement (even when declared_size lies as 0)
    budget = imp._ArchiveBudget(cap=1000)
    with imp._BoundedMemberStream(
        io.BytesIO(b"x" * 2000),
        compress_size=2000,
        declared_size=0,
        archive_budget=budget,
        member_cap=5000,
    ) as stream:
        with pytest.raises(imp.OfficeImportError) as exc2:
            stream.read(1500)
        assert exc2.value.code == "office_zip_bomb"

    # Member cap enforcement during streaming
    budget2 = imp._ArchiveBudget(cap=10_000)
    with imp._BoundedMemberStream(
        io.BytesIO(b"x" * 2000),
        compress_size=2000,
        declared_size=0,
        archive_budget=budget2,
        member_cap=500,
    ) as stream2:
        with pytest.raises(imp.OfficeImportError) as exc3:
            stream2.read(1000)
        assert exc3.value.code == "office_zip_bomb"


def test_too_many_zip_entries_and_corrupt_archive_rejected():
    entries = {f"f{i}.txt": "x" for i in range(imp.MAX_ZIP_ENTRIES + 2)}
    too_many = _zip_bytes(entries)
    with pytest.raises(imp.OfficeImportError) as exc:
        imp.convert_office_stream(io.BytesIO(too_many), "many.docx")
    assert exc.value.code == "office_too_many_entries"
    assert exc.value.status_code == 413

    with pytest.raises(imp.OfficeImportError) as exc2:
        imp.convert_office_stream(io.BytesIO(b"not a zip file"), "bad.docx")
    assert exc2.value.code == "office_corrupt"

    with pytest.raises(imp.OfficeImportError) as exc3:
        imp.convert_office_stream(io.BytesIO(b""), "photo.png")
    assert exc3.value.status_code == 415


def test_truncation_limits_produce_warnings(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(imp, "_DOC_BYTE_BUDGET", 80)
    buf = imp._BoundedTextBuffer(max_bytes=80)
    assert buf.append("A" * 60) is True
    assert buf.append("B" * 60) is False
    assert buf.truncated is True

    # Sheet count cap
    monkeypatch.setattr(svc, "MAX_SHEETS_PER_BOOK", 1)
    res = imp.convert_office_stream(io.BytesIO(_make_sample_xlsx()), "two.xlsx")
    assert any("only the first 1" in w for w in res.warnings)

    # Slide count cap
    monkeypatch.setattr(svc, "MAX_SLIDES", 1)
    res_p = imp.convert_office_stream(io.BytesIO(_make_sample_pptx()), "two.pptx")
    assert res_p.stats["slides"] == 1
    assert any("only the first 1" in w for w in res_p.warnings)


# ---- API endpoint tests ----------------------------------------------------


def test_api_import_upload_and_conflict(sandbox: Path):
    client = _make_client(_person())
    docx_bytes = _make_sample_docx()

    r = client.post(
        "/api/docs/import",
        files={
            "file": (
                "ProjectPlan.docx",
                docx_bytes,
                "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            )
        },
        data={"folder": str(sandbox)},
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "doc"
    assert body["name"] == "ProjectPlan.kdoc.md"
    assert body["imported_from"] == "ProjectPlan.docx"
    assert "# Quarterly Report" in body["content"]
    assert (sandbox / "ProjectPlan.kdoc.md").is_file()

    # Second upload without overwrite returns 409 docs_exists
    r2 = client.post(
        "/api/docs/import",
        files={"file": ("ProjectPlan.docx", docx_bytes, "application/octet-stream")},
        data={"folder": str(sandbox)},
    )
    assert r2.status_code == 409
    assert r2.json()["error"] == "docs_exists"

    # Overwrite succeeds
    r3 = client.post(
        "/api/docs/import",
        files={"file": ("ProjectPlan.docx", docx_bytes, "application/octet-stream")},
        data={"folder": str(sandbox), "overwrite": "true"},
    )
    assert r3.status_code == 200


def test_api_import_upload_rejects_oversize_and_invalid(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    client = _make_client(_person())
    monkeypatch.setattr(imp, "MAX_OFFICE_INPUT_BYTES", 200)
    monkeypatch.setattr(api, "_IMPORT_MULTIPART_OVERHEAD", 100)

    r_big = client.post(
        "/api/docs/import",
        files={"file": ("big.docx", b"0" * 500, "application/octet-stream")},
        data={"folder": str(sandbox)},
    )
    assert r_big.status_code == 413

    r_bad_ct = client.post("/api/docs/import", json={"folder": str(sandbox)})
    assert r_bad_ct.status_code == 400


def test_api_import_path_preserves_original_and_enforces_security(sandbox: Path, monkeypatch: pytest.MonkeyPatch):
    client = _make_client(_person())
    src = sandbox / "Finances.xlsx"
    orig_bytes = _make_sample_xlsx()
    src.write_bytes(orig_bytes)

    r = client.post("/api/docs/import-path", json={"source_path": str(src)})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["kind"] == "sheet"
    assert body["name"] == "Finances.ksheet.json"
    assert body["imported_from"] == str(src)
    assert body["sheet"]["sheets"][0]["name"] == "Budget"
    # Original Office file MUST remain intact
    assert src.read_bytes() == orig_bytes
    assert (sandbox / "Finances.ksheet.json").is_file()

    # Path traversal refused
    r_trav = client.post("/api/docs/import-path", json={"source_path": f"{sandbox}/../etc/evil.docx"})
    assert r_trav.status_code == 403

    # Symlink refused
    link = sandbox / "link.docx"
    link.symlink_to(src)
    r_sym = client.post("/api/docs/import-path", json={"source_path": str(link)})
    assert r_sym.status_code == 403

    # Spindown / drive_asleep returns 409
    monkeypatch.setattr(imp, "asleep_by_words", lambda path: True)
    r_sleep = client.post("/api/docs/import-path", json={"source_path": str(src), "no_wake": True})
    assert r_sleep.status_code == 409
    assert r_sleep.json()["error"] == "drive_asleep"


def test_api_import_guest_and_read_only_refused(sandbox: Path):
    guest_client = _make_client(_person("u-guest", role="guest", scopes=["shares:user_write"]))
    r_g = guest_client.post("/api/docs/import-path", json={"source_path": str(sandbox / "a.docx")})
    assert r_g.status_code == 403

    ro_client = _make_client(_person("u-ro", role="share_user", scopes=["shares:read"]))
    r_ro = ro_client.post("/api/docs/import-path", json={"source_path": str(sandbox / "a.docx")})
    assert r_ro.status_code == 403

    r_ro_up = ro_client.post(
        "/api/docs/import",
        files={"file": ("a.docx", _make_sample_docx(), "application/octet-stream")},
        data={"folder": str(sandbox)},
    )
    assert r_ro_up.status_code == 403


def test_encrypted_zip_malformed_xml_and_missing_parts():
    # Encrypted entry flag bit 0x1
    raw = bytearray(_make_sample_docx())
    # Verify _validate_zip_archive rejects encrypted flag
    buf = io.BytesIO(_zip_bytes({"word/document.xml": "<w:document/>"}))
    with zipfile.ZipFile(buf, "r") as zf:
        zf.infolist()[0].flag_bits |= 0x1
        with pytest.raises(imp.OfficeImportError) as exc:
            imp._validate_zip_archive(zf)
        assert exc.value.code == "office_encrypted"

    # Malformed XML inside valid zip
    bad_xml_zip = _zip_bytes({"word/document.xml": "<w:document><unclosed>"})
    with pytest.raises(imp.OfficeImportError) as exc2:
        imp.convert_office_stream(io.BytesIO(bad_xml_zip), "broken.docx")
    assert exc2.value.code == "office_corrupt"

    # Missing primary parts across all 6 formats
    empty_zip = _zip_bytes({"dummy.txt": "hi"})
    for fname in ("a.docx", "a.xlsx", "a.pptx", "a.odt", "a.ods", "a.odp"):
        with pytest.raises(imp.OfficeImportError) as exc3:
            imp.convert_office_stream(io.BytesIO(empty_zip), fname)
        assert exc3.value.code == "office_corrupt"


def test_multipart_parser_tiny_chunks_and_custom_names(sandbox: Path):
    # Feed multipart stream 7 bytes at a time to exercise boundary-splitting logic
    out = io.BytesIO()
    boundary = b"----TestBound123"
    body = (
        b"--" + boundary + b"\r\n"
        b'Content-Disposition: form-data; name="folder"\r\n\r\n' + str(sandbox).encode("utf-8") + b"\r\n"
        b"--" + boundary + b"\r\n"
        b'Content-Disposition: form-data; name="name"\r\n\r\n'
        b"CustomTitle\r\n"
        b"--" + boundary + b"\r\n"
        b'Content-Disposition: form-data; name="file"; filename="src.docx"\r\n'
        b"Content-Type: application/octet-stream\r\n\r\n" + _make_sample_docx() + b"\r\n"
        b"--" + boundary + b"--\r\n"
    )
    parser = api._OfficeMultipartParser(boundary, out)
    for i in range(0, len(body), 7):
        parser.feed(body[i : i + 7])
    assert parser.file_seen is True
    assert parser.file_name == "src.docx"
    assert parser.fields["name"] == "CustomTitle"
    assert out.getvalue() == _make_sample_docx()

    # Import-path with custom target_folder & target_name + overwrite
    client = _make_client(_person())
    sub = sandbox / "converted"
    sub.mkdir()
    src = sandbox / "Deck.pptx"
    src.write_bytes(_make_sample_pptx())
    r = client.post(
        "/api/docs/import-path",
        json={"source_path": str(src), "target_folder": str(sub), "target_name": "Q4 Slides"},
    )
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Q4 Slides.kdeck.md"
    assert (sub / "Q4 Slides.kdeck.md").is_file()

    # Sheet size trimming warning when MAX_DOC_BYTES is tight
    sheets = [{"name": "Big", "rows": [["abcdef" * 10] * 3 for _ in range(30)], "freeze_header": False, "formats": {}}]
    warnings: list[str] = []
    orig_max = svc.MAX_DOC_BYTES
    try:
        svc.MAX_DOC_BYTES = 1200
        trimmed = imp._trim_sheets_to_doc_limit(sheets, warnings)
        assert len(trimmed.encode("utf-8")) <= 1200
        assert any("trimmed" in w for w in warnings)
    finally:
        svc.MAX_DOC_BYTES = orig_max


def test_sheet_office_target_enforces_ksheet_json(sandbox: Path):
    assert svc.office_target_filename("Budget.xlsx", "Budget.csv") == ("Budget.ksheet.json", "sheet")
    assert svc.office_target_filename("Budget.xlsx", "Budget.tsv") == ("Budget.ksheet.json", "sheet")
    assert svc.office_target_filename("Budget.ods", "Ledger.ksheet.json") == ("Ledger.ksheet.json", "sheet")

    client = _make_client(_person())
    src = sandbox / "Finances.xlsx"
    src.write_bytes(_make_sample_xlsx())
    r = client.post("/api/docs/import-path", json={"source_path": str(src), "target_name": "Export.csv"})
    assert r.status_code == 200, r.text
    assert r.json()["name"] == "Export.ksheet.json"
    assert (sandbox / "Export.ksheet.json").is_file()
    assert not (sandbox / "Export.csv").exists()


def test_spoofed_compress_size_and_unsafe_zip_paths_rejected():
    # Spoofed compress_size larger than actual archive_size cannot bypass 100x ratio guard
    budget = imp._ArchiveBudget(cap=10_000_000, archive_size=400)
    with pytest.raises(imp.OfficeImportError) as exc:
        imp._BoundedMemberStream(
            io.BytesIO(b"A" * 100_000),
            compress_size=99_999_999,
            declared_size=100_000,
            archive_budget=budget,
        )
    assert exc.value.code == "office_zip_bomb"
    assert exc.value.status_code == 413

    # Unsafe member paths: leading '/' and '..' segments
    for bad_path in ("/etc/passwd", "../escape.xml", "word/../../evil.xml"):
        raw = _zip_bytes({bad_path: "x"})
        with pytest.raises(imp.OfficeImportError) as exc2:
            imp.convert_office_stream(io.BytesIO(raw), "bad.docx")
        assert exc2.value.code == "office_unsafe_path"
        assert exc2.value.status_code == 400


def test_multi_sheet_cell_budget_truncates_or_skips_cleanly(monkeypatch: pytest.MonkeyPatch):
    # First sheet has 5x3 = 15 cells, second sheet is empty; with cap=17 only 2 cells remain (<72)
    monkeypatch.setattr(svc, "MAX_TOTAL_SHEET_CELLS", 17)
    res = imp.convert_office_stream(io.BytesIO(_make_sample_xlsx()), "budget.xlsx")
    data = json.loads(res.content)
    total = sum(len(s["rows"]) * len(s["rows"][0]) for s in data["sheets"])
    assert total <= 17

    # When remaining_cells < col_count for a non-empty sheet, skip cleanly with warning instead of 413
    warnings: list[str] = []
    tab, used = imp._materialize_sparse_sheet(
        "Wide",
        {0: {0: "a", 1: "b", 2: "c", 3: "d"}},
        {},
        remaining_cells=2,
        warnings=warnings,
    )
    assert tab is None
    assert used == 0
    assert any("skipped" in w for w in warnings)


def test_truncated_multipart_upload_returns_400(sandbox: Path):
    client = _make_client(_person())
    boundary = "----TruncatedBoundary"
    incomplete_body = (
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="folder"\r\n\r\n{sandbox}\r\n'
        f"--{boundary}\r\n"
        f'Content-Disposition: form-data; name="file"; filename="a.docx"\r\n'
        f"Content-Type: application/octet-stream\r\n\r\n"
        f"PK\x03\x04partial"
    ).encode()
    r = client.post(
        "/api/docs/import",
        content=incomplete_body,
        headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
    )
    assert r.status_code == 400
    assert "Incomplete multipart upload" in r.text

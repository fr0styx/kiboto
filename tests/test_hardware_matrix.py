"""Validate physical evidence offline. Never collect the test machine's inventory."""

import io
import json
import sys

import pytest

from scripts import hardware_matrix as matrix

# Made up in the shape of hardware_report.sh output. Even if a driver contains a
# private name, no input-derived free text may reach the public report.
SYNTHETIC = """
== System
Linux 6.12-private x86_64
/sys/class/dmi/id/product_name: PRIVATE-BOARD
boot: UEFI
== Drives (no serial numbers)
NAME MODEL SIZE TRAN ROTA TYPE
sda PRIVATE-1 4T sata 1 disk
sdb PRIVATE-2 4T sata 1 disk
nvme0n1 PRIVATE-3 64G nvme 0 disk
sdc PRIVATE-4 4T hidden 1 disk
== Network ports (no addresses)
private-port driver=igc state=up speed=2500
private-spare driver=PRIVATE-DRIVER state=down speed=?
== Kernel messages: errors, warnings, missing firmware
PRIVATE-LOG 192.0.2.1 00:11:22:33:44:55
boot: BIOS (legacy)
eth0 driver=r8169 state=up speed=1000
"""


def _reviewed():
    row = matrix.draft(SYNTHETIC)
    row.update(target="hba", physical=True, version="2.1.5", date="2026-05-01", issue=123)
    row["checks"]["install"] = "pass"
    return row


def test_generated_matrix_is_current_and_linked():
    assert matrix.main(["check"]) == 0
    assert "HARDWARE_MATRIX.md" in (matrix.DOCS / "KIBOTO_OS.md").read_text()
    assert "## Physical test reports" in (matrix.DOCS / "HARDWARE_RUNNER.md").read_text()


def test_draft_copies_only_known_categories_and_never_passes_a_check(monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(SYNTHETIC))
    assert matrix.main(["draft"]) == 0
    output = capsys.readouterr()
    for value in ("private", "192.0.2.1", "00:11:22:33:44:55", "hidden", "r8169"):
        assert value not in (output.out + output.err).lower()
    report = json.loads(output.out)
    assert report["boot"] == "UEFI"
    assert report["drivers"] == ["igc"]
    assert report["buses"] == ["nvme", "sata"]
    assert set(report["checks"].values()) == {"untested"}
    with pytest.raises(ValueError, match="physical test"):
        matrix.validate(report)


def test_inventory_without_known_drivers_or_disks_leaves_them_empty():
    result = matrix.draft("== System\nLinux 6.12 x86_64\nboot: BIOS (legacy)")
    assert result["boot"] == "BIOS"
    assert result["drivers"] == result["buses"] == []


@pytest.mark.parametrize("text", ["PRIVATE", SYNTHETIC.replace("x86_64", "aarch64")])
def test_incomplete_or_unsupported_inventory_cannot_make_a_draft(text, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO(text))
    assert matrix.main(["draft"]) == 1
    assert "PRIVATE" not in capsys.readouterr().err


@pytest.mark.parametrize(
    "changes",
    [
        {"private": "PRIVATE"},
        {"physical": False},
        {"physical": 1},
        {"target": "PRIVATE"},
        {"version": "2.1.5-PRIVATE"},
        {"date": "2026-02-30"},
        {"date": "20260501"},
        {"issue": True},
        {"issue": 0},
        {"issue": "https://example.org/PRIVATE"},
        {"boot": "PRIVATE"},
        {"drivers": ["PRIVATE"]},
        {"buses": ["sas", "sas"]},
        {"checks": {"install": "pass"}},
        {"checks": dict.fromkeys(matrix.CHECKS, "untested")},
        {"checks": dict.fromkeys(matrix.CHECKS, "PRIVATE")},
    ],
)
def test_only_complete_reports_with_known_fields_and_observations_can_publish(changes):
    with pytest.raises(ValueError) as error:
        matrix.validate(_reviewed() | changes)
    assert "PRIVATE" not in str(error.value)


def test_only_reviewed_evidence_reaches_the_page_and_a_retest_keeps_the_failure(tmp_path, monkeypatch):
    source, page = tmp_path / "reports.json", tmp_path / "matrix.md"
    monkeypatch.setattr(matrix, "SOURCE", source)
    monkeypatch.setattr(matrix, "PAGE", page)
    before, after = _reviewed(), _reviewed()
    before["checks"]["install"] = "fail"
    after.update(date="2026-05-02", version="2.1.6", issue=124)
    source.write_text(json.dumps({"reports": [before, after]}))
    assert matrix.main(["check"]) == 1
    assert matrix.main(["write"]) == matrix.main(["check"]) == 0
    body = page.read_text()
    assert body.index("issues/124") < body.index("issues/123")
    assert "Pass" in body and "**Fail**" in body and "No report" in body
    assert "UEFI, nvme, sata, igc" in body
    source.write_text(json.dumps({"reports": [after, before]}))
    assert matrix.main(["check"]) == 0
    source.write_text(json.dumps({"reports": [after]}))
    assert matrix.main(["check"]) == 1


@pytest.mark.parametrize(
    "contents",
    [
        '{"reports": [], "reports": []}',
        '{"reports": [], "private": "PRIVATE"}',
        json.dumps({"reports": [_reviewed(), _reviewed()]}),
        json.dumps({"reports": [_reviewed() | {"target": "PRIVATE"}]}),
    ],
)
def test_bad_input_preserves_the_previous_page_and_never_echoes_values(contents, tmp_path, monkeypatch, capsys):
    source, page = tmp_path / "reports.json", tmp_path / "matrix.md"
    monkeypatch.setattr(matrix, "SOURCE", source)
    monkeypatch.setattr(matrix, "PAGE", page)
    source.write_text(contents)
    page.write_text("previous")
    assert matrix.main(["write"]) == 1
    assert page.read_text() == "previous"
    assert "PRIVATE" not in capsys.readouterr().err

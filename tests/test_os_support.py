"""Check the beta support paths and the public form's privacy prompts."""

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]


def test_local_support_links():
    doc = ROOT / "docs/OS_SUPPORT.md"
    for link in re.findall(r"\]\(([^)]+)\)", doc.read_text(encoding="utf-8")):
        if link.startswith("https://"):
            continue
        name, _, anchor = link.partition("#")
        target = doc.parent / name
        assert target.is_file(), name
        if anchor:
            headings = re.findall(r"^## (.*)$", target.read_text(encoding="utf-8"), re.M)
            assert anchor in {title.lower().replace(" ", "-") for title in headings}


def test_public_report_prompts_for_risk_without_requesting_files():
    form = yaml.safe_load((ROOT / ".github/ISSUE_TEMPLATE/os-help.yml").read_text(encoding="utf-8"))
    warning = form["body"][0]["attributes"]["value"]
    assert "public" in warning and "SECURITY.md" in warning and "recovery kits" in warning
    required = {item["id"] for item in form["body"] if item.get("validations", {}).get("required")}
    assert required == {"release", "stage", "data", "observation"}

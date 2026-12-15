"""The setup wizard has no step whose answer is thrown away (UX-2), and its password labels name their fields."""

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parent.parent / "frontend"


# the wizard's markup comes with its code, not in index.html (budgetmv2)
WIZARD = ROOT / "src" / "windows" / "setup-wizard.html"


def test_no_operating_mode_step():
    assert "setup-host-mode" not in WIZARD.read_text(encoding="utf-8")
    assert "kiboto_host_mode" not in (ROOT / "src" / "components" / "setup-wizard.js").read_text(encoding="utf-8")


def test_password_labels_name_their_fields():
    html = WIZARD.read_text(encoding="utf-8")
    for field in ("setup-current-pwd", "setup-new-pwd", "setup-confirm-pwd"):
        assert re.search(rf'<label\b[^>]*\bfor="{field}"', html), field

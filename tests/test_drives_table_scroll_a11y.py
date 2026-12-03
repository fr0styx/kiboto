"""The Drives table scrolls sideways inside its box; with no drives (or none listed yet) the box holds
nothing focusable, so a keyboard user could not scroll it and axe's scrollable-region-focusable rule
failed the dark-theme accessibility run whenever the table was wider than the window."""

import pathlib
import re

HTML = (pathlib.Path(__file__).parent.parent / "frontend/src/windows/management-window.html").read_text(
    encoding="utf-8"
)


def test_the_drives_table_box_can_be_reached_and_is_named():
    pane = HTML.split('id="mgmt-pane-storage-disks"', 1)[1].split('id="mgmt-disks-inventory-tbody"', 1)[0]
    box = re.search(r'<div class="kb-box"[^>]*overflow-x: auto[^>]*>', pane).group(0)
    assert 'tabindex="0"' in box and 'role="region"' in box
    label = re.search(r'aria-labelledby="([^"]+)"', box).group(1)
    assert f'id="{label}"' in pane

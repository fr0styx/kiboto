"""The image's frontend stage builds with only what it copies: every folder the frontend build reads must be there.

Run 272 (15 Dec 2026): the window word parts started reading backend/ for the keys the server names, the
frontend stage copied only frontend/, and every image build failed with ENOENT scandir '/build/backend'.
"""

import os
import re
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _frontend_stage() -> str:
    text = Path(ROOT, "Dockerfile").read_text(encoding="utf-8")
    start = text.index("AS frontend-builder")
    end = text.index("\nFROM ", start)
    return text[start:end]


def _copied(stage: str) -> set[str]:
    out = set()
    for line in stage.splitlines():
        m = re.match(r"COPY\s+(?!--from)(.+)\s+\S+$", line.strip())
        if m:
            out.update(p.rstrip("/") for p in m.group(1).split())
    return out


def test_the_frontend_stage_copies_every_folder_the_build_scripts_read():
    stage = _frontend_stage()
    copied = _copied(stage)
    scripts = os.path.join(ROOT, "frontend", "scripts")
    read = set()
    for name in os.listdir(scripts):
        if name.endswith((".mjs", ".js")):
            src = Path(scripts, name).read_text(encoding="utf-8")
            for m in re.finditer(r"path\.join\(\s*rootDir\s*,\s*'([\w-]+)'", src):
                read.add(m.group(1))
    assert "backend" in read, "the check no longer sees which folders the word parts read"
    missing = sorted(read - copied)
    assert not missing, f"the Dockerfile's frontend stage does not copy {missing}"
    assert stage.index("COPY backend/") < stage.index("RUN npm run build")

"""A11-UX-5: a job's detail line carries the key of its words, so the Jobs app says it in the reader's
language with their number format; English-only lines are listed here or fail the scan."""

from __future__ import annotations

import json
import pathlib
import re

from backend.services import jobs, jobs_more
from backend.services.job_words import Words, detail_fields

ROOT = pathlib.Path(__file__).resolve().parent.parent
# Job(detail=...) calls whose detail is not words: a file's own name, or (open) the Docker cleanup's step
# words, which come from docker_cleanup's own job record
NOT_WORDS = {
    ("jobs.py", 'detail=t.get("current_file") or ""'),
    ("jobs.py", 'detail=str(p.get("file") or "")'),
    ("jobs_more.py", "detail=detail"),
}


def _calls(src: str):
    for m in re.finditer(r"(?<![\w.])Job\(", src):
        depth, i = 1, m.end()
        while depth and i < len(src):
            depth += {"(": 1, ")": -1}.get(src[i], 0)
            i += 1
        yield src[m.end() : i]


def test_every_job_detail_has_its_key():
    missing = []
    for path in (ROOT / "backend").rglob("*.py"):
        for call in _calls(path.read_text(encoding="utf-8")):
            d = re.search(r"\bdetail=[^\n]*?(?=,\n|\n)", call)
            if not d or "detail_id" in call:
                continue
            said = d.group(0).strip().rstrip(",")
            if (path.name, said) not in NOT_WORDS and not (path.name == "jobs.py" and said == "detail=detail"):
                missing.append(f"{path.name}: {said}")
    assert missing == []


def _en() -> dict[str, str]:
    text = (ROOT / "frontend/src/locales/en.js").read_text(encoding="utf-8")
    pairs = re.findall(r'^  "([\w.-]+)": ("(?:[^"\\]|\\.)*"),?$', text, re.M)
    return {k: json.loads(v) for k, v in pairs}


def test_the_keys_exist_and_name_the_same_values():
    en = _en()
    for key, params in {
        "jobs.d.photos_ready": ("done", "photos"),
        "jobs.d.photos_described": ("done", "photos"),
        "jobs.d.photos_sharper": ("left",),
        "jobs.d.chunks": ("done", "all"),
        "jobs.d.ai_index": ("indexed", "unchanged", "waiting"),
        "jobs.d.model_size": ("step", "done", "all"),
        "jobs.d.speed": ("speed",),
        "jobs.d.smart_minutes": ("mins",),
        "jobs.d.files_left": ("left",),
        "jobs.d.thumbs_waiting": ("left",),
        "jobs.t.smart_short": ("disk",),
        "jobs.t.smart_long": ("disk",),
    }.items():
        assert key in en, key
        assert sorted(re.findall(r"\{(\w+)\}", en[key])) == sorted(params), key


def test_words_are_english_with_a_key():
    w = Words("1,234 of 2,000 photos ready", "jobs.d.photos_ready", done=1234, photos=2000)
    assert w == "1,234 of 2,000 photos ready" and isinstance(w, str)
    assert detail_fields(w) == {"detail_id": "jobs.d.photos_ready", "detail_params": {"done": 1234, "photos": 2000}}
    assert detail_fields("Turned off: 3 left") == {"detail_id": "", "detail_params": {}}
    # a job's state is copied (deepcopy, pickle): the words copy with their key
    import copy
    import pickle

    for again in (copy.deepcopy(w), pickle.loads(pickle.dumps(w))):
        assert again == w and detail_fields(again) == detail_fields(w)


def test_a_pass_row_carries_the_key_and_drops_it_for_plain_words(monkeypatch):
    seen: list[dict] = []
    monkeypatch.setattr(jobs.job_manager, "register", lambda *a, **kw: type("J", (), {"id": "j1"})())
    monkeypatch.setattr(jobs.job_manager, "update", lambda _id, **kw: seen.append(kw))
    monkeypatch.setattr(jobs.job_manager, "finish", lambda *a, **kw: None)
    report = jobs.PassReport("photo_vectors", "Preparing photos", "jobs.t.photo_vectors")
    words = Words("5 of 9 photos ready", "jobs.d.photos_ready", done=5, photos=9)
    report.note("done", lambda: (words, 55.0))
    assert seen[-1]["detail_id"] == "jobs.d.photos_ready" and seen[-1]["detail_params"] == {"done": 5, "photos": 9}
    report.note("busy", lambda: (words, 55.0))
    assert seen[-1]["detail_id"] == "" and seen[-1]["wait"] == "busy"
    report.note("disabled", lambda: (words, 55.0))
    assert seen[-1]["detail_id"] == ""  # "Turned off: ..." is no longer the key's words


def test_smart_titles_name_short_and_long_in_the_words(monkeypatch):
    from backend.state import Z_STATE

    class Snap:
        def snapshot(self, _name):
            return {"sda": {"model": "Disk", "test_type": "short", "expected_minutes": 2}}

    monkeypatch.setattr(Z_STATE, "smart", Snap(), raising=False)
    (job,) = jobs_more._smart_tests()
    assert job.title_id == "jobs.t.smart_short" and job.detail_id == "jobs.d.smart_minutes"
    assert job.detail_params == {"mins": 2}

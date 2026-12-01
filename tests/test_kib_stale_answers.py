"""A small model repeated its own earlier answer (a character's name from a TV show's subtitles that
the file search had found) even after the web gave the real answer: its earlier answers in the chat
outweighed the sources. The fixes were measured against a real model before they were written."""

from backend.services import ai_chat_agent as a
from backend.services import chat_synthesis as cs

Q = "Whos the president of the united states?"
EARLIER = "The President of the United States is President Ardent."
HISTORY = [
    {"role": "user", "content": "Whos the vice president?"},
    {"role": "assistant", "content": "The Vice President of the United States is Ellis Marrow."},
    {"role": "user", "content": "Whos the president of the United states?"},
    {"role": "assistant", "content": EARLIER},
    {"role": "user", "content": Q},
    {"role": "assistant", "content": "[Generation cancelled by user]"},
]


def test_earlier_answers_to_the_same_question_leave_when_fresh_sources_answer_it():
    kept = a.history_for_prompt(HISTORY, Q, fresh=True)
    assert [h["content"] for h in kept] == [HISTORY[0]["content"], HISTORY[1]["content"]]
    assert a.history_for_prompt(HISTORY, Q, fresh=False) == HISTORY  # no sources: the chat stays as it was
    assert a.history_for_prompt(None, Q, fresh=True) == []


def test_the_question_carries_the_reminder_only_when_sources_were_found(monkeypatch):
    monkeypatch.setattr(a, "build_llm_recommendations", lambda **k: {"models": []})
    monkeypatch.setattr(a, "read_total_ram_bytes", lambda: 8 * 1024**3)
    web = [{"title": "President of the United States", "url": "https://en.wikipedia.org/x", "snippet": "Donald Trump"}]
    tr = [{"tool": "browse_internet", "status": "ok", "sources": web}]
    common = {"accel": {}, "active_model": "Qwen3-4B", "is_self_identity": False}
    _, msgs, _, _ = a._turn_build_prompt(**common, clean_msg=Q, history=HISTORY, tool_results=tr, web_sources=web)
    assert msgs[-1]["content"] == f"{Q}\n\n{a.FRESH_SOURCES_NOTE}"
    assert EARLIER not in [m["content"] for m in msgs]
    _, plain, _, _ = a._turn_build_prompt(**common, clean_msg="hello", history=HISTORY, tool_results=[], web_sources=[])
    assert plain[-1]["content"] == "hello" and any(m["content"] == EARLIER for m in plain)


def test_a_short_follow_up_takes_the_subject_of_the_previous_question():
    prev = [
        {"role": "user", "content": "Whos the president of the United states now?"},
        {"role": "assistant", "content": "x"},
    ]
    assert a.follow_up_web_query("Whos the vice president?", prev) == "Whos the vice president of the United states"
    assert a.follow_up_web_query("Who is the vice president of France?", prev) == "Who is the vice president of France?"
    assert a.follow_up_web_query("Whos the vice president?", []) == "Whos the vice president?"
    long_q = "What does the vice president do in a normal week at work?"
    assert a.follow_up_web_query(long_q, prev) == long_q


def test_subtitles_are_marked_as_a_shows_dialogue():
    c = {"name": "Some Drama - S01E02.en.srt", "path": "/m/drama.srt", "breadcrumb": "00:00:07,133"}
    xml = cs._document_xml(1, c, "President Ardent, welcome.")
    assert 'modality="subtitles"' in xml and cs.SUBTITLE_NOTE in xml and "[Section:" not in xml
    plain = cs._document_xml(1, {"name": "notes.md", "breadcrumb": "Intro"}, "text")
    assert "[Section: Intro]" in plain and cs.SUBTITLE_NOTE not in plain


def test_only_subtitles_found_does_not_answer_a_real_world_question():
    srt = {"tool": "search_nas_knowledge", "citations": [{"name": "Drama S01E02.en.srt"}, {"path": "/m/b.vtt"}]}
    assert a.only_subtitles_for_a_real_world_question(Q, [srt]) is True
    assert a._documents_unrelated(Q, [srt]) is True  # "not in your files", not a character's name
    assert a.only_subtitles_for_a_real_world_question("Who says President Ardent in the show?", [srt]) is False
    mixed = {"tool": "search_nas_knowledge", "citations": [{"name": "a.srt"}, {"name": "civics.pdf"}]}
    assert a.only_subtitles_for_a_real_world_question(Q, [mixed]) is False
    web = {"tool": "browse_internet", "sources": [{}]}
    assert a._documents_unrelated(Q, [srt, web]) is False  # the web was searched: the model is asked

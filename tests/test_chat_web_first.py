"""With Web on, an open question is answered from the web first, not from the files (a TV series'
subtitles answered "who is the president now" with Web switched on)."""

import pytest

from backend.services import ai_chat_agent as agent

QUESTION = "Whos the president of the United states now?"


@pytest.fixture
def tools(monkeypatch):
    calls = []
    web = {"sources": [{"title": "President of the United States", "url": "https://en.wikipedia.org/wiki/x"}]}

    def browse(query, max_results=5):
        calls.append(("web", query))
        return {"tool": "browse_internet", **web}

    def search(query, principal=None, strict_relevance=False, **kw):
        calls.append(("files", "strict" if strict_relevance else "loose"))
        return {
            "tool": "search_nas_knowledge",
            "citations_count": 6,
            "citations": [{"name": "32 - the F"}],
            "photos": [],
        }

    monkeypatch.setattr(agent, "tool_browse_internet", browse)
    monkeypatch.setattr(agent, "tool_search_nas_knowledge", search)
    monkeypatch.setattr(agent, "rewrite_followup_for_search", lambda msg, history: msg)
    return calls, web


def _turn(msg, web_on):
    results, called = [], []
    low = msg.lower()
    norm = " ".join(low.replace("?", " ").split())
    agent._turn_run_requested_tools(
        allow_nas_tools=True,
        citations=[],
        clean_msg=msg,
        clean_norm=norm,
        combined_prev="",
        history=[],
        is_conversational_affirmation=False,
        msg_lower=low,
        photos=[],
        principal=None,
        tool_results=results,
        tools_called=called,
        web_first=web_on,
    )
    agent._turn_classify(
        allow_nas_tools=True,
        allow_web_search=web_on,
        citations=[],
        clean_msg=msg,
        clean_norm=norm,
        history=[],
        is_conversational_affirmation=False,
        msg_lower=low,
        photos=[],
        principal=None,
        tool_results=results,
        tools_called=called,
        web_sources=[],
    )
    return called


def test_with_web_on_an_open_question_goes_to_the_web_and_not_to_the_files(tools):
    calls, _ = tools
    assert _turn(QUESTION, web_on=True) == ["browse_internet"]
    assert [c[0] for c in calls] == ["web"]


def test_when_the_web_finds_nothing_the_files_are_searched_strictly(tools):
    calls, web = tools
    web["sources"] = []
    assert _turn(QUESTION, web_on=True) == ["search_nas_knowledge"]
    assert calls[-1] == ("files", "strict")


def test_a_question_about_the_files_still_searches_them_first(tools):
    calls, _ = tools
    called = _turn("Which documents mention the president?", web_on=True)
    assert called[0] == "search_nas_knowledge" and calls[0] == ("files", "loose")


def test_with_web_off_an_open_question_searches_the_files_as_before(tools):
    calls, _ = tools
    assert _turn(QUESTION, web_on=False) == ["search_nas_knowledge"]
    assert ("web", QUESTION) not in calls

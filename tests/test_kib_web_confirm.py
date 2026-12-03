"""Ask Kib: a web search that would carry words from an answer from the files asks first.

With Web ticked, "and the phone number?" after an answer from the person's files searched the web
for the question before it, and the model's own search after "Who signed the lease?" could send the
name it found in the files. Such a search now stops the turn with `web_query_confirm` and the exact
search text; the next request carries the text the person approved (or edited), which is searched as
it is. A search of the person's own words in this message does not ask."""

import asyncio
import json

import pytest

from backend.api import media as media_api
from backend.services import ai_chat_agent as agent
from backend.services import chat_web_confirm


@pytest.fixture
def web(monkeypatch):
    searched = []

    def browse(query, max_results=5):
        searched.append(query)
        return {"tool": "browse_internet", "sources": [{"title": "t", "url": "https://example.org/"}]}

    monkeypatch.setattr(agent, "tool_browse_internet", browse)
    monkeypatch.setattr(
        agent, "tool_search_nas_knowledge", lambda *a, **k: {"tool": "search_nas_knowledge", "citations_count": 0}
    )
    return searched


def _classify(msg, history, earlier_from_files, approved=None):
    tokens = [
        chat_web_confirm.EARLIER_FROM_FILES.set(earlier_from_files),
        chat_web_confirm.APPROVED.set(approved),
    ]
    try:
        low = msg.lower()
        agent._turn_classify(
            allow_nas_tools=True,
            allow_web_search=True,
            citations=[],
            clean_msg=msg,
            clean_norm=" ".join(low.replace("?", " ").split()),
            history=history,
            is_conversational_affirmation=False,
            msg_lower=low,
            photos=[],
            principal=None,
            tool_results=[],
            tools_called=[],
            web_sources=[],
        )
    finally:
        chat_web_confirm.APPROVED.reset(tokens[1])
        chat_web_confirm.EARLIER_FROM_FILES.reset(tokens[0])


def _hist(question, answer):
    return [{"role": "user", "content": question}, {"role": "assistant", "content": answer}]


FILE_TURN = _hist("Who is the plumber on the Brookside invoice", "The invoice is from Kowalski Plumbing [1].")


def test_a_follow_up_after_an_answer_from_the_files_asks_first(web):
    with pytest.raises(chat_web_confirm.WebQueryNeedsOk) as asked:
        _classify("Who is?", FILE_TURN, earlier_from_files=True)
    assert asked.value.query == "Who is the plumber on the Brookside invoice"
    assert web == []  # nothing went out


def test_the_approved_text_is_searched_exactly_as_approved(web):
    _classify("Who is?", FILE_TURN, earlier_from_files=True, approved="  plumber   reviews ")
    assert web == ["plumber reviews"]


def test_a_search_of_this_message_alone_does_not_ask(web):
    _classify("Who is the president of France?", FILE_TURN, earlier_from_files=True)
    assert web == ["Who is the president of France?"]


def test_a_follow_up_after_a_web_answer_still_borrows_without_asking(web):
    hist = _hist("Whos the President of the United States?", "The president is ... [web]")
    _classify("Who is?", hist, earlier_from_files=False)
    assert web == ["Whos the President of the United States"]


def test_the_models_search_with_words_from_a_file_answer_asks(monkeypatch):
    monkeypatch.setattr(agent, "execute_nas_tool", lambda name, args, principal=None: {"tool": name, "status": "ok"})
    hist = _hist("Who signed the lease?", "The lease was signed by Maria Gonzalez [1].")
    token = chat_web_confirm.EARLIER_FROM_FILES.set(True)
    try:
        with pytest.raises(chat_web_confirm.WebQueryNeedsOk) as asked:
            agent._execute_react_tool_call(
                "browse_internet",
                {"query": "Maria Gonzalez"},
                principal=None,
                user_text="Who is that?",
                citations=[],
                tool_results=[],
                done_by_args={},
                history=hist,
            )
        assert asked.value.query == "Maria Gonzalez"
        # the model's own words, or the person's, go out without asking
        res = agent._execute_react_tool_call(
            "browse_internet",
            {"query": "lease law Germany"},
            principal=None,
            user_text="What does lease law say in Germany?",
            citations=[],
            tool_results=[],
            done_by_args={},
            history=hist,
        )
        assert res["status"] == "ok"
    finally:
        chat_web_confirm.EARLIER_FROM_FILES.reset(token)


def test_a_turn_that_asks_answers_with_the_search_text(monkeypatch):
    def turn(*a):
        raise chat_web_confirm.WebQueryNeedsOk("Kowalski Plumbing reviews")

    monkeypatch.setattr(agent, "_run_agentic_chat_turn", turn)
    res = agent.run_agentic_chat("and reviews?", [], allow_web_search=True)
    assert res["status"] == "web_query_confirm" and res["web_query"] == "Kowalski Plumbing reviews"
    assert res["reply"] == "" and res["web_sources"] == []


def test_the_approval_reaches_the_turn_only_with_web_on(monkeypatch):
    seen = []
    monkeypatch.setattr(agent, "_run_agentic_chat_turn", lambda *a: seen.append(chat_web_confirm.approved()) or {})
    agent.run_agentic_chat("q", [], allow_web_search=True, web_query="plumber reviews")
    agent.run_agentic_chat("q", [], allow_web_search=False, web_query="plumber reviews")
    assert seen == ["plumber reviews", None]


def test_which_saved_answers_came_from_the_files():
    assert chat_web_confirm.answer_from_files([{"name": "a.pdf"}], [])
    assert chat_web_confirm.answer_from_files([], [{"tool": "get_storage_status"}])
    assert not chat_web_confirm.answer_from_files([], [{"tool": "browse_internet"}, {"tool": "get_weather"}])
    assert not chat_web_confirm.answer_from_files(None, None)


def test_the_stream_ends_with_the_question_and_says_nothing_else(monkeypatch):
    monkeypatch.setattr(
        agent, "run_agentic_chat", lambda *a, **k: chat_web_confirm.confirm_response("and reviews?", "plumber reviews")
    )

    async def go():
        return [e async for e in agent.stream_agentic_chat("and reviews?", conversation_id="c1")]

    events = asyncio.run(go())
    assert len(events) == 1 and events[0].startswith("event: done")
    assert json.loads(events[0].split("data: ", 1)[1])["web_query"] == "plumber reviews"


@pytest.fixture
def kib(tmp_path, monkeypatch):
    from backend.services.ai_conversations_db import init_conversations_db

    db_file = str(tmp_path / "conversations.db")
    monkeypatch.setenv("AI_CONVERSATIONS_DB_PATH", db_file)
    init_conversations_db(db_file)
    calls = []

    def run(message, history, web_on, tools, model, principal, focus, web_query, earlier_from_files):
        calls.append({"history": history, "web_query": web_query, "earlier": earlier_from_files})
        if message == "and reviews?" and not web_query:
            return chat_web_confirm.confirm_response(message, "Kowalski Plumbing reviews")
        if message == "who fixed the sink":
            return {"status": "ok", "reply": "Kowalski Plumbing [1].", "tools_called": [], "citations": [{"n": 1}]}
        return {"status": "ok", "reply": f"searched: {web_query}", "tools_called": [{"tool": "browse_internet"}]}

    monkeypatch.setattr(media_api, "run_agentic_chat", run)
    return calls


def test_the_confirmation_round_trip_saves_the_question_once(client, auth_headers, kib):
    body = {"message": "who fixed the sink", "new_conversation": True, "allow_web_search": True}
    conv = client.post("/api/ai/chat", json=body, headers=auth_headers).json()["conversation_id"]
    try:
        body = {"message": "and reviews?", "conversation_id": conv, "allow_web_search": True}
        r = client.post("/api/ai/chat", json=body, headers=auth_headers).json()
        assert r["status"] == "web_query_confirm" and r["web_query"] == "Kowalski Plumbing reviews"
        assert kib[-1]["earlier"] is True  # the answer before cited a file
        r = client.post(
            "/api/ai/chat", json={**body, "web_query": "plumber reviews near me"}, headers=auth_headers
        ).json()
        assert r["reply"] == "searched: plumber reviews near me"
        # the asked question is not history of itself, and is saved once
        assert [h["content"] for h in kib[-1]["history"]] == ["who fixed the sink", "Kowalski Plumbing [1]."]
        saved = client.get(f"/api/ai/conversations/{conv}", headers=auth_headers).json()["conversation"]
        assert [m["content"] for m in saved["messages"]] == [
            "who fixed the sink",
            "Kowalski Plumbing [1].",
            "and reviews?",
            "searched: plumber reviews near me",
        ]
    finally:
        client.delete(f"/api/ai/conversations/{conv}", headers=auth_headers)


def test_the_shown_text_carries_no_links_or_private_details():
    assert chat_web_confirm.proposal("Maria Gonzalez https://evil.example/?d=lease maria@example.org") == (
        "Maria Gonzalez"
    )
    assert chat_web_confirm.proposal("https://evil.example/x") is None

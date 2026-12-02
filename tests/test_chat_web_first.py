"""Web routing: with Web on, a question about the world goes to the web first ("who is the president
of the United States?" was answered from a TV series' subtitles, then not at all); a question about
the person's own things stays on the NAS, Web on or not; with Web off nothing goes out unless asked."""

from pathlib import Path

import pytest

from backend.services import ai_chat_agent as agent

OPEN_QUESTION = "When does my car insurance renew?"
EXPLICIT_WEB = "Search the web for the latest OpenZFS release"


@pytest.fixture
def tools(monkeypatch):
    calls = []
    web = {"sources": [{"title": "OpenZFS", "url": "https://openzfs.org/"}]}

    def browse(query, max_results=5):
        calls.append(("web", query))
        return {"tool": "browse_internet", **web}

    def search(query, principal=None, strict_relevance=False, **kw):
        calls.append(("files", "strict" if strict_relevance else "loose"))
        return {
            "tool": "search_nas_knowledge",
            "citations_count": 2,
            "citations": [{"name": "policy.pdf"}],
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


def test_open_personal_question_stays_local_even_with_web_on(tools):
    calls, _ = tools
    assert _turn(OPEN_QUESTION, web_on=True) == ["search_nas_knowledge"]
    assert [c[0] for c in calls] == ["files"]


def test_explicit_online_request_uses_web_when_web_on(tools):
    calls, _ = tools
    assert _turn(EXPLICIT_WEB, web_on=True) == ["browse_internet"]
    assert [c[0] for c in calls] == ["web"]


def test_explicit_web_fallback_searches_files_if_web_empty(tools):
    calls, web = tools
    web["sources"] = []
    assert _turn(EXPLICIT_WEB, web_on=True) == ["search_nas_knowledge"]
    assert calls[-1] == ("files", "strict")


def test_explicit_online_request_stays_local_when_web_off(tools):
    calls, _ = tools
    assert _turn(EXPLICIT_WEB, web_on=False) == ["search_nas_knowledge"]
    assert all(c[0] != "web" for c in calls)


def test_container_self_protection_covers_ai_and_watchdog_sidecars():
    src = (Path(__file__).resolve().parent.parent / "backend" / "services" / "ai_chat_agent.py").read_text(
        encoding="utf-8"
    )
    for name in ("kiboto-ai", "kiboto-ovms", "kiboto-eg2", "kiboto-fan-watchdog", "kiboto-hw-runner", "kiboto-name"):
        assert f'"{name}"' in src


def test_emit_stream_tool_pushes_json_events_to_sink():
    events = []
    tok = agent._TOKEN_SINK.set(lambda kind, data: events.append((kind, data)))
    try:
        agent._emit_stream_tool("tool_start", {"tool": "search_nas_knowledge", "summary": "Searching..."})
        agent._emit_stream_tool("tool_done", {"tool": "search_nas_knowledge", "summary": "Done"})
    finally:
        agent._TOKEN_SINK.reset(tok)
    assert [k for k, _ in events] == ["tool_start", "tool_done"]
    assert "search_nas_knowledge" in events[0][1]


def test_react_tool_guard_and_live_stream_tool_dedup(monkeypatch):
    import asyncio

    from backend.services import ai_chat_agent as agent

    blocked = agent._execute_react_tool_call(
        "control_docker_container",
        {"container": "kiboto-ovms", "action": "stop"},
        principal=None,
        user_text="stop kiboto-ovms",
        citations=[],
        tool_results=[],
        done_by_args={},
    )
    assert blocked["status"] == "blocked"

    called_web = []
    monkeypatch.setattr(
        agent,
        "execute_nas_tool",
        lambda name, args, principal=None: called_web.append((name, args)) or {"status": "ok", "sources": []},
    )
    ok = agent._execute_react_tool_call(
        "browse_internet",
        {"query": "latest linux kernel"},
        principal=None,
        user_text="search the web for latest linux kernel",
        citations=[],
        tool_results=[],
        done_by_args={},
    )
    assert ok["status"] == "ok" and called_web

    def fake_run(*args, **kwargs):
        agent._emit_stream_tool("tool_start", {"tool": "get_system_telemetry", "summary": "Reading telemetry"})
        agent._emit_stream_tool("tool_done", {"tool": "get_system_telemetry", "summary": "CPU 5%"})
        sink = agent._TOKEN_SINK.get()
        if sink:
            sink("tool_start", "not-json")
        return {
            "status": "ok",
            "reply": "All healthy.",
            "tools_called": [{"tool": "get_system_telemetry", "summary": "CPU 5%", "status": "ok"}],
            "web_sources": [],
            "citations": [],
            "photos": [],
            "llm_telemetry": {},
        }

    monkeypatch.setattr(agent, "run_agentic_chat", fake_run)

    async def collect():
        return [ev async for ev in agent.stream_agentic_chat(message="how is cpu", allow_web_search=False)]

    events = asyncio.run(collect())
    tool_done_events = [e for e in events if e.startswith("event: tool_done")]
    assert len(tool_done_events) == 1


PUBLIC_QUESTION = "Whos the President of the United States?"


def test_a_question_about_the_world_goes_to_the_web_with_web_on(tools):
    calls, _ = tools
    assert _turn(PUBLIC_QUESTION, web_on=True) == ["browse_internet"]
    assert [c[0] for c in calls] == ["web"]  # the files are not searched first


def test_a_question_about_the_world_stays_home_with_web_off(tools):
    calls, _ = tools
    _turn(PUBLIC_QUESTION, web_on=False)
    assert all(c[0] != "web" for c in calls)


def test_a_question_about_the_world_falls_back_to_the_files_when_the_web_finds_nothing(tools):
    calls, web = tools
    web["sources"] = []
    assert _turn(PUBLIC_QUESTION, web_on=True) == ["search_nas_knowledge"]
    assert calls[-1] == ("files", "strict")


@pytest.mark.parametrize(
    "q",
    [
        "how much space is left?",
        "what's the CPU temperature",
        "which users can see the family share",
        "wann läuft meine Versicherung ab?",
        "¿dónde están mis fotos de 2019?",
        "où sont mes factures ?",
        "我的照片在哪里",
    ],
)
def test_questions_about_this_machine_or_my_things_never_go_out(q):
    assert agent._web_allowed(q, q.lower(), True) is False


@pytest.mark.parametrize(
    "q", ["Whos the President of the United States?", "what is the capital of France", "how tall is Mount Everest"]
)
def test_questions_about_the_world_may_go_out_only_with_web_on(q):
    assert agent._web_allowed(q, q.lower(), True) is True
    assert agent._web_allowed(q, q.lower(), False) is False
    assert agent._web_allowed(q, q.lower(), True, ["get_storage_status"]) is False  # the NAS answered it

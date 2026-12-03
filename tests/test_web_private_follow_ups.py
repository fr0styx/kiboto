"""A follow-up never carries an earlier private question to the web.

"Who is?" after "Who's the President of the United States?" searches that question whole; after
"Who is the doctor in my medical records from Dr Patel" it searched that, names and all, with Web
on. The question borrowed from history is checked like this turn's own words."""

import pytest

from backend.services import ai_chat_agent as agent


def _hist(q):
    return [{"role": "user", "content": q}, {"role": "assistant", "content": "I couldn't find that."}]


@pytest.mark.parametrize(
    "prev,follow",
    [
        ("Who is the doctor in my medical records from Dr Patel", "Who is?"),
        ("Who is the doctor in my medical records from Dr Patel", "and now?"),
        ("Who is the doctor in my medical records from Dr Patel", "what about it?"),
        ("what is the balance of my Chase account 4421", "and the rate?"),
        ("which photos of Anna are on the NAS", "who is she?"),
    ],
)
def test_a_private_question_is_never_borrowed(prev, follow):
    q = agent.follow_up_web_query(follow, _hist(prev))
    assert q == follow  # only this turn's words
    assert "Patel" not in q and "Chase" not in q and "Anna" not in q


def test_a_public_question_still_is():
    assert agent.follow_up_web_query("Who is?", _hist("Whos the President of the United States?")) == (
        "Whos the President of the United States"
    )
    assert (
        agent.follow_up_web_query("and the vice president?", _hist("Whos the President of the United States?"))
        == "and the vice president of the United States"
    )


def _react_web(monkeypatch, user_text, history, query):
    seen = []
    monkeypatch.setattr(agent, "model_web_query", lambda q, typed, private: seen.append(private) or (q, False, ""))
    monkeypatch.setattr(agent, "execute_nas_tool", lambda name, args, principal=None: {"tool": name, "status": "ok"})
    res = agent._execute_react_tool_call(
        "browse_internet",
        {"query": query},
        principal=None,
        user_text=user_text,
        citations=[],
        tool_results=[],
        done_by_args={},
        history=history,
    )
    return res, seen


def test_the_model_cannot_search_after_a_question_about_own_things_without_asking(monkeypatch):
    from backend.services import chat_web_confirm

    hist = _hist("Who signed the lease in my documents folder?")
    hist[1]["content"] = "The lease was signed by Maria Gonzalez [1]."
    seen = []
    monkeypatch.setattr(agent, "model_web_query", lambda q, typed, private: seen.append(private) or (q, False, ""))
    with pytest.raises(chat_web_confirm.WebQueryNeedsOk) as asked:  # the person sees the words first
        _react_web(monkeypatch, "Who is that?", hist, "Maria Gonzalez")
    assert asked.value.query == "Maria Gonzalez"
    # once this turn's search was approved, another one carrying those words is refused
    token = chat_web_confirm.APPROVED.set("lease law")
    try:
        res, seen = _react_web(monkeypatch, "Who is that?", hist, "Maria Gonzalez")
    finally:
        chat_web_confirm.APPROVED.reset(token)
    assert res["status"] == "blocked"
    # and the earlier turns are given to the shingle check as private text
    assert any("Maria Gonzalez" in p for p in seen[0])


def test_the_model_may_search_a_public_follow_up(monkeypatch):
    res, _ = _react_web(monkeypatch, "Who is?", _hist("Whos the President of the United States?"), "US president")
    assert res["status"] == "ok"


def test_a_failed_web_search_gets_a_prompt_that_forbids_stale_facts(monkeypatch):
    monkeypatch.setattr(agent, "resolve_model_runtime_accelerator", lambda m, host_accel=None: {})
    monkeypatch.setattr(agent, "read_total_ram_bytes", lambda: 8 * 1024**3)
    monkeypatch.setattr(agent, "build_llm_recommendations", lambda **kw: {"models": []})
    token = agent._WEB_FOUND_NOTHING.set(True)
    try:
        _a, msgs, _i, _r = agent._turn_build_prompt(
            accel={},
            active_model="Qwen3-4B",
            clean_msg="Who is the president?",
            history=[],
            is_self_identity=False,
            tool_results=[],
            web_sources=[],
        )
    finally:
        agent._WEB_FOUND_NOTHING.reset(token)
    system = msgs[0]["content"]
    assert "found nothing" in system and "Today is " in system and "as of my latest information" in system
    assert "own internal knowledge" not in system

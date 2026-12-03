"""Ask Kib with Web on answers from what the web gave it: a country's leaders reach the model by
name, a bare follow-up searches the question it follows, and the model is told not to fill current
facts in from its own (older) knowledge.

Found on a phone: "Who is?" after "Who's the President of the United States?" searched "Who is of
the United States", found the article on the country, whose infobox names the president through a
template ({{Current leader|United States|President}}), so the model was given "President" with no
name, said the source didn't mention one, and answered "Joe Biden" from memory."""

import io
import json

from backend.services import ai_chat_agent as agent
from backend.services import chat_web_tools as web

US_INFOBOX = (
    "{{Infobox country\n"
    "| leader_title1 = [[President of the United States|President]]\n"
    "| leader_name1 = {{Current leader|United States|President}}\n"
    "| leader_title2 = [[Vice President of the United States|Vice President]]\n"
    "| leader_name2 = {{Incumbent VPOTUS}}\n"
    "| capital = [[Washington, D.C.]]\n}}"
)
HISTORY = [
    {"role": "user", "content": "Whos the President of the United States?"},
    {"role": "assistant", "content": "I couldn't find that in the indexed files."},
]


def test_templated_leader_fields_are_found_and_expanded(monkeypatch):
    fields = web.templated_fields(US_INFOBOX)
    assert fields == {
        "leader_name1": "{{Current leader|United States|President}}",
        "leader_name2": "{{Incumbent VPOTUS}}",
    }
    asked = []

    def urlopen(req, timeout=0):
        asked.append(req.full_url)
        sep = "\n@@KIBOTO@@\n"
        body = {"expandtemplates": {"wikitext": f"[[Donald Trump]]{sep}[[JD Vance]]"}}
        return io.BytesIO(json.dumps(body).encode())

    monkeypatch.setattr(web.urllib.request, "urlopen", urlopen)
    got = web.expand_templates(fields, "United States", {})
    assert got == {"leader_name1": "Donald Trump", "leader_name2": "JD Vance"}
    assert len(asked) == 1 and "action=expandtemplates" in asked[0]  # one request for all of them


def test_each_leader_reaches_the_model_with_its_title():
    ibox = web._extract_wikipedia_infobox_facts(US_INFOBOX)
    assert ibox["leader_title1"] == "President" and "leader_name1" not in ibox  # a template: no text
    ibox.update({"leader_name1": "Donald Trump", "leader_name2": "JD Vance"})
    assert web.leader_lines(ibox) == ["President: Donald Trump", "Vice President: JD Vance"]


def test_a_bare_follow_up_searches_the_question_it_follows():
    assert agent.follow_up_web_query("Who is?", HISTORY) == "Whos the President of the United States"
    assert agent.follow_up_web_query("and now?", HISTORY) == "Whos the President of the United States"
    # a follow-up with a subject of its own keeps it; one with its own noun takes only the subject
    assert (
        agent.follow_up_web_query("and the vice president?", HISTORY) == "and the vice president of the United States"
    )
    assert agent.follow_up_web_query("who is the president of France", HISTORY) == "who is the president of France"
    assert agent.follow_up_web_query("Who is?", []) == "Who is?"


def test_the_web_prompt_gives_the_date_and_forbids_answers_from_memory(monkeypatch):
    monkeypatch.setattr(agent, "resolve_model_runtime_accelerator", lambda m, host_accel=None: {})
    monkeypatch.setattr(agent, "read_total_ram_bytes", lambda: 8 * 1024**3)
    monkeypatch.setattr(agent, "build_llm_recommendations", lambda **kw: {"models": []})
    sources = [{"title": "United States — Wikipedia", "url": "https://en.wikipedia.org/wiki/United_States"}]
    results = [{"tool": "browse_internet", "status": "ok", "sources": sources}]
    _accel, msgs, _info, _ram = agent._turn_build_prompt(
        accel={},
        active_model="Qwen3-4B",
        clean_msg="Who is the president of the United States?",
        history=[],
        is_self_identity=False,
        tool_results=results,
        web_sources=sources,
    )
    system = msgs[0]["content"]
    assert "Today is " in system
    assert "don't fill it in from your own knowledge" in system
    assert "as of my latest information" in system  # named so the model doesn't write it

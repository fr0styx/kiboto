"""Ask Kib goes to the web only when asked in so many words, or for a lookup of something public.
A bare "online", "internet", "browse" or "Google" in a question about the NAS keeps it on the NAS."""

import pytest

from backend.services import ai_chat_agent as agent


@pytest.mark.parametrize(
    "q",
    [
        "Is my Plex server online?",
        "What's my internet provider account number?",
        "Browse my holiday photos",
        "Find my Google Takeout export",
        "look up my latest tax bill",
        "search for my webcam recording from yesterday",
        "show the latest photos",
        "openwebui container logs",
        "is the web server container running",
    ],
)
def test_questions_about_the_nas_stay_on_it(q):
    assert agent._explicitly_asked_for_web(q, q.lower()) is False
    assert agent.asked_for_web(q) is False


@pytest.mark.parametrize(
    "q",
    [
        "look up the latest kernel release",
        "search for news about OpenZFS",
        "search the web for the warranty of this TV",
        "can you google it",
        "what does Wikipedia say about ZFS",
        "check https://example.com/status",
        "bitte im internet nach Debian 13 suchen",
        "buscar en la web noticias de Linux",
        "帮我上网查一下今天的汇率",
    ],
)
def test_asking_for_the_web_reaches_it(q):
    assert agent._explicitly_asked_for_web(q, q.lower()) is True

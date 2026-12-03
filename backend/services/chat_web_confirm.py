"""Ask Kib: a web search that would carry words from somewhere else than this message asks first.

With Web ticked, a search right after an answer from the person's files could take words from that
answer (or from the question before, or from the files themselves) to the search engine. Before such
a search Kib stops and answers `web_query_confirm` with the exact search text; the page shows it in
an editable field, and the person sends it as it is, edits it, or cancels. The next request carries
the approved text (`web_query`), which is searched exactly as approved. A search made only of the
person's own words in this message does not ask.
"""

from __future__ import annotations

import contextvars
import re
from typing import Any

from backend.services.ai_safeguards import MAX_WEB_QUERY_CHARS, safe_web_query

STATUS = "web_query_confirm"
MAX_APPROVED_CHARS = 300

# The search text the person approved for this turn (None: nothing approved yet)
APPROVED: contextvars.ContextVar[str | None] = contextvars.ContextVar("kiboto_ai_web_query_ok", default=None)
# Whether the answer before this turn came from the person's files or this NAS (its citations and
# tools, from the saved conversation). Set for each turn by ai_chat_agent.run_agentic_chat: True when
# the conversation isn't saved (the page's own history can't tell).
EARLIER_FROM_FILES: contextvars.ContextVar[bool] = contextvars.ContextVar("kiboto_ai_earlier_files", default=False)
# What a web, weather or calculator answer used: nothing of the person's
OUTSIDE_TOOLS = frozenset({"browse_internet", "get_weather", "calculate"})

# Words that carry nothing of an earlier answer: asking words and the small words around them
_COMMON = frozenset(
    [
        "who",
        "whom",
        "whose",
        "what",
        "whats",
        "which",
        "where",
        "when",
        "why",
        "how",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "am",
        "it",
        "its",
        "he",
        "she",
        "they",
        "them",
        "him",
        "her",
        "his",
        "hers",
        "their",
        "this",
        "that",
        "these",
        "those",
        "so",
        "and",
        "or",
        "but",
        "then",
        "now",
        "today",
        "currently",
        "again",
        "please",
        "tell",
        "me",
        "about",
        "the",
        "a",
        "an",
        "do",
        "does",
        "did",
        "can",
        "could",
        "of",
        "in",
        "on",
        "at",
        "to",
        "for",
        "from",
        "with",
        "by",
        "as",
        "is",
        "not",
        "no",
        "yes",
        "there",
        "here",
        "my",
        "your",
        "our",
        "us",
        "we",
        "you",
        "i",
        "any",
        "some",
        "more",
        "most",
        "latest",
        "new",
        "news",
        "info",
        "information",
        "search",
        "look",
        "up",
        "find",
        "web",
    ]
)


class WebQueryNeedsOk(Exception):
    """This turn would search the web for words that are not all the person's own in this message."""

    def __init__(self, query: str):
        self.query = query
        super().__init__(query)


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"\w+", str(text or "").lower()) if len(w) > 1 and w not in _COMMON}


def borrowed_words(query: str, user_text: str) -> list[str]:
    """The words of a search that are not in what the person typed this turn."""
    return sorted(_words(query) - _words(user_text))


def approved() -> str | None:
    q = APPROVED.get()
    return " ".join(q.split())[:MAX_APPROVED_CHARS] if q and q.strip() else None


_URL = re.compile(r"https?://\S+", re.I)


def proposal(query: str) -> str | None:
    """The search text to show the person: the query without links (a link can carry data in its
    path), addresses, paths, long numbers or keys (what safe_web_query removes), None when nothing
    is left."""
    safe, _why = safe_web_query(_URL.sub(" ", str(query or "")))
    return safe[:MAX_WEB_QUERY_CHARS] if safe else None


def answer_from_files(citations: list[Any] | None, tools_called: list[Any] | None) -> bool:
    """Whether a saved answer drew on the person's files or this NAS: it cited files, or a tool
    other than the web, the weather or the calculator ran for it."""
    if citations:
        return True
    names = {str(t.get("tool") or t.get("name") or "") if isinstance(t, dict) else str(t) for t in tools_called or []}
    return bool(names - OUTSIDE_TOOLS - {""})


def ask_unless_own(query: str, user_text: str) -> str:
    """The query, unless it borrows words from the question before an answer from the files: then
    WebQueryNeedsOk with it (a search of the person's own words this turn never asks)."""
    if EARLIER_FROM_FILES.get() and borrowed_words(query, user_text):
        shown = proposal(query)
        if shown:
            raise WebQueryNeedsOk(shown)
    return query


def from_private(query: str, user_text: str, private_texts: list[str]) -> bool:
    """Whether a search the model asks for takes words (not in this message) from earlier answers,
    tool results or the person's files."""
    extra = set(borrowed_words(query, user_text))
    if not extra:
        return False
    seen: set[str] = set()
    for text in private_texts:
        seen |= _words(text)
        if extra & seen:
            return True
    return False


def confirm_response(clean_msg: str, query: str, active_model: str = "") -> dict[str, Any]:
    """The answer that asks: no reply yet, the exact search text to approve."""
    return {
        "status": STATUS,
        "message": clean_msg,
        "web_query": query,
        "reply": "",
        "reply_markdown": "",
        "active_model": active_model,
        "web_allowed": True,
        "tools_called": [],
        "tool_names": [],
        "tool_results": [],
        "web_sources": [],
        "citations": [],
        "photos": [],
    }


def drop_asked_turn(history: list[dict[str, Any]] | None, message: str) -> list[dict[str, Any]]:
    """The saved conversation, without the question this approval answers: it was saved when Kib
    asked, and the approved turn is that same question again."""
    turns = list(history or [])
    if turns and turns[-1].get("role") == "user" and str(turns[-1].get("content") or "").strip() == message.strip():
        turns.pop()
    return turns

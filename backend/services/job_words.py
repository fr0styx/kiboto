"""A job's detail line with the key of its words (A11-UX-5): the English is the string itself, for
logs and older pages; `key` and `params` let the Jobs app say it in the reader's language, with the
numbers in their format. A pass's progress callback returns one of these in place of a plain str."""

from __future__ import annotations

from typing import Any


class Words(str):
    """English words that also carry their message key and its values."""

    key: str
    params: dict[str, Any]

    # key has a default: a copy (deepcopy, pickle) makes the string again from its English alone, then
    # puts the key and values back from the object's own state
    def __new__(cls, english: str, key: str = "", **params: Any) -> Words:
        words = super().__new__(cls, english)
        words.key = key
        words.params = params
        return words


def detail_fields(detail: str) -> dict[str, Any]:
    """detail_id and detail_params for a Job from a detail line: empty for plain English."""
    if isinstance(detail, Words):
        return {"detail_id": detail.key, "detail_params": dict(detail.params)}
    return {"detail_id": "", "detail_params": {}}

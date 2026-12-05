"""The age limit as Kib's search and chat apply it to what the index finds (OS9-FILESMEDIA-17).

The video modules sit above the index (they import its search), so the index can't import them:
video_ratings sets `check_for` when it is loaded, and the index's search asks it."""

from collections.abc import Callable
from typing import Any

PathCheck = Callable[[str], bool]


def _nobody(_principal: Any) -> PathCheck | None:
    return None


# principal -> path check (True: they may see it) for a person with an age limit; None for everyone
# else. Until video_ratings is loaded nobody has one.
check_for: Callable[[Any], PathCheck | None] = _nobody

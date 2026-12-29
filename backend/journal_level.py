"""How serious a line of Kiboto's own log is, told to the system's journal (Kiboto OS).

systemd reads a line from a service as "info" unless it starts with <3> (error) or <4> (warning), so
the journal had every line of Kiboto's as info, an error too. Under systemd each line gets that mark;
anywhere else, in a container or a terminal, nothing changes.

Core layer: imports nothing of Kiboto's."""

from __future__ import annotations

import logging
import os
import sys


def to_journal() -> bool:
    """Whether what this process writes to stderr goes straight into the journal."""
    try:
        here = os.fstat(sys.stderr.fileno())
    except (OSError, ValueError, AttributeError):
        return False
    return os.environ.get("JOURNAL_STREAM") == f"{here.st_dev}:{here.st_ino}"


def mark(level: int) -> str:
    return "<3>" if level >= logging.ERROR else "<4>" if level >= logging.WARNING else "<6>"


class JournalFormatter(logging.Formatter):
    """Another formatter's text with the mark in front of its lines. A traceback is an entry a line: its
    first and last line say what happened, those between stay "info"."""

    def __init__(self, inner: logging.Formatter) -> None:
        super().__init__()
        self.inner = inner

    def format(self, record: logging.LogRecord) -> str:
        first, *rest = self.inner.format(record).split("\n")
        marked = [mark(record.levelno) + first, *(f"<6>{line}" for line in rest)]
        if len(rest) > 1 and record.exc_info:
            marked[-1] = mark(record.levelno) + rest[-1]
        return "\n".join(marked)


def mark_lines(root: logging.Logger) -> None:
    """The mark for each handler of `root` that writes to stderr; no other handler, and nothing elsewhere."""
    if not to_journal():
        return
    for handler in root.handlers:
        inner = handler.formatter or logging.Formatter()
        if getattr(handler, "stream", None) is sys.stderr and not isinstance(inner, JournalFormatter):
            handler.setFormatter(JournalFormatter(inner))

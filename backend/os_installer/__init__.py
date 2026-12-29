"""Kiboto's own installer: the questions in front of Debian's installer (docs/adr/0027-fast-os-install.md)."""


def stick_imports() -> str:
    """Even a fresh, isolated interpreter needs the questions shipped on the stick.

    The native application on it may predate these questions. Use only the search
    paths set at start by the stick. No answers belong on a command line.
    """
    import sys

    import backend

    return (
        f"import sys; sys.path[:0] = {sys.path!r}; import backend; backend.__path__[:] = {list(backend.__path__)!r}; "
    )

"""Prepares a version's Python code once, when it is put in place (Kiboto OS).

Python keeps a prepared copy of each file it imports (its bytecode, in `__pycache__`) and reads that
the next time. Kiboto runs as a user who may not write its own code (web_user.py), so nothing ever
kept those copies and every start prepared most files again. This does it once for a whole release:

* the updater runs it while a new version is made ready, and before going back to a kept one;
* the root service's unit runs it before anything of Kiboto starts, which covers a first install,
  an update an older version made, and a machine that lost power in between.

It is a script of its own, run with the release's own Python and nothing of Kiboto imported, so it
also prepares a release from before it. The copies carry each source file's time and size and Python
looks at both, so a changed file is never run from an old copy; a release's folder is new for every
version anyway. A failure is said and nothing more: Kiboto then starts as it did before.

A copy cut short is worse than none: Python takes it for a whole one and the import fails at every
start. So what an unfinished run left is removed first, each copy is read back before the mark is
written, and nothing is started that cannot be marked, or with little space free. The mark counts the
tries: a machine where this never comes to its end stops trying, and does not wait at every start.
"""

import compileall
import contextlib
import ctypes
import fcntl
import importlib.util
import marshal
import os
import sys
from collections.abc import Iterator

MARK = ".prepared"  # beside the copies it speaks for, so it goes when they go
WORKERS = 0  # as many as the processor has cores
SPARE = 300 * 1024 * 1024  # stays free on the system disk beside the copies, which are about as big as the code
TRIES = 3  # runs of one version that did not come to their end before it is left alone
_HEAD = 16  # a copy's first bytes: Python's version, the source's time and size


def _parts(rel: str) -> list[tuple[str, str]]:
    """(folder, where its mark is) of a release: Kiboto's code, and the packages it runs with."""
    venv = os.path.realpath(os.path.join(rel, "venv"))
    here = f"python{sys.version_info[0]}.{sys.version_info[1]}"
    return [
        (os.path.join(rel, "backend"), os.path.join(rel, "backend", "__pycache__", MARK)),
        (os.path.join(venv, "lib", here, "site-packages"), os.path.join(venv, MARK)),
    ]


def _marked(mark: str) -> tuple[bool, int]:
    """(prepared for this Python, how many runs began and did not end)."""
    try:
        with open(mark, encoding="utf-8") as f:
            said = f.read().split()
    except (OSError, ValueError):
        return False, 0
    if said == [sys.implementation.cache_tag]:
        return True, 0
    if len(said) == 3 and said[:2] == [sys.implementation.cache_tag, "try"] and said[2].isdigit():
        return False, int(said[2])
    return False, 0


def _mark(mark: str, words: str) -> None:
    os.makedirs(os.path.dirname(mark), exist_ok=True)
    with open(mark, "w", encoding="utf-8") as f:
        f.write(f"{sys.implementation.cache_tag}{words}\n")


def _sources(folder: str) -> list[str]:
    found = []
    for here, _, names in os.walk(folder):
        found += [os.path.join(here, n) for n in names if n.endswith(".py")]
    return [p for p in found if os.path.isfile(p)]


def _remove_copies(folder: str) -> list[str]:
    """Removes every copy, half-written ones too; returns those that could not be. In a folder that
    takes no changes a copy is emptied instead: Python passes over an empty one."""
    left = []
    for here, _, names in os.walk(folder):
        if os.path.basename(here) != "__pycache__":
            continue
        for path in (os.path.join(here, n) for n in names if ".pyc" in n):
            try:
                os.remove(path)
            except OSError:
                try:
                    os.truncate(path, 0)
                except OSError:
                    left.append(path)
    return left


def _is_whole(copy: str) -> bool:
    try:
        with open(copy, "rb") as f:
            raw = f.read()
        marshal.loads(raw[_HEAD:])
        return raw[:4] == importlib.util.MAGIC_NUMBER
    except (OSError, ValueError, EOFError, TypeError):
        return False


def _compiles(source: str) -> bool:
    try:
        with open(source, "rb") as f:
            compile(f.read(), source, "exec", dont_inherit=True)
        return True
    except (OSError, SyntaxError, ValueError, RecursionError, MemoryError):
        return False


def _not_whole(folder: str, own: bool) -> str:
    """The first source without a whole copy, or "". compileall says only that something went wrong,
    and a package's own broken example file is not Kiboto's to mend."""
    for source in _sources(folder):
        if not _is_whole(importlib.util.cache_from_source(source)) and (own or _compiles(source)):
            return source
    return ""


def _on_disk(folder: str) -> None:
    """The copies reach the disk before the mark does: a power cut could leave half a file behind,
    which Python takes for a whole one. syncfs writes only the disk the folder is on, so it wakes no
    sleeping drive."""
    libc = ctypes.CDLL(None, use_errno=True)
    fd = os.open(folder, os.O_RDONLY)
    try:
        if libc.syncfs(fd) != 0:
            raise OSError(ctypes.get_errno(), "the disk could not be written")
    finally:
        os.close(fd)


def _prepare_part(folder: str, mark: str, own: bool, tries: int) -> str:
    """Prepares one folder; returns what went wrong, or ""."""
    if left := _remove_copies(folder):
        return f"{left[0]} could not be removed"
    if tries >= TRIES:
        return f"{folder}: it did not come to its end {tries} times and is not tried again"
    free = os.statvfs(folder)
    need = sum(os.path.getsize(p) for p in _sources(folder)) + SPARE
    if free.f_bavail * free.f_frsize < need:
        return f"{folder}: less than {need // 1024 // 1024} MB is free on the system disk"
    _mark(mark, f" try {tries + 1}")  # where not even this can be written, nothing is begun
    try:
        compileall.compile_dir(folder, maxlevels=30, quiet=2, force=True, workers=WORKERS)
        if wrong := _not_whole(folder, own):
            raise OSError(f"{wrong} has no whole copy")
        _on_disk(folder)
        _mark(mark, "")
    except (OSError, ValueError, RuntimeError, AttributeError) as e:
        _remove_copies(folder)  # Kiboto starts now, and not from what may be half a file
        return f"{folder}: {e}"
    return ""


@contextlib.contextmanager
def _one_run(rel: str) -> Iterator[None]:
    """One run on a release at a time: a second one could mark as done what the first has not yet
    brought to the disk. It waits, and then finds the mark. The lock ends with this process: the
    workers forked from it close their copy of it, or one left behind would hold it."""
    fd = os.open(rel, os.O_RDONLY)
    inside = True

    def not_the_workers() -> None:
        if inside:
            os.close(fd)

    os.register_at_fork(after_in_child=not_the_workers)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        inside = False
        os.close(fd)


def prepare(rel: str) -> list[str]:
    """Prepares what is not marked as prepared; returns what went wrong, one line each."""
    try:
        with _one_run(rel):
            return _prepare(rel)
    except OSError as e:
        return [f"{rel}: {e}"]


def _prepare(rel: str) -> list[str]:
    wrong = []
    for own, (folder, mark) in zip((True, False), _parts(rel), strict=True):
        done, tries = _marked(mark)
        if done:
            continue
        if not os.path.isdir(folder):
            wrong.append(f"{folder} is not there")
            continue
        try:
            said = _prepare_part(folder, mark, own, tries)
        except OSError as e:
            said = f"{folder}: {e}"
        if said:
            wrong.append(said)
    return wrong


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: prepared_code.py <release folder>", file=sys.stderr)
        return 2
    os.umask(0o022)  # Kiboto's own user reads what root writes here, whatever umask called it
    with contextlib.suppress(OSError):
        os.nice(5)  # an update prepares the new version while the running one still serves
    wrong = prepare(os.path.realpath(argv[1]))
    for line in wrong:
        print(f"Kiboto's code could not be prepared ahead ({line}); it starts a little slower", file=sys.stderr)
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

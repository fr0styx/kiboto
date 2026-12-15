"""A stand-in for backend.door.call that keeps the door's own contract (A11-QA-15).

Tests that fake the door used `lambda op, **a: ...`, which takes any arguments: a call site whose
argument was renamed passed every such test and failed only on Kiboto OS ("takes …"). `DoorFake`
first sends each call through what the door itself checks (host_door._checked: the operation
exists, exactly its arguments, each of its types), after the same JSON round trip the socket does,
and only then answers. A refused call raises the door's own refusal (door.DoorError, kind "") and
is kept in `refused`, so a test fails on it even when the code under test swallows the error:

    fake = door_fake(lambda op, **a: True)
    ...
    assert fake.calls == [("samba.reload", {...})]
"""

from __future__ import annotations

import json
from collections.abc import Callable
from typing import Any

import pytest


class DoorFake:
    def __init__(self, answer: Callable[..., Any] | Any = None) -> None:
        self.answer = answer
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.refused: list[str] = []

    def __call__(self, op: str, *, timeout: float | None = None, sock: str | None = None, **args: Any) -> Any:
        from backend import door
        from backend.services import host_door

        sent = json.loads(json.dumps({"op": op, "args": args}))  # what the socket carries
        try:
            host_door._checked(sent)
        except ValueError as e:
            self.refused.append(f"{op}: {e}")
            raise door.DoorError(str(e)) from None
        self.calls.append((op, args))
        return self.answer(op, **args) if callable(self.answer) else self.answer


@pytest.fixture
def door_fake(monkeypatch):
    """`door_fake(answer)`: door.call replaced by a DoorFake (and the door made available); the test
    fails at its end when any call broke the door's contract."""
    from backend import door

    made: list[DoorFake] = []

    def make(answer: Callable[..., Any] | Any = None) -> DoorFake:
        fake = DoorFake(answer)
        made.append(fake)
        monkeypatch.setattr(door, "available", lambda sock=None, **_kw: True)
        monkeypatch.setattr(door, "call", fake)
        return fake

    yield make
    broken = [r for fake in made for r in fake.refused]
    assert not broken, f"calls the door would refuse: {broken}"

"""
Kiboto JSON serialization, on Python's standard `json`.

orjson was dropped in December 2026: its newest release (3.13.0) has open memory-safety advisories in
dumps() and loads() with no fixed version (PYSEC-2026-4403 to -4406), and every API answer went through
it. This module keeps what the app relied on orjson for: compact output in UTF-8, NaN and Infinity as
null, non-string dict keys as strings, and numpy values, dates, UUIDs, enums and dataclasses serialized.
"""

import dataclasses
import datetime as _dt
import enum
import json
import math
import uuid
from collections.abc import Callable
from typing import Any

from starlette.responses import JSONResponse


def _serialize_default(obj: Any) -> Any:
    """For objects json cannot serialize itself."""
    if hasattr(obj, "model_dump"):  # Pydantic v2
        return obj.model_dump()
    if isinstance(obj, (_dt.datetime, _dt.date, _dt.time)):
        return obj.isoformat()
    if isinstance(obj, uuid.UUID):
        return str(obj)
    if isinstance(obj, enum.Enum):
        return obj.value
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return dataclasses.asdict(obj)
    tolist = getattr(obj, "tolist", None)
    if tolist is not None and hasattr(obj, "dtype"):  # numpy arrays and numpy numbers
        return tolist()
    as_dict = getattr(obj, "dict", None)
    if callable(as_dict):  # Pydantic v1
        return as_dict()
    if isinstance(obj, (set, frozenset)):
        return list(obj)
    if isinstance(obj, (bytes, bytearray, memoryview)):
        return bytes(obj).decode("utf-8", errors="replace")
    if hasattr(obj, "__str__"):
        return str(obj)
    raise TypeError(f"Object of type {type(obj).__name__} is not JSON serializable")


def _key(k: Any) -> str:
    if isinstance(k, str):
        return k
    if isinstance(k, bool):
        return "true" if k else "false"
    if k is None:
        return "null"
    if isinstance(k, enum.Enum):
        return str(k.value)
    if isinstance(k, (_dt.datetime, _dt.date, _dt.time)):
        return k.isoformat()
    return str(k)


def _clean(obj: Any) -> Any:
    """Non-string dict keys become strings and NaN or Infinity become None, all the way down."""
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {_key(k): _clean(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_clean(v) for v in obj]
    return obj


def _encode(obj: Any, handler: Callable[[Any], Any]) -> bytes:
    # Almost every answer has string (or int) keys and no NaN: json.dumps takes it as it is, and the
    # copy _clean makes in pure Python (most of the cost, A11-PERF-13) is skipped. allow_nan=False
    # makes NaN or Infinity raise ValueError and a key json refuses (a date, an Enum) raises
    # TypeError; only then is everything cleaned first, with the same output as always.
    try:
        text = json.dumps(obj, default=handler, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (ValueError, TypeError):  # cleaned below; a value nothing can serialize raises there again
        text = None
    if text is None:

        def deep(o: Any) -> Any:
            # what the handler returns (a numpy array's list, a dataclass's dict) is cleaned too
            return _clean(handler(o))

        text = json.dumps(_clean(obj), default=deep, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return text.encode("utf-8")


def dumps_bytes(obj: Any, default: Callable[[Any], Any] | None = None) -> bytes:
    """Serializes a Python object to JSON bytes."""
    return _encode(obj, default or _serialize_default)


def dumps(obj: Any, default: Callable[[Any], Any] | None = None) -> str:
    """Serializes a Python object to a JSON string."""
    return dumps_bytes(obj, default=default).decode("utf-8")


def loads(data: Any) -> Any:
    """Deserializes JSON string or bytes to Python objects."""
    return json.loads(data)


class FastJSONResponse(JSONResponse):
    """The app's default response class.

    Unlike Starlette's JSONResponse, NaN and Infinity become null instead of raising (a sensor
    reading parsed as float("nan") must not turn /api/stats into a 500), non-string dict keys
    become strings, and numpy values, dates and UUIDs serialize.
    """

    def render(self, content: Any) -> bytes:
        return _encode(content, _serialize_default)

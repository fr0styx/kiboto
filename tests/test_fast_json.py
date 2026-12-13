"""
Unit tests for backend/fast_json.py (Python's json since orjson was dropped):
integer dict key sanitization, NaN as null, and non-serializable object conversion.
"""

import math
import warnings

from backend.fast_json import FastJSONResponse, dumps, dumps_bytes, loads


def test_fast_json_roundtrip():
    data = {
        "status": "healthy",
        "cpu_temp": 42.5,
        "active_disks": ["sda", "sdb", "sdc"],
        "nested": {"fans": [1200, 1500], "zero_rpm": True},
    }
    serialized = dumps(data)
    assert isinstance(serialized, str)
    deserialized = loads(serialized)
    assert deserialized == data


def test_fast_json_integer_dict_keys():
    # SMART metrics attribute maps have integer IDs (e.g. 194, 5, 197)
    smart_map = {
        194: {"name": "Temperature_Celsius", "raw": 38},
        5: {"name": "Reallocated_Sector_Ct", "raw": 0},
        197: {"name": "Current_Pending_Sector", "raw": 0},
    }
    serialized = dumps(smart_map)
    assert isinstance(serialized, str)
    deserialized = loads(serialized)
    # Integer keys are safely converted to strings by fast_json
    assert deserialized["194"]["raw"] == 38
    assert deserialized["5"]["raw"] == 0


def test_fast_json_set_and_bytes_handling():
    data = {
        "tags": {"nas", "storage", "zettlab"},
        "signature": b"header_magic",
    }
    raw_bytes = dumps_bytes(data)
    assert isinstance(raw_bytes, bytes)
    deserialized = loads(raw_bytes)
    assert sorted(deserialized["tags"]) == ["nas", "storage", "zettlab"]
    assert deserialized["signature"] == "header_magic"


def test_fast_json_response_keeps_what_orjson_gave():
    """The bytes FastAPI's ORJSONResponse gave: compact UTF-8, NaN and Infinity as null, int keys as text."""
    payload = {
        "cpu": {"temp": math.nan, "util": 12.25, "load_avg": [0.5, math.inf, -math.inf]},
        194: {"raw": 38},
        "name": "Zettlab D8 \u00fc",
        "big": 2**40,
    }
    body = FastJSONResponse(payload).body
    assert body == (
        '{"cpu":{"temp":null,"util":12.25,"load_avg":[0.5,null,null]},"194":{"raw":38},'
        '"name":"Zettlab D8 \u00fc","big":1099511627776}'
    ).encode("utf-8")
    assert loads(body)["cpu"] == {"temp": None, "util": 12.25, "load_avg": [0.5, None, None]}


def test_fast_json_dates_uuids_enums_dataclasses_and_nan_inside_them():
    import dataclasses
    import datetime as dt
    import enum
    import uuid

    class Kind(enum.Enum):
        DISK = "disk"

    @dataclasses.dataclass
    class Reading:
        kind: Kind
        value: float

    when = dt.datetime(2026, 12, 13, 15, 30, 0, tzinfo=dt.UTC)
    out = loads(
        dumps(
            {
                "at": when,
                "day": when.date(),
                "id": uuid.UUID(int=1),
                "kind": Kind.DISK,
                "reading": Reading(Kind.DISK, math.nan),
                True: 1,
                None: 2,
            }
        )
    )
    assert out["at"] == "2026-12-13T15:30:00+00:00" and out["day"] == "2026-12-13"
    assert out["id"] == "00000000-0000-0000-0000-000000000001"
    assert out["kind"] == "disk"
    assert out["reading"] == {"kind": "disk", "value": None}
    assert out["true"] == 1 and out["null"] == 2


def test_no_orjson_is_imported():
    """orjson stays out until a release fixes PYSEC-2026-4403 to -4406."""
    from pathlib import Path

    import backend.fast_json as fj

    assert "orjson" not in vars(fj)
    root = Path(fj.__file__).resolve().parents[1]
    for name in ("requirements.txt", "requirements.lock", "requirements-dev.lock", "pyproject.toml"):
        assert "orjson" not in (root / name).read_text(encoding="utf-8"), name


def test_app_default_response_is_not_deprecated(client, auth_headers):
    """No FastAPI deprecation warning from the default response class (issue #29)."""
    import app as app_module

    assert app_module.app.router.default_response_class is FastJSONResponse
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        r = client.get("/api/lcd_status", headers=auth_headers)
    assert r.status_code == 200
    assert not [w for w in caught if "ORJSONResponse" in str(w.message)]

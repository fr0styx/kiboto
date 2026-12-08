"""Performance's Over time chart opens on the group the person chose last, on every device (8 Dec)."""

import pytest
from pydantic import ValidationError

from backend.api.auth import MyPreferences


def test_the_chart_group_is_one_of_the_persons_preferences():
    for group in ("system", "disks", "network", "fans"):
        assert MyPreferences(perf_group=group).model_dump()["perf_group"] == group
    assert MyPreferences().perf_group is None  # not sent: not changed


def test_only_a_real_group_is_kept():
    with pytest.raises(ValidationError):
        MyPreferences(perf_group="all")  # "All" is gone

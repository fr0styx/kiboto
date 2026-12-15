"""A11-QA-7: tests never reach a real Docker socket, even on a machine whose environment still
names it under the variable's old (pre-rename) name, which config reads for older installs."""

import os

from backend import config, legacy_names


def test_the_old_name_set_on_the_machine_does_not_reach_the_tests(monkeypatch):
    old = legacy_names.old_env_name("KIBOTO_DOCKER_SOCK")
    assert old and old != "KIBOTO_DOCKER_SOCK"
    # what conftest's autouse guard left: neither name set, the sandbox's raw socket in use
    assert old not in os.environ and "KIBOTO_DOCKER_SOCK" not in os.environ
    assert "no-such-door" in config.docker_sock()


def test_config_still_reads_the_old_name_for_older_installs(monkeypatch, tmp_path):
    """The fallback stays in the product: a Companion container made from a pre-rename template
    carries only the old name; the guard above is what keeps tests away from it."""
    old = legacy_names.old_env_name("KIBOTO_DOCKER_SOCK") or ""
    fake = str(tmp_path / "not-a-socket.sock")
    monkeypatch.setenv(old, fake)
    assert config.docker_sock() == fake

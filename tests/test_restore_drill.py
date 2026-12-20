"""The ordinary test suite must never start the Docker restore exercise."""

from unittest.mock import Mock

import pytest

from scripts.restore_drill import run as drill


def test_restore_drill_requires_opt_in(monkeypatch, capsys):
    docker = Mock(side_effect=AssertionError("unexpected Docker call"))
    monkeypatch.setattr(drill, "docker", docker)
    with pytest.raises(SystemExit) as exc:
        drill.main([])
    assert exc.value.code == 2
    drill.main(["--images", "--engine", "postgres"])
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 2 and all("@sha256:" in line for line in lines)
    assert lines[0].startswith("gitea/gitea@") and lines[1].startswith("postgres@")
    docker.assert_not_called()


def test_restore_drill_refuses_remote_docker(monkeypatch):
    monkeypatch.delenv("DOCKER_CONTEXT", raising=False)
    monkeypatch.setenv("DOCKER_HOST", "ssh://example.invalid")
    monkeypatch.setattr(drill, "docker", Mock(side_effect=AssertionError("unexpected Docker call")))
    with pytest.raises(SystemExit) as exc:
        drill.main(["--run"])
    assert exc.value.code == 2


def test_restore_drill_cleans_up_after_interruption(monkeypatch, tmp_path):
    docker = Mock()
    docker.return_value.stdout = b"test-id\n"
    monkeypatch.setattr(drill, "docker", docker)
    with pytest.raises(KeyboardInterrupt), drill.workspace(tmp_path), drill.db_volume(tmp_path) as volume:
        raise KeyboardInterrupt
    calls = [call.args for call in docker.call_args_list]
    create = calls[0]
    assert create[0] == "create" and "--pull=never" in create
    assert create[create.index("--network") + 1] == "none"
    assert not any("docker.sock" in arg or arg in ("--privileged", "--publish", "-p") for arg in create)
    assert ("volume", "rm", volume) in calls
    assert calls[-1] == ("rm", "-fv", "test-id")

"""Regression tests for r586 upward-import cleanup (docker_client exec, core mfa_policy & ip_block, auth hook)."""

from unittest.mock import MagicMock, patch


def test_core_aliases_for_mfa_policy_and_ip_block():
    from backend import ip_block as core_ipb
    from backend import mfa_policy as core_mfa
    from backend.services import ip_block as svc_ipb
    from backend.services import mfa_policy as svc_mfa

    assert core_mfa is svc_mfa
    assert core_ipb is svc_ipb


def test_docker_client_execute_in_container_paths(tmp_path):
    from backend import docker_client as dc
    from backend.services import compose_synthesizer as cs

    # Missing socket path
    with patch.object(dc, "docker_sock", return_value=str(tmp_path / "missing.sock")):
        res = cs.execute_in_container("demo", "echo ok")
    assert res["success"] is False

    # Multiplexed stdout frame + exit code 0
    fake_sock = tmp_path / "docker.sock"
    fake_sock.write_text("")
    frame = b"\x01\x00\x00\x00\x00\x00\x00\x05hello"

    r_create = MagicMock(status=201)
    r_create.read.return_value = b'{"Id": "exec-1"}'
    r_start = MagicMock(status=200)
    r_start.read.return_value = frame
    r_insp = MagicMock(status=200)
    r_insp.read.return_value = b'{"ExitCode": 0}'

    conn = MagicMock()
    conn.getresponse.side_effect = [r_create, r_start, r_insp]
    with (
        patch.object(dc, "docker_sock", return_value=str(fake_sock)),
        patch.object(dc, "UnixHTTPConnection", return_value=conn),
    ):
        res = dc.execute_in_container("demo", ["echo", "hello"])
    assert res["success"] is True
    assert res["output"] == "hello"
    assert res["exit_code"] == 0


def test_auth_write_freeze_hook_and_ip_block_change_hook():
    from backend import auth, ip_block

    orig = auth._WRITE_FREEZE_CHECK
    try:
        auth.register_write_freeze_check(None)
        assert auth._writes_frozen() is False
        auth.register_write_freeze_check(lambda: True)
        assert auth._writes_frozen() is True
    finally:
        auth.register_write_freeze_check(orig)

    seen: list[str] = []

    def ok_hook() -> None:
        seen.append("ran")

    def bad_hook() -> None:
        raise RuntimeError("boom")

    orig_hooks = list(ip_block._CHANGE_HOOKS)
    try:
        ip_block._CHANGE_HOOKS.clear()
        ip_block.on_block_change(ok_hook)
        ip_block.on_block_change(bad_hook)
        ip_block._sync_samba()
        assert seen == ["ran"]
    finally:
        ip_block._CHANGE_HOOKS[:] = orig_hooks

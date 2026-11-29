"""Regression tests for r581 architectural cleanup (core broadcaster/docker_request, api_docs cycle, helpers)."""

from unittest.mock import MagicMock, patch

import pytest


def test_broadcaster_core_and_service_alias():
    from backend import broadcaster as core_bc
    from backend.services import broadcaster as svc_bc

    assert core_bc is svc_bc
    assert core_bc.broadcaster is svc_bc.broadcaster


def test_core_docker_request_wraps_unavailable():
    from backend import docker_client

    with patch.object(docker_client, "request", return_value=(200, {"ok": True})):
        assert docker_client.docker_request("GET", "/_ping") == (200, {"ok": True})

    with patch.object(docker_client, "request", side_effect=docker_client.DockerUnavailable(0, "down")):
        with pytest.raises(RuntimeError, match="Docker socket not reachable"):
            docker_client.docker_request("GET", "/_ping")


def test_api_docs_default_router_without_importing_main():
    import backend.main  # noqa: F401
    from backend import api_docs

    orig = api_docs._DEFAULT_ROUTER
    try:
        api_docs.set_default_router(None)
        assert list(api_docs.iter_routes()) == []
        api_docs.set_default_router(orig)
        assert list(api_docs.iter_routes())
    finally:
        api_docs.set_default_router(orig)


def test_smart_test_outcome_classification_and_recording():
    from backend.hardware import disks

    st, passed, lvl, title, _, _ = disks._classify_smart_test_outcome("sda", "short", "WD Red", "SN1", True, {}, "-")
    assert (st, passed, lvl) == ("ABORTED", False, "warning")
    assert "Aborted" in title

    st, passed, lvl, _, _, _ = disks._classify_smart_test_outcome(
        "sda", "short", "WD Red", "SN1", False, {"passed": True}, "-"
    )
    assert (st, passed, lvl) == ("PASSED", True, "success")

    st, passed, lvl, _, summary, _ = disks._classify_smart_test_outcome(
        "sda", "extended", "WD Red", "SN1", False, {"passed": False}, "4096"
    )
    assert (st, passed, lvl) == ("FAILED", False, "error")
    assert "4096" in summary

    with (
        patch.object(disks, "log_smart_test_result") as mock_log,
        patch.object(disks, "add_event") as mock_evt,
        patch.object(disks, "_alert_smart_failed") as mock_alert,
    ):
        disks._record_smart_test_completion(
            dev_name="sda",
            test_type="short",
            model="WD Red",
            serial="SN1",
            is_nvme_drive=False,
            duration_sec=12.0,
            temp_start=34,
            temp_end=35,
            progress={"is_aborted": False},
            log_entries=[{"passed": False, "lba_first_error": "123"}],
            doc=None,
        )
        assert mock_log.called
        assert mock_evt.called
        assert mock_alert.called


def test_chunk_python_ast_classes_and_functions():
    from backend.services.rag_documents import _chunk_python_ast

    sample = """
@decorator_a
class EmptyClass:
    x = 1

class Greeter:
    def hello(self, name: str) -> str:
        return f"hi {name}"

def standalone(val: int) -> int:
    return val + 1
"""
    res = _chunk_python_ast("sample.py", sample, canonical_path="/data/code/sample.py")
    assert res is not None
    card_type, title, meta, children, parents = res
    assert card_type == "code"
    assert title == "Sample"
    assert meta["has_classes"] is True
    assert len(parents) == 3
    assert len(children) == 3


def test_media_engine_hardware_tiers_and_live_hf_fetch():
    from backend.services import media_engine

    for npu, gpu in [(True, True), (True, False), (False, True), (False, False)]:
        headline, _, _, summary, rec = media_engine._describe_llm_hardware_tier(
            npu, gpu, "Intel NPU", "Intel Arc", 16.0
        )
        assert headline and summary
        assert isinstance(rec, str)

    # Test-mode fast path
    results, mode, exact = media_engine._fetch_live_huggingface_models("org/repo", 5, {}, 16.0, "")
    assert (results, mode, exact) == ([], "test_catalog", None)

    # Non-test-mode HTTP path with mocked urlopen
    fake_exact = MagicMock()
    fake_exact.__enter__.return_value.read.return_value = b'{"id": "org/repo", "tags": ["gguf"]}'
    fake_list = MagicMock()
    fake_list.__enter__.return_value.read.return_value = b'[{"id": "org/repo"}, {"id": "org/other", "tags": ["gguf"]}]'
    with (
        patch.object(media_engine, "test_mode", return_value=False),
        patch("urllib.request.urlopen", side_effect=[fake_exact, fake_list]),
    ):
        results, mode, exact = media_engine._fetch_live_huggingface_models("org/repo", 5, {}, 16.0, "")
        assert mode == "huggingface_live"
        assert exact is not None
        assert len(results) == 2

    # Fallback on network error
    with (
        patch.object(media_engine, "test_mode", return_value=False),
        patch("urllib.request.urlopen", side_effect=OSError("offline")),
    ):
        results, mode, exact = media_engine._fetch_live_huggingface_models("qwen", 5, {}, 16.0, "")
        assert mode == "catalog_fallback"
        assert results == []


@pytest.mark.asyncio
async def test_broadcaster_lifecycle_and_resync():
    import asyncio

    from backend.broadcaster import StatsBroadcaster

    bc = StatsBroadcaster()
    assert bc._snapshot_payload() is None
    bc.broadcast({"x": 1})
    assert bc._latest_payload is not None
    bc.broadcast({"bad": object()})  # serialization error handled cleanly

    q = await bc.subscribe()
    assert not q.empty()
    _ = await q.get()

    bc.set_loop(asyncio.get_running_loop())
    bc.broadcast({"delta": 1}, full_data={"full": 2})
    await asyncio.sleep(0)
    assert not q.empty()

    # Fill queue completely to trigger full-snapshot resync branch
    for i in range(12):
        bc._deliver(f"data: {i}\n\n")
    assert bc.get_subscriber_count() == 1
    bc.shutdown()
    assert bc.get_subscriber_count() == 0
    await bc.unsubscribe(q)

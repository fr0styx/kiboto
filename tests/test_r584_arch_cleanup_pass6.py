"""Regression tests for r584 architectural cleanup (5 decomposed long functions)."""

from unittest.mock import MagicMock, patch


def test_ai_chat_agent_fallback_and_context_helpers():
    from backend.services import ai_chat_agent as agent

    assert agent._extract_prev_turn_context(None) == ""
    ctx = agent._extract_prev_turn_context(
        [
            {"role": "user", "content": "Check docker"},
            {"role": "assistant", "content": "Jellyfin is running"},
        ]
    )
    assert "jellyfin" in ctx and "docker" in ctx

    assert "Confirmation Needed" in (
        agent._format_tool_fallback_section(
            tname="set_fan_profile",
            tr={"status": "confirmation_required", "summary": "Switch fans"},
            clean_msg="hi",
            active_model="qwen3:4b",
            msg_lower="hi",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Action Not Run" in (
        agent._format_tool_fallback_section(
            tname="control_docker_container",
            tr={"status": "blocked", "error": "not allowed"},
            clean_msg="hi",
            active_model="qwen3:4b",
            msg_lower="hi",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Fan Profile Updated" in (
        agent._format_tool_fallback_section(
            tname="set_fan_profile",
            tr={"status": "ok", "new_profile": "quiet", "previous_profile": "auto", "note": "CPU fan protected"},
            clean_msg="hi",
            active_model="qwen3:4b",
            msg_lower="hi",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Calculation Result" in (
        agent._format_tool_fallback_section(
            tname="calculate",
            tr={"expression": "2+2", "formatted": "4"},
            clean_msg="2+2",
            active_model="qwen3:4b",
            msg_lower="2+2",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Longest-Running" in (
        agent._format_tool_fallback_section(
            tname="list_docker_containers",
            tr={
                "running": 1,
                "total": 1,
                "longest_running": {"name": "plex", "status": "Up 10 days", "image": "plex:latest"},
                "containers": [{"name": "plex", "state": "running", "image": "plex:latest", "status": "Up 10 days"}],
            },
            clean_msg="longest running container",
            active_model="qwen3:4b",
            msg_lower="longest running container",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Physical Disks" in (
        agent._format_tool_fallback_section(
            tname="get_disks_and_standby_status",
            tr={
                "running_disks": ["sda"],
                "sleeping_disks": ["sdb"],
                "running_disks_count": 1,
                "sleeping_disks_count": 1,
                "deferred_ai_queue_count": 0,
            },
            clean_msg="disks",
            active_model="qwen3:4b",
            msg_lower="disks",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Network Interfaces" in (
        agent._format_tool_fallback_section(
            tname="get_network_status",
            tr={
                "default_gateway": "192.168.1.1",
                "dns_servers": ["1.1.1.1"],
                "interfaces": [{"name": "eth0", "ip": "192.168.1.10", "speed": "2500Mb/s", "state": "up"}],
            },
            clean_msg="net",
            active_model="qwen3:4b",
            msg_lower="net",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Thermal & Fan" in (
        agent._format_tool_fallback_section(
            tname="get_fan_and_thermal_status",
            tr={
                "profile": "balanced",
                "temp_min_c": 35,
                "temp_max_c": 55,
                "zero_rpm_enabled": False,
                "pwm_channels": {"pwm1": 120},
            },
            clean_msg="fans",
            active_model="qwen3:4b",
            msg_lower="fans",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Docker Container Action" in (
        agent._format_tool_fallback_section(
            tname="control_docker_container",
            tr={"status": "ok", "message": "Restarted plex"},
            clean_msg="restart plex",
            active_model="qwen3:4b",
            msg_lower="restart plex",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )
    assert "Standby-Safe AI Sync" in (
        agent._format_tool_fallback_section(
            tname="trigger_ai_sync",
            tr={"action": "start"},
            clean_msg="sync",
            active_model="qwen3:4b",
            msg_lower="sync",
            combined_prev="",
            is_conversational_affirmation=False,
        )
        or ""
    )

    resp = agent._build_chat_turn_response(
        clean_msg="hi",
        llm_reply="hello",
        immich_results=[],
        active_model="qwen3:4b",
        elapsed_ms=12.34,
        telemetry={},
        tools_called_trace=[],
        tool_results=[],
        allow_web_search=False,
        tools_called=[],
        web_sources=[],
        citations=[],
        photos=[],
        folder_path=None,
        folder_manifest=None,
        grounding_score=100,
        grounding_detail={},
        crag_grade="high",
    )
    assert resp["elapsed_ms"] == 12.3
    assert resp["reply"] == "hello"

    principal = MagicMock(user_id="alice", username="alice")
    assert agent._stream_principal_uid(principal) == "alice"
    with (
        patch("backend.services.ai_conversations_db.append_message") as mock_app,
        patch("backend.services.ai_conversations_db.update_auto_title_if_not_customized", return_value="Chat Title"),
    ):
        res_dict: dict = {"reply": "hi"}
        title = agent._persist_stream_assistant_reply("conv-1", principal, "hello", res_dict)
        assert title == "Chat Title"
        assert res_dict["conversation_title"] == "Chat Title"
        agent._persist_stream_cancellation("conv-1", principal)
        assert mock_app.call_count == 2


def test_chat_nas_tools_strict_relevance_and_one_file():
    from backend.services.chat_nas_tools import _apply_strict_relevance_filter, _format_one_file_citations

    cits = _format_one_file_citations(
        {
            "file_id": 1,
            "name": "notes.md",
            "title": "Notes",
            "chunks": [{"chunk_id": 7, "text": "hello world", "heading": "Intro"}],
        },
        "/mnt/user/docs/notes.md",
    )
    assert len(cits) == 1
    assert cits[0]["parent_chunk_id"] == 7

    kept, photos = _apply_strict_relevance_filter(
        query="electricity bill",
        target_folder=None,
        neural_scores=False,
        raw_citations=[
            {"name": "electricity_bill.pdf", "breadcrumb": "2026", "excerpt": "monthly electricity bill", "score": 0.9},
            {"name": "unrelated.txt", "breadcrumb": "", "excerpt": "cats", "score": 0.9},
        ],
        raw_photos=[{"name": "img.jpg"}],
    )
    assert len(kept) == 1
    assert photos == []


def test_zettos_adapter_pool_discovery_helpers():
    from backend.hardware.pal.zettos import ZettOSStorageAdapter, _discover_zettos_zfs_pools

    adapter = ZettOSStorageAdapter()
    with (
        patch.object(adapter, "_run_cmd", return_value=(0, "tank\t1000\t250\t750\tONLINE\n", "")),
        patch.object(adapter, "_parse_zpool_members", return_value=[]),
        patch.object(adapter, "_discover_hal_disks", return_value=[]),
    ):
        zpools = _discover_zettos_zfs_pools(adapter)
    assert len(zpools) == 1
    assert zpools[0].id == "tank"
    assert zpools[0].used_pct == 25.0


def test_r584_stream_and_agg_helpers():
    from backend.services import ai_chat_agent as agent
    from backend.services.chat_nas_tools import _format_agg_citations

    assert agent._is_conversational_affirmation("yes please") is True
    assert agent._is_conversational_affirmation("tell me about storage") is False
    assert agent._resolve_stream_target_accel("deepseek-r1:1.5b") == "npu"
    assert agent._resolve_stream_target_accel("qwen3:4b") == "gpu"
    assert agent._resolve_stream_target_accel("other") == "gpu"
    assert "no additional output" in agent._recover_empty_stream_reply("hi", "qwen3:4b", [])
    assert (
        agent._recover_empty_stream_reply(
            "hi", "qwen3:4b", [{"tool": "search_nas_knowledge", "answer_summary": "Found it"}]
        )
        == "Found it"
    )

    agg = _format_agg_citations(
        [{"file_id": 2, "file_path": "/mnt/user/docs/a.md", "chunk_text": "body", "heading": "H1"}]
    )
    assert agg[0]["name"] == "a.md"
    assert agg[0]["breadcrumb"] == "H1"

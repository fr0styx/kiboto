"""AI Chips on Intel's xe driver, and the device a model server names in its graph."""

import io
import tarfile

from backend.hardware import host_telemetry
from backend.services import ai_device

GRAPH = 'node: {\n  calculator: "HttpLLMCalculator"\n  node_options: { [type.googleapis.com/x] { device: "GPU", cache_size: 2 } }\n}\n'


def test_the_device_comes_from_the_models_graph():
    info = {"Config": {"Cmd": ["--model_name", "Qwen3-4B", "--model_path", "/models/q", "--rest_port", "8000"]}}
    asked = []
    dev = ai_device.ovms_device(
        "http://kiboto-ovms:8000/v3", inspect=lambda n: info, fetch=lambda c, p: asked.append((c, p)) or GRAPH
    )
    assert dev == "GPU" and asked == [("kiboto-ovms", "/models/q/graph.pbtxt")]
    assert ai_device._graph_device("nothing here") is None
    assert ai_device._arg(["--model_path=/m"], "--model_path") == "/m"


def test_the_start_arguments_still_win():
    info = {"Config": {"Cmd": ["--target_device", "NPU", "--model_path", "/models/q"]}}
    assert ai_device.ovms_device("http://ovms:8000/v3", inspect=lambda n: info, fetch=lambda c, p: GRAPH) == "NPU"


def test_the_graph_is_read_from_the_container(monkeypatch):
    from backend import docker_client

    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w") as tar:
        data = GRAPH.encode()
        member = tarfile.TarInfo("graph.pbtxt")
        member.size = len(data)
        tar.addfile(member, io.BytesIO(data))
    monkeypatch.setattr(docker_client, "raw_request", lambda *a, **k: (200, buf.getvalue()))
    assert "GPU" in ai_device._graph_text("kiboto-ovms", "/models/q/graph.pbtxt")
    monkeypatch.setattr(docker_client, "raw_request", lambda *a, **k: (404, b""))
    assert ai_device._graph_text("kiboto-ovms", "/x") is None


def test_xe_gpu_clock_and_idle_time_are_read(tmp_path, monkeypatch):
    gt = tmp_path / "class/drm/card0/device/tile0/gt0"
    (gt / "freq0").mkdir(parents=True)
    (gt / "gtidle").mkdir()
    (gt / "freq0/act_freq").write_text("1950\n")
    (gt / "freq0/max_freq").write_text("2350\n")
    (gt / "gtidle/idle_residency_ms").write_text("1000\n")
    monkeypatch.setattr(host_telemetry, "HOST_SYS", str(tmp_path))
    monkeypatch.setattr(host_telemetry, "_DRM_SYSFS_PATHS", None)
    monkeypatch.setattr(host_telemetry, "_GPU_LAST_SAMPLE", {})
    out = host_telemetry._sample_gpu_dynamic()
    assert out["cur_freq_mhz"] == 1950 and out["max_freq_mhz"] == 2350

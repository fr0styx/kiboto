"""Regression tests for Batch 4.3 (r565): multi-vendor GPU detection & presets in ai_pack.py."""

from __future__ import annotations

from pathlib import Path

from backend.services import ai_pack


def test_detect_gpu_vendor_and_recommend_across_intel_nvidia_amd_cpu(tmp_path: Path) -> None:
    # 1. CPU only
    dev_cpu = tmp_path / "dev_cpu"
    dev_cpu.mkdir()
    assert ai_pack.detect_gpu_vendor(str(dev_cpu)) == "cpu"
    rec_cpu = ai_pack.recommend({"ram_gb": 32, "gpu": False, "gpu_vendor": "cpu"})
    assert rec_cpu["preset"] == "small" and rec_cpu["gpu_backend"] == "cpu"

    # 2. Intel OpenVINO (/dev/dri/renderD128)
    dev_intel = tmp_path / "dev_intel"
    (dev_intel / "dri").mkdir(parents=True)
    (dev_intel / "dri" / "renderD128").write_text("")
    assert ai_pack.detect_gpu_vendor(str(dev_intel)) == "intel"
    rec_intel = ai_pack.recommend({"ram_gb": 16, "gpu": True, "gpu_vendor": "intel"})
    assert rec_intel["preset"] == "standard" and rec_intel["gpu_backend"] == "openvino"
    spec_intel = ai_pack.vendor_runtime_spec("intel", str(dev_intel))
    assert "/dev/dri" in spec_intel["devices"] and spec_intel["device_requests"] == []

    # 3. NVIDIA CUDA (/dev/nvidia0)
    dev_nv = tmp_path / "dev_nv"
    dev_nv.mkdir()
    (dev_nv / "nvidia0").write_text("")
    assert ai_pack.detect_gpu_vendor(str(dev_nv)) == "nvidia"
    rec_nv = ai_pack.recommend({"ram_gb": 32, "gpu": True, "gpu_vendor": "nvidia"})
    assert rec_nv["preset"] == "large" and rec_nv["gpu_backend"] == "cuda"
    assert "NVIDIA" in rec_nv["why"]
    spec_nv = ai_pack.vendor_runtime_spec("nvidia", str(dev_nv))
    assert spec_nv["device_requests"][0]["Driver"] == "nvidia"

    # 4. AMD ROCm (/dev/dri/renderD128 + /dev/kfd)
    dev_amd = tmp_path / "dev_amd"
    (dev_amd / "dri").mkdir(parents=True)
    (dev_amd / "dri" / "renderD128").write_text("")
    (dev_amd / "kfd").write_text("")
    assert ai_pack.detect_gpu_vendor(str(dev_amd)) == "amd"
    rec_amd = ai_pack.recommend({"ram_gb": 16, "gpu": True, "gpu_vendor": "amd"})
    assert rec_amd["preset"] == "standard" and rec_amd["gpu_backend"] == "rocm"
    spec_amd = ai_pack.vendor_runtime_spec("amd", str(dev_amd))
    assert "/dev/kfd" in spec_amd["devices"] and "/dev/dri" in spec_amd["devices"]

    # 5. Unknown vendor falls back safely to cpu/intel
    assert ai_pack.vendor_runtime_spec("unknown", str(dev_cpu))["vendor"] == "cpu"
    assert ai_pack.recommend({"ram_gb": 16, "gpu": True, "gpu_vendor": "mystery"})["gpu_vendor"] == "intel"


def test_a_card_that_is_not_intel_on_an_open_driver_is_not_taken_for_intel(tmp_path):
    """C4: any render node without /dev/kfd counted as Intel, so an NVIDIA card on nouveau got
    OpenVINO's pack, which cannot use it."""
    from backend.services.ai_pack import detect_gpu_vendor

    dev, sysr = tmp_path / "dev", tmp_path / "sys"
    (dev / "dri").mkdir(parents=True)
    (dev / "dri" / "renderD128").write_text("")
    card = sysr / "class" / "drm" / "renderD128" / "device"
    card.mkdir(parents=True)
    (card / "vendor").write_text("0x10de\n")
    assert detect_gpu_vendor(str(dev), str(sysr)) == "cpu"
    (card / "vendor").write_text("0x8086\n")
    assert detect_gpu_vendor(str(dev), str(sysr)) == "intel"
    assert detect_gpu_vendor(str(dev), str(tmp_path / "no-sys")) == "intel"  # /sys says nothing: as before

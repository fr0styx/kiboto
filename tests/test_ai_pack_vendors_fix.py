"""The AI pack: every model server image is pinned by digest, NVIDIA cards are sized by their own
memory, an AMD APU by system memory, and a box without a usable GPU still hands the NPU over."""

import subprocess
from types import SimpleNamespace

from backend.services import ai_pack, image_ref


def test_every_model_server_image_is_pinned():
    for v in ai_pack.VENDOR_BACKENDS.values():
        img = str(v["image_hint"])
        if ":" in img:
            assert "@sha256:" in image_ref.pinned(img), img
    assert "@sha256:" in image_ref.pinned(ai_pack.IMAGE)


def _box(tmp_path, monkeypatch, vendor, vram_file=None, smi=None):
    dev, sysr, proc = tmp_path / "dev", tmp_path / "sys", tmp_path / "proc"
    for d in (dev, sysr / "class" / "drm" / "card0" / "device", proc):
        d.mkdir(parents=True, exist_ok=True)
    (proc / "meminfo").write_text("MemTotal:       33554432 kB\n")
    if vram_file is not None:
        (sysr / "class" / "drm" / "card0" / "device" / "mem_info_vram_total").write_text(str(vram_file))
    monkeypatch.setattr(ai_pack, "detect_gpu_vendor", lambda d, sys_root=None: vendor)

    def fake_run(cmd, **kw):
        if smi is None:
            raise FileNotFoundError("nvidia-smi")
        return SimpleNamespace(returncode=0, stdout=smi)

    monkeypatch.setattr(ai_pack.subprocess, "run", fake_run)
    return ai_pack.box(proc=str(proc), dev=str(dev), sys_root=str(sysr))


def test_an_nvidia_card_is_sized_by_its_own_memory(tmp_path, monkeypatch):
    b = _box(tmp_path, monkeypatch, "nvidia", smi="6144\n")
    assert b["vram_gb"] == 6.0
    assert ai_pack.recommend(b)["preset"] == "small"  # 32 GB of RAM, but a 6 GB card


def test_without_nvidia_smi_the_system_memory_decides(tmp_path, monkeypatch):
    b = _box(tmp_path, monkeypatch, "nvidia", smi=None)
    assert "vram_gb" not in b


def test_an_amd_apu_is_sized_by_system_memory(tmp_path, monkeypatch):
    b = _box(tmp_path, monkeypatch, "amd", vram_file=512 * 1024**2)
    assert "vram_gb" not in b and ai_pack.recommend(b)["preset"] != "small"
    b = _box(tmp_path, monkeypatch, "amd", vram_file=16 * 1024**3)
    assert b["vram_gb"] == 16.0


def test_a_processor_pack_still_gets_the_npu(tmp_path):
    (tmp_path / "accel").mkdir()
    (tmp_path / "accel" / "accel0").write_text("")
    spec = ai_pack.vendor_runtime_spec("cpu", str(tmp_path))
    assert spec["devices"] == ["/dev/accel/accel0"]
    assert ai_pack.vendor_runtime_spec("cpu", str(tmp_path / "none"))["devices"] == []


def test_nvidia_smi_failing_is_no_size(monkeypatch):
    monkeypatch.setattr(
        ai_pack.subprocess, "run", lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired("x", 5))
    )
    assert ai_pack._nvidia_vram_gb() is None
    monkeypatch.setattr(ai_pack.subprocess, "run", lambda *a, **k: SimpleNamespace(returncode=9, stdout=""))
    assert ai_pack._nvidia_vram_gb() is None

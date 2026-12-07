"""The AI pack (AI-40, PERF-1): chat and search embeddings on the Intel GPU in one OpenVINO
Model Server, installed from the app catalog and set up for Kiboto.

- One container, "kiboto-ai" (legacy_names.OLD_AI_PACK when an install made it before the rebrand), on
  Kiboto's own Docker network with no published port (OVMS has no sign-in),
  with a memory limit, the GPU (/dev/dri) and the NPU when there is one.
- The image is pinned by digest (catalog_digests.json, inside the signed Kiboto image).
- On first start it downloads the preset's two models from Hugging Face (OpenVINO's own
  int4/int8 builds), writes one OVMS config serving them as kiboto-chat and kiboto-embed,
  and serves them; later starts reuse the downloads.
- No reranker: OVMS 2026.4's rerank put an invoice above the roof repair a question was about
  (bge-reranker-base) or failed outright (Qwen3-Reranker), so the pack leaves reranking alone.
- Presets follow the box: recommend() reads its memory, GPU and NPU.
- Installing never touches AI containers someone built by hand, and Kiboto uses the pack only
  after use_pack() (the "Use it" button), which leaves anything it doesn't set alone.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import socket
import subprocess
import threading
import time
import urllib.request
from collections.abc import Iterator
from typing import Any

from backend import legacy_names, product
from backend.config import logger

CONTAINER = "kiboto-ai"
IMAGE = "openvino/model_server:latest-gpu"
LABEL = "kiboto.ai-pack"
STYLE_LABEL = "kiboto.ai-pack-style"
PORT = 8000
OLLAMA_PORT = 11434
OVMS_UID = 5000  # the image runs as ovms (5000:5000); the models folder is handed to it
CHAT_NAME, EMBED_NAME = "kiboto-chat", "kiboto-embed"
EMBED_MODEL = "OpenVINO/Qwen3-Embedding-0.6B-int8-ov"  # multilingual, 1024 dimensions
OLLAMA_EMBED_MODEL = "qwen3-embedding:0.6b"
EMBED_DIM = 1024

PRESETS: dict[str, dict[str, Any]] = {
    "small": {"chat": "OpenVINO/Qwen3-1.7B-int4-ov", "ollama_chat": "qwen3:1.7b", "mem_mb": 6144, "min_ram_gb": 0},
    "standard": {"chat": "OpenVINO/Qwen3-4B-int4-ov", "ollama_chat": "qwen3:4b", "mem_mb": 10240, "min_ram_gb": 12},
    "large": {"chat": "OpenVINO/Qwen3-8B-int4-ov", "ollama_chat": "qwen3:8b", "mem_mb": 16384, "min_ram_gb": 32},
}

OLLAMA_SCRIPT = r"""set -e
ollama serve &
SRV=$!
i=0
while [ "$i" -lt 60 ]; do
  if ollama list >/dev/null 2>&1; then break; fi
  i=$((i + 1))
  sleep 1
done
for m in "$CHAT_MODEL" "$EMBED_MODEL"; do
  if ! ollama list 2>/dev/null | awk '{print $1}' | grep -qx "$m"; then
    echo "$PACK_NAME: downloading $m"
    ollama pull "$m"
  fi
done
echo "$PACK_NAME: serving"
wait "$SRV"
"""

# Runs inside the container (bash): download what is missing, describe the two models in one
# config, then serve it. A download that fails leaves the container restarting, so it retries.
SCRIPT = r"""set -e
M=/models
pull() {
  if [ ! -f "$M/$1/graph.pbtxt" ]; then
    echo "$PACK_NAME: downloading $1"
    /ovms/bin/ovms --pull --source_model "$1" --model_repository_path "$M" --task "$2" --target_device "$DEVICE"
  fi
}
pull "$CHAT_MODEL" text_generation
pull "$EMBED_MODEL" embeddings
rm -f "$M/config.json"
/ovms/bin/ovms --add_to_config --config_path "$M/config.json" --model_name "$CHAT_ID" --model_path "$M/$CHAT_MODEL"
/ovms/bin/ovms --add_to_config --config_path "$M/config.json" --model_name "$EMBED_ID" --model_path "$M/$EMBED_MODEL"
echo "$PACK_NAME: serving"
exec /ovms/bin/ovms --config_path "$M/config.json" --rest_port 8000
"""


def pack_name() -> str:
    """The pack's container: one made before the rebrand keeps its name, its models folder and its
    model names until 2.2 (legacy_names); otherwise kiboto-ai."""
    old = legacy_names.OLD_AI_PACK
    st, info = _docker("GET", f"/containers/{old}/json")
    if (
        st == 200
        and isinstance(info, dict)
        and ((info.get("Config") or {}).get("Labels") or {}).get(legacy_names.OLD_AI_PACK_LABEL)
    ):
        return old
    return CONTAINER


def _label(name: str) -> str:
    return legacy_names.OLD_AI_PACK_LABEL if name == legacy_names.OLD_AI_PACK else LABEL


def _model_ids(name: str) -> tuple[str, str]:
    return legacy_names.OLD_AI_PACK_MODELS if name == legacy_names.OLD_AI_PACK else (CHAT_NAME, EMBED_NAME)


def is_pack_url(url: str | None) -> bool:
    """Whether a model URL points at the AI pack, under its name or the one from before."""
    return bool(url) and any(f"//{n}:" in str(url) for n in (CONTAINER, legacy_names.OLD_AI_PACK))


def _docker(method: str, path: str, body: dict | None = None, headers: dict | None = None):
    from backend.services.container_mutator import _docker_request

    return _docker_request(method, path, body=body, headers=headers or {})


# --- the box ---------------------------------------------------------------------------------


VENDOR_BACKENDS: dict[str, dict[str, Any]] = {
    "intel": {
        "backend": "openvino",
        "label": "Intel GPU (OpenVINO)",
        "image_hint": "openvino/model_server",
        "api_style": "openai_v3",
    },
    "nvidia": {
        "backend": "cuda",
        "label": "NVIDIA GPU (CUDA)",
        "image_hint": "ollama/ollama:latest",
        "api_style": "ollama",
    },
    "amd": {
        "backend": "rocm",
        "label": "AMD GPU (ROCm)",
        "image_hint": "ollama/ollama:rocm",
        "api_style": "ollama",
    },
    "cpu": {
        "backend": "cpu",
        "label": "CPU",
        "image_hint": "openvino/model_server",
        "api_style": "openai_v3",
    },
}


INTEL_PCI = "0x8086"


def _render_vendors(sys_root: str = "/sys") -> set[str]:
    """The PCI vendor ids of the graphics devices with a render node ("0x8086" Intel, "0x10de"
    NVIDIA, "0x1002" AMD); empty where /sys does not say."""
    base = os.path.join(sys_root, "class", "drm")
    found: set[str] = set()
    try:
        names = [n for n in os.listdir(base) if n.startswith("renderD")]
    except OSError:
        return found
    for name in names:
        try:
            with open(os.path.join(base, name, "device", "vendor"), encoding="utf-8") as f:
                found.add(f.read().strip().lower())
        except OSError:
            continue
    return found


def detect_gpu_vendor(dev: str = "/dev", sys_root: str = "/sys") -> str:
    """Detect GPU accelerator vendor from host device nodes: nvidia, amd, intel, or cpu."""
    if os.path.exists(os.path.join(dev, "nvidia0")) or os.path.exists(os.path.join(dev, "nvidiactl")):
        return "nvidia"
    has_dri = False
    try:
        has_dri = any(n.startswith("renderD") for n in os.listdir(os.path.join(dev, "dri")))
    except OSError:
        has_dri = False
    if has_dri and os.path.exists(os.path.join(dev, "kfd")):
        return "amd"
    if has_dri:
        vendors = _render_vendors(sys_root)
        if vendors and INTEL_PCI not in vendors:
            # an NVIDIA card on its open driver (nouveau) or another non-Intel card: OpenVINO cannot
            # use it, so the CPU pack, not Intel's (C4)
            return "cpu"
        return "intel"
    return "cpu"


def vendor_runtime_spec(vendor: str, dev: str = "/dev") -> dict[str, Any]:
    """Return Docker HostConfig runtime additions and backend metadata for the detected GPU vendor."""
    v = vendor if vendor in VENDOR_BACKENDS else "cpu"
    meta = dict(VENDOR_BACKENDS[v])
    if v == "nvidia":
        return {
            **meta,
            "vendor": "nvidia",
            "devices": [],
            "device_requests": [{"Driver": "nvidia", "Count": -1, "Capabilities": [["gpu"]]}],
            "env": ["NVIDIA_VISIBLE_DEVICES=all", "NVIDIA_DRIVER_CAPABILITIES=compute,utility"],
        }
    if v == "amd":
        devs = [d for d in ("/dev/kfd", "/dev/dri") if os.path.exists(os.path.join(dev, d[len("/dev/") :]))]
        return {
            **meta,
            "vendor": "amd",
            "devices": devs,
            "device_requests": [],
            "env": [],
        }
    if v == "intel":
        devs = [d for d in ("/dev/dri", "/dev/accel/accel0") if os.path.exists(os.path.join(dev, d[len("/dev/") :]))]
        return {**meta, "vendor": "intel", "devices": devs, "device_requests": [], "env": []}
    # the processor pack still gets the NPU (and a render node OpenVINO can't use is harmless), as
    # before the vendor split
    devs = [d for d in ("/dev/dri", "/dev/accel/accel0") if os.path.exists(os.path.join(dev, d[len("/dev/") :]))]
    return {**meta, "vendor": "cpu", "devices": devs, "device_requests": [], "env": []}


INTEGRATED_VRAM_GB = 2.0  # an AMD APU reports only its small carve-out; it uses system memory


def _nvidia_vram_gb() -> float | None:
    """The largest NVIDIA card's memory from nvidia-smi, a read needing no root: NVIDIA's driver
    puts none in sysfs. None where the tool isn't there (inside Kiboto's own container)."""
    try:
        out = subprocess.run(
            ["nvidia-smi", "--query-gpu=memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    mib = [int(x) for x in re.findall(r"\d+", out.stdout or "")] if out.returncode == 0 else []
    return round(max(mib) / 1024, 1) if mib else None


def _probe_vram_gb(sys_root: str = "/sys") -> float | None:
    """Best-effort discrete GPU VRAM size in GB from sysfs (AMD's amdgpu driver)."""
    drm = os.path.join(sys_root, "class", "drm")
    best = 0
    try:
        cards = [n for n in os.listdir(drm) if n.startswith("card") and "-" not in n]
    except OSError:
        return None
    for card in cards:
        path = os.path.join(drm, card, "device", "mem_info_vram_total")
        try:
            with open(path, encoding="utf-8") as f:
                val = int(f.read().strip())
                if val > best:
                    best = val
        except (OSError, ValueError):
            continue
    return round(best / (1024**3), 1) if best > 0 else None


def box(proc: str | None = None, dev: str = "/dev", sys_root: str = "/sys") -> dict[str, Any]:
    """Memory, GPU (Intel/NVIDIA/AMD), VRAM and NPU of this machine."""
    from backend.config import HOST_PROC

    ram_kb = 0
    with contextlib.suppress(OSError, ValueError):
        with open(os.path.join(proc or HOST_PROC, "meminfo")) as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    ram_kb = int(line.split()[1])
                    break
    vendor = detect_gpu_vendor(dev, sys_root=sys_root)
    gpu = vendor != "cpu"
    out: dict[str, Any] = {
        "ram_gb": round(ram_kb / 1048576, 1),
        "gpu": gpu,
        "gpu_vendor": vendor,
        "gpu_backend": VENDOR_BACKENDS[vendor]["backend"],
        "npu": os.path.exists(os.path.join(dev, "accel", "accel0")),
        "cpus": os.cpu_count() or 1,
    }
    vram_gb = _probe_vram_gb(sys_root)
    if vram_gb is None and vendor == "nvidia":
        vram_gb = _nvidia_vram_gb()
    if vram_gb is not None and not (vendor == "amd" and vram_gb < INTEGRATED_VRAM_GB):
        out["vram_gb"] = vram_gb
    return out


def recommend(b: dict[str, Any]) -> dict[str, Any]:
    """The preset for this box, and why (supporting Intel OpenVINO, NVIDIA CUDA, and AMD ROCm)."""
    ram = float(b.get("ram_gb") or 0)
    vendor = str(b.get("gpu_vendor") or ("intel" if b.get("gpu") else "cpu"))
    if vendor not in VENDOR_BACKENDS:
        vendor = "intel" if b.get("gpu") else "cpu"
    spec = VENDOR_BACKENDS[vendor]
    vlabel = spec["label"]
    vram = b.get("vram_gb")
    eff_mem = min(ram, float(vram)) if (vendor in ("nvidia", "amd") and vram and float(vram) > 0) else ram
    if not b.get("gpu"):
        name, why = "small", "no supported GPU was found, so the small chat model runs on the processor"
    elif eff_mem >= PRESETS["large"]["min_ram_gb"] or (vendor in ("nvidia", "amd") and vram and float(vram) >= 16):
        name, why = "large", f"{ram:.0f} GB of memory and {vlabel}"
    elif eff_mem >= PRESETS["standard"]["min_ram_gb"] or (vendor in ("nvidia", "amd") and vram and float(vram) >= 8):
        name, why = "standard", f"{ram:.0f} GB of memory and {vlabel}"
    else:
        name, why = "small", f"{eff_mem:.0f} GB of GPU/system memory leaves room for the small chat model only"
    p = PRESETS[name]
    is_ollama = spec["api_style"] == "ollama"
    return {
        "preset": name,
        "why": why,
        "chat_model": p["ollama_chat"] if is_ollama else p["chat"],
        "embed_model": OLLAMA_EMBED_MODEL if is_ollama else EMBED_MODEL,
        "mem_mb": p["mem_mb"],
        "device": "GPU" if b.get("gpu") else "CPU",
        "gpu_vendor": vendor,
        "gpu_backend": spec["backend"],
        "api_style": spec["api_style"],
    }


# --- install ---------------------------------------------------------------------------------


def own_network() -> str | None:
    """The Docker network Kiboto itself is on (its container's first user network). Run natively
    Kiboto is on none: the pack gets a network of its own, and Kiboto reaches it by its name, which
    the machine's hosts file keeps for every app (services/app_hosts.py)."""
    from backend import runtime

    if runtime.native():
        from backend.services import app_networks

        return app_networks.private_network(pack_name())
    st, me = _docker("GET", f"/containers/{socket.gethostname()}/json")
    if st != 200 or not isinstance(me, dict):
        return None
    nets = list(((me.get("NetworkSettings") or {}).get("Networks") or {}).keys())
    for n in nets:
        if n not in ("host", "none"):
            return n
    return None


def render_groups(dev: str = "/dev") -> list[str]:
    """The groups that own the GPU's device files, so the model server (user ovms) may open them
    on hosts that don't leave them open to everyone."""
    try:
        names = [n for n in os.listdir(os.path.join(dev, "dri")) if n.startswith(("renderD", "card"))]
        return sorted({str(os.stat(os.path.join(dev, "dri", n)).st_gid) for n in names} - {"0"})
    except OSError:
        return []


def create_body(
    preset: str,
    models_dir: str,
    network: str,
    image: str,
    dev: str = "/dev",
    name: str = CONTAINER,
    vendor: str | None = None,
) -> dict[str, Any]:
    p = PRESETS[preset]
    v = vendor or detect_gpu_vendor(dev)
    spec = vendor_runtime_spec(v, dev)
    is_ollama = spec.get("api_style") == "ollama"
    device = "GPU" if v in ("intel", "nvidia", "amd") else "CPU"
    devices = list(spec.get("devices") or [])
    chat_model = p["ollama_chat"] if is_ollama else p["chat"]
    embed_model = OLLAMA_EMBED_MODEL if is_ollama else EMBED_MODEL
    env = [
        f"CHAT_MODEL={chat_model}",
        f"EMBED_MODEL={embed_model}",
        f"DEVICE={device}",
        f"CHAT_ID={chat_model if is_ollama else _model_ids(name)[0]}",
        f"EMBED_ID={embed_model if is_ollama else _model_ids(name)[1]}",
        f"PACK_NAME={name}",
        f"GPU_VENDOR={v}",
        *([f"OLLAMA_HOST=0.0.0.0:{OLLAMA_PORT}"] if is_ollama else []),
        *list(spec.get("env") or []),
    ]
    labels = {
        _label(name): preset,
        STYLE_LABEL: "ollama" if is_ollama else "openai_v3",
        **product.managed_labels(),
    }  # no Unraid label: Unraid's stop list
    if "@" in image:
        labels.update(product.follow_tag_labels())
    mount_target = "/root/.ollama" if is_ollama else "/models"
    host_cfg: dict[str, Any] = {
        "Binds": [f"{models_dir}:{mount_target}:rw"],
        "Devices": [{"PathOnHost": d, "PathInContainer": d, "CgroupPermissions": "rwm"} for d in devices],
        "GroupAdd": render_groups(dev) if v in ("intel", "amd") else [],
        "Memory": int(p["mem_mb"]) * 1024 * 1024,
        "RestartPolicy": {"Name": "unless-stopped"},
        "NetworkMode": network,
    }
    if spec.get("device_requests"):
        host_cfg["DeviceRequests"] = spec["device_requests"]
    return {
        "Image": image,
        "Entrypoint": ["/bin/sh"] if is_ollama else ["/bin/bash"],
        "Cmd": ["-c", OLLAMA_SCRIPT if is_ollama else SCRIPT],
        "Env": env,
        "HostConfig": host_cfg,
        "NetworkingConfig": {"EndpointsConfig": {network: {"Aliases": [name]}}},
        "Labels": labels,
    }


def stream_install(preset: str | None = None, storage_root: str = "/mnt/user/appdata") -> Iterator[dict[str, Any]]:
    """Installs the pack, yielding progress events like the catalog's deploy."""
    from backend.services.app_catalog import _pull_image_blocking
    from backend.services.image_ref import pinned

    preset = preset or recommend(box())["preset"]
    if preset not in PRESETS:
        yield {"step": "error", "percent": 0, "message": f"Unknown preset {preset}.", "done": True}
        return
    name = pack_name()
    st, old = _docker("GET", f"/containers/{name}/json")
    if st == 200 and not ((old.get("Config") or {}).get("Labels") or {}).get(_label(name)):
        yield {
            "step": "error",
            "percent": 0,
            "message": f"A container named {name} exists and wasn't made by the AI pack; it is left alone.",
            "done": True,
        }
        return
    network = own_network()
    if not network:
        yield {"step": "error", "percent": 0, "message": "Kiboto couldn't find its own Docker network.", "done": True}
        return
    vendor = detect_gpu_vendor()
    spec = vendor_runtime_spec(vendor)
    is_ollama = spec.get("api_style") == "ollama"
    base_image = str(spec.get("image_hint") or IMAGE) if is_ollama else IMAGE
    image = pinned(base_image)
    yield {"step": "pull", "percent": 10, "message": f"Downloading the model server ({base_image})...", "done": False}
    ok, err = _pull_image_blocking(image)
    if not ok:
        yield {"step": "error", "percent": 0, "message": f"Could not download {base_image}: {err}", "done": True}
        return
    from backend.services.app_catalog import app_dir_for

    app_dir, problem = app_dir_for(storage_root, name)  # not a system or Kiboto folder
    if problem:
        yield {"step": "error", "percent": 0, "message": problem, "done": True}
        return
    models_dir = os.path.join(app_dir, "models")
    os.makedirs(models_dir, exist_ok=True)
    if not is_ollama:
        from backend.door import chown_app_dir

        if not chown_app_dir(models_dir, OVMS_UID, OVMS_UID):
            logger.warning("[AI pack] could not hand %s to the model server (uid %d)", models_dir, OVMS_UID)
    if st == 200:
        _docker("POST", f"/containers/{name}/stop?t=20")
        _docker("DELETE", f"/containers/{name}")
    yield {"step": "create", "percent": 60, "message": "Creating the AI container...", "done": False}
    st, resp = _docker(
        "POST",
        f"/containers/create?name={name}",
        body=create_body(preset, models_dir, network, image, name=name, vendor=vendor),
        headers={"X-Kiboto-Elevated": "1"},  # the GPU: a built-in app's device, like Jellyfin's
    )
    if st != 201:
        yield {"step": "error", "percent": 0, "message": f"Could not create {name}: {resp}", "done": True}
        return
    _docker("POST", f"/containers/{resp.get('Id')}/start")
    yield {
        "step": "done",
        "percent": 100,
        "message": "The AI pack is starting. It downloads its models first (a few GB), then warms up.",
        "done": True,
        "container_name": name,
    }


# --- status and use --------------------------------------------------------------------------


def _pack_meta() -> tuple[str, str, str]:
    """Returns (api_style, chat_model_id, embed_model_id) for the installed AI pack container."""
    name = pack_name()
    default_chat, default_embed = _model_ids(name)
    try:
        st, info = _docker("GET", f"/containers/{name}/json")
    except RuntimeError:
        return "openai_v3", default_chat, default_embed
    if st != 200 or not isinstance(info, dict):
        return "openai_v3", default_chat, default_embed
    cfg = info.get("Config") or {}
    labels = cfg.get("Labels") or {}
    style = str(labels.get(STYLE_LABEL) or "")
    img = str(cfg.get("Image") or "").lower()
    if not style:
        style = "ollama" if "ollama/ollama" in img else "openai_v3"
    if style != "ollama":
        return "openai_v3", default_chat, default_embed
    preset = str(labels.get(_label(name)) or "standard")
    p = PRESETS.get(preset, PRESETS["standard"])
    env_map = {}
    for item in cfg.get("Env") or []:
        if "=" in str(item):
            k, v = str(item).split("=", 1)
            env_map[k] = v
    return "ollama", env_map.get("CHAT_ID") or p["ollama_chat"], env_map.get("EMBED_ID") or OLLAMA_EMBED_MODEL


def base_url(style: str | None = None) -> str:
    api_style = style or _pack_meta()[0]
    port = OLLAMA_PORT if api_style == "ollama" else PORT
    return f"http://{pack_name()}:{port}"


def models_ready(timeout: float = 2.0) -> bool:
    """Both models loaded and AVAILABLE (OVMS /v1/config or Ollama /api/tags)."""
    api_style, chat_id, embed_id = _pack_meta()
    url_base = base_url(api_style)
    try:
        if api_style == "ollama":
            with urllib.request.urlopen(f"{url_base}/api/tags", timeout=timeout) as r:  # noqa: S310
                data = json.loads(r.read())
            names = {str(m.get("name") or "") for m in (data.get("models") or []) if isinstance(m, dict)}
            return chat_id in names and embed_id in names
        with urllib.request.urlopen(f"{url_base}/v1/config", timeout=timeout) as r:  # noqa: S310
            cfg = json.loads(r.read())
        states = [v["model_version_status"][0]["state"] for v in cfg.values() if v.get("model_version_status")]
        return len(states) >= 2 and all(s == "AVAILABLE" for s in states)
    except Exception:
        return False


def _phase(logs: str) -> str:
    """What the container says it is doing: downloading, loading or serving."""
    lines = [ln for ln in logs.splitlines() if f"{CONTAINER}:" in ln or f"{legacy_names.OLD_AI_PACK}:" in ln]
    if not lines:
        return "starting"
    last = lines[-1]
    if "serving" in last:
        return "loading"
    m = re.search(r"downloading (\S+)", last)
    return f"downloading {m.group(1)}" if m else "starting"


def status(cfg: dict[str, Any]) -> dict[str, Any]:
    """cfg: the AI settings (passed in: this module doesn't import the AI engine, which calls it)."""
    b = box()
    out: dict[str, Any] = {"box": b, "recommendation": recommend(b), "installed": False, "state": "absent"}
    try:
        name = pack_name()  # asks Docker too
        st, info = _docker("GET", f"/containers/{name}/json")
    except RuntimeError as e:
        if "Docker socket not reachable" not in str(e):
            raise
        out["state"] = "no-docker"  # the page says so; this used to answer 500
        return out
    if st != 200 or not isinstance(info, dict):
        return out
    labels = (info.get("Config") or {}).get("Labels") or {}
    if not labels.get(_label(name)):
        out["state"] = "not-ours"  # someone's own container under that name: never touched
        return out
    out.update(installed=True, preset=labels.get(_label(name)))
    if not (info.get("State") or {}).get("Running"):
        out["state"] = "stopped"
    elif models_ready():
        out["state"] = "ready"
    else:
        st_l, logs = _docker("GET", f"/containers/{name}/logs?stdout=1&stderr=1&tail=200")
        out["state"] = "warming"
        out["phase"] = _phase(logs if isinstance(logs, str) else "")
    out["in_use"] = in_use(cfg)
    return out


def pack_config() -> dict[str, Any]:
    """What use_pack() sets: chat at once; embeddings through a re-index."""
    api_style, chat_id, _ = _pack_meta()
    return {"llm_endpoint": f"{base_url(api_style)}/v1", "active_model": chat_id}


def reindex_request() -> dict[str, Any]:
    """The re-embed onto the pack's embedder (POST /api/ai/reindex); search keeps the old
    vectors until every chunk is done."""
    api_style, _, embed_id = _pack_meta()
    url_base = base_url(api_style)
    return {
        "embedding_model": embed_id,
        "embedding_dim": EMBED_DIM,
        "embedding_host": url_base if api_style == "ollama" else f"{url_base}/v3",
    }


def in_use(cfg: dict[str, Any]) -> bool:
    base = base_url()
    return str(cfg.get("llm_endpoint") or "").startswith(base) or str(cfg.get("embedding_host") or "").startswith(base)


def use_pack(engine: Any) -> dict[str, Any]:
    """Chat through the pack (the person said so in AI settings); engine: the AI engine."""
    if not models_ready():
        raise RuntimeError("The AI pack isn't ready yet.")
    return engine.update_config(pack_config())


# --- idle stop, and back on the first question --------------------------------------------------
# The pack's models hold several GB. After idle_unload_minutes (AI settings, default 15) without
# a question, a search or indexing, Kiboto stops the container; the next request that needs it
# starts it again and waits while it warms up (B14 gate: under 300 MB held while idle).

WARM_TIMEOUT_SECS = 180.0
RUNNING_CACHE_SECS = 15.0
NOT_READY_SECS = 60.0  # a pack that didn't come up isn't waited for again for this long (NAI-1)
_LAST_USE = {"at": time.monotonic()}
_RUNNING = {"at": -1e9, "value": False}
_STARTED = {"at": -1e9}
_NOT_READY = {"at": -1e9}


def _clock() -> float:
    """The clock the idle stop and the warm-up go by, looked up when called so a test can set it."""
    return time.monotonic()


def warming(clock=_clock) -> bool:
    """The pack was started for a request and hasn't answered yet: a search says "warming up"."""
    return clock() - _STARTED["at"] < WARM_TIMEOUT_SECS and not _RUNNING["value"]


def mark_used() -> None:
    _LAST_USE["at"] = time.monotonic()


def _ours_running() -> tuple[bool, bool]:
    """(the pack's own container exists, it runs), cached for a few seconds."""
    now = time.monotonic()
    name = pack_name()
    st, info = _docker("GET", f"/containers/{name}/json")
    ours = (
        st == 200
        and isinstance(info, dict)
        and bool(((info.get("Config") or {}).get("Labels") or {}).get(_label(name)))
    )
    running = ours and bool((info.get("State") or {}).get("Running"))
    if not running:
        _RUNNING.update(at=now, value=False)
    return ours, running


_WAKE_LOCK = threading.Lock()


def wake_for(url: str | None, sleep=time.sleep, clock=_clock, wait: float | None = None) -> bool:
    """Before a request to url: when it is the pack and the pack was stopped for idling, start it
    and wait until its models are loaded, at most `wait` seconds (a search passes what its own
    deadline leaves; indexing waits the full warm-up). True when the pack answers (or url isn't
    the pack). A search never waits minutes for a pack that is warming up or broken (NAI-1)."""
    if not is_pack_url(url):
        return True
    mark_used()
    if clock() - _RUNNING["at"] < RUNNING_CACHE_SECS and _RUNNING["value"]:
        return True
    limit = WARM_TIMEOUT_SECS if wait is None else max(0.0, min(wait, WARM_TIMEOUT_SECS))
    if wait is not None and clock() - _NOT_READY["at"] < NOT_READY_SECS:
        limit = 0.0  # it didn't come up a moment ago: don't hold this search for it
    with _WAKE_LOCK:
        if clock() - _RUNNING["at"] < RUNNING_CACHE_SECS and _RUNNING["value"]:
            return True
        ours, running = _ours_running()
        if not ours:
            return True  # not ours to start: the request goes as it would have
        if not running:
            logger.info("[AI pack] starting the AI container for a request (warming up)")
            _docker("POST", f"/containers/{pack_name()}/start")
            _STARTED["at"] = clock()
    deadline = clock() + limit
    while True:
        if models_ready():
            _RUNNING.update(at=clock(), value=True)
            return True
        if clock() + 2.0 > deadline:
            break
        sleep(2.0)
    if limit >= WARM_TIMEOUT_SECS:
        _NOT_READY["at"] = clock()  # waited the whole warm-up: broken, not warming
    return False


def idle_tick(cfg: dict[str, Any], indexing: bool = False, clock=_clock) -> bool:
    """Stops the pack's container when Kiboto uses it and nothing asked for it for the idle
    time. True when it stopped it."""
    try:
        idle_secs = max(1, int(cfg.get("idle_unload_minutes") or 15)) * 60
    except (TypeError, ValueError):
        idle_secs = 15 * 60
    if indexing or not in_use(cfg) or clock() - _LAST_USE["at"] < idle_secs:
        return False
    from backend.services import gpu_queue

    snap = gpu_queue.snapshot()
    running_map = snap.get("running")
    has_running = isinstance(running_map, dict) and any(running_map.values())
    if has_running or snap.get("active") or snap.get("waiting"):
        return False
    ours, running = _ours_running()
    if not (ours and running):
        return False
    logger.info("[AI pack] idle: stopping the AI container until the next question")
    _docker("POST", f"/containers/{pack_name()}/stop?t=20")
    _RUNNING.update(at=clock(), value=False)
    return True

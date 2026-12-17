"""Hardware probe and runtime recommendation for the local LLM.

The probe is read-only: it calls `nvidia-smi` if present and reads CPU/RAM counts.
Recommendations follow the memory budget of the machine:
- NVIDIA GPU with enough free VRAM for weights + KV cache -> full offload (fastest).
- Some VRAM but not enough -> Ollama splits layers between GPU and CPU automatically.
- No usable GPU -> CPU only, threads = physical cores (hyper-threads slow token generation).
"""
from __future__ import annotations

import math
import os
import shutil
import subprocess
from dataclasses import asdict, dataclass, field
from functools import lru_cache

import psutil

# Approximate resident size (GB) of Q4_K_M weights + 4K KV cache + compute buffers.
MODEL_FOOTPRINT_GB = {
    "qwen2.5:0.5b": 0.7,
    "qwen2.5:1.5b": 1.6,
    "qwen2.5:3b": 2.6,
    "qwen2.5:7b": 5.4,
}
VRAM_RESERVE_GB = 0.3


@dataclass
class GPU:
    name: str
    total_mb: int
    free_mb: int


@dataclass
class HardwareProfile:
    cpu_physical: int
    cpu_logical: int
    ram_total_gb: float
    ram_available_gb: float
    gpus: list[GPU] = field(default_factory=list)

    @property
    def best_gpu(self) -> GPU | None:
        return max(self.gpus, key=lambda g: g.free_mb, default=None)

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class RuntimeRecommendation:
    device: str            # "gpu" | "hybrid" | "cpu"
    model: str
    num_thread: int
    num_ctx: int
    num_batch: int
    reason: str

    def as_dict(self) -> dict:
        return asdict(self)


def _nvidia_gpus() -> list[GPU]:
    exe = shutil.which("nvidia-smi")
    if not exe:
        return []
    try:
        out = subprocess.run([exe, "--query-gpu=name,memory.total,memory.free", "--format=csv,noheader,nounits"],
                             capture_output=True, text=True, timeout=5, check=True).stdout
    except (subprocess.SubprocessError, OSError):
        return []
    gpus = []
    for line in out.strip().splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) == 3 and parts[1].isdigit() and parts[2].isdigit():
            gpus.append(GPU(parts[0], int(parts[1]), int(parts[2])))
    return gpus


@lru_cache(maxsize=1)
def probe() -> HardwareProfile:
    vm = psutil.virtual_memory()
    return HardwareProfile(
        cpu_physical=psutil.cpu_count(logical=False) or max(1, (os.cpu_count() or 2) // 2),
        cpu_logical=psutil.cpu_count(logical=True) or os.cpu_count() or 1,
        ram_total_gb=round(vm.total / 1024**3, 1),
        ram_available_gb=round(vm.available / 1024**3, 1),
        gpus=_nvidia_gpus(),
    )


def recommend(profile: HardwareProfile, preferred_model: str, device_pref: str = "auto",
              num_ctx: int = 4096) -> RuntimeRecommendation:
    need = MODEL_FOOTPRINT_GB.get(preferred_model, 2.0)
    required = round(need + VRAM_RESERVE_GB, 1)
    gpu = profile.best_gpu
    free_gb = (gpu.free_mb / 1024) if gpu else 0.0
    threads = max(1, profile.cpu_physical)
    if device_pref == "cpu" or gpu is None:
        why = "No NVIDIA GPU detected" if gpu is None else "CPU forced by configuration"
        return RuntimeRecommendation("cpu", preferred_model, threads, num_ctx, 256,
                                     f"{why}: CPU inference with {threads} threads (one per physical core).")
    if free_gb >= required:
        return RuntimeRecommendation("gpu", preferred_model, threads, num_ctx, 512,
                                     f"{gpu.name}: {free_gb:.1f} GB free VRAM fits the model "
                                     f"(~{need:.1f} GB + {VRAM_RESERVE_GB:.1f} GB reserve): all layers on GPU.")
    shown_free = math.floor(free_gb * 10) / 10
    return RuntimeRecommendation("hybrid", preferred_model, threads, num_ctx, 512,
                                 f"{gpu.name}: {shown_free:.1f} GB free VRAM < ~{required:.1f} GB needed "
                                 f"(model ~{need:.1f} GB + {VRAM_RESERVE_GB:.1f} GB reserve): Ollama offloads as "
                                 f"many layers as fit and runs the rest on {threads} CPU threads.")

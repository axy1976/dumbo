"""Hardware detection.

Dumbo must run on modest machines *and* make good use of big ones, so model
choice and GPU offload are decided from what the machine actually has, not
from what the developer's laptop happens to be.

No third-party dependencies (psutil is deliberately not required).
"""

from __future__ import annotations

import os
import platform
import sys
from dataclasses import dataclass, asdict


@dataclass(frozen=True)
class Hardware:
    system: str          # "Darwin" | "Linux" | "Windows"
    machine: str         # "arm64" | "x86_64" | ...
    cores: int
    ram_gb: float
    apple_silicon: bool  # Metal-capable unified-memory Mac

    @property
    def gpu_offload(self) -> bool:
        """Whether offloading layers to the GPU is expected to help by default.

        Apple Silicon (Metal) yes. CUDA/ROCm/Vulkan builds can't be detected
        reliably without importing the backend, so those users opt in with
        ``DUMBO_N_GPU_LAYERS``.
        """
        return self.apple_silicon

    def as_dict(self) -> dict:
        d = asdict(self)
        d["gpu_offload"] = self.gpu_offload
        return d


def _ram_bytes() -> int:
    """Total physical memory in bytes, 0 if unknown."""
    try:
        if hasattr(os, "sysconf") and "SC_PHYS_PAGES" in os.sysconf_names:
            return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (ValueError, OSError):
        pass
    if sys.platform == "win32":  # pragma: no cover - exercised on Windows only
        try:
            import ctypes

            class _MemStatus(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            st = _MemStatus()
            st.dwLength = ctypes.sizeof(_MemStatus)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))  # type: ignore[attr-defined]
            return int(st.ullTotalPhys)
        except Exception:
            return 0
    return 0


def detect_hardware() -> Hardware:
    system = platform.system()
    machine = platform.machine().lower()
    ram_gb = round(_ram_bytes() / (1024**3), 1)
    # DUMBO_RAM_GB lets tests (and unusual setups) override detection.
    override = os.getenv("DUMBO_RAM_GB")
    if override:
        try:
            ram_gb = float(override)
        except ValueError:
            pass
    return Hardware(
        system=system,
        machine=machine,
        cores=os.cpu_count() or 1,
        ram_gb=ram_gb,
        apple_silicon=(system == "Darwin" and machine in ("arm64", "aarch64")),
    )

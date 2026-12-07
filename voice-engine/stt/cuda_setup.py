"""Make the CUDA DLLs shipped in the nvidia-* pip wheels visible on Windows.

ctranslate2 loads cublas64_12.dll and cudnn*64_9.dll at runtime. The pip wheels
place them in site-packages/nvidia/<lib>/bin, which Windows does not search by
default. Must be imported before faster_whisper / ctranslate2.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

_added: list[str] = []


def register_cuda_dlls() -> list[str]:
    """Add every site-packages/nvidia/*/bin folder to the DLL search path."""
    if sys.platform != "win32" or _added:
        return list(_added)
    for base in map(Path, sys.path):
        nvidia = base / "nvidia"
        if not nvidia.is_dir():
            continue
        for bin_dir in sorted(nvidia.glob("*/bin")):
            path = str(bin_dir)
            os.add_dll_directory(path)
            # Some loaders ignore add_dll_directory; PATH covers them too.
            os.environ["PATH"] = path + os.pathsep + os.environ.get("PATH", "")
            _added.append(path)
    return list(_added)

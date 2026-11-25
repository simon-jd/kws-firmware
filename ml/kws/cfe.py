"""Host build of the firmware's C front end (lib/kwscore/src/features.c) loaded with ctypes."""

from __future__ import annotations

import ctypes
import subprocess
from pathlib import Path

import numpy as np

from .data import OUT, ROOT

SRC = [ROOT / "lib/kwscore/src/features.c", ROOT / "ml/csrc/fe_host.c"]
LIB = OUT / "libkwsfe.so"


def build(force: bool = False) -> Path:
    newest = max(p.stat().st_mtime for p in SRC + [ROOT / "lib/kwscore/src/features_tables.h"])
    if force or not LIB.exists() or LIB.stat().st_mtime < newest:
        OUT.mkdir(parents=True, exist_ok=True)
        cmd = ["cc", "-O2", "-std=c11", "-Wall", "-Werror", "-shared", "-fPIC", "-D_DEFAULT_SOURCE",
               f"-I{ROOT / 'lib/kwscore/include'}", f"-I{ROOT / 'lib/kwscore/src'}", *map(str, SRC), "-o", str(LIB), "-lm"]
        subprocess.run(cmd, check=True)
    return LIB


_lib = None


def columns(pcm: np.ndarray) -> np.ndarray:
    """Stream pcm (int16, 1-D) through the C front end in 160-sample frames; returns (ncol, 10) float32."""
    global _lib
    if _lib is None:
        _lib = ctypes.CDLL(str(build()))
        _lib.kws_fe_host_columns.restype = ctypes.c_int
    pcm = np.ascontiguousarray(pcm, dtype=np.int16)
    out = np.zeros((len(pcm) // 320 + 1, 10), dtype=np.float32)
    n = _lib.kws_fe_host_columns(pcm.ctypes.data_as(ctypes.c_void_p), len(pcm), out.ctypes.data_as(ctypes.c_void_p))
    return out[:n]


def window(pcm16000: np.ndarray) -> np.ndarray:
    """(49, 10) features of a 1 s clip through the C front end (same as the device's newest window)."""
    c = columns(pcm16000)
    assert c.shape[0] == 49, c.shape
    return c

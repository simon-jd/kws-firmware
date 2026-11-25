"""KWS model pipeline: data, features, DS-CNN model, training, INT8 quantisation, evaluation, clip, export."""

import ctypes
import glob
import site


def preload_cuda():
    """TF 2.21 dlopens libcusolver.so.11 by soname and misses the copy in the nvidia-cusolver wheel (the other CUDA
    wheels are found). Loading the wheel libraries RTLD_GLOBAL first makes that dlopen succeed. Call before
    `import tensorflow`; harmless without a GPU."""
    for sp in site.getsitepackages():
        base = f"{sp}/nvidia"
        for pat in ("nvjitlink", "cusparse", "cublas", "cusolver"):
            for lib in sorted(glob.glob(f"{base}/{pat}/lib/lib*.so*")):
                try:
                    ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
                except OSError:
                    pass

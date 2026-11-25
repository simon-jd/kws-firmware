"""Reference INT8 input features of the known clip, for the on-board `kws features` check (Task 11).

    cd ml && .venv/bin/python -m kws.ref_features [--windows 120]

Writes app/audio/expected_features.csv: one row per window w (window ends at sample 16000 + 1600 w,
i.e. frame seq 10 w + 99, the same windows as expected_results.csv): w, then 49 x 10 INT8 values in
the device's in_q order (column-major in time: column 0 = oldest, 10 coefficients each). The C front end
is the firmware's own features.c built for the host (kws.cfe); quantisation uses quant.json.
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from . import cfe, data, features
from . import features as F
from .clip import STRIDE


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--windows", type=int, default=120)
    a = ap.parse_args()
    q = json.loads((data.OUT / "quant.json").read_text())
    pcm = np.frombuffer((data.ROOT / "app/audio/clip.bin").read_bytes(), dtype="<i2")
    rows = []
    for w in range(a.windows):
        e = F.CLIP + w * STRIDE
        idx = np.arange(e - F.CLIP, e) % len(pcm)
        xq = features.quantize(cfe.window(pcm[idx])[None], q["input_scale"], q["input_zero_point"])[0]
        rows.append([w, *np.asarray(xq, dtype=np.int64).reshape(-1).tolist()])
    out = data.ROOT / "app/audio/expected_features.csv"
    out.write_text("\n".join(",".join(map(str, r)) for r in rows) + "\n")
    print(f"REF_FEATURES {len(rows)} windows x {len(rows[0]) - 1} values -> {out}")


if __name__ == "__main__":
    main()

"""Reference INT8 input features of the known clip, for the on-board `kws features` check (Task 11).

    uv run --locked --directory ml python -m kws.ref_features [--committed]

A thin wrapper around `kws.clip --expected-only`: it rewrites app/audio/expected_features.csv together with
expected_results.csv from app/audio/clip.bin, from the same per-window features (--committed: the shipped model in
app/model instead of build/ml).

expected_features.csv: one row per window w (window ends at sample 16000 + 1600 w, i.e. frame seq 10 w + 99, the
same 120 windows as expected_results.csv): w, then 49 x 10 INT8 values in the device's in_q order (column-major in
time: column 0 = oldest, 10 coefficients each). The C front end is the firmware's own features.c built for the host
(kws.cfe); quantisation is the model's input scale and zero point.
"""
from __future__ import annotations

import sys

from . import clip


def main(argv=None) -> None:
    clip.main(["--expected-only", *(sys.argv[1:] if argv is None else argv)])


if __name__ == "__main__":
    main()

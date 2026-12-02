"""Known clip for the timer input path: 12 s, 16 kHz int16, twelve 1 s slots from the official test set
(_silence_, the ten keywords, _unknown_), a low noise floor over the whole clip.

Keyword/unknown utterances are drawn (seeded) from test clips that the INT8 model classifies correctly; that
selection is deliberate: the clip is a functional reference for the firmware, not an accuracy measurement.

Outputs (app/audio/):
  clip.bin               raw little-endian int16, 192000 samples (384000 B; audio partition is 432 KiB)
  clip_timeline.csv      slot, start_sample, end_sample, label, source
  expected_results.csv   one row per 100 ms window over one loop of the clip (the device loops it): window end
                         sample and last frame seq (frame = 160 samples), top label, INT8 top score, whether the
                         window wraps across the loop point. Computed with the C front end + INT8 model.
  expected_features.csv  the same windows' INT8 model input (format in kws.ref_features), from the same features
                         as expected_results.csv, for the on-board `kws features` check.

    uv run --locked --directory ml python -m kws.clip [--committed] [--expected-only]

--committed uses the shipped model (app/model) instead of the training outputs in build/ml; --expected-only keeps
clip.bin and clip_timeline.csv and rewrites only the two expected CSVs (no dataset needed).
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path

import numpy as np

from . import data, export
from . import features as F

SLOTS = ["_silence_", "yes", "no", "up", "down", "_unknown_", "left", "right", "on", "off", "stop", "go"]
N = len(SLOTS) * F.CLIP
FRAME = 160
STRIDE_SAMPLES = 1600  # 100 ms
AUDIO_PARTITION = 432 * 1024
NOISE_FLOOR = 0.01


def expected(pcm: np.ndarray, tfl: bytes, q: dict):
    """Per-window results over one loop: window ends at E = 16000 + w*1600 (mod N, circular). Returns the rows and
    the (windows, 49, 10) C front-end features they were computed from."""
    from . import cfe
    from .evaluate import int8_predict

    rows, feats = [], []
    for w in range(N // STRIDE_SAMPLES):
        e = F.CLIP + w * STRIDE_SAMPLES
        idx = np.arange(e - F.CLIP, e) % N
        feats.append(cfe.window(pcm[idx]))
        rows.append({"w": w, "end_sample": e, "end_seq": e // FRAME - 1, "wraps": int(e > N)})
    feats = np.stack(feats)
    pred, score = int8_predict(tfl, feats, q)
    for r, p, s in zip(rows, pred, score):
        r.update(top=data.LABELS[p], top_index=int(p), score=int(s))
    return rows, feats


def write_expected(out: Path, pcm: np.ndarray, tfl: bytes, q: dict):
    """Write expected_results.csv and expected_features.csv into out from one pass over the windows, so the two
    references always share features and quantisation. Returns the result rows."""
    rows, feats = expected(pcm, tfl, q)
    with open(out / "expected_results.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=["w", "end_sample", "end_seq", "wraps", "top", "top_index", "score"])
        w.writeheader()
        w.writerows(rows)
    xq = F.quantize(feats, q["input_scale"], q["input_zero_point"]).reshape(len(rows), -1).tolist()
    lines = [",".join(map(str, [r["w"], *x])) for r, x in zip(rows, xq)]
    (out / "expected_features.csv").write_text("\n".join(lines) + "\n")
    return rows


def trained() -> tuple[bytes, dict]:
    """The training outputs in build/ml (kws.quantize), before kws.export copies them into app/model."""
    return (data.OUT / "dscnn_int8.tflite").read_bytes(), json.loads((data.OUT / "quant.json").read_text())


def make_clip(tfl: bytes, q: dict, out: Path) -> np.ndarray:
    """Select the slot utterances, add the noise floor, write clip.bin and clip_timeline.csv into out."""
    from .evaluate import int8_predict

    rng = np.random.default_rng(data.SEED)
    tl = data.test_list()
    noises = data._noise_bank()

    pcm = np.zeros(N, dtype=np.float32)
    timeline = []
    for k, lab in enumerate(SLOTS):
        cands = [p for p, y in tl if data.LABELS[y] == lab]
        cands = [cands[i] for i in rng.permutation(len(cands))[:40]]
        x = np.stack([data.load_wav(p) for p in cands])
        pred, score = int8_predict(tfl, F.mfcc(x), q)
        ok = [i for i in range(len(cands)) if data.LABELS[pred[i]] == lab]
        best = max(ok, key=lambda i: score[i]) if ok else 0
        pcm[k * F.CLIP : (k + 1) * F.CLIP] = x[best]
        timeline.append({"slot": k, "start_sample": k * F.CLIP, "end_sample": (k + 1) * F.CLIP, "label": lab,
                         "source": f"{cands[best].parent.name}/{cands[best].name}"})
    nz = noises[rng.integers(len(noises))]
    o = rng.integers(0, len(nz) - N)
    pcm += nz[o : o + N].astype(np.float32) * NOISE_FLOOR
    pcm = np.clip(np.round(pcm), -32768, 32767).astype("<i2")

    assert pcm.nbytes <= AUDIO_PARTITION, pcm.nbytes
    (out / "clip.bin").write_bytes(pcm.tobytes())
    with open(out / "clip_timeline.csv", "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(timeline[0]))
        w.writeheader()
        w.writerows(timeline)
    return pcm


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--committed", action="store_true", help="use the shipped model in app/model, not build/ml")
    ap.add_argument("--expected-only", action="store_true",
                    help="keep clip.bin and clip_timeline.csv; rewrite only the two expected CSVs")
    a = ap.parse_args(argv)
    tfl, q = export.committed() if a.committed else trained()
    out = data.ROOT / "app/audio"
    out.mkdir(parents=True, exist_ok=True)
    if a.expected_only:
        pcm = np.frombuffer((out / "clip.bin").read_bytes(), dtype="<i2")
    else:
        pcm = make_clip(tfl, q, out)
    rows = write_expected(out, pcm, tfl, q)
    aligned = [r for r in rows if (r["end_sample"] % F.CLIP) == 0 and not r["wraps"]]
    hit = sum(r["top"] == SLOTS[r["end_sample"] // F.CLIP - 1] for r in aligned)
    print(f"CLIP {pcm.nbytes} B of {AUDIO_PARTITION}; {len(rows)} windows; slot-aligned windows correct "
          f"{hit}/{len(aligned)}")


if __name__ == "__main__":
    main()

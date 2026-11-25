"""Speech Commands v0.02, 12-class task (10 keywords + _silence_ + _unknown_).

train/val: the official validation_list.txt / testing_list.txt split of the main archive. test: the official 12-class
test archive (speech_commands_test_set_v0.02), used unchanged. _unknown_ is downsampled to the mean keyword-class size,
_silence_ clips are random 1 s crops of _background_noise_ (scaled), same count. Train gets augmented copies (random
shift +-100 ms, background noise mixed in). Features are cached in build/ml/cache/.
"""

from __future__ import annotations

import json
import zlib
from pathlib import Path

import numpy as np
import soundfile as sf

from . import features

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
MAIN = DATA / "speech_commands_v0.02"
TEST = DATA / "speech_commands_test_set_v0.02"
OUT = ROOT / "build" / "ml"
CACHE = OUT / "cache"

KEYWORDS = ["yes", "no", "up", "down", "left", "right", "on", "off", "stop", "go"]
LABELS = ["_silence_", "_unknown_"] + KEYWORDS
SEED = 20261125


def have_data() -> bool:
    return (MAIN / "testing_list.txt").exists() and (TEST / "yes").is_dir()


def load_wav(path: Path) -> np.ndarray:
    x, sr = sf.read(str(path), dtype="int16")
    assert sr == features.SR, path
    if len(x) < features.CLIP:
        x = np.pad(x, (0, features.CLIP - len(x)))
    return x[: features.CLIP]


def _label_of(word: str) -> int:
    return LABELS.index(word) if word in KEYWORDS else 1


def split_lists():
    """Returns {split: [(relpath, label)]} for train/val from the main archive (silence added later)."""
    val = set(MAIN.joinpath("validation_list.txt").read_text().split())
    tst = set(MAIN.joinpath("testing_list.txt").read_text().split())
    out = {"train": [], "val": []}
    for wav in sorted(MAIN.glob("*/*.wav")):
        word = wav.parent.name
        if word.startswith("_"):
            continue
        rel = f"{word}/{wav.name}"
        if rel in tst:
            continue
        out["val" if rel in val else "train"].append((rel, _label_of(word)))
    return out


def test_list():
    return [(p, LABELS.index(p.parent.name)) for p in sorted(TEST.glob("*/*.wav"))]


def _noise_bank():
    return [load_noise(p) for p in sorted((MAIN / "_background_noise_").glob("*.wav"))]


def load_noise(p: Path) -> np.ndarray:
    x, sr = sf.read(str(p), dtype="int16")
    return x


def _balance(items, rng):
    """Downsample _unknown_ to the mean keyword-class count."""
    kw = [it for it in items if it[1] >= 2]
    unk = [it for it in items if it[1] == 1]
    n_per = len(kw) // len(KEYWORDS)
    idx = rng.choice(len(unk), size=min(n_per, len(unk)), replace=False)
    return kw + [unk[i] for i in sorted(idx)], n_per, len(unk)


def _silence(n, noises, rng, max_gain=1.0):
    out = np.zeros((n, features.CLIP), dtype=np.int16)
    for i in range(n):
        if rng.random() < 0.1:
            continue  # some pure digital silence
        nz = noises[rng.integers(len(noises))]
        s = rng.integers(0, len(nz) - features.CLIP)
        g = rng.uniform(0.0, max_gain)
        out[i] = np.clip(nz[s : s + features.CLIP].astype(np.float32) * g, -32768, 32767).astype(np.int16)
    return out


def _augment(x, noises, rng, shift=1600, p_noise=0.8, noise_max=0.1):
    out = np.empty_like(x)
    for i in range(len(x)):
        s = rng.integers(-shift, shift + 1)
        y = np.roll(x[i], s)
        if s > 0:
            y[:s] = 0
        elif s < 0:
            y[s:] = 0
        y = y.astype(np.float32)
        if rng.random() < p_noise:
            nz = noises[rng.integers(len(noises))]
            o = rng.integers(0, len(nz) - features.CLIP)
            y += nz[o : o + features.CLIP].astype(np.float32) * rng.uniform(0, noise_max)
        out[i] = np.clip(y, -32768, 32767).astype(np.int16)
    return out


def build(n_aug: int = 2, force: bool = False) -> dict:
    """Build (or load) the feature cache. Returns dict of arrays + meta."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / f"features_aug{n_aug}.npz"
    if f.exists() and not force:
        z = np.load(f)
        return {k: z[k] for k in z.files} | {"meta": json.loads((CACHE / "meta.json").read_text())}
    rng = np.random.default_rng(SEED)
    noises = _noise_bank()
    lists = split_lists()
    meta = {"seed": SEED, "labels": LABELS}
    out = {}
    for split in ("train", "val"):
        items, n_per, n_unk_all = _balance(lists[split], rng)
        pcm = np.stack([load_wav(MAIN / rel) for rel, _ in items])
        y = np.array([lab for _, lab in items], dtype=np.int64)
        sil = _silence(n_per, noises, rng)
        pcm = np.concatenate([pcm, sil])
        y = np.concatenate([y, np.zeros(len(sil), dtype=np.int64)])
        meta[split] = {
            "keyword_clips": int((y >= 2).sum()),
            "unknown_kept": int((y == 1).sum()),
            "unknown_available": n_unk_all,
            "silence": int(len(sil)),
        }
        feats = [features.mfcc(pcm)]
        ys = [y]
        if split == "train":
            for _ in range(n_aug):
                feats.append(features.mfcc(_augment(pcm, noises, rng)))
                ys.append(y)
        out[f"x_{split}"] = np.concatenate(feats)
        out[f"y_{split}"] = np.concatenate(ys)
    tl = test_list()
    pcm = np.stack([load_wav(p) for p, _ in tl])
    out["x_test"] = features.mfcc(pcm)
    out["y_test"] = np.array([lab for _, lab in tl], dtype=np.int64)
    out["pcm_test"] = pcm
    meta["test"] = {lab: int((out["y_test"] == i).sum()) for i, lab in enumerate(LABELS)}
    np.savez(f, **out)
    (CACHE / "meta.json").write_text(json.dumps(meta, indent=1))
    return out | {"meta": meta}


def speaker_hash(rel: str) -> int:
    return zlib.crc32(rel.split("/")[-1].split("_nohash_")[0].encode())

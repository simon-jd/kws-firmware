"""Speech Commands v0.02, 12-class task (10 keywords + _silence_ + _unknown_).

train/val: the official validation_list.txt / testing_list.txt split of the main archive. test: the official 12-class
test archive (speech_commands_test_set_v0.02), used unchanged. _unknown_ is downsampled to the mean keyword-class size,
_silence_ clips are random 1 s crops of _background_noise_ (scaled), same count. Train gets augmented copies (random
shift +-100 ms, background noise mixed in). Features are cached in build/ml/cache/, keyed by cache_key().

    uv run --locked --directory ml python -m kws.data fetch

downloads both archives into data/dl/ (or uses the ones already there), checks them against the sha256 values in
docs/versions.md, extracts them, and checks the extraction file by file against the archive. Only then does the
dataset count as present (have_data()); training and the dataset-dependent tests refuse or skip otherwise.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import tarfile
import urllib.request
import zlib
from pathlib import Path

import numpy as np
import soundfile as sf

from . import features

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data"
MAIN = DATA / "speech_commands_v0.02"
TEST = DATA / "speech_commands_test_set_v0.02"
DL = DATA / "dl"
OUT = ROOT / "build" / "ml"
CACHE = OUT / "cache"

URL = "https://storage.googleapis.com/download.tensorflow.org/data/"
# Socket timeout, in seconds, for each blocking operation of the download.
DOWNLOAD_TIMEOUT_S = 60
# archive name (without .tar.gz) -> sha256 (docs/versions.md); each extracts into data/<name>/
ARCHIVES = {
    "speech_commands_v0.02": "af14739ee7dc311471de98f5f9d2c9191b18aedfe957f4a6ff791c709868ff58",
    "speech_commands_test_set_v0.02": "cc2a00c1147c2254e9be3fa0f779d8c17421dc349b86366567a8edfa9acd51df",
}

KEYWORDS = ["yes", "no", "up", "down", "left", "right", "on", "off", "stop", "go"]
LABELS = ["_silence_", "_unknown_"] + KEYWORDS
SEED = 20261125


def _marker(name: str) -> Path:
    """Written by fetch() once data/<name>/ has been checked against the verified archive."""
    return DATA / f"{name}.verified"


def have_data() -> bool:
    return all(_marker(n).is_file() and _marker(n).read_text().split()[:1] == [sha] for n, sha in ARCHIVES.items())


def require_data() -> None:
    if not have_data():
        raise RuntimeError(f"dataset missing or not verified under {DATA}: run `uv run --locked --directory ml "
                           "python -m kws.data fetch`")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def _bad_files(tgz: Path, root: Path) -> list[str]:
    """Regular files of the archive that are missing under root or have another size."""
    bad = []
    with tarfile.open(tgz) as t:
        for m in t:
            if m.isfile():
                p = root / m.name
                if not p.is_file() or p.stat().st_size != m.size:
                    bad.append(m.name)
    return bad


def fetch(download: bool = True) -> None:
    """Download (unless already in data/dl), verify, extract and check both archives; see the module docstring.
    An existing data/<name>/ is never overwritten: it is adopted if it matches the archive, otherwise fetch stops."""
    DL.mkdir(parents=True, exist_ok=True)
    for name, sha in ARCHIVES.items():
        tgz = DL / f"{name}.tar.gz"
        if not tgz.exists():
            if not download:
                raise FileNotFoundError(tgz)
            part = tgz.with_name(tgz.name + ".part")
            print(f"FETCH {URL}{tgz.name}")
            with urllib.request.urlopen(URL + tgz.name, timeout=DOWNLOAD_TIMEOUT_S) as r, open(part, "wb") as f:
                shutil.copyfileobj(r, f, 1 << 20)
            part.replace(tgz)
        got = _sha256(tgz)
        if got != sha:
            raise RuntimeError(f"{tgz}: sha256 {got}, expected {sha} (docs/versions.md); delete it and fetch again")
        _marker(name).unlink(missing_ok=True)
        dest = DATA / name
        if not dest.exists():
            tmp = DATA / f".{name}.extract"
            if tmp.exists():
                shutil.rmtree(tmp)  # left over from an interrupted extraction
            with tarfile.open(tgz) as t:
                t.extractall(tmp, filter="data")
            tmp.rename(dest)
        bad = _bad_files(tgz, dest)
        if bad:
            raise RuntimeError(f"{dest}: {len(bad)} files missing or truncated (first: {bad[0]}); remove the "
                               "directory and fetch again")
        _marker(name).write_text(f"{sha}  {tgz.name}\n")
        print(f"DATA {name}: archive sha256 ok, extraction matches the archive")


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
    require_data()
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
    require_data()
    return [(p, LABELS.index(p.parent.name)) for p in sorted(TEST.glob("*/*.wav"))]


def _noise_bank():
    require_data()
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


# The cached features depend on these sources (MFCC front end; splits, balancing, silence and augmentation).
CACHE_SOURCES = [Path(features.__file__), Path(__file__)]


def cache_key(n_aug: int) -> str:
    """Hash of everything the cached features depend on: the sources above, the seed, the augmentation count, the
    labels and the dataset archive checksums."""
    h = hashlib.sha256()
    for p in CACHE_SOURCES:
        h.update(p.name.encode() + b"\0" + p.read_bytes() + b"\0")
    h.update(json.dumps({"seed": SEED, "n_aug": n_aug, "labels": LABELS, "archives": ARCHIVES},
                        sort_keys=True).encode())
    return h.hexdigest()[:16]


def build(n_aug: int = 2, force: bool = False) -> dict:
    """Build (or load) the feature cache. Returns dict of arrays + meta. The cache file is named by cache_key(), so
    a change to any input builds a new one instead of reusing stale features."""
    CACHE.mkdir(parents=True, exist_ok=True)
    key = cache_key(n_aug)
    f, fm = CACHE / f"features_aug{n_aug}_{key}.npz", CACHE / f"features_aug{n_aug}_{key}.json"
    if f.exists() and fm.exists() and not force:
        z = np.load(f)
        return {k: z[k] for k in z.files} | {"meta": json.loads(fm.read_text())}
    rng = np.random.default_rng(SEED)
    noises = _noise_bank()
    lists = split_lists()
    meta = {"seed": SEED, "labels": LABELS, "n_aug": n_aug, "cache_key": key}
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
    tmp = f.with_name(f.name + ".tmp")
    with open(tmp, "wb") as fh:
        np.savez(fh, **out)
    fm.write_text(json.dumps(meta, indent=1))
    tmp.replace(f)  # the .npz appears last, complete
    return out | {"meta": meta}


def speaker_hash(rel: str) -> int:
    return zlib.crc32(rel.split("/")[-1].split("_nohash_")[0].encode())


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description="Speech Commands v0.02: fetch and verify the dataset into data/")
    ap.add_argument("cmd", choices=["fetch"])
    ap.add_argument("--no-download", action="store_true", help="use only archives already in data/dl")
    a = ap.parse_args(argv)
    fetch(download=not a.no_download)


if __name__ == "__main__":
    main()

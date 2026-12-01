"""Feature cache (data.build): reused only while the feature and data code, the seed, the augmentation count and the
dataset checksums are unchanged. A tiny fake dataset stands in for Speech Commands."""

import zlib
from pathlib import Path

import numpy as np
import pytest

from kws import data
from kws import features as F


@pytest.fixture
def fake(tmp_path, monkeypatch):
    def load_wav(path):
        rng = np.random.default_rng(zlib.crc32(str(path).encode()))
        return rng.integers(-3000, 3000, F.CLIP).astype(np.int16)

    kw = [(f"{w}/s{i}_nohash_0.wav", data.LABELS.index(w)) for w in data.KEYWORDS for i in range(2)]
    unk = [(f"bed/u{i}_nohash_0.wav", 1) for i in range(3)]
    monkeypatch.setattr(data, "CACHE", tmp_path / "cache")
    monkeypatch.setattr(data, "split_lists", lambda: {"train": kw + unk, "val": kw[::2] + unk[:1]})
    monkeypatch.setattr(data, "test_list", lambda: [(Path(r), lab) for r, lab in kw[:4]])
    monkeypatch.setattr(data, "_noise_bank", lambda: [np.tile(load_wav("noise"), 3)])
    monkeypatch.setattr(data, "load_wav", load_wav)
    return tmp_path / "cache"


def test_cache_reused_when_nothing_changed(fake):
    a = data.build(n_aug=1)
    b = data.build(n_aug=1)
    assert len(list(fake.glob("*.npz"))) == 1
    np.testing.assert_array_equal(a["x_train"], b["x_train"])
    assert a["meta"] == b["meta"]


def test_cache_invalidated_by_seed(fake, monkeypatch):
    a = data.build(n_aug=1)
    monkeypatch.setattr(data, "SEED", data.SEED + 1)
    b = data.build(n_aug=1)
    assert b["meta"]["seed"] == data.SEED
    assert not np.array_equal(a["x_train"], b["x_train"])  # different augmentation draws


def test_cache_invalidated_by_dataset_checksum(fake, monkeypatch):
    data.build(n_aug=1)
    monkeypatch.setitem(data.ARCHIVES, "speech_commands_v0.02", "0" * 64)
    data.build(n_aug=1)
    assert len(list(fake.glob("*.npz"))) == 2


def test_cache_invalidated_by_feature_source(fake, monkeypatch, tmp_path):
    src = tmp_path / "features.py"
    src.write_bytes(Path(F.__file__).read_bytes())
    monkeypatch.setattr(data, "CACHE_SOURCES", [src, *data.CACHE_SOURCES[1:]])
    data.build(n_aug=1)
    src.write_text(src.read_text().replace("LOG_EPS = 1e-6", "LOG_EPS = 1e-5"))
    data.build(n_aug=1)
    assert len(list(fake.glob("*.npz"))) == 2


def test_cache_sources_cover_features_and_data():
    assert {p.name for p in data.CACHE_SOURCES} >= {"features.py", "data.py"}

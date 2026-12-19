"""Front-end tests: shapes, framing, generated C tables up to date, C front end == Python front end."""

import numpy as np
import pytest

from kws import cfe, data
from kws import features as F


def _speechlike(seed, n=16000):
    rng = np.random.default_rng(seed)
    t = np.arange(n) / F.SR
    f0 = rng.uniform(90, 250)
    x = sum(np.sin(2 * np.pi * f0 * k * t) / k for k in range(1, 12))
    env = np.clip(np.sin(np.pi * (t - rng.uniform(0, 0.3)) / rng.uniform(0.3, 0.7)), 0, None)
    x = x * env * rng.uniform(1000, 9000) + rng.standard_normal(n) * rng.uniform(1, 300)
    return np.clip(x, -32768, 32767).astype(np.int16)


def test_features_shape_49x10():
    assert F.mfcc(np.zeros(16000, np.int16)).shape == (49, 10)
    assert F.mfcc(np.zeros((3, 16000), np.int16)).shape == (3, 49, 10)


def test_framing_end_aligned():
    idx = F.frames(np.arange(16000, dtype=np.float32))
    assert idx.shape == (49, 512)
    assert idx[0, 0] == 128 and idx[-1, -1] == 15999


def test_batched_equals_single():
    x = np.stack([_speechlike(s) for s in range(3)])
    big = np.repeat(x, 1000, axis=0)[:2500]
    np.testing.assert_array_equal(F.mfcc(big)[[0, 2049]], F.mfcc(big[[0, 2049]]))


def test_c_tables_up_to_date(tmp_path):
    p = tmp_path / "t.h"
    F.write_c_tables(p)
    assert p.read_text() == (data.ROOT / "lib/kwscore/src/features_tables.h").read_text()


FEATURES_CMD = "uv run --locked --directory ml python -m kws.features"


def test_features_main_writes_committed_tables(tmp_path):
    """The features entry point writes the committed header when its output path is redirected."""
    out = tmp_path / "features_tables.h"
    F.main(out)
    assert out.read_bytes() == (data.ROOT / "lib/kwscore/src/features_tables.h").read_bytes()


def test_features_main_default_path_writes_committed_tables(tmp_path, monkeypatch):
    """python -m kws.features with no argument writes lib/kwscore/src/features_tables.h under ROOT."""
    assert F.ROOT == data.ROOT
    monkeypatch.setattr(F, "ROOT", tmp_path)
    (tmp_path / "lib/kwscore/src").mkdir(parents=True)
    F.main()
    out = tmp_path / "lib/kwscore/src/features_tables.h"
    assert out.read_bytes() == (data.ROOT / "lib/kwscore/src/features_tables.h").read_bytes()


def test_features_c_error_names_generator():
    """features.c tells you to regenerate with the features module entry point."""
    src = (data.ROOT / "lib/kwscore/src/features.c").read_text().splitlines()
    err = next(line for line in src if line.startswith("#error"))
    assert FEATURES_CMD in err
    doc = (data.ROOT / "ml/kws/features.py").read_text().split('"""', 2)[1]
    assert FEATURES_CMD in doc


def test_c_streaming_columns_count():
    # one column per 320 new samples once 512 are buffered
    for n in (511, 512, 831, 832, 16000, 32000):
        c = cfe.columns(np.zeros(n - n % 160, np.int16))
        assert len(c) == (0 if n - n % 160 < 512 else (n - n % 160 - 512) // 320 + 1)


@pytest.mark.parametrize("seed", range(10))
def test_c_matches_python_synthetic(seed):
    x = _speechlike(seed)
    np.testing.assert_allclose(cfe.window(x), F.mfcc(x), atol=2e-3, rtol=0)


def test_c_matches_python_silence():
    x = np.zeros(16000, np.int16)
    np.testing.assert_allclose(cfe.window(x), F.mfcc(x), atol=1e-4)


@pytest.mark.skipif(not data.have_data(), reason="dataset not fetched (kws.data fetch)")
def test_c_features_match_python():
    """200 official test clips: INT8 features within +-1 LSB for >= 99 % of values (plan, Task 5)."""
    tl = data.test_list()
    rng = np.random.default_rng(0)
    pick = rng.choice(len(tl), 200, replace=False)
    scale, zp = 0.2, 0  # conservative: finer than any trained input scale seen (checked against quant.json below)
    qj = data.OUT / "quant.json"
    if qj.exists():
        import json

        q = json.loads(qj.read_text())
        scale, zp = q["input_scale"], q["input_zero_point"]
    a, c = [], []
    for i in pick:
        x = data.load_wav(tl[i][0])
        a.append(F.quantize(F.mfcc(x), scale, zp))
        c.append(F.quantize(cfe.window(x), scale, zp))
    d = np.abs(np.stack(a).astype(int) - np.stack(c).astype(int))
    assert (d <= 1).mean() >= 0.99
    assert d.max() <= 2


def test_twiddle_grid_reproduces_reference_angles():
    """Every butterfly and real split coefficient keeps the old binary32 value."""
    import math
    import re
    import struct

    text = (data.ROOT / "lib/kwscore/src/features_tables.h").read_text()
    for suffix, fn in (("re", math.cos), ("im", math.sin)):
        body = text.split(f"kws_fe_twiddle_{suffix}[", 1)[1].split("{", 1)[1].split("}", 1)[0]
        table = [struct.pack("f", float(v)) for v in re.findall(r"(-?\d+\.\d+e[+-]\d+)f", body)]
        assert len(table) == F.NFFT // 2
        for length in (2, 4, 8, 16, 32, 64, 128, 256, 512):
            for k in range(length // 2):
                angle = -2 * math.pi / length * k
                assert table[k * (F.NFFT // length)] == struct.pack("f", fn(angle))


@pytest.mark.parametrize("kind", ["impulse", "alternating", "clipped", "noise"])
def test_extreme_pcm_through_reference_fft(kind):
    x = np.zeros(16000, dtype=np.int16)
    if kind == "impulse":
        x[::257] = -32768
    elif kind == "alternating":
        x[::2], x[1::2] = 32767, -32768
    elif kind == "clipped":
        x[:] = 32767
    else:
        x = np.random.default_rng(288).integers(-32768, 32768, x.shape, dtype=np.int16)
    actual = cfe.window(x)
    assert np.isfinite(actual).all()
    np.testing.assert_allclose(actual, F.mfcc(x), atol=2e-3, rtol=0)

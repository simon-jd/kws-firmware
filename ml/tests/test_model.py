"""Model tests: architecture, op set after INT8 conversion, INT8 I/O. Conversion of an untrained model keeps them
fast and independent of training. The committed model (app/model) is always checked; the trained artifact in
build/ml (git-ignored) only when it exists."""

import hashlib
import json

import numpy as np
import pytest

from kws import data, export, preload_cuda

ALLOWED_OPS = {"CONV_2D", "DEPTHWISE_CONV_2D", "AVERAGE_POOL_2D", "RESHAPE", "FULLY_CONNECTED", "SOFTMAX"}


@pytest.fixture(scope="module")
def tfl_untrained():
    preload_cuda()
    import tensorflow as tf

    from kws.model import dscnn_s, to_int8_tflite

    tf.keras.utils.set_random_seed(1)
    rep = np.random.default_rng(0).normal(0, 5, (32, 49, 10, 1)).astype(np.float32)
    return to_int8_tflite(dscnn_s(), rep)


def _interp(tfl):
    from kws.model import interpreter

    return interpreter(tfl)


def test_model_shape_and_size():
    preload_cuda()
    from kws.model import dscnn_s

    m = dscnn_s()
    assert m.input_shape == (None, 49, 10, 1) and m.output_shape == (None, 12)
    assert 20_000 < m.count_params() < 40_000


def test_quantized_model_ops(tfl_untrained):
    ops = {op["op_name"] for op in _interp(tfl_untrained)._get_ops_details()}
    assert ops <= ALLOWED_OPS, ops - ALLOWED_OPS


def test_int8_io(tfl_untrained):
    it = _interp(tfl_untrained)
    i, o = it.get_input_details()[0], it.get_output_details()[0]
    assert i["dtype"] == np.int8 and o["dtype"] == np.int8
    assert list(i["shape"]) == [1, 49, 10, 1] and list(o["shape"]) == [1, 12]
    it.set_tensor(i["index"], np.zeros((1, 49, 10, 1), np.int8))
    it.invoke()
    assert it.get_tensor(o["index"]).shape == (1, 12)


def test_committed_model():
    """model_data.c holds the model of model.sha256, with the allowed ops and labels.h's I/O quantisation."""
    tfl, q = export.committed()
    sha = hashlib.sha256(tfl).hexdigest()
    assert sha == (data.ROOT / "app/model/model.sha256").read_text().split()[0]
    assert f'KWS_MODEL_SHA256 "{sha}"' in (data.ROOT / "app/model/model_data.h").read_text()
    it = _interp(tfl)
    ops = {op["op_name"] for op in it._get_ops_details()}
    assert ops <= ALLOWED_OPS, ops - ALLOWED_OPS
    i, o = it.get_input_details()[0], it.get_output_details()[0]
    assert (q["input_scale"], q["input_zero_point"]) == i["quantization"]
    assert (q["output_scale"], q["output_zero_point"]) == o["quantization"]


@pytest.mark.skipif(not (data.OUT / "dscnn_int8.tflite").exists(), reason="model not trained yet")
def test_trained_artifact_matches_export():
    tfl = (data.OUT / "dscnn_int8.tflite").read_bytes()
    ops = {op["op_name"] for op in _interp(tfl)._get_ops_details()}
    assert ops <= ALLOWED_OPS
    sha = data.ROOT / "app/model/model.sha256"
    if sha.exists():
        assert sha.read_text().split()[0] == hashlib.sha256(tfl).hexdigest()
    ev = data.OUT / "eval.json"
    if ev.exists():
        e = json.loads(ev.read_text())
        assert e["fe_q_within1"] >= 0.99


@pytest.mark.skipif(not (data.ROOT / "app/audio/clip.bin").exists(), reason="clip not generated yet")
def test_known_clip_artifacts(tmp_path):
    """clip.bin fits the audio partition; both expected CSVs regenerate byte for byte from clip.bin + the committed
    model (what `kws.clip --committed --expected-only` writes)."""
    from kws import clip

    pcm = np.frombuffer((data.ROOT / "app/audio/clip.bin").read_bytes(), dtype="<i2")
    assert len(pcm) == clip.N and pcm.nbytes <= clip.AUDIO_PARTITION
    tfl, q = export.committed()
    rows = clip.write_expected(tmp_path, pcm, tfl, q)
    assert len(rows) == clip.N // clip.STRIDE_SAMPLES
    for name in ("expected_results.csv", "expected_features.csv"):
        assert (tmp_path / name).read_bytes() == (data.ROOT / "app/audio" / name).read_bytes(), name

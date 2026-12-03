"""Numbers in docs/results/model.md trace to the committed records in docs/results/model/.

The checks load those JSON files and render lines with report_lines(), the same formatting write_report() uses.
They do not import TensorFlow or LiteRT and do not read build/.
"""

import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
RECORDS = ROOT / "docs/results/model"
RECORD_NAMES = ("train.json", "quant.json", "eval.json", "data-meta.json")


def _load():
    res = json.loads((RECORDS / "eval.json").read_text())
    q = json.loads((RECORDS / "quant.json").read_text())
    tr = json.loads((RECORDS / "train.json").read_text())
    meta = json.loads((RECORDS / "data-meta.json").read_text())
    return res, q, tr, meta


def _assert_report(md_text, res, q, tr, meta):
    """The record-derived lines and the Reproduce block are exactly what the generator writes.

    That is the three accuracy rows, the INT8-vs-float and C-vs-Python deltas, the front-end agreement line,
    the model line (bytes, sha256, parameters, ops), the quantisation line, the training line (epochs, batch,
    lr, augmented copies, best val, seconds, GPU/CPU), the Data line and the confusion matrix.
    """
    from kws.evaluate import report_lines, reproduce_lines

    lines = md_text.splitlines()
    start = lines.index("Reproduce:")
    end = next(i for i, line in enumerate(lines) if i > start and line.startswith("Versions:"))
    assert lines[:start] == report_lines(res, q, tr, meta)
    assert lines[start:end] == reproduce_lines()
    assert end == len(lines) - 1


def test_model_md_numbers_match_committed_records():
    """docs/results/model.md is the lines report_lines() renders from the committed records, then Reproduce and Versions."""
    res, q, tr, meta = _load()
    _assert_report((ROOT / "docs/results/model.md").read_text(), res, q, tr, meta)


def test_number_check_rejects_a_wrong_value(tmp_path):
    """A wrong accuracy in model.md, or in eval.json, fails the same check."""
    res, q, tr, meta = _load()
    md = (ROOT / "docs/results/model.md").read_text()
    assert md.count("94.76 %") == 1
    wrong_md = tmp_path / "model.md"
    wrong_md.write_text(md.replace("94.76 %", "94.75 %", 1))
    with pytest.raises(AssertionError):
        _assert_report(wrong_md.read_text(), res, q, tr, meta)

    payload = json.loads((RECORDS / "eval.json").read_text())
    payload["acc_float"] = 0.5
    wrong_eval = tmp_path / "eval.json"
    wrong_eval.write_text(json.dumps(payload))
    shifted = json.loads(wrong_eval.read_text())
    with pytest.raises(AssertionError):
        _assert_report(md, shifted, q, tr, meta)


def _assert_shipped_quant(q, shipped_q):
    """Each quantisation parameter committed() returns equals the same key in quant.json. Exact, no tolerance."""
    assert {k: q[k] for k in shipped_q} == shipped_q


def test_eval_sha_and_quant_bytes_match_shipped_model():
    """eval.json's tflite_sha256 is model.sha256 and the sha256 in model.md; quant.json matches the shipped model.

    The size is len() of the model app/model/model_data.c holds (kws.export.committed, as test_model.py uses).
    committed() also returns the INT8 scales and zero-points read from labels.h (input_scale, input_zero_point,
    output_scale, output_zero_point). Each equals the same key in quant.json. model.md prints a scale to 6
    significant digits, which would still match after 0.5112193822860718 -> 0.51121939; this comparison would not.
    """
    res, q, _, _ = _load()
    sha = (ROOT / "app/model/model.sha256").read_text().split()[0]
    assert res["tflite_sha256"] == sha
    assert f"sha256 `{sha}`" in (ROOT / "docs/results/model.md").read_text()
    from kws import export

    tfl, shipped_q = export.committed()
    assert q["bytes"] == len(tfl)
    _assert_shipped_quant(q, shipped_q)


def test_quant_check_rejects_scale_below_printed_digits(tmp_path):
    """A quant.json input_scale of 0.51121939 fails the same shipped-parameter comparison."""
    from kws import export

    _, shipped_q = export.committed()
    payload = json.loads((RECORDS / "quant.json").read_text())
    payload["input_scale"] = 0.51121939
    wrong = tmp_path / "quant.json"
    wrong.write_text(json.dumps(payload))
    shifted = json.loads(wrong.read_text())
    with pytest.raises(AssertionError):
        _assert_shipped_quant(shifted, shipped_q)


def test_confusion_matrix_rows_match_test_counts():
    """Each confusion-matrix row sums to that class's data-meta.json test count, and the rows sum to n_test."""
    res, _, _, meta = _load()
    rows = res["confusion_int8_cfe"]
    assert sum(sum(row) for row in rows) == res["n_test"]
    assert sum(meta["test"].values()) == res["n_test"]
    assert [sum(row) for row in rows] == [meta["test"][label] for label in meta["labels"]]


def test_committed_records_use_pipeline_json():
    """The committed records are json.dumps(..., indent=1) with no trailing newline, as the pipeline writes them."""
    for name in RECORD_NAMES:
        raw = (RECORDS / name).read_bytes()
        assert json.dumps(json.loads(raw), indent=1).encode() == raw


def test_write_result_records_copies_bytes(tmp_path, monkeypatch):
    """write_result_records copies train.json, quant.json and eval.json and dumps data-meta.json.

    data.ROOT and data.OUT are the tmp paths, as test_write_report_writes_reproduce_lines sets them.
    """
    from kws import data
    from kws.evaluate import write_result_records

    root = tmp_path / "root"
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(data, "ROOT", root)
    monkeypatch.setattr(data, "OUT", out)
    # A trailing newline is not what json.dumps writes. A byte copy keeps it; a re-dump would not.
    train = (RECORDS / "train.json").read_bytes() + b"\n"
    quant = (RECORDS / "quant.json").read_bytes()
    eval_bytes = (RECORDS / "eval.json").read_bytes() + b"\n"
    (out / "train.json").write_bytes(train)
    (out / "quant.json").write_bytes(quant)
    (out / "eval.json").write_bytes(eval_bytes)
    meta = {"seed": 1, "labels": ["yes"], "train": {"keyword_clips": 3}, "val": {"keyword_clips": 1},
            "test": {"yes": 3}}
    write_result_records(meta)
    dest = root / "docs/results/model"
    assert (dest / "train.json").read_bytes() == train
    assert (dest / "quant.json").read_bytes() == quant
    assert (dest / "eval.json").read_bytes() == eval_bytes
    assert (dest / "data-meta.json").read_bytes() == json.dumps(meta, indent=1).encode()
    assert sorted(p.name for p in dest.iterdir()) == sorted(RECORD_NAMES)

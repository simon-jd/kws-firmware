"""Accuracy on the official 12-class test set: float, INT8 with Python features, INT8 with the C front end.
Writes build/ml/eval.json, the records under docs/results/model/, and docs/results/model.md.

    flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.evaluate
"""

from __future__ import annotations

import hashlib
import json
import platform

from . import preload_cuda

# Reproduce block of docs/results/model.md (commands in pipeline order, then the note under the fence).
REPRODUCE = [
    "uv run --locked --directory ml python -m kws.data fetch",
    "flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.train",
    "flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.quantize",
    "uv run --locked --directory ml python -m kws.export",
    "uv run --locked --directory ml python -m kws.clip",
    "flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.evaluate",
]
REPRODUCE_NOTE = [
    "Training is not bit-for-bit repeatable (the GPU kernels are nondeterministic and op determinism is not "
    "enabled), so rerunning the chain gives a different model with different weights and accuracies, and it "
    "replaces app/model, app/audio and the records in docs/results/model/.",
    "The INT8 numbers above belong to the shipped model (its sha256 is the one in the Model line and in "
    "app/model/model.sha256). The Float32 row belongs to the Keras model it was quantised from "
    "(build/ml/dscnn_float.keras, not committed). app/model/model_data.c is the root artefact: "
    "`uv run --locked --directory ml python -m kws.clip --committed --expected-only` regenerates "
    "app/audio/expected_results.csv and expected_features.csv byte for byte from it and app/audio/clip.bin "
    "(which it keeps) (ml/tests/test_model.py checks this).",
]
# One sentence in docs/results/model.md: the numbers above the Reproduce block come from this run's records.
RECORDS_NOTE = (
    "The numbers above come from the records in `docs/results/model/` "
    "(train.json, quant.json, eval.json, data-meta.json) written by the same run."
)


def reproduce_lines() -> list[str]:
    """Reproduce block of docs/results/model.md: heading, fenced commands, then the note."""
    return ["Reproduce:", "```", *REPRODUCE, "```", *REPRODUCE_NOTE]


def int8_predict(tfl: bytes, x, q):
    import numpy as np
    from . import features
    from .model import interpreter

    it = interpreter(tfl)
    i, o = it.get_input_details()[0], it.get_output_details()[0]
    xq = features.quantize(x, q["input_scale"], q["input_zero_point"])
    pred, score = np.zeros(len(x), dtype=np.int64), np.zeros(len(x), dtype=np.int8)
    for k in range(len(x)):
        it.set_tensor(i["index"], xq[k][None, :, :, None])
        it.invoke()
        y = it.get_tensor(o["index"])[0]
        pred[k], score[k] = int(np.argmax(y)), y.max()
    return pred, score


def confusion(y, p, n):
    import numpy as np

    m = np.zeros((n, n), dtype=np.int64)
    for a, b in zip(y, p):
        m[a, b] += 1
    return m


def main():
    preload_cuda()
    import numpy as np
    import tensorflow as tf

    from . import cfe, data

    d = data.build()
    x, y = d["x_test"], d["y_test"]
    model = tf.keras.models.load_model(data.OUT / "dscnn_float.keras")
    p_float = np.argmax(model.predict(x[..., None], verbose=0), axis=1)
    tfl = (data.OUT / "dscnn_int8.tflite").read_bytes()
    q = json.loads((data.OUT / "quant.json").read_text())
    p_int8, _ = int8_predict(tfl, x, q)
    xc = np.stack([cfe.window(pcm) for pcm in d["pcm_test"]])
    p_c, _ = int8_predict(tfl, xc, q)
    diff = np.abs(xc - x)
    qa = data.features.quantize(x, q["input_scale"], q["input_zero_point"]).astype(int)
    qc = data.features.quantize(xc, q["input_scale"], q["input_zero_point"]).astype(int)
    res = {
        "n_test": int(len(y)),
        "acc_float": float((p_float == y).mean()),
        "acc_int8_pyfe": float((p_int8 == y).mean()),
        "acc_int8_cfe": float((p_c == y).mean()),
        "fe_max_abs_diff": float(diff.max()),
        "fe_q_exact": float((qa == qc).mean()),
        "fe_q_within1": float((np.abs(qa - qc) <= 1).mean()),
        "fe_q_values": int(qa.size),
        "fe_q_differ": int(np.count_nonzero(qa != qc)),
        "confusion_int8_cfe": confusion(y, p_c, len(data.LABELS)).tolist(),
        "tflite_sha256": hashlib.sha256(tfl).hexdigest(),
    }
    (data.OUT / "eval.json").write_text(json.dumps(res, indent=1))
    print("EVAL", json.dumps({k: v for k, v in res.items() if k != "confusion_int8_cfe"}))
    write_result_records(d["meta"])
    write_report(res, q, d["meta"])


def write_result_records(meta) -> None:
    """Copy build/ml/{train,quant,eval}.json into docs/results/model/ and write data-meta.json.

    The three files are copied byte for byte, so eval.json matches the text this run wrote under build/ml.
    data-meta.json is the dataset meta already loaded, dumped the way data.py dumps it.
    """
    from . import data

    dest = data.ROOT / "docs/results/model"
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("train.json", "quant.json", "eval.json"):
        (dest / name).write_bytes((data.OUT / name).read_bytes())
    (dest / "data-meta.json").write_text(json.dumps(meta, indent=1))


def _percent_below_one(frac: float) -> str:
    """Percent with enough decimals that a share below 1 does not read as 100 %."""
    for digits in (2, 4, 6, 8, 10, 12):
        rendered = f"{100 * frac:.{digits}f}"
        if not rendered.startswith("100"):
            return f"{rendered} %"
    return f"{100 * frac:.16f} %"


def fe_agreement(res) -> str:
    """INT8 C-vs-Python agreement. A share below 1 is never printed as 100 %.

    Counts come from `fe_q_values` / `fe_q_differ` when present. An older eval.json has only the
    shares: the differing count is then `round((1 - share) * n_test * NCOL * NMFCC)`.
    When both counts and `fe_q_exact` are present they must agree
    (`fe_q_differ == round((1 - fe_q_exact) * fe_q_values)`), or this raises ValueError.
    """
    from .features import NCOL, NMFCC

    per = NCOL * NMFCC
    n_test = int(res["n_test"])
    values = int(res["fe_q_values"]) if "fe_q_values" in res else n_test * per
    if "fe_q_values" in res and "fe_q_differ" in res and "fe_q_exact" in res:
        from_share = int(round((1.0 - float(res["fe_q_exact"])) * values))
        if int(res["fe_q_differ"]) != from_share:
            raise ValueError(
                f"fe_q_differ {int(res['fe_q_differ'])} != round((1 - fe_q_exact) * fe_q_values) "
                f"({from_share}) for fe_q_exact {float(res['fe_q_exact'])}"
            )
    if "fe_q_differ" in res:
        differ = int(res["fe_q_differ"])
    else:
        differ = int(round((1.0 - float(res["fe_q_exact"])) * n_test * per))
    if differ == 0:
        text = f"INT8 features all equal ({values:,} values)"
    else:
        text = (
            f"INT8 features equal except {differ:,} of {values:,} values "
            f"({_percent_below_one(float(res['fe_q_exact']))})"
        )
    if "fe_q_within1" not in res:
        return text
    within = float(res["fe_q_within1"])
    if within >= 1.0:
        return f"{text}, within +-1 LSB {100 * within:.2f} %"
    w_differ = int(round((1.0 - within) * values))
    return (
        f"{text}, within +-1 LSB except {w_differ:,} of {values:,} values "
        f"({_percent_below_one(within)})"
    )


def report_lines(res, q, tr, meta) -> list[str]:
    """Lines of docs/results/model.md before the Reproduce block.

    TensorFlow and LiteRT are not imported here. write_report() adds reproduce_lines() and the Versions line;
    only that line needs them.
    """
    from . import data

    L = data.LABELS
    pt = lambda v: f"{100 * v:.2f} %"  # noqa: E731
    lines = [
        "# Model results (H2, Task 5)",
        "",
        "DS-CNN-S (MLPerf Tiny KWS architecture), 12 classes, trained here on Speech Commands v0.02.",
        "Features: 49x10 MFCC (512-sample Hann window, 320 hop, 40 mel 20-7600 Hz, log, DCT-II 10), end-aligned framing.",
        "",
        "| | Accuracy (official 12-class test set, n = %d) |" % res["n_test"],
        "|---|---|",
        f"| Float32 (Keras) | {pt(res['acc_float'])} |",
        f"| INT8, Python features | {pt(res['acc_int8_pyfe'])} |",
        f"| INT8, C front end (firmware code, host build, streamed in 10 ms frames) | {pt(res['acc_int8_cfe'])} |",
        "",
        "Targets (docs/plan.md): float >= 92 %; INT8 within 1 pt of float; C front end within 0.5 pt of Python features.",
        "",
        f"- INT8 vs float: {100 * (res['acc_int8_pyfe'] - res['acc_float']):+.2f} pt; "
        f"C vs Python front end: {100 * (res['acc_int8_cfe'] - res['acc_int8_pyfe']):+.2f} pt.",
        f"- Front-end agreement: max |float diff| {res['fe_max_abs_diff']:.2e}; {fe_agreement(res)}.",
        f"- Model: {q['bytes']} B `.tflite`, sha256 `{res['tflite_sha256']}`, {tr['params']} parameters; ops "
        f"{', '.join(q['ops'])}.",
        f"- Quantisation: input scale {q['input_scale']:.6g} zp {q['input_zero_point']}; output scale "
        f"{q['output_scale']:.6g} zp {q['output_zero_point']}.",
        f"- Training: {tr['epochs']} epochs, batch {tr['batch']}, Adam lr {tr['lr']} cosine, {tr['aug']} augmented "
        f"copies (shift +-100 ms, background noise); best val {pt(tr['best_val_acc'])}; {tr['train_s']} s on "
        f"{'GPU' if tr['gpu'] else 'CPU'}.",
        f"- Data: train {meta['train']}, val {meta['val']}; unknown downsampled to the mean keyword-class size.",
        "",
        "Confusion matrix (INT8, C front end; rows = truth, columns = prediction):",
        "",
        "| | " + " | ".join(L) + " |",
        "|---|" + "---|" * len(L),
    ]
    for i, row in enumerate(res["confusion_int8_cfe"]):
        lines.append(f"| {L[i]} | " + " | ".join(str(v) for v in row) + " |")
    lines += ["", RECORDS_NOTE, ""]
    return lines


def versions_line() -> str:
    """The Versions line. This is the only report text that imports TensorFlow and LiteRT."""
    import ai_edge_litert
    import numpy as np
    import tensorflow as tf

    return (
        f"Versions: Python {platform.python_version()}, TensorFlow {tf.__version__}, ai-edge-litert "
        f"{getattr(ai_edge_litert, '__version__', '?')}, numpy {np.__version__}."
    )


def write_report(res, q, meta):
    from . import data

    tr = json.loads((data.OUT / "train.json").read_text())
    lines = [*report_lines(res, q, tr, meta), *reproduce_lines(), versions_line()]
    out = data.ROOT / "docs/results/model.md"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n")


if __name__ == "__main__":
    main()

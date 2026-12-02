"""Full-integer (INT8 in/out) post-training quantisation with a representative dataset from the train features.

    flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.quantize
"""

from __future__ import annotations

import json

from . import preload_cuda


def main():
    preload_cuda()
    import numpy as np
    import tensorflow as tf

    from . import data
    from .model import interpreter, tflite_ops, to_int8_tflite

    d = data.build()
    model = tf.keras.models.load_model(data.OUT / "dscnn_float.keras")
    rng = np.random.default_rng(data.SEED)
    rep = d["x_train"][rng.choice(len(d["x_train"]), 1000, replace=False)][..., None].astype(np.float32)

    tfl = to_int8_tflite(model, rep)
    path = data.OUT / "dscnn_int8.tflite"
    path.write_bytes(tfl)

    it = interpreter(tfl)
    i, o = it.get_input_details()[0], it.get_output_details()[0]
    q = {
        "input_scale": float(i["quantization"][0]), "input_zero_point": int(i["quantization"][1]),
        "output_scale": float(o["quantization"][0]), "output_zero_point": int(o["quantization"][1]),
        "bytes": len(tfl), "ops": sorted(tflite_ops(tfl)),
    }
    (data.OUT / "quant.json").write_text(json.dumps(q, indent=1))
    print("QUANT", json.dumps(q))


if __name__ == "__main__":
    main()

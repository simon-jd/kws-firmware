"""Train DS-CNN-S. Run on the shared GPU under the lock:

    flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.train [--epochs 40]
"""

from __future__ import annotations

import argparse
import json
import time

from . import preload_cuda


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--epochs", type=int, default=40)
    ap.add_argument("--batch", type=int, default=128)
    ap.add_argument("--lr", type=float, default=2e-3)
    ap.add_argument("--aug", type=int, default=2)
    a = ap.parse_args(argv)

    preload_cuda()
    import numpy as np
    import tensorflow as tf

    from . import data
    from .model import dscnn_s

    tf.keras.utils.set_random_seed(data.SEED)
    t0 = time.time()
    d = data.build(n_aug=a.aug)
    print(f"features ready in {time.time() - t0:.0f}s: train {d['x_train'].shape} val {d['x_val'].shape} "
          f"test {d['x_test'].shape}", flush=True)
    x_tr, y_tr = d["x_train"][..., None], d["y_train"]
    x_va, y_va = d["x_val"][..., None], d["y_val"]

    model = dscnn_s(len(data.LABELS))
    steps = a.epochs * int(np.ceil(len(x_tr) / a.batch))
    lr = tf.keras.optimizers.schedules.CosineDecay(a.lr, steps, alpha=0.01)
    model.compile(optimizer=tf.keras.optimizers.Adam(lr), loss="sparse_categorical_crossentropy",
                  metrics=["accuracy"])
    data.OUT.mkdir(parents=True, exist_ok=True)
    ckpt = data.OUT / "dscnn_float.keras"
    cb = [tf.keras.callbacks.ModelCheckpoint(str(ckpt), monitor="val_accuracy", save_best_only=True)]
    h = model.fit(x_tr, y_tr, validation_data=(x_va, y_va), epochs=a.epochs, batch_size=a.batch, callbacks=cb,
                  verbose=2)
    best = tf.keras.models.load_model(ckpt)
    _, test_acc = best.evaluate(d["x_test"][..., None], d["y_test"], verbose=0)
    info = {
        "epochs": a.epochs, "batch": a.batch, "lr": a.lr, "aug": a.aug, "params": int(best.count_params()),
        "best_val_acc": float(max(h.history["val_accuracy"])), "test_acc_float": float(test_acc),
        "train_s": round(time.time() - t0), "gpu": [g.name for g in tf.config.list_physical_devices("GPU")],
    }
    (data.OUT / "train.json").write_text(json.dumps(info, indent=1))
    print("TRAIN", json.dumps(info), flush=True)


if __name__ == "__main__":
    main()

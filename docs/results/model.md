# Model results (H2, Task 5)

DS-CNN-S (MLPerf Tiny KWS architecture), 12 classes, trained here on Speech Commands v0.02.
Features: 49x10 MFCC (512-sample Hann window, 320 hop, 40 mel 20-7600 Hz, log, DCT-II 10), end-aligned framing.

| | Accuracy (official 12-class test set, n = 4890) |
|---|---|
| Float32 (Keras) | 94.76 % |
| INT8, Python features | 94.72 % |
| INT8, C front end (firmware code, host build, streamed in 10 ms frames) | 94.72 % |

Targets (docs/plan.md): float >= 92 %; INT8 within 1 pt of float; C front end within 0.5 pt of Python features.

- INT8 vs float: -0.04 pt; C vs Python front end: +0.00 pt.
- Front-end agreement: max |float diff| 2.98e-04; INT8 features equal except 16 of 2,396,100 values (99.9993 %), within +-1 LSB 100.00 %.
- Model: 47800 B `.tflite`, sha256 `6d36665ff1a19504ab0972653455cfd74201d52130a11874909b299b6c52fb6e`, 24332 parameters; ops AVERAGE_POOL_2D, CONV_2D, DEPTHWISE_CONV_2D, FULLY_CONNECTED, SOFTMAX.
- Quantisation: input scale 0.511219 zp 43; output scale 0.00390625 zp -128.
- Training: 40 epochs, batch 128, Adam lr 0.002 cosine, 2 augmented copies (shift +-100 ms, background noise); best val 94.96 %; 105 s on GPU.
- Data: train {'keyword_clips': 30769, 'unknown_kept': 3076, 'unknown_available': 54074, 'silence': 3076}, val {'keyword_clips': 3703, 'unknown_kept': 370, 'unknown_available': 6278, 'silence': 370}; unknown downsampled to the mean keyword-class size.

Confusion matrix (INT8, C front end; rows = truth, columns = prediction):

| | _silence_ | _unknown_ | yes | no | up | down | left | right | on | off | stop | go |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| _silence_ | 408 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| _unknown_ | 0 | 380 | 1 | 4 | 1 | 4 | 2 | 2 | 7 | 2 | 1 | 4 |
| yes | 0 | 6 | 408 | 2 | 0 | 0 | 1 | 0 | 0 | 2 | 0 | 0 |
| no | 0 | 6 | 1 | 380 | 0 | 10 | 1 | 0 | 0 | 0 | 0 | 7 |
| up | 0 | 11 | 0 | 0 | 388 | 1 | 1 | 0 | 10 | 11 | 2 | 1 |
| down | 0 | 6 | 2 | 14 | 0 | 374 | 1 | 0 | 1 | 0 | 0 | 8 |
| left | 0 | 7 | 5 | 0 | 0 | 1 | 397 | 1 | 0 | 1 | 0 | 0 |
| right | 0 | 14 | 0 | 0 | 0 | 2 | 6 | 373 | 0 | 0 | 0 | 1 |
| on | 0 | 7 | 0 | 0 | 5 | 4 | 1 | 0 | 371 | 8 | 0 | 0 |
| off | 0 | 3 | 0 | 2 | 9 | 0 | 0 | 0 | 10 | 374 | 0 | 4 |
| stop | 0 | 3 | 1 | 0 | 1 | 1 | 0 | 0 | 0 | 0 | 404 | 1 |
| go | 0 | 4 | 0 | 13 | 3 | 4 | 1 | 0 | 0 | 1 | 1 | 375 |

The numbers above come from the records in `docs/results/model/` (train.json, quant.json, eval.json, data-meta.json) written by the same run.

Reproduce:
```
uv run --locked --directory ml python -m kws.data fetch
flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.train
flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.quantize
uv run --locked --directory ml python -m kws.export
uv run --locked --directory ml python -m kws.clip
flock /var/tmp/rtx4090.lock uv run --locked --directory ml python -m kws.evaluate
```
Training is not bit-for-bit repeatable (the GPU kernels are nondeterministic and op determinism is not enabled), so rerunning the chain gives a different model with different weights and accuracies, and it replaces app/model, app/audio and the records in docs/results/model/.
The INT8 numbers above belong to the shipped model (its sha256 is the one in the Model line and in app/model/model.sha256). The Float32 row belongs to the Keras model it was quantised from (build/ml/dscnn_float.keras, not committed). app/model/model_data.c is the root artefact: `uv run --locked --directory ml python -m kws.clip --committed --expected-only` regenerates app/audio/expected_results.csv and expected_features.csv byte for byte from it and app/audio/clip.bin (which it keeps) (ml/tests/test_model.py checks this).
Versions: Python 3.12.15, TensorFlow 2.21.0, ai-edge-litert 2.4.0, numpy 2.5.5.

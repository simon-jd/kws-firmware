"""DS-CNN-S (MLPerf Tiny KWS reference architecture), input 49x10x1, 12 classes.

Ops after conversion: CONV_2D, DEPTHWISE_CONV_2D, AVERAGE_POOL_2D, RESHAPE, FULLY_CONNECTED, SOFTMAX (all supported
by TFLM + CMSIS-NN and by the MCXN Neutron converter).
"""

from __future__ import annotations


def to_int8_tflite(model, rep) -> bytes:
    """Full-integer conversion (INT8 in/out). Converts a batch-1 clone so Flatten becomes a constant-shape RESHAPE
    (a dynamic batch adds SHAPE/STRIDED_SLICE/PACK). rep: float32 array (n, 49, 10, 1)."""
    import tensorflow as tf

    fixed = dscnn_s(model.output_shape[-1], batch_size=1)
    fixed.set_weights(model.get_weights())
    conv = tf.lite.TFLiteConverter.from_keras_model(fixed)
    conv.optimizations = [tf.lite.Optimize.DEFAULT]
    conv.representative_dataset = lambda: ([rep[i : i + 1]] for i in range(len(rep)))
    conv.target_spec.supported_ops = [tf.lite.OpsSet.TFLITE_BUILTINS_INT8]
    conv.inference_input_type = tf.int8
    conv.inference_output_type = tf.int8
    return conv.convert()


def interpreter(tfl: bytes):
    """LiteRT interpreter with the reference kernels only (no XNNPack delegate), tensors allocated."""
    from ai_edge_litert.interpreter import Interpreter, OpResolverType

    it = Interpreter(model_content=tfl,
                     experimental_op_resolver_type=OpResolverType.BUILTIN_WITHOUT_DEFAULT_DELEGATES)
    it.allocate_tensors()
    return it


def tflite_ops(tfl: bytes) -> set[str]:
    return {op["op_name"] for op in interpreter(tfl)._get_ops_details()}


def dscnn_s(n_classes: int = 12, filters: int = 64, dropout: float = 0.2, batch_size=None):
    import tensorflow as tf

    L = tf.keras.layers
    inp = L.Input(shape=(49, 10, 1), batch_size=batch_size, name="mfcc")
    x = L.Conv2D(filters, (10, 4), strides=(2, 2), padding="same", use_bias=False)(inp)
    x = L.BatchNormalization()(x)
    x = L.ReLU()(x)
    x = L.Dropout(dropout)(x)
    for _ in range(4):
        x = L.DepthwiseConv2D((3, 3), padding="same", use_bias=False)(x)
        x = L.BatchNormalization()(x)
        x = L.ReLU()(x)
        x = L.Conv2D(filters, (1, 1), use_bias=False)(x)
        x = L.BatchNormalization()(x)
        x = L.ReLU()(x)
    x = L.Dropout(dropout)(x)
    x = L.AveragePooling2D(pool_size=(25, 5))(x)
    x = L.Flatten()(x)
    x = L.Dense(n_classes)(x)
    out = L.Softmax(name="probs")(x)
    return tf.keras.Model(inp, out, name="dscnn_s")

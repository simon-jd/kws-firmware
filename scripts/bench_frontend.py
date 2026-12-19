"""Run every official test utterance through the C front end and the shipped INT8 model."""
import argparse
import ctypes
import hashlib
import json
import math
import os
import platform
import re
import resource
import subprocess
import sys
import tempfile
import time
from importlib.metadata import version
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "ml"))
from kws import cfe, data, features, model

BASE = "f80188cf1e3a511f12769777504249701b272349"
FLAGS = "-O2 -std=c11 -Wall -Werror -fPIC -shared -D_DEFAULT_SOURCE".split()


def git(*args):
    return subprocess.check_output(["git", "-C", ROOT, *args])


def compile_frontend(tmp, rev, profile):
    # Each build uses an immutable copy of its own source and tables.
    tmp.mkdir()
    for name in ["features.c", "features_tables.h"]:
        (tmp / name).write_bytes(git("show", rev + ":lib/kwscore/src/" + name))
    source = tmp / "features.c"
    if profile:
        code = source.read_text()
        point = "rfft_ref(x, s);"
        if code.count(point) != 1:
            raise RuntimeError("cannot instrument FFT")
        header = """
#include <time.h>
unsigned long long fft_ns;
static unsigned long long ns(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return 1000000000ULL * ts.tv_sec + ts.tv_nsec;
}
"""
        source.write_text(header + code.replace(
            point, "unsigned long long start = ns(); " + point + " fft_ns += ns() - start;"))
    dest = tmp / "front.so"
    subprocess.run(["cc", *FLAGS, "-I", ROOT / "lib/kwscore/include", source,
                    ROOT / "ml/csrc/fe_host.c", "-o", dest, "-lm"], check=True)
    lib = ctypes.CDLL(str(dest))
    lib.kws_fe_host_columns.restype = ctypes.c_int
    return lib


def percentiles(xs):
    xs = sorted(xs)
    return [xs[math.ceil(p * len(xs)) - 1] / 1000 for p in (.5, .95, .99, .999)]


def run(lib, pcm, labels, tfl, profile):
    cfe._lib = lib
    it = model.interpreter(tfl)
    inp, out = it.get_input_details()[0], it.get_output_details()[0]
    trace = np.empty((len(pcm), 49, 10), dtype=np.float32)
    outputs = np.empty((len(pcm), 12), dtype=np.int8)
    clock = time.perf_counter_ns

    def predict(samples, index):
        t0 = clock()
        x = cfe.window(samples)
        t1 = clock()
        q = features.quantize(x, *inp["quantization"])
        it.set_tensor(inp["index"], q.reshape(inp["shape"]))
        it.invoke()
        outputs[index] = it.get_tensor(out["index"])[0]
        trace[index] = x
        return t1 - t0, clock() - t0

    for x in pcm[-128:]:
        predict(x, 0)
    if profile:
        counter = ctypes.c_ulonglong.in_dll(lib, "fft_ns")
        counter.value = 0
    cpu = time.process_time()
    start = clock()
    times = [predict(x, i) for i, x in enumerate(pcm)]
    ns = clock() - start
    cpu = time.process_time() - cpu
    fft = counter.value if profile else None
    correct = int(np.sum(outputs.argmax(axis=1) == labels))
    digest = hashlib.sha256(trace.tobytes() + outputs.tobytes()).hexdigest()
    for x in pcm[:128]:
        predict(x, 0)
    front, full = zip(*times)
    result = dict(front_us=percentiles(front), full_us=percentiles(full),
                  clips_s=len(pcm) * 1e9 / ns, cpu_s=cpu, elapsed_ns=ns,
                  frontend_ns=sum(front), correct=correct, digest=digest,
                  peak_process_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
    if profile:
        result.update(fft_ns=fft, fft_front_pct=100 * fft / sum(front),
                      fft_full_pct=100 * fft / ns)
    return result


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--before-only", action="store_true")
    p.add_argument("--test-dir", type=Path, default=data.TEST)
    args = p.parse_args()
    data.TEST = args.test_dir
    items = data.test_list()
    if len(items) != 4890:
        p.error("expected 4,890 official test clips, see ml/kws/data.py")
    pcm = np.stack([data.load_wav(path) for path, _ in items])
    labels = np.asarray([label for _, label in items], dtype="<i8")
    tfl = bytes.fromhex("".join(re.findall("0x([0-9a-f]{2})", (ROOT / "app/model/model_data.c").read_text())))
    model_hash = hashlib.sha256(tfl).hexdigest()
    if model_hash != (ROOT / "app/model/model.sha256").read_text().split()[0]:
        raise RuntimeError("model digest mismatch")
    digest = hashlib.sha256(pcm.tobytes() + labels.tobytes()).hexdigest()
    if digest != "6d576dc3f218a1bab482191938dfb21ca48fb5ba628e8a010610395a79438ab2":
        raise RuntimeError("unexpected PCM or label order")
    revs = [BASE] if args.before_only else [BASE, git("rev-parse", "HEAD").decode().strip()]
    print(json.dumps(dict(revisions=revs, os=platform.platform(), python=platform.python_version(),
                          compiler=subprocess.check_output(["cc", "--version"], text=True).splitlines()[0],
                          flags=FLAGS, pcm_and_labels=digest, model=model_hash, clips=len(pcm),
                          numpy=np.__version__, litert=version("ai-edge-litert"),
                          cpu=sorted(os.sched_getaffinity(0)))), flush=True)
    with tempfile.TemporaryDirectory() as work:
        oracle = None
        for profile in (True, False):
            libs = [compile_frontend(Path(work) / f"{i}-{profile}", rev, profile)
                    for i, rev in enumerate(revs)]
            for pair in range(1 if profile or args.before_only else 6):
                for i in (range(len(libs)) if pair % 2 == 0 else reversed(range(len(libs)))):
                    row = run(libs[i], pcm, labels, tfl, profile)
                    if oracle is None:
                        oracle = row["digest"]
                    if oracle != row["digest"]:
                        raise RuntimeError("MFCC or inference changed")
                    print(json.dumps(dict(profile=profile, arm=i, pair=pair, **row)), flush=True)


if __name__ == "__main__":
    main()

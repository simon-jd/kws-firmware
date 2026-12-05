"""Build the MCXN947 model from the checked-in INT8 bytes, using eIQ Neutron SDK 3.3.1."""
import hashlib
from pathlib import Path
import re
import subprocess
import sys


def convert(compiler: Path, model: Path, out: Path) -> None:
    version = subprocess.check_output([compiler, "--version"], text=True).strip()
    if not re.search(r"\bversion 3\.3\.1(?:\+|$)", version):
        raise ValueError(f"expected neutron-compiler 3.3.1, found {version}")
    print(version, flush=True)
    src = (model / "model_data.c").read_text()
    data = bytes(int(x, 16) for x in re.findall(r"0x([0-9a-f]{2})", src[src.index("{"):]))
    digest = hashlib.sha256(data).hexdigest()
    if digest != (model / "model.sha256").read_text().split()[0]:
        raise ValueError("model_data.c differs from model.sha256")
    out.mkdir(parents=True, exist_ok=True)
    source = out / "dscnn_int8.tflite"
    compiled = out / "dscnn_mcxn94x.tflite"
    source.write_bytes(data)
    subprocess.run([compiler, "--target", "mcxn94x", "--input", source, "--output", compiled,
                    "--dump-statistics"], check=True)
    data = compiled.read_bytes()
    converted = hashlib.sha256(data).hexdigest()
    print(f"source {digest}, converted {converted}")
    (out / "model_data.h").write_text(
        '#pragma once\n#include <stdint.h>\n'
        f'#define KWS_MODEL_SHA8 "{converted[:8]}"\n'
        f'extern const uint8_t kws_model_data[{len(data)}];\n')
    with (out / "model_data.c").open("w") as output:
        output.write('#include "model_data.h"\n'
                     '__attribute__((aligned(16))) const uint8_t kws_model_data[] = {\n')
        for i in range(0, len(data), 16):
            output.write("    " + ", ".join(map(str, data[i:i + 16])) + ",\n")
        output.write("};\n")


if __name__ == "__main__":
    convert(*(Path(arg) for arg in sys.argv[1:]))

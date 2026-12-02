"""scripts/qemu-stream.sh runs one QEMU test; with no stream image it must fail, not report a skip as success."""

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_qemu_stream_sh_fails_without_the_stream_image(tmp_path):
    missing = tmp_path / "app-qemu-m33-stream"  # never built
    r = subprocess.run(
        ["bash", "scripts/qemu-stream.sh", str(missing)],
        cwd=ROOT, capture_output=True, text=True, timeout=300, check=False,
    )
    assert r.returncode != 0, r.stdout + r.stderr
    assert f"{missing}/zephyr/zephyr.elf" in r.stderr and "not built" in r.stderr, r.stderr
    assert "passed" not in r.stdout and "skipped" not in r.stdout, r.stdout  # pytest never ran

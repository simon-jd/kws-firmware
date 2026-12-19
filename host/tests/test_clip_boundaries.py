"""Only score single-slot windows of the recorded paired-board replay."""
import csv
import re
from collections import defaultdict
from pathlib import Path


def test_paired_board_clip_alignment():
    root = Path(__file__).resolve().parents[2]
    source = root / "docs/results/m4/2026-12-05T044631Z-test_cpu_vs_npu.log"
    labels = defaultdict(list)
    for line in source.read_text(errors="replace").splitlines():
        if line.startswith("#"):
            continue
        match = re.search(r"KWS R w=(\d+) seq=\d+ top=\d+ lbl=(\S+).*gap=0 miss=0", line)
        if match and 20 <= int(match[1]) < 220:
            labels[int(match[1])].append(match[2])
    assert set(labels) == set(range(20, 220))
    assert all(len(v) == 2 for v in labels.values())
    with (root / "app/audio/clip_timeline.csv").open() as f:
        timeline = list(csv.DictReader(f))
    starts = {int(slot["start_sample"]): slot["label"] for slot in timeline}
    loop = int(timeline[-1]["end_sample"])
    assert all(int(s["end_sample"]) - int(s["start_sample"]) == 16000 for s in timeline)
    aligned = {w: starts[w * 1600 % loop] for w in labels if w * 1600 % loop in starts}
    assert len(aligned) == 20
    assert all(labels[w] == [truth, truth] for w, truth in aligned.items())
    disagreements = {w for w, (cpu, neuron) in labels.items() if cpu != neuron}
    assert disagreements == {75, 118, 133, 136, 195}
    assert disagreements.isdisjoint(aligned)

"""Compare firmware `KWS R` lines against app/audio/expected_results.csv.

    python -m kwshost.compare <console log> [expected csv]

Windows flagged gap=1 (silence-filled after lost frames) are counted, not
scored. Window w is compared with expected row w mod N (the clip loops). Prints
windows, matches, the max |score - expected| over matching windows and the
distinct mismatches; exit status 1 when any label differs.
"""
from __future__ import annotations

import csv
import sys
from dataclasses import dataclass, field
from pathlib import Path

from .constants import STRIDE_FRAMES, WINDOW_FRAMES
from .results import parse_line


@dataclass
class Comparison:
    windows: int = 0
    matches: int = 0
    max_score_diff: int = 0
    seq_errors: int = 0
    gap_windows: int = 0  # windows holding a sequence gap: not scored
    mismatches: set = field(default_factory=set)  # (row, got, expected)

    @property
    def accuracy(self) -> float:
        return self.matches / self.windows if self.windows else 0.0


def load_expected(path: Path) -> list[dict]:
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    for i, r in enumerate(rows):
        if int(r["w"]) != i:
            raise ValueError("expected_results.csv rows must be w = 0..N-1")
    return rows


def compare(lines, expected: list[dict]) -> Comparison:
    c = Comparison()
    n = len(expected)
    for line in lines:
        try:
            parsed = parse_line(line)
        except ValueError:
            continue  # a partial R line is not a result
        if parsed is None or parsed[0] != "R":
            continue  # '#' notes are not results, even when they quote a KWS R line
        rec = parsed[1]
        w, seq, top, score, gap = rec["w"], rec["seq"], rec["top"], rec["score"], rec["gap"]
        if gap:
            c.gap_windows += 1
            continue
        e = expected[w % n]
        c.windows += 1
        if seq != STRIDE_FRAMES * w + (WINDOW_FRAMES - 1):
            c.seq_errors += 1
        if top == int(e["top_index"]):
            c.matches += 1
            c.max_score_diff = max(c.max_score_diff, abs(score - int(e["score"])))
        else:
            c.mismatches.add((w % n, top, int(e["top_index"])))
    return c


def main(argv: list[str]) -> int:
    root = Path(__file__).resolve().parents[2]
    log = Path(argv[1])
    exp = Path(argv[2]) if len(argv) > 2 else root / "app/audio/expected_results.csv"
    c = compare(log.read_text(errors="replace").splitlines(), load_expected(exp))
    print(f"windows={c.windows} matches={c.matches} acc={c.accuracy:.4f} "
          f"max_score_diff={c.max_score_diff} seq_errors={c.seq_errors} gap_windows={c.gap_windows}")
    for row, got, want in sorted(c.mismatches)[:10]:
        print(f"  row {row}: got {got} expected {want}")
    return 0 if c.windows and not c.mismatches and not c.seq_errors else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))

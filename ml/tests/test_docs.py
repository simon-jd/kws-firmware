"""The model report's Reproduce block is generated from the pipeline commands, and every documented
`uv run` is locked to ml/uv.lock."""

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
EVALUATE = ROOT / "ml/kws/evaluate.py"
STEPS = ("kws.data fetch", "kws.train", "kws.quantize", "kws.export", "kws.clip", "kws.evaluate")


def _literal(name):
    """Module-level list assigned to `name` in evaluate.py, without importing it (that imports TensorFlow)."""
    tree = ast.parse(EVALUATE.read_text())
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return ast.literal_eval(node.value)
    raise AssertionError(f"{name} is not a module-level literal")


def test_reproduce_block_matches_model_md():
    """docs/results/model.md quotes REPRODUCE and REPRODUCE_NOTE, and write_report() is what writes them."""
    reproduce, note = _literal("REPRODUCE"), _literal("REPRODUCE_NOTE")
    assert isinstance(reproduce, list) and isinstance(note, list)
    found = [step for step in STEPS if any(step in line for line in reproduce)]
    assert found == list(STEPS)
    positions = [next(i for i, line in enumerate(reproduce) if step in line) for step in STEPS]
    assert positions == sorted(positions) and len(set(positions)) == len(STEPS)
    block = ["Reproduce:", "```", *reproduce, "```", *note]
    lines = (ROOT / "docs/results/model.md").read_text().splitlines()
    assert any(lines[i : i + len(block)] == block for i in range(len(lines) - len(block) + 1))
    report = next(n for n in ast.walk(ast.parse(EVALUATE.read_text()))
                  if isinstance(n, ast.FunctionDef) and n.name == "write_report")
    used = {n.id for n in ast.walk(report) if isinstance(n, ast.Name)}
    assert {"REPRODUCE", "REPRODUCE_NOTE"} <= used


def test_uv_run_commands_are_locked():
    """A `uv run` without --locked may rewrite the tracked ml/uv.lock. scripts/ci.sh already passes --locked;
    the commands written for people must too."""
    paths = sorted((ROOT / "ml/kws").glob("*.py")) + [ROOT / "docs/results/model.md"]
    unlocked = []
    for path in paths:
        for n, line in enumerate(path.read_text().splitlines(), 1):
            if "uv run" in line and "uv run --locked" not in line:
                unlocked.append(f"{path.relative_to(ROOT)}:{n}: {line.strip()}")
    assert unlocked == []

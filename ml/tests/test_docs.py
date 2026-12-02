"""The model report's Reproduce block is generated from the pipeline commands, and every documented
`uv run` is locked to ml/uv.lock."""

import ast
import re
from pathlib import Path

import pytest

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


def _imports_tensorflow(path: Path) -> bool:
    """True when `path` contains an import of tensorflow (including inside functions)."""
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.Import) and any(a.name.split(".")[0] == "tensorflow" for a in node.names):
            return True
        if isinstance(node, ast.ImportFrom) and node.module and node.module.split(".")[0] == "tensorflow":
            return True
    return False


def test_fe_agreement_does_not_round_exact_share_to_100():
    """16 of 2,396,100 INT8 values is not 'equal 100.00 %'. An exact share of 1 is all equal."""
    from kws.evaluate import fe_agreement

    text = fe_agreement({"fe_q_exact": 0.9999933224823672, "fe_q_within1": 1.0, "n_test": 4890})
    assert "16 of 2,396,100" in text
    exact, _, within = text.partition(", within")
    assert "100.00 %" not in exact
    assert "99.9993 %" in exact
    assert within.strip() == "+-1 LSB 100.00 %"
    assert "all equal" in fe_agreement({"fe_q_exact": 1.0, "n_test": 4890})


def test_tensorflow_reproduce_commands_use_flock():
    """A Reproduce command whose module imports tensorflow (it creates GPU:0 on the shared GPU) takes the GPU lock, and
    one that does not, does not. kws.clip and kws.export reach the model only through LiteRT on the CPU."""
    reproduce = _literal("REPRODUCE")
    needs = set()
    for line in reproduce:
        mod = re.search(r"python -m kws\.(\w+)", line)
        assert mod, line
        name = mod.group(1)
        uses_tf = _imports_tensorflow(ROOT / "ml" / "kws" / f"{name}.py")
        if uses_tf:
            needs.add(name)
        assert line.startswith("flock /var/tmp/rtx4090.lock ") == uses_tf, line
    assert needs == {"train", "quantize", "evaluate"}


def test_model_md_agreement_line_matches_eval_json():
    """Where the evaluation output of the shipped model is present (build/ml/eval.json, git-ignored), model.md's
    front-end agreement sentence is what write_report prints for it."""
    import json

    from kws import data
    from kws.evaluate import fe_agreement

    ev = data.OUT / "eval.json"
    if not ev.exists():
        pytest.skip("no build/ml/eval.json")
    res = json.loads(ev.read_text())
    md = (ROOT / "docs/results/model.md").read_text()
    if res["tflite_sha256"] not in md:
        pytest.skip("build/ml/eval.json is not the evaluation of the model in model.md")
    assert f"; {fe_agreement(res)}.\n" in md

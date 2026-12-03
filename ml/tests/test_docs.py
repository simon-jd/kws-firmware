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
    """docs/results/model.md quotes REPRODUCE and REPRODUCE_NOTE, which write_report() writes via reproduce_lines()."""
    reproduce, note = _literal("REPRODUCE"), _literal("REPRODUCE_NOTE")
    assert isinstance(reproduce, list) and isinstance(note, list)
    found = [step for step in STEPS if any(step in line for line in reproduce)]
    assert found == list(STEPS)
    positions = [next(i for i, line in enumerate(reproduce) if step in line) for step in STEPS]
    assert positions == sorted(positions) and len(set(positions)) == len(STEPS)
    block = ["Reproduce:", "```", *reproduce, "```", *note]
    lines = (ROOT / "docs/results/model.md").read_text().splitlines()
    assert any(lines[i : i + len(block)] == block for i in range(len(lines) - len(block) + 1))
    tree = ast.parse(EVALUATE.read_text())
    report = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "write_report")
    block_fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "reproduce_lines")
    used = {n.id for n in ast.walk(block_fn) if isinstance(n, ast.Name)}
    assert {"REPRODUCE", "REPRODUCE_NOTE"} <= used
    assert "reproduce_lines" in {n.id for n in ast.walk(report) if isinstance(n, ast.Name)}


def test_uv_run_commands_are_locked():
    """A `uv run` without --locked may rewrite the tracked ml/uv.lock. scripts/ci.sh already passes --locked;
    the commands written for people must too: the ml modules, the model report and the plan."""
    paths = sorted((ROOT / "ml/kws").glob("*.py")) + [ROOT / "docs/results/model.md", ROOT / "docs/plan.md"]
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


def _span_until_versions(lines):
    """Lines from the Reproduce heading up to, not including, the Versions line."""
    start = lines.index("Reproduce:")
    end = next(i for i, line in enumerate(lines) if i > start and line.startswith("Versions:"))
    return lines[start:end]


def test_write_report_writes_reproduce_lines(tmp_path, monkeypatch):
    """write_report() writes reproduce_lines(), and docs/results/model.md carries that same block.

    The lines before Reproduce: are report_lines() of the res, q and meta this test passes and of the
    train.json it writes under the tmp data.OUT. TensorFlow and LiteRT are stand-ins: write_report imports
    them only for the Versions line.
    """
    import json
    import sys
    import types

    from kws import data
    from kws.evaluate import report_lines, reproduce_lines, write_report

    root = tmp_path / "root"
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(data, "ROOT", root)
    monkeypatch.setattr(data, "OUT", out)
    (out / "train.json").write_text(
        json.dumps(
            {
                "params": 1,
                "epochs": 1,
                "batch": 1,
                "lr": 0.001,
                "aug": 0,
                "best_val_acc": 0.5,
                "train_s": 1,
                "gpu": False,
            }
        )
    )
    for name in ("tensorflow", "ai_edge_litert"):
        stand_in = types.ModuleType(name)
        stand_in.__version__ = "0"
        monkeypatch.setitem(sys.modules, name, stand_in)
    n = len(data.LABELS)
    res = {
        "n_test": n,
        "acc_float": 0.5,
        "acc_int8_pyfe": 0.5,
        "acc_int8_cfe": 0.5,
        "fe_max_abs_diff": 0.0,
        "fe_q_exact": 1.0,
        "fe_q_within1": 1.0,
        "fe_q_values": n,
        "fe_q_differ": 0,
        "tflite_sha256": "abc",
        "confusion_int8_cfe": [[0] * n for _ in range(n)],
    }
    q = {
        "bytes": 1,
        "ops": ["SOFTMAX"],
        "input_scale": 1.0,
        "input_zero_point": 0,
        "output_scale": 1.0,
        "output_zero_point": 0,
    }
    meta = {"train": {"keyword_clips": 1}, "val": {"keyword_clips": 1}}
    write_report(res, q, meta)
    text = (root / "docs/results/model.md").read_text().splitlines()
    written = _span_until_versions(text)
    committed = _span_until_versions((ROOT / "docs/results/model.md").read_text().splitlines())
    assert written == reproduce_lines()
    assert committed == reproduce_lines()
    tr = json.loads((out / "train.json").read_text())
    start = text.index("Reproduce:")
    assert text[:start] == report_lines(res, q, tr, meta)


def test_fe_agreement_counts_match_share_only_text():
    """Counts in a new eval.json print the same sentence as the share-only dict."""
    from kws.evaluate import fe_agreement

    share = {"n_test": 4890, "fe_q_exact": 0.9999933224823672, "fe_q_within1": 1.0}
    counted = {
        "n_test": 4890,
        "fe_q_values": 2396100,
        "fe_q_differ": 16,
        "fe_q_exact": 0.9999933224823672,
        "fe_q_within1": 1.0,
    }
    assert fe_agreement(counted) == fe_agreement(share)


def test_fe_agreement_within1_below_one_names_exceptions():
    """A within-1 share below 1 names the exceptions and is not printed as 100 %."""
    from kws.evaluate import fe_agreement

    text = fe_agreement(
        {
            "n_test": 4890,
            "fe_q_values": 2396100,
            "fe_q_differ": 16,
            "fe_q_exact": 0.9999933224823672,
            "fe_q_within1": 1 - 3 / 2396100,
        }
    )
    assert text == (
        "INT8 features equal except 16 of 2,396,100 values (99.9993 %), "
        "within +-1 LSB except 3 of 2,396,100 values (99.9999 %)"
    )


def test_fe_agreement_rejects_count_that_disagrees_with_share():
    """fe_q_differ must equal round((1 - fe_q_exact) * fe_q_values)."""
    from kws.evaluate import fe_agreement

    bad = {
        "n_test": 4890,
        "fe_q_values": 2396100,
        "fe_q_differ": 17,
        "fe_q_exact": 0.9999933224823672,
        "fe_q_within1": 1.0,
    }
    with pytest.raises(ValueError) as caught:
        fe_agreement(bad)
    message = str(caught.value)
    assert "fe_q_differ" in message
    assert "fe_q_exact" in message

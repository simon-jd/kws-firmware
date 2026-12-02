"""Repository-level host configuration: pytest runs with the repo's own config, and the host tools are pinned to the
versions recorded in docs/versions.md."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_pytest_uses_repo_config(request):
    assert request.config.rootpath == ROOT
    assert request.config.inipath == ROOT / "pyproject.toml"


def test_pytest_config_has_no_unknown_options(tmp_path):
    """The repo config loads without PytestConfigWarning, also under -p no:cacheprovider (board-test.sh, ml)."""
    import subprocess
    import sys

    (tmp_path / "pyproject.toml").write_text((ROOT / "pyproject.toml").read_text())
    (tmp_path / "test_ok.py").write_text("def test_ok():\n    pass\n")
    for extra in ([], ["-p", "no:cacheprovider"]):
        r = subprocess.run([sys.executable, "-m", "pytest", "-q", "-W", "error::pytest.PytestConfigWarning", *extra,
                            "test_ok.py"], cwd=tmp_path, capture_output=True, text=True)
        assert r.returncode == 0, (extra, (r.stdout + r.stderr).splitlines()[-1:])


def test_host_tools_pinned_as_recorded():
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    pins = dict(d.split("==") for d in deps)
    versions = (ROOT / "docs/versions.md").read_text()
    m = re.search(r"\| west / pyocd / pytest / pyserial \| ([\d.]+) / ([\d.]+) / ([\d.]+) / ([\d.]+) ", versions)
    assert m, "versions.md host tools row"
    assert [pins["west"], pins["pyocd"], pins["pytest"], pins["pyserial"]] == list(m.groups())
    assert re.search(rf"\| smpmgr \(SMP host for M3\) \| {re.escape(pins['smpmgr'])} ", versions)


def test_constraints_cover_the_pins():
    """setup-tools installs everything with -c host-constraints.txt; the constraints agree with the pins."""
    deps = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["dependencies"]
    lines = [ln.strip() for ln in (ROOT / "host-constraints.txt").read_text().splitlines()]
    cons = dict(ln.split("==") for ln in lines if ln and not ln.startswith("#"))
    for d in deps:
        name, ver = d.split("==")
        assert cons.get(name) == ver, name


def _read(rel):
    return (ROOT / rel).read_text()


def test_zephyr_pinned_by_commit():
    import yaml

    projects = {p["name"]: p for p in yaml.safe_load(_read("manifest/west.yml"))["manifest"]["projects"]}
    rev = projects["zephyr"]["revision"]
    assert re.fullmatch(r"[0-9a-f]{40}", rev), rev
    assert f"| Zephyr | v4.5.0 = `{rev}` |" in _read("docs/versions.md")


def test_sdk_checksums_embedded_in_full():
    """setup-tools checks the SDK archives against sha256 values of its own (not the release's sha256.sum alone),
    and versions.md records the same full values."""
    setup, versions = _read("scripts/setup-tools.sh"), _read("docs/versions.md")
    sums = dict((f, h) for h, f in re.findall(r"\b([0-9a-f]{64})  (\S+\.tar\.xz)\b", setup))
    assert set(sums) == {"zephyr-sdk-${SDK_VER}_linux-x86_64_minimal.tar.xz",
                         "toolchain_gnu_linux-x86_64_arm-zephyr-eabi.tar.xz", "hosttools_linux-x86_64.tar.xz"}
    for h in sums.values():
        assert h in versions


def test_uv_run_locked_and_twister_clobbers():
    """ml/uv.lock is never re-locked silently, and twister output dirs are reused instead of piling up."""
    for rel in ("scripts/ci.sh", "scripts/gpu.sh"):
        for line in _read(rel).splitlines():
            if "uv run" in line:
                assert "uv run --locked" in line, (rel, line)
    lines = _read("scripts/ci.sh").splitlines()
    for i, line in enumerate(lines):
        if "west twister" in line:
            cmd = line + (lines[i + 1] if line.rstrip().endswith("\\") else "")
            assert "--clobber-output" in cmd, cmd


def test_workflow_follows_ci_sh_and_zephyr_ci():
    """The GitHub workflow runs scripts/ci.sh's steps (all but ml), pins every action by commit, and uses the CI image
    of the pinned Zephyr (when the west workspace is present)."""
    import yaml

    wf = yaml.safe_load(_read(".github/workflows/ci.yml"))
    job = wf["jobs"]["ci"]
    runs = " ".join(s.get("run", "") for s in job["steps"])
    for step in ("fast", "twister", "board-selftest"):
        assert f"bash scripts/ci.sh {step}" in runs, step
    for s in job["steps"]:
        if "uses" in s:
            assert re.fullmatch(r"[\w-]+/[\w-]+@[0-9a-f]{40}", s["uses"]), s["uses"]
    zci = ROOT / "external/zephyr/.github/workflows/twister.yaml"
    if zci.exists():
        images = set(re.findall(r"image: (\S+)", zci.read_text()))
        assert job["container"]["image"] in images, images


def test_board_evidence_logs_are_not_ignored():
    """Board console logs under docs/results are evidence; build logs stay ignored.

    `git check-ignore -q --no-index` exits 0 when a path is ignored and 1 when it is not.
    The paths need not exist and need not be tracked.
    """
    import subprocess

    def ignored(rel: str) -> bool:
        r = subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=ROOT)
        assert r.returncode in (0, 1), r.returncode
        return r.returncode == 0

    assert not ignored("docs/results/m0/2026-01-01-test_banner.log")
    assert not ignored("docs/results/m2/2026-01-01T000000Z-x.log")
    assert ignored("build/logs/ci-host.log")
    assert ignored("build/board-selftest/m0/x.log")
    # Outside build/ only the *.log rule ignores a log (the training log, for one).
    assert ignored("ml/x.log")
    assert ignored("docs/x.log")

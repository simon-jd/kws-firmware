"""Repository-level host configuration: pytest runs with the repo's own config, and the host tools are pinned to the
versions recorded in docs/versions.md."""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_pytest_uses_repo_config(request):
    assert request.config.rootpath == ROOT
    assert request.config.inipath == ROOT / "pyproject.toml"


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

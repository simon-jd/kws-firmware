"""The KWS V banner identifies what is running (QEMU, mps2/an521/cpu0).

git= must be the source tree the image was built from: its commit, with -dirty for uncommitted changes. The
docs/results provenance copies this line, so a stale or clean-looking sha would point at the wrong code.
"""
from __future__ import annotations

import re
import subprocess

from conftest import ROOT


def tree_describe() -> str:
    """The identity the build records: 12-hex commit (tags ignored), '-dirty' when tracked files changed."""
    r = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(ROOT), "describe", "--always", "--dirty", "--abbrev=12",
         "--exclude=*"],
        capture_output=True, text=True, timeout=30)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else "unknown"


def banner(console) -> str:
    return next(l for l in reversed(console.lines) if "KWS V " in l)


def test_banner_git_is_the_tree(console):
    m = re.search(r"\bgit=(\S+)", banner(console))
    assert m, banner(console)
    assert m.group(1) == tree_describe()

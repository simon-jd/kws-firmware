"""Check the same-path image comparison sentence in docs/results/m2.md against its log.

``docs/results/m2/2026-12-02T193712Z-bincmp.log`` holds the linker summaries of the
two ``frdm-mcuboot`` builds (3cc1d38e6d42 and d178f50ee852 from one checkout path),
their image sizes and the byte comparison. m2.md says the two ``zephyr.bin`` files have
the same size and differ in a number of bytes; both numbers must be the log's, and the
log must say the images match after the git id swap and the ``.config`` files match.
Nothing is built or written.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
M2_PAGE = ROOT / "docs" / "results" / "m2.md"
BINCMP = ROOT / "docs" / "results" / "m2" / "2026-12-02T193712Z-bincmp.log"

INT = r"\d{1,3}(?:,\d{3})*"


def log_figures(text: str) -> dict:
    """Image size and differing bytes from the bincmp log; raises if the log does not support the claim."""
    flash = [int(v) for v in re.findall(r"^\s+FLASH:\s+(\d+) B\s+769898 B", text, re.M)]
    sizes = re.findall(r"^zephyr\.bin sizes: (\d+) B and (\d+) B$", text, re.M)
    images = [int(v) for v in re.findall(r"^zephyr\.bin: (\d+) B sha256 [0-9a-f]{64}$", text, re.M)]
    diff = re.findall(r"^differing bytes: (\d+)$", text, re.M)
    if len(flash) != 2 or len(sizes) != 1 or len(images) != 2 or len(diff) != 1:
        raise AssertionError(f"bincmp log: FLASH {flash}, sizes {sizes}, images {images}, diff {diff}")
    size_a, size_b = (int(v) for v in sizes[0])
    if not (flash[0] == flash[1] == size_a == size_b == images[0] == images[1]):
        raise AssertionError(f"bincmp log sizes disagree: FLASH {flash}, sizes {sizes[0]}, images {images}")
    for line in ("identical after replacing 3cc1d38e6d42 with d178f50ee852: True", ".config identical: True"):
        if line not in text.splitlines():
            raise AssertionError(f"bincmp log lacks {line!r}")
    return {"size": size_a, "diff": int(diff[0])}


def page_figures(text: str) -> dict:
    """``gives two <size> B `zephyr.bin` files that differ in <n> bytes`` from m2.md, exactly once."""
    found = re.findall(r"gives\s+two\s+(" + INT + r")\s+B\s+`zephyr\.bin`\s+files\s+that\s+differ\s+in\s+(\d+)\s+bytes",
                       text)
    if len(found) != 1:
        raise AssertionError(f"m2.md same-path comparison: {len(found)} matches, expected 1")
    return {"size": int(found[0][0].replace(",", "")), "diff": int(found[0][1])}


def test_m2_page_cites_the_bincmp_log():
    assert f"`{BINCMP.name}`" in M2_PAGE.read_text(encoding="utf-8")


def test_m2_comparison_matches_its_log():
    assert page_figures(M2_PAGE.read_text(encoding="utf-8")) == log_figures(BINCMP.read_text(encoding="utf-8"))


def test_changed_page_figure_is_caught():
    page, log = M2_PAGE.read_text(encoding="utf-8"), log_figures(BINCMP.read_text(encoding="utf-8"))
    edits = ((r"(gives\s+two\s+)356,000", r"\g<1>356,016"), (r"(differ\s+in\s+)20(\s+bytes)", r"\g<1>21\2"))
    for pattern, repl in edits:
        changed, n = re.subn(pattern, repl, page)
        assert n == 1, pattern
        assert page_figures(changed) != log


def test_log_that_does_not_support_the_claim_is_rejected():
    log = BINCMP.read_text(encoding="utf-8")
    for old, new in (("FLASH:      356000 B", "FLASH:      356016 B"),
                     (".config identical: True", ".config identical: False"),
                     ("d178f50ee852: True", "d178f50ee852: False")):
        changed = log.replace(old, new, 1)
        assert changed != log, old
        try:
            log_figures(changed)
        except AssertionError:
            continue
        raise AssertionError(f"accepted a log with {new!r}")

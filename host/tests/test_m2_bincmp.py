"""Check the same-path image comparison sentence in docs/results/m2.md against its log.

``docs/results/m2/2026-12-02T193712Z-bincmp.log`` holds the linker summaries of the
two ``frdm-mcuboot`` builds (3cc1d38e6d42 and d178f50ee852 from one checkout path),
their image sizes and the byte comparison. m2.md says the two ``zephyr.bin`` files have
the same size and differ in a number of bytes; both numbers must be the log's. The same
sentence names those two commits (``built at `<A>` and at `<B>```) and says the
``.config`` files are identical. The ids must equal the log's two
``build-frdm-mcuboot.log`` section headers and its
``identical after replacing <A> with <B>: True`` line, in that order, and the log must
keep ``.config identical: True``. Each ``offsets START..END`` run is a half-open byte
range (END exclusive); the widths must sum to the differing-byte count. The log must
say the images match after the git id swap. Nothing is built or written.
"""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
M2_PAGE = ROOT / "docs" / "results" / "m2.md"
BINCMP = ROOT / "docs" / "results" / "m2" / "2026-12-02T193712Z-bincmp.log"

INT = r"\d{1,3}(?:,\d{3})*"


def log_figures(text: str) -> dict:
    """Image size, differing bytes and the two commit ids; raises if the log does not support the claim.

    Header ids, in order, must be the ``<A>`` and ``<B>`` of the identical-after-replacing
    line. Offset runs are half-open: ``offsets START..END`` covers ``END - START`` bytes
    (324483 - 324473 is 10). The quoted blobs are the bytes around each run, so their
    length is not the width. The widths must sum to ``differing bytes``.
    """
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
    headers = re.findall(r"^== ([0-9a-f]{12}): build-frdm-mcuboot\.log lines ", text, re.M)
    swaps = re.findall(r"^identical after replacing ([0-9a-f]{12}) with ([0-9a-f]{12}): True$", text, re.M)
    if len(headers) != 2 or len(swaps) != 1:
        raise AssertionError(f"bincmp log headers {headers}, identical-after line {swaps}")
    replaced = swaps[0]
    if tuple(headers) != replaced:
        raise AssertionError(f"bincmp log header ids {tuple(headers)} != identical-after {replaced}")
    ranges = re.findall(r"^  offsets (\d+)\.\.(\d+):", text, re.M)
    covered = 0
    for start, end in ranges:
        width = int(end) - int(start)
        if width < 0:
            raise AssertionError(f"bincmp offsets {start}..{end} run backwards")
        covered += width
    diff_n = int(diff[0])
    if covered != diff_n:
        raise AssertionError(f"bincmp offsets cover {covered} B, differing bytes {diff_n}")
    return {"size": size_a, "diff": diff_n, "ids": replaced}


def page_figures(text: str) -> dict:
    """Size, differing-byte count and commit ids from the same-path sentence, each exactly once.

    The ids are ``built at `<A>` and at `<B>` from the same checkout path``. That sentence
    must also contain ``identical `.config` files``.
    """
    found = re.findall(r"gives\s+two\s+(" + INT + r")\s+B\s+`zephyr\.bin`\s+files\s+that\s+differ\s+in\s+(\d+)\s+bytes",
                       text)
    if len(found) != 1:
        raise AssertionError(f"m2.md same-path comparison: {len(found)} matches, expected 1")
    ids = re.findall(
        r"built at `([0-9a-f]{12})` and at `([0-9a-f]{12})` from the same\s+"
        r"checkout path\b.*?identical `\.config` files",
        text,
        re.S,
    )
    if len(ids) != 1:
        raise AssertionError(
            f"m2.md built-at commits and identical .config sentence: {len(ids)} matches, expected 1"
        )
    return {"size": int(found[0][0].replace(",", "")), "diff": int(found[0][1]), "ids": ids[0]}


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


def test_changed_page_commit_id_is_caught():
    page = M2_PAGE.read_text(encoding="utf-8")
    changed = page.replace("`d178f50ee852`", "`d178f50ee853`", 1)
    assert changed != page
    got = page_figures(changed)
    log = log_figures(BINCMP.read_text(encoding="utf-8"))
    assert got["size"] == log["size"] and got["diff"] == log["diff"]
    assert got["ids"] != log["ids"]


def test_changed_config_sentence_is_caught():
    page = M2_PAGE.read_text(encoding="utf-8")
    changed = page.replace("identical `.config` files", "different `.config` files", 1)
    assert changed != page
    try:
        page_figures(changed)
    except AssertionError as err:
        assert "identical" in str(err)
        return
    raise AssertionError("accepted a page that does not say the .config files are identical")


def test_changed_log_header_id_is_caught():
    log = BINCMP.read_text(encoding="utf-8")
    changed = log.replace("== 3cc1d38e6d42:", "== aaaaaaaaaaaa:", 1)
    assert changed != log
    try:
        log_figures(changed)
    except AssertionError as err:
        assert "header" in str(err)
        return
    raise AssertionError("accepted a log whose section header id changed")


def test_removed_offsets_line_is_caught():
    log = BINCMP.read_text(encoding="utf-8")
    changed, n = re.subn(r"(?m)^  offsets \d+\.\.\d+:.*\n", "", log, count=1)
    assert n == 1 and changed != log
    try:
        log_figures(changed)
    except AssertionError as err:
        assert "offsets" in str(err)
        return
    raise AssertionError("accepted a log missing an offsets line")

"""Check the same-path image comparison sentence in docs/results/m2.md against its log.

``docs/results/m2/2026-12-02T193712Z-bincmp.log`` holds the linker summaries of the
two ``frdm-mcuboot`` builds (3cc1d38e6d42 and d178f50ee852 from one checkout path),
their image sizes and the byte comparison. m2.md says the two ``zephyr.bin`` files have
the same size and differ in a number of bytes; both numbers must be the log's. The same
sentence names those two commits (``built at `<A>` and at `<B>```) and says the
``.config`` files are identical. The ids must equal the log's two
``build-frdm-mcuboot.log`` section headers and its
``identical after replacing <A> with <B>: True`` line, in that order, and the log must
keep ``.config identical: True``. Each ``offsets START..END`` run is inclusive (first
and last differing byte; a run may contain single equal bytes). The literals are the
run with 4 bytes of context on each side. The differing positions counted from the
literals must sum to ``differing bytes``. The log does not contain the images, so a
uniform shift of both START and END by the same amount cannot be detected from the log
alone (it is checked only that the numbers are consistent with the quoted bytes). The
log must say the images match after the git id swap. Nothing is built or written.
"""

import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
M2_PAGE = ROOT / "docs" / "results" / "m2.md"
BINCMP = ROOT / "docs" / "results" / "m2" / "2026-12-02T193712Z-bincmp.log"

INT = r"\d{1,3}(?:,\d{3})*"

# Python repr of a bytes object: b'...' or b"...", with backslash escapes.
_BYTES_LIT = r"b'(?:\\.|[^'\\])*'" + r'|b"(?:\\.|[^"\\])*"'
_OFFSETS = re.compile(
    r"^  offsets (\d+)\.\.(\d+): (" + _BYTES_LIT + r") vs (" + _BYTES_LIT + r")$"
)


def offsets_cover(text: str) -> int:
    """Differing bytes counted from inclusive ``offsets START..END`` literals.

    START is the first differing byte and END the last; a run may contain single equal
    bytes. Each literal is that run with 4 bytes of context on each side, so its length
    is ``END - START + 9``. The log does not contain the images, so a uniform shift of
    both START and END by the same amount cannot be detected from the log alone; only
    consistency with the quoted bytes is checked. Every failure message contains
    ``offsets``.
    """
    total = 0
    prev_end = None
    for line in text.splitlines():
        if not line.startswith("  offsets "):
            continue
        match = _OFFSETS.match(line)
        if match is None:
            raise AssertionError(f"offsets line is not START..END with two bytes literals: {line!r}")
        start, end = int(match.group(1)), int(match.group(2))
        if start > end or start < 4:
            raise AssertionError(f"offsets {start}..{end} is not an inclusive run at or after byte 4")
        try:
            left = ast.literal_eval(match.group(3))
            right = ast.literal_eval(match.group(4))
        except (SyntaxError, ValueError) as err:
            raise AssertionError(f"offsets {start}..{end} literals do not parse: {err}") from err
        if not isinstance(left, bytes) or not isinstance(right, bytes):
            raise AssertionError(f"offsets {start}..{end} literals are not bytes")
        expect = end - start + 9
        if len(left) != expect or len(right) != expect:
            raise AssertionError(
                f"offsets {start}..{end} literal length {len(left)} and {len(right)}, expected {expect}"
            )
        run_left, run_right = left[4:len(left) - 4], right[4:len(right) - 4]
        if run_left[0] == run_right[0] or run_left[-1] == run_right[-1]:
            raise AssertionError(f"offsets {start}..{end} first or last byte does not differ")
        # Two equal bytes in a row would have split the run (a single equal byte does not).
        for index in range(len(run_left) - 1):
            if run_left[index] == run_right[index] and run_left[index + 1] == run_right[index + 1]:
                raise AssertionError(f"offsets {start}..{end} has two equal bytes in a row")
        if prev_end is not None and start <= prev_end + 2:
            raise AssertionError(
                f"offsets {start}..{end} is not more than two bytes after {prev_end}"
            )
        prev_end = end
        total += sum(byte_l != byte_r for byte_l, byte_r in zip(run_left, run_right))
    return total


def log_figures(text: str) -> dict:
    """Image size, differing bytes and the two commit ids; raises if the log does not support the claim.

    Header ids, in order, must be the ``<A>`` and ``<B>`` of the identical-after-replacing
    line. ``offsets START..END`` is inclusive (first and last differing byte; a run may
    contain single equal bytes). The literals are the run with 4 bytes of context on each
    side. The differing positions counted from the literals must sum to ``differing bytes``.
    The log does not contain the images, so a uniform shift of both START and END by the
    same amount cannot be detected from the log alone (it is checked only that the numbers
    are consistent with the quoted bytes).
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
    diff_n = int(diff[0])
    covered = offsets_cover(text)
    n_offsets = sum(1 for line in text.splitlines() if line.startswith("  offsets "))
    if diff_n > 0 and n_offsets < 1:
        raise AssertionError(f"offsets missing for differing bytes {diff_n}")
    if diff_n == 0 and n_offsets != 0:
        raise AssertionError(f"offsets present but differing bytes is {diff_n}")
    if covered != diff_n:
        raise AssertionError(f"bincmp offsets cover {covered} differing bytes, log says {diff_n}")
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


def _assert_offsets_rejected(text: str) -> None:
    try:
        log_figures(text)
    except AssertionError as err:
        assert "offsets" in str(err), err
        return
    raise AssertionError("accepted a log whose offsets do not match the quoted bytes")


def test_widened_offsets_run_is_caught():
    log = BINCMP.read_text(encoding="utf-8")
    assert log.count("324473..324483") == 1
    changed = log.replace("324473..324483", "324473..324484", 1)
    _assert_offsets_rejected(changed)


def test_narrowed_offsets_run_is_caught():
    log = BINCMP.read_text(encoding="utf-8")
    assert log.count("324473..324483") == 1
    changed = log.replace("324473..324483", "324474..324483", 1)
    _assert_offsets_rejected(changed)


def test_changed_offsets_byte_is_caught():
    log = BINCMP.read_text(encoding="utf-8")
    old = r"b'08x\x00d178f50ee852\x000.'"
    new = r"b'08x\x003178f50ee852\x000.'"
    assert log.count(old) == 1
    _assert_offsets_rejected(log.replace(old, new, 1))


def test_swapped_offsets_lines_are_caught():
    log = BINCMP.read_text(encoding="utf-8")
    lines = log.splitlines(keepends=True)
    found = [i for i, line in enumerate(lines) if line.startswith("  offsets ")]
    assert len(found) == 2 and found[1] == found[0] + 1
    lines[found[0]], lines[found[1]] = lines[found[1]], lines[found[0]]
    _assert_offsets_rejected("".join(lines))


def _images(differ: list[int]) -> tuple[bytes, bytes]:
    left = bytes(range(200))
    right = bytearray(left)
    for index in differ:
        right[index] ^= 0xFF
    return left, bytes(right)


def _run_line(start: int, end: int, left: bytes, right: bytes) -> str:
    return f"  offsets {start}..{end}: {left[start - 4:end + 5]!r} vs {right[start - 4:end + 5]!r}"


def _replace_runs(log: str, diff_n: int, runs: list[str]) -> str:
    """Keep the ``zephyr.bin sizes`` line; replace the differing-bytes and offsets lines."""
    lines = log.splitlines()
    out = []
    index = 0
    replaced = False
    while index < len(lines):
        out.append(lines[index])
        if not replaced and lines[index].startswith("zephyr.bin sizes:"):
            index += 1
            while index < len(lines) and (
                lines[index].startswith("differing bytes:") or lines[index].startswith("  offsets ")
            ):
                index += 1
            out.append(f"differing bytes: {diff_n}")
            out.extend(runs)
            replaced = True
            continue
        index += 1
    if not replaced:
        raise AssertionError("bincmp log has no zephyr.bin sizes line")
    text = "\n".join(out)
    if log.endswith("\n"):
        text += "\n"
    return text


def test_contiguous_offsets_run_is_accepted():
    # Ten contiguous differing bytes: END - START is 9, so a half-open width check rejects it.
    differ = list(range(100, 110))
    left, right = _images(differ)
    assert [i for i in range(len(left)) if left[i] != right[i]] == differ
    text = _replace_runs(BINCMP.read_text(encoding="utf-8"), 10, [_run_line(100, 109, left, right)])
    assert offsets_cover(text) == 10
    assert log_figures(text)["diff"] == 10


def test_offsets_run_with_one_equal_byte_is_accepted():
    # Differ at 100..104 and 106..110: one equal byte inside, still one run, ten differences.
    differ = list(range(100, 105)) + list(range(106, 111))
    left, right = _images(differ)
    assert [i for i in range(len(left)) if left[i] != right[i]] == differ
    text = _replace_runs(BINCMP.read_text(encoding="utf-8"), 10, [_run_line(100, 110, left, right)])
    assert offsets_cover(text) == 10
    assert log_figures(text)["diff"] == 10


def test_offsets_run_with_two_equal_bytes_is_rejected():
    # Differ at 100..104 and 107..111. Two equal bytes inside must not be one offsets 100..111 run.
    differ = list(range(100, 105)) + list(range(107, 112))
    left, right = _images(differ)
    assert [i for i in range(len(left)) if left[i] != right[i]] == differ
    text = _replace_runs(BINCMP.read_text(encoding="utf-8"), 10, [_run_line(100, 111, left, right)])
    try:
        offsets_cover(text)
    except AssertionError as err:
        assert "offsets" in str(err), err
        return
    raise AssertionError("accepted a run with two equal bytes in a row")

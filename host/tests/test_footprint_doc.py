"""Check the figures in docs/results/footprint.md against the committed logs.

The byte counts, KiB conversions and sums on that page come from the raw reports
in docs/results/footprint/. docs/results/footprint/README.md says what each file
is and how one path prefix in each size_report tree was folded. This module also
reads the M2 footprint log, ``docs/results/m2.md`` (the third-path image size), the M0
reference-build log, the M0 and M1 board logs (the ``ram_arena=`` field of every
measured ``KWS S`` line) and ``app/audio/clip.bin``.

``check_page`` compares each listed figure with the value taken from those files.
It returns one error string per figure that does not match the page exactly once,
or whose value differs. It does not build firmware and it does not write anything.
"""

import hashlib
import os
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
PAGE = ROOT / "docs" / "results" / "footprint.md"
FOOT = ROOT / "docs" / "results" / "footprint"
M2_LOG = ROOT / "docs" / "results" / "m2" / "2026-12-02T182005Z-footprint.log"
M2_PAGE = ROOT / "docs" / "results" / "m2.md"
SAMPLES_LOG = ROOT / "docs" / "results" / "m0" / "2026-12-02T081332Z-samples.log"
CLIP = ROOT / "app" / "audio" / "clip.bin"

K = 1024

# A byte count as written on the page: 96, 1,253, 355,996. A trailing comma
# (the punctuation after a list item) is not part of the number.
INT = r"\d{1,3}(?:,\d{3})*"
DEC = r"\d+\.\d+"

BLK_APP = "build-frdm-mcuboot.log lines 940-944"
BLK_BOOT = "build-frdm-mcuboot.log lines 344-348"
BLK_FRDM = "build-frdm.log lines 582-585"
BLK_STREAM = "build-frdm-stream.log lines 611-614"

ZEPHYR_BIN = "build/app-frdm-mcuboot/app/zephyr/zephyr.bin"
SIGNED_BIN = "build/app-frdm-mcuboot/app/zephyr/zephyr.signed.bin"
MCUBOOT_BIN = "build/app-frdm-mcuboot/mcuboot/zephyr/zephyr.bin"
CLIP_REL = "app/audio/clip.bin"

_MEM = re.compile(r"^\s*(FLASH|RAM):\s+([\d,]+) B\s+([\d,]+) (B|KB|MB)\b", re.M)
_IMAGE = re.compile(r"^(\d+) B\s+([0-9a-f]{64})\s+(\S+)\s*$", re.M)
_NODE = re.compile(r"(.+?)\s+(\d+)\s+\d+\.\d+%")


def _cap() -> str:
    return "(" + INT + ")"


def _commas(value: int) -> str:
    return f"{value:,}"


def _kib(value: int) -> str:
    """One decimal place (``round(bytes / 1024, 1)``)."""
    return f"{round(value / K, 1):.1f}"


def _kib_int(value: int) -> str:
    return str(round(value / K))


def _pct(used: int, total: int) -> str:
    return f"{round(100 * used / total, 1):.1f}"


def _pct_int(used: int, total: int) -> str:
    return str(round(100 * used / total))


def _headroom(used: int, total: int) -> str:
    return f"{round(100 - 100 * used / total, 1):.1f}"


def _hundreds(value: int) -> str:
    return str(int(round(value / K, -2)))


def _as_bytes(amount: str, unit: str) -> int:
    scale = {"B": 1, "KB": K, "MB": K * K}[unit]
    return int(amount.replace(",", "")) * scale


def _need(tree: dict, path: tuple) -> int:
    if path not in tree:
        raise AssertionError(f"missing size_report path {path}")
    return tree[path]


def _one_named(tree: dict, name: str) -> int:
    hits = [path for path in tree if path[-1] == name]
    if len(hits) != 1:
        raise AssertionError(f"{name}: {len(hits)} nodes, expected 1")
    return tree[hits[0]]


def _under(tree: dict, prefix: tuple, name: str) -> int:
    hits = [
        path
        for path in tree
        if len(path) > len(prefix) and path[: len(prefix)] == prefix and path[-1] == name
    ]
    if len(hits) != 1:
        raise AssertionError(f"{name} under {prefix}: {len(hits)} nodes, expected 1")
    return tree[hits[0]]


def parse_size_report(text: str) -> dict:
    """Parse one Zephyr ``size_report`` tree into ``{path tuple: size}``.

    Depth is the character index of ``── `` divided by 4, plus 1. Root is depth 0.
    The path is a stack: pop while the top is at least as deep as the new node.
    README "The one change": one ``<checkout>`` or ``<workspace>`` node is folded,
    so its children stay four levels deeper than a direct child would be. The
    stack rule attaches those children to the folded node.

    A few header symbols are printed twice under the same parent with the same
    size. A repeated path is kept when the size matches, and rejected when it
    does not (that is a mis-read tree). A second Root is always rejected.
    """
    sizes: dict[tuple, int] = {}
    stack: list[tuple[int, str]] = []
    started = False
    for lineno, line in enumerate(text.splitlines(), 1):
        if not started:
            if line.startswith("Root") and re.search(r"\d+\.\d+%", line):
                started = True
            else:
                continue
        bar = line.find("── ")
        if bar >= 0:
            depth = bar // 4 + 1
            content = line[bar + 3 :]
        elif line.startswith("Root"):
            depth = 0
            content = line
        else:
            continue
        matched = _NODE.match(content)
        if not matched:
            raise AssertionError(f"unparsed size_report line {lineno}: {line[:100]!r}")
        name, size = matched.group(1), int(matched.group(2))
        while stack and stack[-1][0] >= depth:
            stack.pop()
        stack.append((depth, name))
        path = tuple(node for _, node in stack)
        if path in sizes:
            if depth == 0 or sizes[path] != size:
                raise AssertionError(
                    f"duplicate path {path} ({sizes[path]} and {size}) at line {lineno}"
                )
            continue
        sizes[path] = size
    if ("Root",) not in sizes:
        raise AssertionError("size_report has no Root")
    return sizes


def _memory_blocks(text: str) -> list:
    blocks = []
    for chunk in re.split(r"(?=^Memory region\b)", text, flags=re.M):
        found = {}
        for kind, used, size, unit in _MEM.findall(chunk):
            found[kind] = (int(used.replace(",", "")), _as_bytes(size, unit))
        if found:
            blocks.append(found)
    return blocks


def _linker_excerpt(text: str) -> tuple:
    """Labeled memory-region blocks and ``size B  sha256  path`` image lines."""
    labeled = {}
    images = {}
    for sec in re.split(r"(?=^## )", text, flags=re.M):
        header = re.match(r"## ([^\n]+)", sec)
        blocks = _memory_blocks(sec)
        if header and blocks:
            label = header.group(1).strip()
            if len(blocks) != 1:
                raise AssertionError(f"{label}: {len(blocks)} memory blocks")
            labeled[label] = blocks[0]
        for size, sha, path in _IMAGE.findall(sec):
            images[path] = (int(size), sha)
    return labeled, images


def _between(text: str, start: str, end: str) -> str:
    begin = text.index(start)
    stop = text.index(end, begin + len(start))
    return text[begin:stop]


def _samples(text: str) -> dict:
    """``ref <name> OK`` sections: FLASH/RAM used sizes, and the signed-app line."""
    out: dict[str, dict] = {}
    cur = None
    for line in text.splitlines():
        header = re.match(r"ref (\w+) OK\b", line)
        if header:
            cur = {"flash": [], "flash_region": [], "ram": [], "signed": None, "boot_bin": None}
            out[header.group(1)] = cur
            continue
        if cur is None:
            continue
        if line.startswith("=="):
            cur = None
            continue
        flash = re.match(r"\s+FLASH:\s+([\d,]+) B\s+([\d,]+) (B|KB|MB)\b", line)
        ram = re.match(r"\s+RAM:\s+([\d,]+) B\b", line)
        signed = re.match(r"\s+mcuboot\.bin (\d+) B, app signed (\d+) B", line)
        if flash:
            cur["flash"].append(int(flash.group(1).replace(",", "")))
            cur["flash_region"].append(_as_bytes(flash.group(2), flash.group(3)))
        elif ram:
            cur["ram"].append(int(ram.group(1).replace(",", "")))
        elif signed:
            cur["boot_bin"] = int(signed.group(1))
            cur["signed"] = int(signed.group(2))
    return out


def _arena_used(results: Path = ROOT / "docs/results") -> int:
    """Compare device S records from the measured boots. Harness notes can quote an earlier image."""
    found = set()
    count = 0
    for mile in ("m0", "m1"):
        for path in sorted((results / mile).glob("*.log")):
            for line in path.read_text().splitlines():
                if line.startswith("#") or not re.search(r"\bKWS S\b", line):
                    continue
                matched = re.search(r"\bram_arena=(\d+)\b", line)
                if not matched:
                    raise AssertionError(f"KWS S line without ram_arena in {path.name}")
                found.add(int(matched.group(1)))
                count += 1
    if count == 0 or len(found) != 1:
        raise AssertionError(f"ram_arena values {found} from {count} KWS S lines")
    (used,) = found
    return used


def test_arena_uses_measured_boot(tmp_path):
    result_dir = tmp_path / "m0"
    result_dir.mkdir(parents=True)
    capture = result_dir / "capture.log"
    quoted = "# 05:19:41.448 during flash: KWS S ram_arena=18884\n"
    measured = "05:19:55.816 KWS S ram_arena=23028\n"
    truncated = "# 05:19:41.449 during flash: KWS S rx=1 proc=1\n"
    capture.write_text(quoted + truncated + measured)
    assert _arena_used(tmp_path) == 23028
    capture.write_text(quoted + measured + "05:19:57.040 KWS S ram_arena=18884\n")
    with pytest.raises(AssertionError, match="ram_arena values"):
        _arena_used(tmp_path)
    capture.write_text(measured + "05:19:56.000 KWS S rx=1 proc=1\n")
    with pytest.raises(AssertionError, match="KWS S line without ram_arena"):
        _arena_used(tmp_path)
    capture.write_text(quoted + truncated)
    with pytest.raises(AssertionError, match="0 KWS S lines"):
        _arena_used(tmp_path)


def _m2_third_path_bin(text: str) -> int:
    """Bytes in ``gives two 356,000 B `zephyr.bin` files`` from ``docs/results/m2.md``."""
    found = re.findall(r"gives\s+two\s+(" + INT + r")\s+B\s+`zephyr\.bin`\s+files", text)
    if len(found) != 1:
        raise AssertionError(f"m2.md third-path zephyr.bin: {len(found)} matches, expected 1")
    return int(found[0].replace(",", ""))


def load_raw(rom_text: str | None = None, m2_page_text: str | None = None) -> dict:
    """Read the committed logs and compute every figure the page is checked against.

    ``rom_text`` replaces the 6fc098b rom tree (the negative test passes a copy
    with one size changed). ``m2_page_text`` replaces ``docs/results/m2.md``
    (the negative test passes a copy with the third-path image size changed).
    Nothing is written.
    """
    if rom_text is None:
        rom_text = (FOOT / "6fc098b-frdm-mcuboot-rom.log").read_text()
    if m2_page_text is None:
        m2_page_text = M2_PAGE.read_text()
    m2_third_path_bin = _m2_third_path_bin(m2_page_text)
    rom = parse_size_report(rom_text)
    ram = parse_size_report((FOOT / "6fc098b-frdm-mcuboot-ram.log").read_text())
    neutron = parse_size_report((FOOT / "ref-neutron-rom.log").read_text())
    labeled, images = _linker_excerpt((FOOT / "6fc098b-linker-and-images.log").read_text())
    m2_text = M2_LOG.read_text()
    m2_blocks = _memory_blocks(m2_text)
    m2_rom = parse_size_report(_between(m2_text, "== rom_report", "== ram_report"))
    m2_ram = parse_size_report(_between(m2_text, "== ram_report", "\n== rom\n"))
    samples = _samples(SAMPLES_LOG.read_text())

    for label in (BLK_APP, BLK_BOOT, BLK_FRDM, BLK_STREAM):
        if label not in labeled or "FLASH" not in labeled[label] or "RAM" not in labeled[label]:
            raise AssertionError(f"linker excerpt missing {label}")
    if len(m2_blocks) != 2:
        raise AssertionError(f"M2 log has {len(m2_blocks)} linker blocks")
    for rel in (ZEPHYR_BIN, SIGNED_BIN, MCUBOOT_BIN, CLIP_REL):
        if rel not in images:
            raise AssertionError(f"image size line missing for {rel}")

    app_flash, app_region = labeled[BLK_APP]["FLASH"]
    app_ram, ram_region = labeled[BLK_APP]["RAM"]
    boot_flash, boot_region = labeled[BLK_BOOT]["FLASH"]
    frdm_ram = labeled[BLK_FRDM]["RAM"][0]
    stream_ram = labeled[BLK_STREAM]["RAM"][0]
    if images[ZEPHYR_BIN][0] != app_flash:
        raise AssertionError("zephyr.bin size differs from the app FLASH used")
    if images[MCUBOOT_BIN][0] != boot_flash:
        raise AssertionError("mcuboot zephyr.bin size differs from MCUboot FLASH used")
    clip_size = os.path.getsize(CLIP)
    clip_sha = hashlib.sha256(CLIP.read_bytes()).hexdigest()
    if images[CLIP_REL] != (clip_size, clip_sha):
        raise AssertionError("clip.bin size or sha256 differs from the image line")

    checkout = ("Root", "/", "<checkout>")
    workspace = ("Root", "WORKSPACE", "external")
    src = checkout + ("app", "src")
    model = _need(rom, checkout + ("app", "model", "model_data.c", "kws_model_data"))
    tflm = _need(rom, workspace + ("optional", "modules", "lib", "tflite-micro"))
    dsp = _need(rom, workspace + ("modules", "lib", "cmsis-dsp"))
    dsp_tables = _need(
        rom, workspace + ("modules", "lib", "cmsis-dsp", "Source", "CommonTables", "arm_common_tables.c")
    )
    nn = _need(rom, workspace + ("modules", "lib", "cmsis-nn"))
    hal = _need(rom, workspace + ("modules", "hal", "nxp"))
    zcbor = _need(rom, workspace + ("modules", "lib", "zcbor"))
    mcuboot_mod = _need(rom, workspace + ("bootloader", "mcuboot"))
    bootutil = _need(rom, workspace + ("bootloader", "mcuboot", "boot", "bootutil"))
    app_node = _need(rom, checkout + ("app",))
    kwscore = _need(rom, checkout + ("lib", "kwscore"))
    zephyr = _need(rom, workspace + ("zephyr",))
    z_shell = _need(rom, workspace + ("zephyr", "subsys", "shell"))
    z_drivers = _need(rom, workspace + ("zephyr", "drivers"))
    z_kernel = _need(rom, workspace + ("zephyr", "kernel"))
    z_mcumgr = _need(rom, workspace + ("zephyr", "subsys", "mgmt", "mcumgr"))
    z_lib = _need(rom, workspace + ("zephyr", "lib"))
    z_arch = _need(rom, workspace + ("zephyr", "arch"))
    z_parts = (z_shell, z_drivers, z_kernel, z_mcumgr, z_lib, z_arch)
    hidden = _need(rom, ("Root", "(hidden)"))
    no_paths = _need(rom, ("Root", "(no paths)"))
    generated = _need(rom, ("Root", "OUTPUT_DIR"))
    tools = _need(rom, ("Root", "WORKSPACE", ".tools"))
    rom_rows = [
        model,
        tflm,
        dsp,
        nn,
        hal + zcbor + mcuboot_mod,
        app_node - model,
        kwscore,
        zephyr,
        hidden + no_paths,
        generated,
        tools,
    ]

    arena_cfg = _need(ram, ("Root", "(no paths)", "_ZN12_GLOBAL__N_15arenaE"))
    slots = _need(ram, src + ("consumer.c", "slots"))
    fe = _need(ram, src + ("consumer.c", "fe"))
    fring = _need(ram, src + ("consumer.c", "fring"))
    consumer_stack = _need(ram, src + ("consumer.c", "consumer_stack"))
    consumer_thread = _need(ram, src + ("consumer.c", "consumer_thread"))
    report = _need(ram, src + ("report.c",))
    report_stack = _need(ram, src + ("report.c", "report_stack"))
    report_queue = _need(ram, src + ("report.c", "_k_fifo_buf_report_q"))
    report_dump = _need(ram, src + ("report.c", "feat_dump"))
    report_thread = _need(ram, src + ("report.c", "report_thread"))
    app_src = _need(ram, src)
    main_stack = _need(ram, workspace + ("zephyr", "kernel", "init.c", "z_main_stack"))
    kernel = _need(ram, workspace + ("zephyr", "kernel"))
    irq_stack = _need(ram, workspace + ("zephyr", "kernel", "init.c", "z_interrupt_stacks"))
    work_q = _need(ram, workspace + ("zephyr", "kernel", "system_work_q.c"))
    work_q_stack = _need(ram, workspace + ("zephyr", "kernel", "system_work_q.c", "sys_work_q_stack"))
    work_q_obj = _need(ram, workspace + ("zephyr", "kernel", "system_work_q.c", "k_sys_work_q"))
    shell_path = workspace + ("zephyr", "subsys", "shell")
    shell_ram = _need(ram, shell_path)
    shell_stack = _under(ram, shell_path, "shell_uart_stack")
    mgmt_path = workspace + ("zephyr", "subsys", "mgmt")
    mcumgr_ram = _need(ram, mgmt_path)
    smp_stack = _under(ram, mgmt_path, "smp_work_queue_stack")
    idle_stack = _need(ram, workspace + ("zephyr", "kernel", "init.c", "z_idle_stacks"))
    rest_of_app = app_src - (slots + fe + fring + consumer_stack + consumer_thread + report)
    ram_eleven = [
        arena_cfg,
        slots,
        fe,
        fring,
        consumer_stack + consumer_thread,
        report,
        rest_of_app,
        main_stack,
        kernel - main_stack,
        shell_ram,
        mcumgr_ram,
    ]
    drivers_rest = _need(ram, ("Root",)) - sum(ram_eleven)
    stack_bytes = (
        consumer_stack
        + main_stack
        + report_stack
        + irq_stack
        + shell_stack
        + smp_stack
        + work_q_stack
        + idle_stack
    )

    nw = ("Root", "/", "<workspace>", "external")
    g_model = _one_named(neutron, "_ZL7g_model")
    n_tflm = _need(neutron, nw + ("optional", "modules", "lib", "tflite-micro"))
    n_modules = _need(neutron, nw + ("modules",))
    n_softmax = _need(neutron, nw + ("modules", "lib", "cmsis-nn"))
    n_mcux = _need(neutron, nw + ("modules", "hal", "nxp", "mcux", "mcux-sdk-ng"))
    n_glue = _need(neutron, nw + ("modules", "hal", "nxp", "mcux", "middleware"))
    n_no_paths = _need(neutron, ("Root", "(no paths)"))
    if n_softmax + n_mcux + n_glue != n_modules:
        raise AssertionError("Neutron external/modules parts do not sum to the modules node")
    n_upper = n_modules + n_no_paths

    boot = samples["mcuboot"]
    if boot["signed"] is None or boot["boot_bin"] != boot["flash"][0] or len(boot["ram"]) < 2:
        raise AssertionError("mcuboot reference section is missing FLASH, RAM or the signed size")
    neutron_ref = samples["neutron"]
    cdc_ref = samples["cdc"]

    m2_flash = m2_blocks[1]["FLASH"][0]
    m2_ram_used = m2_blocks[1]["RAM"][0]
    image_delta = app_flash - m2_flash
    hidden_delta = hidden - _need(m2_rom, ("Root", "(hidden)"))
    if image_delta != hidden_delta:
        raise AssertionError(f"image delta {image_delta} B, hidden delta {hidden_delta} B")
    if m2_ram_used != app_ram or _need(m2_ram, ("Root",)) != _need(ram, ("Root",)):
        raise AssertionError("M2 RAM used or ram Root differs from the 6fc098b image")
    if _need(m2_rom, ("Root", "WORKSPACE")) != _need(rom, ("Root", "WORKSPACE")):
        raise AssertionError("M2 rom WORKSPACE differs from the 6fc098b tree")
    if _need(m2_rom, ("Root", "/")) != _need(rom, ("Root", "/")):
        raise AssertionError("M2 rom / differs from the 6fc098b tree")
    if _need(m2_rom, ("Root", "(no paths)")) != no_paths:
        raise AssertionError("M2 rom (no paths) differs from the 6fc098b tree")
    if slots != 32 * 332:
        raise AssertionError(f"slots {slots} are not 32 x 332")
    if fring != 49 * 10 * 4:
        raise AssertionError(f"fring {fring} is not 49 x 10 x 4")
    if work_q != work_q_stack + work_q_obj:
        raise AssertionError("system workqueue is not its stack plus its object")
    margin_kib = ram_region / K - stream_ram / K
    if not margin_kib > 220:
        raise AssertionError(f"USB image leaves {margin_kib:.1f} K, not more than 220 K")

    return {
        "rom_root": _need(rom, ("Root",)),
        "rom_rows": rom_rows,
        "ram_root": _need(ram, ("Root",)),
        "ram_rows": ram_eleven + [drivers_rest],
        "app_flash": app_flash,
        "app_region": app_region,
        "app_ram": app_ram,
        "ram_region": ram_region,
        "signed": images[SIGNED_BIN][0],
        "boot_flash": boot_flash,
        "boot_region": boot_region,
        "clip_size": clip_size,
        "arena_used": _arena_used(),
        "arena_cfg": arena_cfg,
        "model": model,
        "tflm": tflm,
        "dsp": dsp,
        "dsp_tables": dsp_tables,
        "nn": nn,
        "hal": hal,
        "zcbor": zcbor,
        "mcuboot_mod": mcuboot_mod,
        "bootutil": bootutil,
        "other_modules": hal + zcbor + mcuboot_mod,
        "app_code": app_node - model,
        "kwscore": kwscore,
        "zephyr": zephyr,
        "z_shell": z_shell,
        "z_drivers": z_drivers,
        "z_kernel": z_kernel,
        "z_mcumgr": z_mcumgr,
        "z_lib": z_lib,
        "z_arch": z_arch,
        "z_other": zephyr - sum(z_parts),
        "hidden_total": hidden + no_paths,
        "generated": generated,
        "tools": tools,
        "slots": slots,
        "fe": fe,
        "fring": fring,
        "consumer_stack": consumer_stack,
        "consumer_thread": consumer_thread,
        "consumer_row": consumer_stack + consumer_thread,
        "report_stack": report_stack,
        "report_queue": report_queue,
        "report_dump": report_dump,
        "report_thread": report_thread,
        "report": report,
        "rest_of_app": rest_of_app,
        "main_stack": main_stack,
        "kernel_rest": kernel - main_stack,
        "irq_stack": irq_stack,
        "work_q": work_q,
        "work_q_stack": work_q_stack,
        "work_q_obj": work_q_obj,
        "shell_ram": shell_ram,
        "shell_stack": shell_stack,
        "mcumgr_ram": mcumgr_ram,
        "smp_stack": smp_stack,
        "drivers_rest": drivers_rest,
        "stack_bytes": stack_bytes,
        "frdm_ram": frdm_ram,
        "stream_ram": stream_ram,
        "m2_flash": m2_flash,
        "m2_third_path_bin": m2_third_path_bin,
        "m2_rom_root": _need(m2_rom, ("Root",)),
        "image_delta": image_delta,
        "m2_no_paths": no_paths,
        "ref_neutron_flash": neutron_ref["flash"][0],
        "ref_neutron_ram": neutron_ref["ram"][0],
        "ref_boot_flash": boot["flash"][0],
        "ref_boot_ram": boot["ram"][0],
        "ref_boot_region": boot["flash_region"][0],
        "ref_signed": boot["signed"],
        "ref_signed_ram": boot["ram"][1],
        "ref_cdc_flash": cdc_ref["flash"][0],
        "ref_cdc_ram": cdc_ref["ram"][0],
        "g_model": g_model,
        "n_tflm": n_tflm,
        "n_modules": n_modules,
        "n_softmax": n_softmax,
        "n_mcux": n_mcux,
        "n_glue": n_glue,
        "n_no_paths": n_no_paths,
        "n_upper": n_upper,
    }


def entries(raw: dict) -> list:
    """``(name, regex, expected text)``. Each regex has one capture group."""
    c = _cap()
    rows = [
        # Task 6, against the memory layout.
        ("app_image_bytes", r"\| App image \(`zephyr\.bin`\) \| " + c + r" B", _commas(raw["app_flash"])),
        (
            "app_image_kib",
            r"\| App image \(`zephyr\.bin`\) \| " + INT + r" B \(" + "(" + DEC + ")" + r" K\)",
            _kib(raw["app_flash"]),
        ),
        ("app_flash_usable", r"(" + INT + r") B usable after header", _commas(raw["app_region"])),
        (
            "app_flash_pct",
            r"the linker's FLASH region\) \| fits, (" + DEC + r") % used",
            _pct(raw["app_flash"], raw["app_region"]),
        ),
        ("signed_app_bytes", r"\| Signed app \(`zephyr\.signed\.bin`\) \| " + c + r" B", _commas(raw["signed"])),
        ("mcuboot_image_bytes", r"\| MCUboot \(`zephyr\.bin`\) \| " + c + r" B", _commas(raw["boot_flash"])),
        (
            "mcuboot_image_kib",
            r"\| MCUboot \(`zephyr\.bin`\) \| " + INT + r" B \(" + "(" + DEC + ")" + r" K\)",
            _kib(raw["boot_flash"]),
        ),
        (
            "mcuboot_flash_pct",
            r"\| `mcuboot` 80 K \| fits, (" + DEC + r") % used",
            _pct(raw["boot_flash"], raw["boot_region"]),
        ),
        ("clip_bytes", r"\| Clip \| " + c + r" B", _commas(raw["clip_size"])),
        ("app_ram_bytes", r"\| App RAM \(static\) \| " + c + r" B", _commas(raw["app_ram"])),
        (
            "app_ram_kib",
            r"\| App RAM \(static\) \| " + INT + r" B \(" + "(" + DEC + ")" + r" K\)",
            _kib(raw["app_ram"]),
        ),
        (
            "app_ram_pct",
            r"\| App RAM \(static\) \| " + INT + r" B \(" + DEC + r" K\) \| 320 K \| (" + DEC + r") % used",
            _pct(raw["app_ram"], raw["ram_region"]),
        ),
        ("app_ram_headroom", r"\*\*(" + DEC + r") % headroom\*\*", _headroom(raw["app_ram"], raw["ram_region"])),
        ("arena_used_bytes", r"\| TFLM arena \| " + c + r" B used of", _commas(raw["arena_used"])),
        (
            "arena_used_sentence",
            r"\(`ram_arena=`\):\s+" + c + r"\s+B\s+on",
            _commas(raw["arena_used"]),
        ),
        ("arena_configured_bytes", r"B used of " + c + r" B configured", _commas(raw["arena_cfg"])),
        ("arena_used_pct", r"(\d+) % of the configured arena", _pct_int(raw["arena_used"], raw["arena_cfg"])),
        ("arena_margin_kib", r"≈ (" + DEC + r") K margin", _kib(raw["arena_cfg"] - raw["arena_used"])),
        # ROM breakdown. The eleven row totals are raw["rom_rows"].
        ("rom_report_bytes", r"ROM breakdown \(" + c + r" B in rom_report\)", _commas(raw["rom_root"])),
        ("rom_model", r"\| Model flatbuffer \(`kws_model_data`\) \| " + c + r" \|", _commas(raw["model"])),
        ("rom_tflite_micro", r"\| TFLM runtime \+ kernels \(`tflite-micro`\) \| " + c + r" \|", _commas(raw["tflm"])),
        (
            "rom_cmsis_dsp_tables",
            r"\| CMSIS-DSP \(" + c + r" B of it is `arm_common_tables\.c`\)",
            _commas(raw["dsp_tables"]),
        ),
        (
            "rom_cmsis_dsp",
            r"\| CMSIS-DSP \(" + INT + r" B of it is `arm_common_tables\.c`\) \| " + c + r" \|",
            _commas(raw["dsp"]),
        ),
        ("rom_cmsis_nn", r"\| CMSIS-NN \| " + c + r" \|", _commas(raw["nn"])),
        ("rom_hal_nxp", r"hal_nxp " + c, _commas(raw["hal"])),
        ("rom_zcbor", r"zcbor " + c, _commas(raw["zcbor"])),
        ("rom_mcuboot_module", r"MCUboot " + c + r" \(bootutil", _commas(raw["mcuboot_mod"])),
        ("rom_bootutil", r"bootutil " + c + r"\)", _commas(raw["bootutil"])),
        ("rom_other_modules", r"\| Other modules:.*?\| " + c + r" \|", _commas(raw["other_modules"])),
        ("rom_app_code", r"\| App code \(excl\. model\) \| " + c + r" \|", _commas(raw["app_code"])),
        ("rom_kwscore", r"\| `lib/kwscore`.*?\| " + c + r" \|", _commas(raw["kwscore"])),
        ("rom_zephyr_shell_kib", r"Zephyr: shell (" + DEC + r") K", _kib(raw["z_shell"])),
        ("rom_zephyr_drivers_kib", r"drivers (" + DEC + r") K, kernel", _kib(raw["z_drivers"])),
        ("rom_zephyr_kernel_kib", r"kernel (" + DEC + r") K, mcumgr", _kib(raw["z_kernel"])),
        ("rom_zephyr_mcumgr_kib", r"mcumgr (" + DEC + r") K, lib", _kib(raw["z_mcumgr"])),
        ("rom_zephyr_lib_kib", r"lib (" + DEC + r") K, arch", _kib(raw["z_lib"])),
        ("rom_zephyr_arch_kib", r"arch (" + DEC + r") K, other", _kib(raw["z_arch"])),
        ("rom_zephyr_other_kib", r"other (" + DEC + r") K \|", _kib(raw["z_other"])),
        ("rom_zephyr", r"other " + DEC + r" K \| " + c + r" \|", _commas(raw["zephyr"])),
        ("rom_hidden", r"\| Hidden / no paths.*?\| " + c + r" \|", _commas(raw["hidden_total"])),
        ("rom_generated", r"\| Generated \(`OUTPUT_DIR`\) \| " + c + r" \|", _commas(raw["generated"])),
        ("rom_sdk_glue", r"\| SDK glue \(`\.tools`\) \| " + c + r" \|", _commas(raw["tools"])),
        # RAM breakdown.
        ("ram_report_bytes", r"RAM breakdown \(" + c + r" B in ram_report\)", _commas(raw["ram_root"])),
        ("ram_arena", r"\| TFLM arena \(`arena`, static\) \| " + c + r" \|", _commas(raw["arena_cfg"])),
        ("ram_slots", r"\| Frame ring `slots` \(32 × 332 B\) \| " + c + r" \|", _commas(raw["slots"])),
        ("ram_fe", r"\| Feature extractor state `fe`.*?\| " + c + r" \|", _commas(raw["fe"])),
        ("ram_fring", r"\| Feature ring `fring` \(49 × 10 floats\) \| " + c + r" \|", _commas(raw["fring"])),
        (
            "ram_consumer_stack",
            r"\| Consumer \(`kws_infer`\) stack " + c + r" \+ thread",
            _commas(raw["consumer_stack"]),
        ),
        (
            "ram_consumer_thread",
            r"\| Consumer \(`kws_infer`\) stack " + INT + r" \+ thread " + c + r" \|",
            _commas(raw["consumer_thread"]),
        ),
        (
            "ram_consumer_row",
            r"\| Consumer \(`kws_infer`\) stack " + INT + r" \+ thread " + INT + r" \| " + c + r" \|",
            _commas(raw["consumer_row"]),
        ),
        ("ram_report_stack", r"\| Report thread: stack " + c + r",", _commas(raw["report_stack"])),
        ("ram_report_queue", r"32-message queue buffer " + c, _commas(raw["report_queue"])),
        ("ram_report_dump", r"feature-dump copy " + c, _commas(raw["report_dump"])),
        ("ram_report_thread", r"feature-dump copy " + INT + r", thread " + c + r",", _commas(raw["report_thread"])),
        ("ram_report_row", r"queue object and counters \| " + c + r" \|", _commas(raw["report"])),
        ("ram_rest_of_app", r"\| Rest of the app.*?\| " + c + r" \|", _commas(raw["rest_of_app"])),
        ("ram_main_stack", r"\| Main stack \| " + c + r" \|", _commas(raw["main_stack"])),
        ("ram_irq_stack", r"interrupt stack " + c + r",", _commas(raw["irq_stack"])),
        ("ram_workqueue", r"system workqueue " + c + r" =", _commas(raw["work_q"])),
        ("ram_workqueue_stack", r"= " + c + r" B stack \+", _commas(raw["work_q_stack"])),
        ("ram_workqueue_object", r"\+ " + c + r" B object", _commas(raw["work_q_obj"])),
        ("ram_kernel_rest", r"idle and main threads\) \| " + c + r" \|", _commas(raw["kernel_rest"])),
        ("ram_shell_stack", r"\| Shell \(UART backend, its " + c + r" B stack", _commas(raw["shell_stack"])),
        (
            "ram_shell",
            r"\| Shell \(UART backend, its " + INT + r" B stack, history\) \| " + c + r" \|",
            _commas(raw["shell_ram"]),
        ),
        ("ram_smp_stack", r"\| mcumgr \(SMP work queue stack " + c + r", buffers\)", _commas(raw["smp_stack"])),
        (
            "ram_mcumgr",
            r"\| mcumgr \(SMP work queue stack " + INT + r", buffers\) \| " + c + r" \|",
            _commas(raw["mcumgr_ram"]),
        ),
        ("ram_drivers_rest", r"\| Drivers and the rest \| " + c + r" \|", _commas(raw["drivers_rest"])),
        ("budget_ring_kib", r"Budget check against plan.md: ring (" + DEC + r") K", _kib(raw["slots"])),
        ("budget_fring_kib", r"feature\s+ring\s+≈\s+(\d+)\s+K", _kib_int(raw["fring"])),
        ("budget_stacks_kib", r"stacks\s+(" + DEC + r") K", _kib(raw["stack_bytes"])),
        ("budget_consumer_kib", r"\(consumer\s+(\d+)\s+K", _kib_int(raw["consumer_stack"])),
        ("budget_main_kib", r"main\s+(\d+)\s+K", _kib_int(raw["main_stack"])),
        ("budget_report_kib", r"report\s+(\d+)\s+K", _kib_int(raw["report_stack"])),
        ("budget_irq_kib", r"interrupt\s+(\d+)\s+K", _kib_int(raw["irq_stack"])),
        ("budget_shell_kib", r"shell\s+(\d+)\s+K", _kib_int(raw["shell_stack"])),
        ("budget_smp_kib", r"SMP\s+work\s+queue\s+(\d+)\s+K", _kib_int(raw["smp_stack"])),
        ("budget_work_q_kib", r"system\s+workqueue\s+(\d+)\s+K", _kib_int(raw["work_q_stack"])),
        ("usb_ram_bytes", r"uses " + c + r" B of RAM", _commas(raw["stream_ram"])),
        ("timer_ram_bytes", r"against " + c + r" B for the same app", _commas(raw["frdm_ram"])),
        ("usb_ram_added_kib", r"add ≈ (\d+) K", _kib_int(raw["stream_ram"] - raw["frdm_ram"])),
        # M2 footprint log, quoted in the introduction.
        ("m2_linker_flash", r"linker FLASH " + c + r" B", _commas(raw["m2_flash"])),
        ("m2_rom_report", r"rom_report " + c + r" B", _commas(raw["m2_rom_root"])),
        ("m2_image_smaller", r"image (\d+) B smaller", str(raw["image_delta"])),
        ("m2_hidden_smaller", r"the (\d+) B are in the\s+hidden part", str(raw["image_delta"])),
        (
            "m2_third_path_bin",
            r"links to\s+" + c + r"\s+B\s+\(`docs/results/m2\.md`\)",
            _commas(raw["m2_third_path_bin"]),
        ),
        # Task 7 reference builds.
        (
            "task7_neutron_flash",
            r"\| `samples/boards/nxp/tflm_neutron` \| " + c + r" B \|",
            _commas(raw["ref_neutron_flash"]),
        ),
        (
            "task7_neutron_ram",
            r"\| `samples/boards/nxp/tflm_neutron` \| " + INT + r" B \| " + c + r" B \|",
            _commas(raw["ref_neutron_ram"]),
        ),
        (
            "task7_mcuboot_flash",
            r"\| `samples/sysbuild/with_mcuboot`: MCUboot \| " + c + r" B \|",
            _commas(raw["ref_boot_flash"]),
        ),
        (
            "task7_mcuboot_ram",
            r"\| `samples/sysbuild/with_mcuboot`: MCUboot \| " + INT + r" B \| " + c + r" B \|",
            _commas(raw["ref_boot_ram"]),
        ),
        (
            "task7_mcuboot_pct",
            r"80 K boot partition: (" + DEC + r") %",
            _pct(raw["ref_boot_flash"], raw["ref_boot_region"]),
        ),
        (
            "task7_signed_flash",
            r"\| `samples/sysbuild/with_mcuboot`: app \(signed\) \| " + c + r" B \|",
            _commas(raw["ref_signed"]),
        ),
        (
            "task7_signed_ram",
            r"\| `samples/sysbuild/with_mcuboot`: app \(signed\) \| " + INT + r" B \| " + c + r" B \|",
            _commas(raw["ref_signed_ram"]),
        ),
        (
            "task7_cdc_flash",
            r"\| `samples/subsys/usb/cdc_acm` \(device_next\) \| " + c + r" B \|",
            _commas(raw["ref_cdc_flash"]),
        ),
        (
            "task7_cdc_ram",
            r"\| `samples/subsys/usb/cdc_acm` \(device_next\) \| " + INT + r" B \| " + c + r" B \|",
            _commas(raw["ref_cdc_ram"]),
        ),
        # Neutron sample ROM, and the design-risk paragraph that uses it.
        ("neutron_model", r"its model `g_model` " + c + r" B", _commas(raw["g_model"])),
        ("neutron_tflm", r"`g_model` " + INT + r" B, TFLM " + c + r" B", _commas(raw["n_tflm"])),
        ("neutron_modules", r"rest of `external/modules` " + c + r" B", _commas(raw["n_modules"])),
        (
            "neutron_modules_kib",
            r"rest of `external/modules` " + INT + r" B \(" + "(" + DEC + ")" + r" K",
            _kib(raw["n_modules"]),
        ),
        ("neutron_softmax", r"CMSIS-NN softmax " + c + r" B", _commas(raw["n_softmax"])),
        ("neutron_mcux", r"MCUXpresso drivers " + c + r" B", _commas(raw["n_mcux"])),
        ("neutron_glue", r"Neutron TFLM glue\s+" + c + r" B", _commas(raw["n_glue"])),
        ("neutron_no_paths", r"\), and " + c + r" B \(", _commas(raw["n_no_paths"])),
        (
            "neutron_no_paths_kib",
            r"\), and " + INT + r" B \(" + "(" + DEC + ")" + r" K\) without debug paths",
            _kib(raw["n_no_paths"]),
        ),
        ("neutron_upper_kib", r"costs at most ≈ (\d+) K", _kib_int(raw["n_upper"])),
        ("neutron_upper_bytes", r"costs at most ≈ \d+ K \(" + c + r" B\)", _commas(raw["n_upper"])),
        ("neutron_upper_kib_again", r"Adding at most ≈ (\d+) K of Neutron", _kib_int(raw["n_upper"])),
        ("m2_no_debug_paths", r"\(" + c + r" B without debug paths in", _commas(raw["m2_no_paths"])),
        ("design_app_kib", r"our app is (" + DEC + r") K \(", _kib(raw["app_flash"])),
        ("design_app_bytes", r"our app is " + DEC + r" K \(" + c + r" B,", _commas(raw["app_flash"])),
        (
            "design_app_pct",
            r"our app is " + DEC + r" K \(" + INT + r" B, (\d+) % of the\s+",
            _pct_int(raw["app_flash"], raw["app_region"]),
        ),
        ("design_slot_bytes", r"% of the\s+" + c + r" B the slot", _commas(raw["app_region"])),
        ("design_neutron_model_kib", r"the sample's (" + DEC + r") K model", _kib(raw["g_model"])),
        ("design_our_model_kib", r"about twice our (" + DEC + r") K \(", _kib(raw["model"])),
        ("design_our_model_bytes", r"about twice our " + DEC + r" K \(" + c + r" B\)", _commas(raw["model"])),
        ("design_combined_kib", r"gives ≈ (\d+) K", _hundreds(raw["app_flash"] + raw["n_upper"] + raw["g_model"])),
        ("design_our_mcuboot_kib", r"MCUboot is (" + DEC + r") K \(our build\)", _kib(raw["boot_flash"])),
        ("design_sample_mcuboot_kib", r"\(our build\) / (\d+) K", _kib_int(raw["ref_boot_flash"])),
        ("design_sample_ram_kib", r"the sample uses (\d+) K", _kib_int(raw["ref_neutron_ram"])),
        ("design_our_ram_kib", r"ours is (" + DEC + r") K, and", _kib(raw["app_ram"])),
        ("design_usb_ram_kib", r"ours is " + DEC + r" K, and (" + DEC + r") K with", _kib(raw["stream_ram"])),
        # The page rounds this margin down to the stated 220 K. load_raw rejects a margin that is not above 220.
        ("design_ram_left", r"leaving more than (\d+) K", "220"),
    ]
    names = [name for name, _pat, _exp in rows]
    if len(names) != len(set(names)):
        raise AssertionError("repeated footprint check name")
    return rows


def check_page(page_text: str, raw: dict) -> list:
    """One error per entry whose regex does not match once, or whose value differs."""
    errors = []
    for name, pattern, expected in entries(raw):
        compiled = re.compile(pattern)
        if compiled.groups != 1:
            errors.append(f"{name}: pattern must have one capture group")
            continue
        found = compiled.findall(page_text)
        if len(found) != 1:
            errors.append(f"{name}: expected 1 match, found {len(found)}")
            continue
        if found[0] != expected:
            errors.append(f"{name}: page has {found[0]!r}, expected {expected!r}")
    return errors


def _tree_line(depth: int, name: str, size: int, last: bool = False, tight: bool = False) -> str:
    """One size_report line. ``tight`` puts a single space between the name and the size."""
    if depth == 0:
        return f"Root{' ' * 40}{size} 100.00%  - "
    index = (depth - 1) * 4 + 1
    glyph = "└" if last else "├"
    if depth == 1:
        prefix = f"{glyph}── "
    else:
        prefix = "│" + (" " * (index - 2)) + f"{glyph}── "
    gap = " " if tight else "   "
    return f"{prefix}{name}{gap}{size}   1.00%  - "


def _bump_capture(page_text: str, pattern: str) -> str:
    """Replace the one captured number, adding 1 to its last digit."""
    compiled = re.compile(pattern)
    found = list(compiled.finditer(page_text))
    if len(found) != 1:
        raise AssertionError(f"bump needs 1 match, found {len(found)}")
    start, end = found[0].span(1)
    digit = page_text[end - 1]
    if not digit.isdigit():
        raise AssertionError(f"capture does not end in a digit: {found[0].group(1)!r}")
    replacement = page_text[start : end - 1] + str((int(digit) + 1) % 10)
    return page_text[:start] + replacement + page_text[end:]


@pytest.fixture(scope="module")
def raw() -> dict:
    return load_raw()


@pytest.fixture(scope="module")
def page_text() -> str:
    return PAGE.read_text()


def test_footprint_page_matches_reports(raw, page_text):
    assert len(raw["rom_rows"]) == 11
    assert sum(raw["rom_rows"]) == raw["rom_root"]
    assert len(raw["ram_rows"]) == 12
    # drivers_rest is Root minus the eleven rows, so this holds by construction; the
    # "Drivers and the rest" figure (entry ram_drivers_rest) guards the RAM table sum.
    assert sum(raw["ram_rows"]) == raw["ram_root"]
    assert len(entries(raw)) >= 70
    assert check_page(page_text, raw) == []


_MUTATED = (
    "rom_tflite_micro",
    "ram_rest_of_app",
    "rom_zephyr_shell_kib",
    "app_image_bytes",
    "neutron_upper_bytes",
    "task7_neutron_flash",
    "arena_used_sentence",
    "budget_smp_kib",
    "budget_fring_kib",
    "m2_third_path_bin",
)


@pytest.mark.parametrize("name", _MUTATED)
def test_changed_figure_is_reported(name, raw, page_text):
    pattern = next(pat for entry, pat, _exp in entries(raw) if entry == name)
    changed = _bump_capture(page_text, pattern)
    errors = check_page(changed, raw)
    assert len(errors) == 1, errors
    assert errors[0].startswith(name + ":")
    assert check_page(page_text, raw) == []


def test_changed_rom_tree_is_reported(page_text):
    original = (FOOT / "6fc098b-frdm-mcuboot-rom.log").read_text().splitlines()
    hits = [i for i, line in enumerate(original) if "tflite-micro" in line and " 30554 " in line]
    assert len(hits) == 1
    assert original[hits[0]].count("30554") == 1
    original[hits[0]] = original[hits[0]].replace("30554", "30555", 1)
    changed = load_raw(rom_text="\n".join(original) + "\n")
    errors = check_page(page_text, changed)
    assert len(errors) == 1, errors
    assert errors[0].startswith("rom_tflite_micro:")


def test_changed_m2_page_is_reported(page_text):
    original = M2_PAGE.read_text()
    bumped, n = re.subn(r"(gives\s+two\s+)356,000(\s+B\s+`zephyr\.bin`\s+files)", r"\g<1>356,001\g<2>", original)
    assert n == 1
    changed = load_raw(m2_page_text=bumped)
    errors = check_page(page_text, changed)
    assert len(errors) == 1, errors
    assert errors[0].startswith("m2_third_path_bin:")


def test_parse_size_report_folded_node_and_long_name():
    checkout = _tree_line(2, "<checkout>", 100, last=True)
    child = _tree_line(7, "app", 64)
    long_name = _tree_line(8, "CLOCK_GetCoreSysClkFreq", 36, tight=True)
    assert checkout.find("── ") // 4 + 1 == 2
    assert child.find("── ") // 4 + 1 == 7
    assert "CLOCK_GetCoreSysClkFreq 36" in long_name
    text = "\n".join(
        [
            "west build: noise that must be ignored, 12 3.00% not a node",
            _tree_line(0, "Root", 1000),
            _tree_line(1, "/", 100),
            checkout,
            child,
            long_name,
            _tree_line(7, "lib", 36, last=True),
            _tree_line(1, "(no paths)", 900, last=True),
        ]
    )
    tree = parse_size_report(text)
    assert tree == {
        ("Root",): 1000,
        ("Root", "/"): 100,
        ("Root", "/", "<checkout>"): 100,
        ("Root", "/", "<checkout>", "app"): 64,
        ("Root", "/", "<checkout>", "app", "CLOCK_GetCoreSysClkFreq"): 36,
        ("Root", "/", "<checkout>", "lib"): 36,
        ("Root", "(no paths)"): 900,
    }


def test_parse_size_report_rejects_a_repeated_path():
    text = "\n".join(
        [
            _tree_line(0, "Root", 10),
            _tree_line(1, "foo", 4),
            _tree_line(1, "foo", 6, last=True),
        ]
    )
    with pytest.raises(AssertionError, match="duplicate path"):
        parse_size_report(text)


@pytest.mark.parametrize(
    "name,snippet",
    (
        ("rom_tflite_micro", "| TFLM runtime + kernels (`tflite-micro`) | 30,554 |\n"),
        ("design_ram_left", "leaving more than 220 K"),
        ("ram_rest_of_app", "| Rest of the app (frame queue, TFLM interpreter and resolver, counters) | 1,253 |\n"),
    ),
)
def test_deleted_anchor_is_reported(name, snippet, raw, page_text):
    assert snippet in page_text
    errors = check_page(page_text.replace(snippet, "", 1), raw)
    missing = [err for err in errors if err.startswith(name + ":") and "found 0" in err]
    assert len(missing) == 1, errors

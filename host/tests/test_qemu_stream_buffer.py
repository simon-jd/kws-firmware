"""The QEMU stream image's byte buffer holds the backlog of a host stall; the board stream images keep the default.

QEMU has no line rate. When the host stalls (the sender, or QEMU itself), the frames written meanwhile reach the
guest afterwards in one burst at emulation speed, and the UART ISR reads them in long runs while the stream thread
waits: what does not fit in the byte buffer counts as rx_ovr. One self-test run showed it after a 5 s gap between S
lines: rx_ovr 2775 beyond the 4096-byte buffer, a peak of about 6.9 KB. boards/mps2_an521_cpu0_stream.conf sizes
the QEMU buffer for one second of the self-test stream. On the board the line rate bounds a burst, so the board
stream images keep KWS_STREAM_RX_BUF's default.
"""

import re
from pathlib import Path

from kwshost import frame
from kwshost.constants import FRAME_SAMPLES, FRAMES_PER_S

ROOT = Path(__file__).resolve().parents[2]

APP = ROOT / "app"
QEMU_STREAM_CONF = APP / "boards" / "mps2_an521_cpu0_stream.conf"
RING_BUFFER_MAX = 32767  # Zephyr ring_buf without CONFIG_RING_BUFFER_LARGE: UINT16_MAX / 2
SELF_TEST_RATE = 0.5  # tests/board/test_m1_input.py _stream_rate on QEMU (checked below)


def _rx_buf(conf: Path) -> int | None:
    m = re.search(r"^CONFIG_KWS_STREAM_RX_BUF=(\d+)\s*$", conf.read_text(), re.M)
    return int(m.group(1)) if m else None


def _wire_frame_bytes() -> int:
    return len(frame.encode(frame.Frame(frame.TYPE_AUDIO, 0, 0, [0x0101] * FRAME_SAMPLES)))


def test_the_qemu_stream_build_uses_the_qemu_stream_conf():
    build_sh = (ROOT / "scripts" / "build.sh").read_text()
    m = re.search(r"^\s*qemu-m33-stream\)\n(.*?);;", build_sh, re.M | re.S)
    assert m, "no qemu-m33-stream target in scripts/build.sh"
    assert "boards/mps2_an521_cpu0_stream.conf" in m.group(1), m.group(1)


def test_the_self_test_rate_is_the_one_sized_for():
    src = (ROOT / "tests" / "board" / "test_m1_input.py").read_text()
    body = src.split("def _stream_rate(", 1)[1].split("\ndef ", 1)[0]
    assert re.search(r"if ctx\.qemu:.*?return rate \* " + re.escape(str(SELF_TEST_RATE)) + r"\b", body, re.S), body


def test_the_qemu_stream_buffer_holds_one_second_of_the_self_test_stream():
    size = _rx_buf(QEMU_STREAM_CONF)
    one_second = int(FRAMES_PER_S * SELF_TEST_RATE) * _wire_frame_bytes()
    assert size is not None and one_second <= size <= RING_BUFFER_MAX, (size, one_second)


FRDM_BOARD = "frdm_mcxn947/mcxn947/cpu0"
# Variables through which a build names conf files: EXTRA_CONF_FILE (OVERLAY_CONFIG is its old name) adds files,
# CONF_FILE replaces prj.conf and the board/SoC confs Zephyr would otherwise pick up from app/.
CONF_FILE_RE = re.compile(r'(?:EXTRA_CONF_FILE|OVERLAY_CONFIG|(?<!EXTRA_)CONF_FILE)=(?:"([^"]*)"|([^\s"]+))')
# Twister keys that add conf files to a scenario, and keys whose lists twister adds from common: to every scenario.
SAMPLE_CONF_KEYS = ("extra_conf_files", "extra_overlay_confs")
SAMPLE_TEXT_KEYS = ("extra_args", "extra_configs")


def _app_confs() -> list[Path]:
    return sorted(APP.rglob("*.conf"))


def _conf_files(text: str) -> list[str]:
    """The files named by every EXTRA_CONF_FILE=, OVERLAY_CONFIG= or CONF_FILE= in text (quoted "a;b" or bare a)."""
    files = []
    for m in CONF_FILE_RE.finditer(text):
        files += [f for f in re.split(r"[; ]", m.group(1) if m.group(1) is not None else m.group(2)) if f]
    return files


def _build_sh_board_targets() -> dict[str, str]:
    """scripts/build.sh case arms that build for the FRDM board: target pattern -> arm text."""
    arms = re.findall(r"^\s*([\w|-]+)\)(.*?);;", (ROOT / "scripts" / "build.sh").read_text(), re.M | re.S)
    return {name: body for name, body in arms if "west build" in body and f"-b {FRDM_BOARD}" in body}


def _as_list(v) -> list:
    if v is None:
        return []
    return v.split() if isinstance(v, str) else list(v)


def _sample_board_scenarios() -> dict[str, tuple[str, list[str]]]:
    """app/sample.yaml scenarios whose platform_allow names the FRDM board, with common:'s extra_args,
    extra_configs, extra_conf_files and extra_overlay_confs lists added to the scenario's (other keys of common:
    count only where the scenario lacks them): name -> (their extra_args and extra_configs as text, the conf files
    named by extra_conf_files and extra_overlay_confs)."""
    import yaml

    doc = yaml.safe_load((APP / "sample.yaml").read_text())
    common = doc.get("common") or {}
    out = {}
    for name, sc in doc["tests"].items():
        merged = {**common, **sc}
        for key in SAMPLE_TEXT_KEYS + SAMPLE_CONF_KEYS:
            merged[key] = _as_list(common.get(key)) + _as_list(sc.get(key))
        assert "required_snippets" not in merged, f"app/sample.yaml {name}: snippets can add conf files"
        if FRDM_BOARD in _as_list(merged.get("platform_allow")):
            text = "\n".join(merged["extra_args"] + merged["extra_configs"])
            out[name] = (text, merged["extra_conf_files"] + merged["extra_overlay_confs"])
    return out


def _check_board_build(where: str, text: str, more_files: list[str] = ()) -> list[str]:
    assert "KWS_STREAM_RX_BUF" not in text, f"{where} sets KWS_STREAM_RX_BUF itself"
    for var in ("APPLICATION_CONFIG_DIR", "SNIPPET", "west build -S", " -S "):
        assert var not in text, f"{where}: {var.strip()} can bring conf files this test does not read"
    files = _conf_files(text) + list(more_files)
    for f in files:
        assert (APP / f).is_file(), f"{where}: no conf file app/{f}"
        assert (APP / f).resolve() != QEMU_STREAM_CONF.resolve(), f"{where} uses the QEMU stream conf"
        assert _rx_buf(APP / f) is None, f"{where}: app/{f} sets KWS_STREAM_RX_BUF"
    return files


def test_the_board_stream_images_keep_the_default_buffer():
    """The FRDM builds in scripts/build.sh and app/sample.yaml do not set KWS_STREAM_RX_BUF in the ways read here.

    The QEMU stream conf is the only conf file under app/ that sets it, so none of the files Zephyr picks up from
    app/ by itself (prj.conf, socs/, boards/) does. The conf files an FRDM build names in EXTRA_CONF_FILE=,
    OVERLAY_CONFIG= or CONF_FILE= (build.sh case arms, sample.yaml extra_args) or in twister's extra_conf_files and
    extra_overlay_confs do not include the QEMU stream conf, and the build does not set the option in that text or
    in extra_configs. This is a text guard over those files: it does not see west's --extra-conf or --snippet,
    typed -DVAR:TYPE= cache entries, conf files added in app/CMakeLists.txt or through the environment, scenarios
    without platform_allow (twister also builds those for the board), or options a caller adds to build.sh's own
    command line. The built images' .config is the final word."""
    setters = [c.relative_to(APP).as_posix() for c in _app_confs() if _rx_buf(c) is not None]
    assert setters == [QEMU_STREAM_CONF.relative_to(APP).as_posix()], setters
    for conf in _app_confs():
        assert "KWS_STREAM_RX_BUF" not in conf.read_text() or conf == QEMU_STREAM_CONF, conf
    targets = _build_sh_board_targets()
    for name, body in targets.items():
        _check_board_build(f"scripts/build.sh {name}", body)
    scenarios = _sample_board_scenarios()
    for name, (text, files) in scenarios.items():
        _check_board_build(f"app/sample.yaml {name}", text, files)
    # The parsing found the board stream builds, and they use the stream conf, so the checks above covered them.
    for name in ("frdm-stream", "frdm-stream-vcom"):
        assert name in targets and "stream.conf" in _conf_files(targets[name]), (name, sorted(targets))
    for name in ("kws.app.build.frdm_stream_cdc", "kws.app.build.frdm_stream_vcom"):
        assert name in scenarios and "stream.conf" in _conf_files(scenarios[name][0]), (name, sorted(scenarios))


def test_the_kconfig_default_is_the_only_default():
    """Kconfig takes the first default whose condition holds, so a conditional default ahead of 4096 would change
    the board images without touching any conf file."""
    block = (APP / "Kconfig").read_text().split("config KWS_STREAM_RX_BUF\n", 1)[1].split("\nconfig ", 1)[0]
    defaults = [line.strip() for line in block.splitlines() if re.match(r"\s*default\b", line)]
    assert defaults == ["default 4096"], defaults

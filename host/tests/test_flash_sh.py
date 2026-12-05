"""The audio-clip address comes from the build's devicetree, not a fixed constant.

scripts/lib/clip_addr.sh reads the audio partition (node label audio_partition,
label "audio") from <dir>/app/zephyr/zephyr.dts (sysbuild) or <dir>/zephyr/zephyr.dts
(plain) and prints the absolute flash address. flash.sh --clip and --clip-only
program that address. The programmer commands are KWS_PYOCD and KWS_WEST, so this
file can stand in for them; nothing here opens a probe.
"""

import json
import os
import re
import shlex
import stat
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CLIP_ADDR = ROOT / "scripts" / "lib" / "clip_addr.sh"
FLASH = ROOT / "scripts" / "flash.sh"
DEFAULT_BUILD = "build/app-frdm-mcuboot"


def _dts(offset, flash_base="0x0", fixed=False, node=None):
    """A small zephyr.dts: internal flash plus an external flash that is not the clip."""
    node = node or "partition@" + offset[2:]
    flash_unit = "0" if flash_base in ("0x0", "0") else flash_base[2:]
    fixed_line = '\n                    compatible = "fixed-partitions";' if fixed else ""
    return f"""/dts-v1/;
/ {{
    soc {{
        flash-controller@50043000 {{
            flash: flash@{flash_unit} {{
                compatible = "soc-nv-flash";
                reg = < {flash_base} 0x200000 >;
                partitions {{{fixed_line}
                    #address-cells = < 0x1 >;
                    #size-cells = < 0x1 >;
                    ranges;
                    audio_partition: {node} {{
                        compatible = "zephyr,mapped-partition"; /* clip */
                        label = "audio";
                        reg = < {offset} 0x6c000 >;
                    }};
                }};
            }};
        }};
        spi@500c8000 {{
            w25q64jvssiq: flash@0 {{
                compatible = "soc-nv-flash";
                reg = < 0x0 0x800000 >;
                partitions {{
                    storage_partition: partition@0 {{
                        label = "storage";
                        reg = < 0x0 0x800000 >;
                    }};
                }};
            }};
        }};
    }};
}};
"""


_NO_AUDIO = """/dts-v1/;
/ {
    flash: flash@0 {
        compatible = "soc-nv-flash";
        reg = < 0x0 0x200000 >;
        partitions {
            slot0_partition: partition@14000 {
                label = "image-0";
                reg = < 0x14000 0xc0000 >;
            };
        };
    };
};
"""


def _write(build: Path, layout: str, text: str) -> None:
    rel = "app/zephyr/zephyr.dts" if layout == "sysbuild" else "zephyr/zephyr.dts"
    path = build / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)


def _clip(build: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", str(CLIP_ADDR), str(build)],
        cwd=ROOT, capture_output=True, text=True, check=False,
    )


def _programmer_ready() -> None:
    """Do not execute flash.sh until a fake can replace pyocd and west."""
    text = FLASH.read_text()
    if "KWS_PYOCD" not in text or "KWS_WEST" not in text:
        pytest.fail(
            "flash.sh invokes pyocd and west by name; KWS_PYOCD and KWS_WEST must select "
            "those commands so a test can record them"
        )
    if re.search(r"^CLIP_ADDR=", text, re.M):
        pytest.fail("flash.sh still assigns CLIP_ADDR instead of reading the devicetree")


def _run_flash(tmp_path: Path, args: list[str], fail_first: int = 0, fail_text: str = "",
               outcomes: list[str] | None = None):
    """Run flash.sh with a fake programmer that records each call. The first `fail_first` calls print
    `fail_text` and exit 1. `outcomes` instead gives each call's result in order: '' succeeds, any
    other text is printed and the call exits 1; calls after the last repeat the last."""
    _programmer_ready()
    fake = tmp_path / "fake-prog"
    log = tmp_path / "prog.log"
    fake.write_text(
        "#!/usr/bin/env python3\n"
        "import json, os, shlex, sys\n"
        "from pathlib import Path\n"
        "Path(os.environ['FLASH_FAKE_LOG']).open('a').write(shlex.join(sys.argv[1:]) + '\\n')\n"
        "n = len(Path(os.environ['FLASH_FAKE_LOG']).read_text().splitlines())\n"
        "outcomes = json.loads(os.environ.get('FLASH_FAKE_OUTCOMES', 'null'))\n"
        "if outcomes is not None:\n"
        "    text = outcomes[min(n, len(outcomes)) - 1]\n"
        "    if text:\n"
        "        print(text, file=sys.stderr)\n"
        "        sys.exit(1)\n"
        "    sys.exit(0)\n"
        "if n <= int(os.environ.get('FLASH_FAKE_FAIL_FIRST', '0')):\n"
        "    print(os.environ['FLASH_FAKE_FAIL_TEXT'], file=sys.stderr)\n"
        "    sys.exit(1)\n"
    )
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    env = os.environ.copy()
    env["KWS_PYOCD"] = str(fake)
    env["KWS_WEST"] = str(fake)
    env["FLASH_FAKE_LOG"] = str(log)
    env["FLASH_FAKE_FAIL_FIRST"] = str(fail_first)
    env["FLASH_FAKE_FAIL_TEXT"] = fail_text
    env["KWS_FLASH_LOG"] = str(tmp_path / "flash.log")  # not the checkout's build/logs/flash.log
    if outcomes is not None:
        env["FLASH_FAKE_OUTCOMES"] = json.dumps(outcomes)
    result = subprocess.run(
        ["bash", "scripts/flash.sh", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=60, check=False,
    )
    calls = log.read_text().splitlines() if log.exists() else []
    return result, calls


def _programmed(calls):
    return [c for c in calls if "--base-address" in shlex.split(c)]


def _west(calls):
    return [c for c in calls if "-d" in shlex.split(c)]


@pytest.mark.parametrize("layout", ["sysbuild", "plain"])
def test_shipped_layout_address_is_the_audio_reg(tmp_path, layout):
    """Sysbuild and plain trees both yield the partition reg. The flash base is 0."""
    build = tmp_path / layout
    _write(build, layout, _dts("0x194000"))
    got = _clip(build)
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "0x194000"


def test_moved_partition_address(tmp_path):
    build = tmp_path / "moved"
    _write(build, "sysbuild", _dts("0x190000", node="partition@190000"))
    got = _clip(build)
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "0x190000"


@pytest.mark.parametrize("fixed", [False, True], ids=["under-flash", "fixed-partitions"])
def test_nonzero_flash_base_is_added(tmp_path, fixed):
    """Partition reg is an offset. A non-zero parent flash base is added to it."""
    build = tmp_path / ("fixed" if fixed else "plain-flash")
    _write(build, "plain", _dts("0x194000", flash_base="0x8000000", fixed=fixed))
    got = _clip(build)
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "0x8194000"


def test_sysbuild_dts_wins_when_both_exist(tmp_path):
    build = tmp_path / "both"
    _write(build, "sysbuild", _dts("0x190000", node="partition@190000"))
    _write(build, "plain", _dts("0x194000"))
    got = _clip(build)
    assert got.returncode == 0, got.stderr
    assert got.stdout.strip() == "0x190000"


def test_missing_audio_partition(tmp_path):
    build = tmp_path / "no-audio"
    _write(build, "sysbuild", _NO_AUDIO)
    got = _clip(build)
    assert got.returncode != 0
    assert "audio" in (got.stdout + got.stderr).lower()
    assert got.stdout.strip() == ""


def test_missing_dts(tmp_path):
    build = tmp_path / "empty"
    build.mkdir()
    got = _clip(build)
    assert got.returncode != 0
    text = got.stdout + got.stderr
    assert "zephyr.dts" in text
    assert "build it first" in text
    assert got.stdout.strip() == ""


@pytest.mark.parametrize("mode", ["clip", "clip-only"])
def test_flash_sh_programs_the_address_from_the_build(tmp_path, mode):
    """--clip <dir> and --clip-only <dir> program the address that dir's devicetree names."""
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x190000", node="partition@190000"))
    flag = "--clip" if mode == "clip" else "--clip-only"
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", flag, str(build)])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "flash OK" in result.stdout
    programmed = _programmed(calls)
    assert programmed == [
        f"flash --no-wait -t mcxn947 -Oreset_type=hardware -Oload.pre_reset=hardware --base-address 0x190000 "
        "app/audio/clip.bin"
    ], calls
    west = _west(calls)
    if mode == "clip":
        assert len(west) == 1, calls
        assert str(build) in west[0]
        assert calls.index(west[0]) > calls.index(programmed[0])
    else:
        assert west == [], calls


@pytest.mark.parametrize(
    "kind",
    ["no-dts", "no-audio"],
    ids=["missing-dts", "missing-audio"],
)
@pytest.mark.parametrize("mode", ["clip", "clip-only"])
def test_lookup_failure_programs_nothing(tmp_path, mode, kind):
    """A missing devicetree or audio partition exits non-zero and does not call west or the programmer."""
    build = tmp_path / kind
    if kind == "no-dts":
        build.mkdir()
        needle = "build it first"
    else:
        _write(build, "plain", _NO_AUDIO)
        needle = "audio"
    flag = "--clip" if mode == "clip" else "--clip-only"
    result, calls = _run_flash(tmp_path, [flag, str(build)])
    assert result.returncode != 0
    text = result.stdout + result.stderr
    assert needle in text
    assert "flash FAILED" in result.stdout
    assert calls == []
    assert _west(calls) == []
    assert _programmed(calls) == []


def test_clip_only_defaults_to_the_harness_image(tmp_path):
    """--clip-only with no directory reads build/app-frdm-mcuboot, and says so when it was not built."""
    default = ROOT / DEFAULT_BUILD
    has_dts = (default / "app/zephyr/zephyr.dts").is_file() or (default / "zephyr/zephyr.dts").is_file()
    result, calls = _run_flash(tmp_path, ["--clip-only"])
    if not has_dts:
        assert result.returncode != 0
        text = result.stdout + result.stderr
        assert DEFAULT_BUILD in text
        assert "build it first" in text
        assert "flash FAILED" in result.stdout
        assert calls == []
        return
    looked_up = _clip(default)
    assert looked_up.returncode == 0, looked_up.stderr
    assert result.returncode == 0, result.stdout + result.stderr
    assert looked_up.stdout.strip() in _programmed(calls)[0]
    assert _west(calls) == []


def test_reset_programs_nothing(tmp_path):
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", "--reset"])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "flash OK" in result.stdout
    assert calls == ["reset --no-wait -t mcxn947"]


def test_clip_without_a_build_dir_is_usage(tmp_path):
    result, calls = _run_flash(tmp_path, ["--clip"])
    assert result.returncode == 2
    assert calls == []


def test_flash_sh_programs_after_a_hardware_reset(tmp_path):
    """Between sessions the board runs a Zephyr image (MCUboot, then the app). pyocd's default connect halts it
    wherever it is and the flash algorithm then times out in its init; a hardware reset before programming stops the
    core early in MCUboot, where programming works (seen on the FRDM-MCXN947 at first power-up). Every pyocd
    programming call, the clip and both west flash images, asks for that reset."""
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", "--clip", str(build)])
    assert result.returncode == 0, result.stdout + result.stderr
    programmed, west = _programmed(calls), _west(calls)
    assert len(programmed) == 1 and len(west) == 1, calls
    for opt in ("-Oreset_type=hardware", "-Oload.pre_reset=hardware"):
        assert opt in shlex.split(programmed[0]), (opt, programmed[0])
        assert f"--flash-opt={opt}" in shlex.split(west[0]), (opt, west[0])


_TIMEOUT = "0006946 C flash init timed out [__main__]"


def test_frozen_images_pass_no_rebuild_to_west(tmp_path):
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(tmp_path, ["--no-rebuild", str(build)])
    assert result.returncode == 0, result.stdout + result.stderr
    assert "--no-rebuild" in shlex.split(_west(calls)[0])


def test_flash_sh_repeats_a_clip_programming_after_flash_init_timeout(tmp_path):
    """The hardware reset does not always stop the core early enough (2 of about 25 programming calls on the board
    still hit the flash init timeout). That error, and only that one, repeats the call, at most three calls."""
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", "--clip-only", str(build)], 1, _TIMEOUT)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "flash OK" in result.stdout
    assert len(_programmed(calls)) == 2 and calls[0] == calls[1], calls


def test_flash_sh_repeats_west_flash_after_flash_init_timeout(tmp_path):
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", str(build)], 1, _TIMEOUT)
    assert result.returncode == 0, result.stdout + result.stderr
    west = _west(calls)
    assert len(west) == 2 and west[0] == west[1], calls


def test_flash_sh_gives_up_after_three_flash_init_timeouts(tmp_path):
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", "--clip", str(build)], 99, _TIMEOUT)
    assert result.returncode != 0
    assert "flash FAILED" in result.stdout
    assert len(_programmed(calls)) == 3, calls
    assert _west(calls) == [], calls


def test_flash_sh_retry_reads_only_the_failed_call(tmp_path):
    """The clip call times out once and its repeat works; then west flash fails for another reason.
    That failure is not repeated: an earlier call's timeout in the same log does not count."""
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(
        tmp_path, ["-r", "pyocd", "--clip", str(build)],
        outcomes=[_TIMEOUT, "", "No connected debug probes"],
    )
    assert result.returncode != 0
    assert "flash FAILED" in result.stdout
    assert len(_programmed(calls)) == 2 and len(_west(calls)) == 1, calls


def test_flash_sh_does_not_repeat_other_programming_errors(tmp_path):
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", "--clip", str(build)], 99, "No connected debug probes")
    assert result.returncode != 0
    assert len(_programmed(calls)) == 1 and _west(calls) == [], calls


def test_flash_sh_log_goes_where_kws_flash_log_says(tmp_path):
    """The tests point KWS_FLASH_LOG at tmp_path: a checkout's build/logs/flash.log keeps the last real
    flash (bring-up evidence is taken from it) however often ci.sh fast runs these tests."""
    real = ROOT / "build" / "logs" / "flash.log"
    before = (real.stat().st_mtime_ns, real.read_bytes()) if real.exists() else None
    build = tmp_path / "img"
    _write(build, "sysbuild", _dts("0x194000"))
    result, calls = _run_flash(tmp_path, ["-r", "pyocd", "--clip-only", str(build)])
    assert result.returncode == 0, result.stdout + result.stderr
    log = (tmp_path / "flash.log").read_text()
    assert log.startswith("+ ") and "--base-address 0x194000" in log, log
    after = (real.stat().st_mtime_ns, real.read_bytes()) if real.exists() else None
    assert after == before

"""scripts/smp.sh upgrade marks the uploaded image for test before it resets.

The upload (scripts/smp_upload.py) writes the file into the secondary slot and does not mark it pending.
The script uploads, writes that image's hash for test (no --confirm), reads the state
back, and resets only when the block for that hash says pending. A stand-in for
smpmgr records every call. The test sets KWS_PORT, so no serial device is opened.
"""

import fcntl
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
from smpclient.mcuboot import (
    IMAGE_HEADER_STRUCT,
    IMAGE_MAGIC,
    IMAGE_TLV,
    IMAGE_TLV_INFO_MAGIC,
    IMAGE_TLV_INFO_STRUCT,
    IMAGE_TLV_STRUCT,
    ImageInfo,
)
from smpmgr.image_management import get_image_hash_tlv

ROOT = Path(__file__).resolve().parents[2]

# Known SHA256 TLV. smpmgr prints this hex in upper case inside HashBytes('...').
HASH = bytes(range(0x50, 0x70))
OTHER = bytes(range(32))

_VALUE_OPTS = {"--port", "--baudrate", "--timeout", "--logfile"}

_FAKE = r"""#!/usr/bin/env python3
import os
import shlex
import sys
from pathlib import Path

log = Path(os.environ["SMP_FAKE_LOG"])
with log.open("a", encoding="utf-8") as fh:
    fh.write(shlex.join(sys.argv) + "\n")

if "state-read" in sys.argv[1:]:
    text = Path(os.environ["SMP_FAKE_STATE"]).read_text(encoding="utf-8")
    sys.stdout.write(text)
    if text and not text.endswith("\n"):
        sys.stdout.write("\n")
"""


def _block(layout, slot, version, digest, pending, confirmed, active, image="0"):
    """One ImageState the way smpmgr 0.20.2's rich printer emits it."""
    h = digest.hex().upper()
    if layout == "multi":
        image_line = "" if image is None else f"    image={image},\n"
        return (
            "ImageState(\n"
            f"    slot={slot},\n"
            f"    version='{version}',\n"
            f"{image_line}"
            "    hash=HashBytes(\n"
            f"        '{h}'\n"
            "    ),\n"
            "    bootable=True,\n"
            f"    pending={pending},\n"
            f"    confirmed={confirmed},\n"
            f"    active={active},\n"
            "    permanent=False\n"
            ")\n"
        )
    if layout == "reordered":
        # Same fields, different order, and no image field (it is optional).
        return (
            f"ImageState(pending={pending}, permanent=False, slot={slot}, "
            f"version='{version}', confirmed={confirmed}, active={active}, "
            f"hash=HashBytes('{h}'), bootable=True)\n"
        )
    return (
        f"ImageState(slot={slot}, version='{version}', image={image}, "
        f"hash=HashBytes('{h}'), bootable=True, pending={pending}, "
        f"confirmed={confirmed}, active={active}, permanent=False)\n"
    )


def _state(layout, our_pending="True", other_pending="False", include_ours=True):
    """Slot 0 (the running image) plus, usually, the image just uploaded."""
    slot0_layout = "multi" if layout == "multi" else "oneline"
    parts = [
        _block(slot0_layout, 0, "0.1.0", OTHER, other_pending, "True", "True"),
    ]
    if include_ours:
        parts.append(_block(layout, 1, "0.1.1", HASH, our_pending, "False", "False"))
    return "".join(parts)


def _signed_image(path: Path, digest: bytes | None) -> None:
    """Minimal MCUboot image: header, a short body, one TLV. digest None is not a hash TLV."""
    body = b"\x11\x22\x33\x44"
    header = IMAGE_HEADER_STRUCT.pack(
        IMAGE_MAGIC, 0, IMAGE_HEADER_STRUCT.size, 0, len(body), 0, 0, 1, 1, 0,
    )
    if digest is None:
        kind, payload = IMAGE_TLV.KEYHASH, b"\x00" * 4
    else:
        kind, payload = IMAGE_TLV.SHA256, digest
    tlv = IMAGE_TLV_STRUCT.pack(kind, len(payload)) + payload
    info = IMAGE_TLV_INFO_STRUCT.pack(
        IMAGE_TLV_INFO_MAGIC, IMAGE_TLV_INFO_STRUCT.size + len(tlv),
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(header + body + info + tlv)


def _calls(log: Path) -> list[list[str]]:
    if not log.exists():
        return []
    return [shlex.split(line) for line in log.read_text(encoding="utf-8").splitlines() if line]


def _parse(argv: list[str]) -> tuple[list[str], dict[str, str]]:
    """Drop the program path and the global options. Flags such as --confirm stay as keys."""
    args = list(argv)
    if args and not args[0].startswith("-") and args[0] not in {"image", "os", "upgrade", "smp_upload"}:
        args = args[1:]
    pos: list[str] = []
    opts: dict[str, str] = {}
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in _VALUE_OPTS:
            opts[arg] = args[i + 1]
            i += 2
        elif arg.startswith("-"):
            opts[arg] = ""
            i += 1
        else:
            pos.append(arg)
            i += 1
    return pos, opts


# Stand-in for scripts/smp_upload.py: records its arguments in the same log, as `smp_upload <args>`.
_FAKE_UPLOAD = r"""#!/usr/bin/env python3
import os
import shlex
import sys
from pathlib import Path

with Path(os.environ["SMP_FAKE_LOG"]).open("a", encoding="utf-8") as fh:
    fh.write(shlex.join(["smp_upload", *sys.argv[1:]]) + "\n")
"""


def _run(tmp_path: Path, args: list[str], state: str, fake: str = _FAKE):
    script = fake
    fake = tmp_path / "smpmgr"
    log = tmp_path / "calls.log"
    state_path = tmp_path / "state.txt"
    port = tmp_path / "vcom"
    fake.write_text(script, encoding="utf-8")
    fake.chmod(0o755)
    state_path.write_text(state, encoding="utf-8")
    log.unlink(missing_ok=True)
    env = os.environ.copy()
    env["KWS_PORT"] = str(port)
    env["KWS_SMPMGR"] = str(fake)
    uploader = tmp_path / "smp_upload"
    uploader.write_text(_FAKE_UPLOAD, encoding="utf-8")
    uploader.chmod(0o755)
    env["KWS_SMP_UPLOAD"] = str(uploader)
    env["SMP_FAKE_LOG"] = str(log)
    env["SMP_FAKE_STATE"] = str(state_path)
    env.pop("KWS_BAUD", None)
    result = subprocess.run(
        ["bash", "scripts/smp.sh", *args],
        cwd=ROOT, env=env, capture_output=True, text=True, check=False,
    )
    return result, _calls(log), str(port)


def _build(tmp_path: Path, digest: bytes | None = HASH) -> tuple[Path, Path]:
    build = tmp_path / "app-next"
    image = build / "app" / "zephyr" / "zephyr.signed.bin"
    _signed_image(image, digest)
    return build, image


def _assert_transport(calls, port):
    assert calls, "smpmgr was not called"
    for argv in calls:
        pos, opts = _parse(argv)
        assert opts["--port"] == port
        assert opts["--baudrate"] == "115200"
        # smp_upload.py's timeout is per reply, after which it resends; smpmgr's ends the command.
        assert opts["--timeout"] == ("2" if pos[:1] == ["smp_upload"] else "10")
        assert opts["--logfile"] == "build/logs/smp.log"
        assert "--confirm" not in argv


@pytest.mark.parametrize("layout", ["multi", "oneline", "reordered"])
def test_upgrade_uploads_marks_for_test_checks_pending_and_resets(tmp_path, layout):
    build, image = _build(tmp_path)
    loaded = get_image_hash_tlv(ImageInfo.load_file(str(image)))
    assert loaded is not None and loaded.value == HASH
    assert loaded.header.type == IMAGE_TLV.SHA256 == 0x10
    assert IMAGE_MAGIC == 0x96F3B83D and IMAGE_TLV_INFO_MAGIC == 0x6907

    result, calls, port = _run(tmp_path, ["upgrade", str(build)], _state(layout))
    pos = [_parse(argv)[0] for argv in calls]
    assert pos == [
        ["smp_upload", str(image)],
        ["image", "state-write", HASH.hex()],
        ["image", "state-read"],
        ["os", "reset"],
    ], pos
    assert "reset" not in pos[0] and "upgrade" not in pos[0]
    assert result.returncode == 0, result.stderr
    _assert_transport(calls, port)
    steps = [line.split()[1] for line in result.stdout.splitlines() if line.startswith("smp:")]
    assert steps == ["upload", "state-write", "state-read", "reset"]


@pytest.mark.parametrize(
    "state",
    [
        pytest.param(_state("multi", our_pending="False", other_pending="True"), id="pending-false"),
        pytest.param(_state("oneline", include_ours=False, other_pending="True"), id="other-hash"),
        pytest.param("ErrorV1(rc=<MGMT_ERR.EUNKNOWN: 1>)\n", id="error"),
    ],
)
def test_upgrade_does_not_reset_unless_the_uploaded_image_is_pending(tmp_path, state):
    build, image = _build(tmp_path)
    result, calls, port = _run(tmp_path, ["upgrade", str(build)], state)
    pos = [_parse(argv)[0] for argv in calls]
    assert pos == [
        ["smp_upload", str(image)],
        ["image", "state-write", HASH.hex()],
        ["image", "state-read"],
    ], pos
    assert result.returncode != 0
    assert f"smp: uploaded image {HASH.hex()} is not pending" in result.stderr
    assert not any(argv_pos == ["os", "reset"] for argv_pos in pos)
    steps = [line.split()[1] for line in result.stdout.splitlines() if line.startswith("smp:")]
    assert steps == ["upload", "state-write", "state-read"]
    _assert_transport(calls, port)


def test_upgrade_rejects_an_image_with_no_hash_tlv(tmp_path):
    build, image = _build(tmp_path, digest=None)
    assert get_image_hash_tlv(ImageInfo.load_file(str(image))) is None
    result, calls, _port = _run(tmp_path, ["upgrade", str(build)], _state("multi"))
    assert result.returncode != 0
    assert "no image hash TLV" in result.stderr
    assert calls == []


def test_state_and_reset_keep_the_smpmgr_commands(tmp_path):
    expected = {"state": ["image", "state-read"], "reset": ["os", "reset"]}
    for cmd, want in expected.items():
        run_dir = tmp_path / cmd
        run_dir.mkdir()
        result, calls, port = _run(run_dir, [cmd], _state("multi"))
        assert result.returncode == 0, result.stderr
        assert len(calls) == 1
        pos, _opts = _parse(calls[0])
        assert pos == want
        _assert_transport(calls, port)


# smpmgr's state-read is `rich.print(image)` for each smp ImageState. rich takes its width from
# COLUMNS (or the terminal) even when stdout is a pipe, and FORCE_COLOR adds ANSI colours.
_RICH_FAKE = r"""#!{python}
import os
import shlex
import sys
from pathlib import Path

log = Path(os.environ["SMP_FAKE_LOG"])
with log.open("a", encoding="utf-8") as fh:
    fh.write(shlex.join(sys.argv) + "\n")

if "state-read" in sys.argv[1:]:
    from rich import print
    from smp.image_management import ImageState

    print(ImageState(image=0, slot=0, version="0.1.0", hash=bytes(range(32)), bootable=True,
                     pending=False, confirmed=True, active=True, permanent=False))
    print(ImageState(image=0, slot=1, version="0.1.1", hash=bytes(range(0x50, 0x70)), bootable=True,
                     pending=True, confirmed=False, active=False, permanent=False))
"""


@pytest.mark.parametrize(
    "term",
    [
        pytest.param({"COLUMNS": "70"}, id="narrow"),  # the 64-digit hash folds across two lines
        pytest.param({"COLUMNS": "12"}, id="very-narrow"),  # 'hash=Has' / 'hBytes(': only a fixed width reads
        pytest.param({"COLUMNS": "100", "FORCE_COLOR": "1"}, id="colour"),
        pytest.param({"COLUMNS": "100"}, id="plain"),
    ],
)
def test_upgrade_reads_the_real_printer_whatever_the_terminal(tmp_path, term, monkeypatch):
    import sys

    for key in ("COLUMNS", "FORCE_COLOR", "NO_COLOR", "TERM"):
        monkeypatch.delenv(key, raising=False)
    for key, value in term.items():
        monkeypatch.setenv(key, value)
    build, image = _build(tmp_path)
    result, calls, port = _run(tmp_path, ["upgrade", str(build)], "", fake=_RICH_FAKE.replace("{python}", sys.executable))
    pos = [_parse(argv)[0] for argv in calls]
    assert result.returncode == 0, result.stderr
    assert pos[-1] == ["os", "reset"], pos


def test_pending_check_reads_a_folded_or_coloured_state(tmp_path):
    """The match itself does not depend on the layout: ANSI colours and a hash folded inside its
    quotes (rich at 70 columns) still name the uploaded image."""
    h = HASH.hex().upper()
    folded = (
        _block("multi", 0, "0.1.0", OTHER, "False", "True", "True")
        + "ImageState(\n    slot=1,\n    version='0.1.1',\n    image=0,\n    hash=HashBytes(\n"
        + f"        '{h[:62]}\n{h[62:]}'\n    ),\n    bootable=True,\n    pending=True,\n"
        + "    confirmed=False,\n    active=False,\n    permanent=False\n)\n"
    )
    coloured = (
        "\x1b[1;35mImageState\x1b[0m\x1b[1m(\x1b[0m\x1b[33mslot\x1b[0m=\x1b[1;36m1\x1b[0m, "
        f"\x1b[33mhash\x1b[0m=\x1b[1;35mHashBytes\x1b[0m\x1b[1m(\x1b[0m\x1b[32m'{h}'\x1b[0m\x1b[1m)\x1b[0m, "
        "\x1b[33mpending\x1b[0m=\x1b[3;92mTrue\x1b[0m\x1b[1m)\x1b[0m\n"
    )
    for state in (folded, coloured):
        run_dir = tmp_path / str(len(list(tmp_path.iterdir())))
        run_dir.mkdir()
        build, _image = _build(run_dir)
        result, calls, _port = _run(run_dir, ["upgrade", str(build)], state)
        assert result.returncode == 0, result.stderr
        assert [_parse(argv)[0] for argv in calls][-1] == ["os", "reset"]


def test_not_pending_prints_the_state_it_read(tmp_path):
    build, _image = _build(tmp_path)
    state = _state("multi", our_pending="False", other_pending="True")
    result, _calls, _port = _run(tmp_path, ["upgrade", str(build)], state)
    assert result.returncode != 0
    assert "pending=False" in result.stderr and HASH.hex().upper() in result.stderr, result.stderr


# M3's interrupted-upgrade tests drive the steps of `upgrade` one at a time: `upload` alone (the probe resets the
# board part way through it), `test` (mark for test and check pending, no reset: the reset comes from the test, so
# that it can watch MCUboot's swap), and `erase` (slot 1, a flash operation on its own).
def test_upload_only_uploads(tmp_path):
    build, image = _build(tmp_path)
    result, calls, port = _run(tmp_path, ["upload", str(build)], _state("multi"))
    assert result.returncode == 0, result.stderr
    assert [_parse(argv)[0] for argv in calls] == [["smp_upload", str(image)]]
    _assert_transport(calls, port)


def test_upload_needs_the_signed_image(tmp_path):
    result, calls, _port = _run(tmp_path, ["upload", str(tmp_path / "missing")], _state("multi"))
    assert result.returncode == 2
    assert "zephyr.signed.bin missing" in result.stderr
    assert calls == []


def test_test_marks_for_test_checks_pending_and_does_not_reset(tmp_path):
    build, _image = _build(tmp_path)
    result, calls, port = _run(tmp_path, ["test", str(build)], _state("multi"))
    assert result.returncode == 0, result.stderr
    assert [_parse(argv)[0] for argv in calls] == [
        ["image", "state-write", HASH.hex()],
        ["image", "state-read"],
    ]
    _assert_transport(calls, port)


def test_test_fails_when_the_image_is_not_pending(tmp_path):
    build, _image = _build(tmp_path)
    state = _state("multi", our_pending="False", other_pending="True")
    result, calls, _port = _run(tmp_path, ["test", str(build)], state)
    assert result.returncode != 0
    assert f"smp: uploaded image {HASH.hex()} is not pending" in result.stderr
    assert not any(_parse(argv)[0] == ["os", "reset"] for argv in calls)


def test_erase_erases_slot_1(tmp_path):
    result, calls, port = _run(tmp_path, ["erase"], _state("multi"))
    assert result.returncode == 0, result.stderr
    assert [_parse(argv)[0] for argv in calls] == [["image", "erase", "1"]]
    _assert_transport(calls, port)


def test_upload_timeout_releases_the_port(tmp_path, monkeypatch):
    sys.path.insert(0, str(ROOT / "tests" / "board"))
    try:
        from kwsboard import BoardTarget
    finally:
        sys.path.pop(0)

    build, _ = _build(tmp_path)
    fake_port = tmp_path / "locked-port"
    uploader = tmp_path / "slow-upload"
    uploader.write_text(
        "#!/usr/bin/env python3\n"
        "import fcntl, os, time\n"
        "with open(os.environ['KWS_PORT'], 'w') as port:\n"
        "    fcntl.flock(port, fcntl.LOCK_EX)\n"
        "    port.write('opened'); port.flush()\n"
        "    time.sleep(3)\n"
    )
    uploader.chmod(0o755)
    monkeypatch.setenv("KWS_SMP_UPLOAD", str(uploader))
    target = BoardTarget(str(fake_port), "pyocd", build, flash=False)
    with pytest.raises(subprocess.TimeoutExpired):
        target.smp("upload", str(build), timeout=1)
    with fake_port.open() as port:
        assert port.read() == "opened"
        fcntl.flock(port, fcntl.LOCK_EX | fcntl.LOCK_NB)

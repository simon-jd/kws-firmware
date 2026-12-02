import argparse

import pytest

from kwshost import cli


class RateClock:
    """monotonic() is bytes written divided by `rate`, so the measured throughput is that rate."""

    def __init__(self, rate: float):
        self.rate = rate
        self.nbytes = 0

    def monotonic(self) -> float:
        return self.nbytes / self.rate

    def on_write(self, n: int) -> None:
        self.nbytes += n


class FakePort:
    def __init__(self, clock: RateClock):
        self.clock = clock

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, tb):
        return False

    def write(self, data) -> int:
        self.clock.on_write(len(data))
        return len(data)

    def flush(self) -> None:
        return None


@pytest.mark.parametrize("rate, code", [(40_000, 1), (64_000, 0), (70_000, 0)])
def test_throughput_threshold(monkeypatch, capsys, rate, code):
    clock = RateClock(rate)
    monkeypatch.setattr(cli, "_open_port", lambda _port: FakePort(clock))
    monkeypatch.setattr(cli.time, "monotonic", clock.monotonic)
    rc = cli.main(["throughput", "--port", "fake", "--seconds", "0.25"])
    out = capsys.readouterr().out.strip()
    assert rc == code, out
    assert out.startswith("throughput frames=")
    assert f"bytes_per_s={rate:.0f}" in out
    assert "need=64000" in out


def _subparser(parser: argparse.ArgumentParser, cmd: str):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            found = action.choices.get(cmd)
            assert found is not None, f"unknown command {cmd}"
            return found
    raise AssertionError("parser has no subcommands")


def _option(parser, flag: str):
    for action in parser._actions:
        if flag in getattr(action, "option_strings", ()):
            return action
    return None


def _placeholder(action) -> str:
    if action.type is int:
        return "0"
    if action.type is float:
        return "1.0"
    return "x"


def _usage_argv(parser: argparse.ArgumentParser, line: str) -> list[str]:
    """argv for one docstring line. Brackets mark optional options; they are included."""
    body = line.split("python -m kwshost", 1)[1].split("(", 1)[0]
    tokens = body.replace("[", " ").replace("]", " ").split()
    cmd, *rest = tokens
    sub = _subparser(parser, cmd)
    argv = [cmd]
    i = 0
    while i < len(rest):
        tok = rest[i]
        assert tok.startswith("--"), f"expected an option in {line!r}, got {tok!r}"
        action = _option(sub, tok)
        assert action is not None, f"{tok} in {line!r} is not accepted"
        argv.append(tok)
        i += 1
        if action.nargs != 0:
            argv.append(_placeholder(action))
            if i < len(rest) and not rest[i].startswith("--"):
                i += 1
    return argv


def test_docstring_usage_parses():
    parser = cli.build_parser()
    lines = [ln.strip() for ln in cli.__doc__.splitlines() if "python -m kwshost " in ln]
    cmds = []
    for line in lines:
        argv = _usage_argv(parser, line)
        cmds.append(argv[0])
        try:
            parser.parse_args(argv)
        except SystemExit as exc:
            raise AssertionError(f"rejected {line!r} as {argv}") from exc
    assert cmds == ["send", "throughput", "check", "report", "gen-vectors"]

from kwshost.results import latency_stats, parse_lines, percentile

LOG = """\
*** Booting Zephyr OS build 41d10b597304 ***
KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=confirmed clk=150000000 model=1a2b3c4d
KWS R w=0 seq=99 top=2 lbl=yes score=97 t_last=990000 t_res=1003000 inf_us=9000 gap=0 miss=0
some unrelated printk
KWS R w=1 seq=109 top=0 lbl=_silence_ score=120 t_last=1090000 t_res=1101000 inf_us=9100 gap=0 miss=0
KWS R w=2 seq=119 top=0 lbl=_silence_ score=127 t_last=1190000 t_res=1295000 inf_us=9000 gap=1 miss=1
KWS R w=3 seq=oops top=0
KWS Q what=1
KWS S rx=120 proc=118 drop=0 lvl=2 lost=0 hwm=4 run=3 skip=0 miss=1 ram_arena=24000 stack_min=512
"""


def test_results_parse():
    log = parse_lines(LOG.splitlines())
    assert len(log.v) == 1 and log.v[0]["fw"] == "0.1.0" and log.v[0]["clk"] == 150000000
    assert log.v[0]["git"] == "be2cb6732e04"
    assert [r["w"] for r in log.r] == [0, 1, 2]
    assert log.r[0]["lbl"] == "yes" and log.r[0]["score"] == 97
    assert log.s[-1]["lvl"] == 2
    assert log.malformed == 2  # bad R line and unknown type; other text is ignored
    assert log.other == 2


def test_results_parse_after_shell_prompt():
    # The shell prompt (and ANSI codes) can precede a printk line on the same console line.
    log = parse_lines(["kws> KWS R w=4 seq=139 top=1 lbl=x score=5 t_last=1 t_res=2 inf_us=3 gap=0 miss=0",
                       "\x1b[1;32mkws:~$ \x1b[mKWS S rx=1 proc=1 drop=0 lost=0 hwm=1 run=0 skip=0 miss=0"])
    assert [r["w"] for r in log.r] == [4] and log.s[0]["rx"] == 1 and log.malformed == 0


def test_percentile_nearest_rank():
    xs = list(range(1, 101))
    assert percentile(xs, 50) == 50
    assert percentile(xs, 99) == 99
    assert percentile(xs, 100) == 100
    assert percentile([7], 99) == 7


def test_latency_stats():
    log = parse_lines(LOG.splitlines())
    st = latency_stats(log.r)
    assert st["n"] == 3
    assert st["lat_p50_us"] == 13000
    assert st["lat_max_us"] == 105000
    assert st["lat_p99_us"] == 105000
    assert abs(st["miss_ratio"] - 1 / 3) < 1e-9
    assert st["inf_max_us"] == 9100
    assert st["gap_windows"] == 1


def test_results_parse_selftest_verdict_and_ignore_feature_rows():
    log = parse_lines([
        "KWS U st=pass checked=30 bad=0 first_bad_w=-1 got=0 want=0 act=confirmed err=0",
        "KWS F 3 -12 4 7",
        "KWS U st=fail checked=3",
    ])
    assert log.u == [{"st": "pass", "checked": 30, "bad": 0, "first_bad_w": -1, "got": 0, "want": 0,
                      "act": "confirmed", "err": 0}]
    assert log.malformed == 1  # second U line misses bad/act
    assert log.other == 1      # the F row


def test_results_parse_optional_dropped_seq():
    """dfirst and dlast parse as ints when present. Older S lines without them still parse."""
    newer = (
        "KWS S rx=400 proc=210 drop=170 lvl=20 lost=150 hwm=32 run=8 skip=3 miss=1 "
        "ram_arena=24000 stack_min=512 rx_bad=0 rx_ovr=0 old=0 rst=0 rep_lost=0 "
        "dfirst=48 dlast=399"
    )
    older = (
        "KWS S rx=120 proc=118 drop=0 lvl=2 lost=0 hwm=4 run=3 skip=0 miss=1 "
        "ram_arena=24000 stack_min=512"
    )
    log = parse_lines([newer, older])
    assert log.malformed == 0
    assert log.s[0]["dfirst"] == 48 and log.s[0]["dlast"] == 399
    assert isinstance(log.s[0]["dfirst"], int) and isinstance(log.s[0]["dlast"], int)
    assert "dfirst" not in log.s[1] and "dlast" not in log.s[1]
    assert log.s[1]["rx"] == 120 and log.s[1]["drop"] == 0


def test_banner_clip_and_slots():
    # clip= is a CRC-32 in hex: kept as text even when all digits or with a leading zero; slots= is a number.
    for clip in ("0badf00d", "12345678", "none"):
        log = parse_lines([f"KWS V fw=0.1.0 git=f552bd5e1a23-dirty slot=0 img=test clk=150000000 model=6d36665f "
                           f"clip={clip} slots=32"])
        assert log.malformed == 0
        assert log.v[0]["clip"] == clip and log.v[0]["slots"] == 32


# Firmware printk strings (app/src): free text after "KWS E ", with sample numbers filled in.
_DEVICE_ERRORS = [
    "KWS E infer failed seq=5",
    "KWS E init failed: -22",
    "KWS E producer failed: -5",
    "KWS E model schema 1 != 3",
    "KWS E AllocateTensors failed (arena 65536 B)",
    "KWS E model I/O mismatch",
]


def test_device_error_lines_are_text():
    # Not key=value, so a token without '=' must not make the line malformed.
    log = parse_lines(_DEVICE_ERRORS)
    texts = [line.split("KWS E ", 1)[1] for line in _DEVICE_ERRORS]
    assert (getattr(log, "e", None), log.malformed, log.other) == (texts, 0, 0)


def test_harness_notes_are_skipped():
    # Console.note writes "# HH:MM:SS ...", and lines read while flashing are logged the same way.
    # A note is not a record even when it quotes a KWS line, including a line that would not parse.
    log = parse_lines([
        "# 12:00:01 harness ready",
        "# 12:00:01 during flash: KWS V fw=0.1.1 git=aaaaaaaaaaaa slot=1 img=test clk=96000000 model=deadbeef",
        "KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=confirmed clk=150000000 model=1a2b3c4d",
        "# 12:00:01 during flash: KWS R w=3 se",
        "   # 12:00:01 during flash: KWS Q what=1",
    ])
    assert ([v["fw"] for v in log.v], log.r, log.malformed, log.other) == (["0.1.0"], [], 0, 0)


def test_stream_ready_line_is_ignored():
    """`KWS I stream=ready` is start-up information: not a record and not malformed.

    An ignored line counts in `other`, the same as an F row. The V, R and S
    records match the same log without the I line, and `other` is one higher.
    """
    base = [
        "KWS V fw=0.1.0 git=be2cb6732e04 slot=0 img=confirmed clk=150000000 model=1a2b3c4d",
        "KWS R w=0 seq=99 top=2 lbl=yes score=97 t_last=990000 t_res=1003000 inf_us=9000 gap=0 miss=0",
        "KWS S rx=120 proc=118 drop=0 lvl=2 lost=0 hwm=4 run=3 skip=0 miss=1",
    ]
    plain = parse_lines(base)
    with_i = parse_lines([base[0], "KWS I stream=ready", *base[1:]])
    assert with_i.malformed == 0
    assert (with_i.v, with_i.r, with_i.s) == (plain.v, plain.r, plain.s)
    assert with_i.other == plain.other + 1

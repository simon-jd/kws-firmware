from kwshost.seqcheck import check_accounting, check_sequence, check_windows


def test_seqcheck_gaps_dups_reorder():
    seqs = [0, 1, 2, 5, 6, 6, 4, 7, 8, 20]
    r = check_sequence(seqs)
    assert r.count == 10
    assert r.gaps == 2  # 3..4 then 9..19
    assert r.lost == 2 + 11 - 1  # 4 arrived late, so it is not lost
    assert r.dups == 1
    assert r.reorder == 1
    assert r.first == 0 and r.last == 20


def test_seqcheck_wrap():
    r = check_sequence([0xFFFFFFFE, 0xFFFFFFFF, 0, 1])
    assert r.gaps == 0 and r.reorder == 0 and r.lost == 0


def test_check_windows():
    # stride 10: R seqs advance by 10; a skipped window shows up as +20
    rs = [{"w": i, "seq": 99 + 10 * i, "gap": 0} for i in range(5)]
    rs.append({"w": 5, "seq": 99 + 10 * 6, "gap": 1})
    r = check_windows(rs, stride=10)
    assert r.windows == 6
    assert r.skipped == 1
    assert r.gap_windows == 1
    assert r.misaligned == 0
    rs.append({"w": 6, "seq": 99 + 10 * 7 + 3, "gap": 0})
    assert check_windows(rs, stride=10).misaligned == 1


def test_check_accounting():
    ok = {"rx": 1000, "proc": 990, "drop": 7, "lvl": 3, "lost": 7}
    assert check_accounting(ok) == []
    bad = dict(ok, proc=989)
    assert any("rx" in e for e in check_accounting(bad))
    drained = dict(ok, proc=993, lvl=0)
    assert any("lost" in e for e in check_accounting(dict(drained, lost=5)))
    assert check_accounting(dict(ok, lost=5)) == [], "frame after the hole may still be queued while lvl > 0"
    errs = check_accounting(ok, sent=1004)
    assert errs == [], "transport loss is reported, not an accounting error"

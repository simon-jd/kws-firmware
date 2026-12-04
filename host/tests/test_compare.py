import pytest

from kwshost.compare import compare, load_expected

EXP = [
    {"w": "0", "top_index": "0", "score": "127"},
    {"w": "1", "top_index": "5", "score": "63"},
]


def r(w, seq, top, score, gap=0, prompt=""):
    return (f"{prompt}KWS R w={w} seq={seq} top={top} lbl=x score={score} "
            f"t_last=1 t_res=2 inf_us=3 gap={gap} miss=0")


def test_match_wraps_rows_and_tolerates_prompt_prefix():
    c = compare([r(0, 99, 0, 127, prompt="kws> "), r(1, 109, 5, 61), r(2, 119, 0, 126), "noise"], EXP)
    assert (c.windows, c.matches, c.max_score_diff, c.seq_errors) == (3, 3, 2, 0)
    assert not c.mismatches


def test_mismatch_and_seq_error():
    c = compare([r(1, 109, 0, 127), r(2, 118, 0, 127)], EXP)
    assert c.mismatches == {(1, 0, 5)}
    assert c.seq_errors == 1


def test_gap_windows_are_counted_not_scored():
    c = compare([r(1, 113, 3, 1, gap=1), r(3, 129, 5, 63)], EXP)
    assert c.gap_windows == 1
    assert (c.windows, c.matches) == (1, 1)


def test_expected_rows_must_be_w_in_order(tmp_path):
    good = tmp_path / "good.csv"
    good.write_text("w,top_index,score\n0,1,10\n1,2,11\n")
    assert [int(row["w"]) for row in load_expected(good)] == [0, 1]
    bad = tmp_path / "bad.csv"
    bad.write_text("w,top_index,score\n0,1,10\n2,2,11\n")
    with pytest.raises(ValueError) as exc:
        load_expected(bad)
    assert str(exc.value) == "expected_results.csv rows must be w = 0..N-1"

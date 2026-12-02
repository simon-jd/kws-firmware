/* ztest: consumer-side sequence accounting and the window-level overload policy. */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/ztest.h>

#include <kws/ring.h>
#include <kws/sched.h>

#define STRIDE 10  /* 100 ms of 10 ms frames */
#define WINDOW 100 /* 1 s */
#define SKIPB  10

static struct kws_sched s;

static void before(void *unused)
{
	ARG_UNUSED(unused);
	kws_sched_init(&s, STRIDE, WINDOW, SKIPB);
}

ZTEST_SUITE(kws_sched, NULL, NULL, before, NULL, NULL);

/* Feed seqs [a, b) contiguously; return total boundaries crossed. */
static uint32_t feed(uint32_t a, uint32_t b)
{
	uint32_t n = 0;

	for (uint32_t q = a; q != b; q++) {
		bool first = !s.have_seq;
		struct kws_frame_verdict v = kws_sched_on_frame(&s, q);

		zassert_false(v.discard);
		zassert_equal(v.missing, 0);
		zassert_equal(v.start, first, "start only on the first frame of a stream (seq %u)", q);
		n += v.boundaries;
	}
	return n;
}

ZTEST(kws_sched, test_gap_counts)
{
	feed(0, 5);
	struct kws_frame_verdict v = kws_sched_on_frame(&s, 9); /* 5..8 missing */

	zassert_false(v.discard);
	zassert_false(v.start, "a forward hole is not a new stream");
	zassert_equal(v.missing, 4);
	zassert_equal(s.st.lost_seq, 4);
	zassert_equal(s.st.gaps, 1);
	zassert_equal(v.boundaries, 1, "frames 0..9 (with fill) close the first stride");

	v = kws_sched_on_frame(&s, 9); /* duplicate */
	zassert_true(v.discard);
	zassert_false(v.start, "a discarded frame is not a start");
	v = kws_sched_on_frame(&s, 3); /* old */
	zassert_true(v.discard);
	zassert_false(v.start);
	zassert_equal(s.st.seq_old, 2);
	zassert_equal(s.st.proc, 6, "discarded frames are not processed");

	v = kws_sched_on_frame(&s, 12); /* 10, 11 missing */
	zassert_equal(v.missing, 2);
	zassert_equal(s.st.lost_seq, 6);
	zassert_equal(s.st.gaps, 2);
}

ZTEST(kws_sched, test_phase_follows_first_seq)
{
	/* A stream that starts mid-stride keeps boundaries at seq % stride == stride - 1. */
	zassert_equal(feed(5, 9), 0);
	zassert_equal(kws_sched_on_frame(&s, 9).boundaries, 1, "seq 9 closes a stride");
	zassert_equal(feed(10, 19), 0);
	zassert_equal(kws_sched_on_frame(&s, 19).boundaries, 1);
}

ZTEST(kws_sched, test_restart_on_backward_jump)
{
	/* A new host session restarts at seq 0: more than a window behind is a restart, not 'old'. */
	feed(0, 250);
	struct kws_frame_verdict v = kws_sched_on_frame(&s, 0);

	zassert_false(v.discard);
	zassert_true(v.start, "the frame that restarts a stream is a start");
	zassert_equal(v.missing, 0);
	zassert_equal(s.st.restarts, 1);
	zassert_equal(s.st.seq_old, 0);
	zassert_equal(s.st.proc, 251);
	zassert_false(kws_sched_window_has_gap(&s, 0));

	/* The window has to refill with frames of the new session before anything runs. */
	for (uint32_t q = 1; q < 99; q++) {
		v = kws_sched_on_frame(&s, q);
		zassert_false(v.start, "seq %u is inside the new stream", q);
		zassert_equal(kws_sched_decide(&s, v.full, 0, q), KWS_INGEST, "seq %u", q);
	}
	v = kws_sched_on_frame(&s, 99);
	zassert_false(v.start);
	zassert_equal(v.boundaries, 1);
	zassert_equal(kws_sched_decide(&s, v.full, 0, 99), KWS_RUN);

	/* Within one window behind is still a late/duplicate frame. */
	v = kws_sched_on_frame(&s, 99 - WINDOW + 1);
	zassert_true(v.discard);
	zassert_false(v.start, "a discarded frame is not a start");
	zassert_equal(s.st.restarts, 1);
}

ZTEST(kws_sched, test_seq_wrap)
{
	uint32_t start = UINT32_MAX - 4;

	feed(start, start + 10); /* crosses 0xFFFFFFFF -> 0 */
	zassert_equal(s.st.lost_seq, 0);
	zassert_equal(s.st.seq_old, 0);
	struct kws_frame_verdict v = kws_sched_on_frame(&s, start + 12);

	zassert_equal(v.missing, 2, "gap across the wrap");
	v = kws_sched_on_frame(&s, UINT32_MAX);
	zassert_true(v.discard, "pre-wrap seq is old after the wrap");
}

ZTEST(kws_sched, test_run_every_stride)
{
	uint32_t runs = 0, ingests = 0, boundaries = 0;

	for (uint32_t q = 0; q < 300; q++) {
		struct kws_frame_verdict v = kws_sched_on_frame(&s, q);

		zassert_equal(v.start, q == 0, "a contiguous stream starts only on its first frame");
		if (v.boundaries == 0) {
			continue;
		}
		boundaries += v.boundaries;
		enum kws_action a = kws_sched_decide(&s, v.full, 0, q);

		if (a == KWS_RUN) {
			runs++;
			zassert_true(q + 1 >= WINDOW, "no run before the window is full (q=%u)", q);
			zassert_equal((q + 1) % STRIDE, 0, "runs on stride boundaries");
			kws_sched_on_result(&s, 0, 1, 100);
		} else {
			zassert_equal(a, KWS_INGEST);
			ingests++;
		}
	}
	zassert_equal(boundaries, 30);
	zassert_equal(ingests, WINDOW / STRIDE - 1, "warm-up boundaries");
	zassert_equal(runs, 30 - (WINDOW / STRIDE - 1));
	zassert_equal(s.st.win_run, runs);
	zassert_equal(s.st.win_skip, 0);
}

ZTEST(kws_sched, test_skip_when_backlog)
{
	feed(0, WINDOW - 1);
	struct kws_frame_verdict v = kws_sched_on_frame(&s, WINDOW - 1);

	zassert_equal(v.boundaries, 1);
	zassert_equal(kws_sched_decide(&s, 1, SKIPB + 1, WINDOW - 1), KWS_SKIP);
	zassert_equal(s.st.win_skip, 1);
	zassert_false(kws_sched_inflight(&s));
	feed(WINDOW, WINDOW + STRIDE - 1);
	kws_sched_on_frame(&s, WINDOW + STRIDE - 1);
	zassert_equal(kws_sched_decide(&s, 1, SKIPB, WINDOW + STRIDE - 1), KWS_RUN,
		      "backlog == threshold still runs");
}

ZTEST(kws_sched, test_single_inflight)
{
	feed(0, WINDOW);
	zassert_equal(kws_sched_decide(&s, 1, 0, WINDOW - 1), KWS_RUN);
	zassert_true(kws_sched_inflight(&s));
	feed(WINDOW, WINDOW + STRIDE);
	zassert_equal(kws_sched_decide(&s, 1, 0, WINDOW + STRIDE - 1), KWS_SKIP,
		      "second window while one is in flight");
	kws_sched_on_result(&s, 0, 5, 100);
	zassert_false(kws_sched_inflight(&s));
	feed(WINDOW + STRIDE, WINDOW + 2 * STRIDE);
	zassert_equal(kws_sched_decide(&s, 1, 0, WINDOW + 2 * STRIDE - 1), KWS_RUN);
	zassert_equal(s.st.win_run, 2);
	zassert_equal(s.st.win_skip, 1);
}

ZTEST(kws_sched, test_gap_boundaries_count_as_skips)
{
	feed(0, WINDOW);
	kws_sched_decide(&s, 1, 0, WINDOW - 1);
	kws_sched_on_result(&s, 0, 1, 100);
	/* 35 frames lost: the fill crosses 3 boundaries + this frame closes none extra. */
	struct kws_frame_verdict v = kws_sched_on_frame(&s, WINDOW + 35);

	zassert_equal(v.missing, 35);
	zassert_equal(s.st.lost_seq, 35, "the whole hole is lost, not one stride of it");
	zassert_equal(v.boundaries, 3);
	zassert_equal(kws_sched_decide(&s, v.full, 0, WINDOW + 35), KWS_RUN);
	zassert_equal(s.st.win_skip, 2, "boundaries inside the gap can never run");
	zassert_true(kws_sched_window_has_gap(&s, WINDOW + 35));
	zassert_true(kws_sched_window_has_gap(&s, WINDOW + 33 + WINDOW));
	zassert_false(kws_sched_window_has_gap(&s, WINDOW + 34 + WINDOW), "hole left the window");
}

ZTEST(kws_sched, test_hole_longer_than_window)
{
	feed(0, WINDOW);
	kws_sched_decide(&s, 1, 0, WINDOW - 1);
	kws_sched_on_result(&s, 0, 1, 100);
	/* 150 frames lost (1.5 windows): the fill crosses 15 boundaries, only the newest can run. */
	struct kws_frame_verdict v = kws_sched_on_frame(&s, WINDOW + 150);

	zassert_false(v.discard, "a forward jump is a hole, not a restart");
	zassert_false(v.start, "a forward hole is not a new stream");
	zassert_equal(v.missing, 150);
	zassert_equal(s.st.lost_seq, 150);
	zassert_equal(s.st.gaps, 1);
	zassert_equal(s.st.restarts, 0);
	zassert_equal(v.boundaries, 15);
	zassert_equal(kws_sched_decide(&s, v.full, 0, WINDOW + 150), KWS_RUN);
	zassert_equal(s.st.win_skip, 14);
	zassert_true(kws_sched_window_has_gap(&s, WINDOW + 150));
	zassert_false(kws_sched_window_has_gap(&s, WINDOW + 150 + WINDOW), "hole left the window");
}

/*
 * Warm-up boundaries are ingest, including ones that fall inside a silence-filled gap.
 * Stride 10, window 100: seqs 0..49 then 129 crosses 8 boundaries (59..129), but only the
 * four at 99, 109, 119 and 129 have a full window. run + skip is (proc + lost) / 10 - 9.
 */
ZTEST(kws_sched, test_warmup_gap_not_skipped)
{
	struct kws_frame_verdict v;

	/* A hole that ends before the window is full crosses boundaries and counts nothing. */
	feed(0, 20);
	v = kws_sched_on_frame(&s, 49); /* 20..48 missing; clock ends at 50 */
	zassert_equal(v.missing, 29);
	zassert_equal(v.boundaries, 3, "seqs 29, 39 and 49");
	zassert_equal(v.full, 0, "the hole ends before the window is full");
	zassert_true(s.clock < WINDOW);
	zassert_equal(kws_sched_decide(&s, v.full, 0, 49), KWS_INGEST);
	zassert_equal(s.st.win_skip, 0);
	zassert_equal(s.st.win_run, 0);

	kws_sched_init(&s, STRIDE, WINDOW, SKIPB);
	for (uint32_t q = 0; q < 50; q++) {
		v = kws_sched_on_frame(&s, q);
		if (v.boundaries > 0U) {
			zassert_equal(v.full, 0);
			zassert_equal(kws_sched_decide(&s, v.full, 0, q), KWS_INGEST, "seq %u", q);
		}
	}
	v = kws_sched_on_frame(&s, 129); /* 50..128 missing */
	zassert_equal(v.missing, 79);
	zassert_equal(v.boundaries, 8, "seqs 59, 69, ..., 129");
	zassert_equal(v.full, 4, "seqs 99, 109, 119 and 129");
	zassert_equal(kws_sched_decide(&s, v.full, 0, 129), KWS_RUN);
	TC_PRINT("warmup-gap: boundaries=%u full=%u missing=%u run=%u skip=%u proc=%u lost=%u ident=%u\n",
		 v.boundaries, v.full, v.missing, s.st.win_run, s.st.win_skip, s.st.proc, s.st.lost_seq,
		 (s.st.proc + s.st.lost_seq) / STRIDE - (WINDOW / STRIDE - 1));
	zassert_equal(s.st.win_skip, 3, "warm-up boundaries inside the gap are not skips");
	zassert_equal(s.st.win_run, 1);
	zassert_equal(s.st.win_run + s.st.win_skip,
		      (s.st.proc + s.st.lost_seq) / STRIDE - (WINDOW / STRIDE - 1),
		      "run + skip == (proc + lost) / 10 - 9");
}

ZTEST(kws_sched, test_deadline_miss)
{
	feed(0, WINDOW);
	kws_sched_decide(&s, 1, 0, WINDOW - 1);
	zassert_false(kws_sched_on_result(&s, 1000, 1100, 100), "exactly on the deadline");
	kws_sched_decide(&s, 1, 0, WINDOW - 1);
	zassert_true(kws_sched_on_result(&s, 1000, 1101, 100));
	kws_sched_decide(&s, 1, 0, WINDOW - 1);
	zassert_false(kws_sched_on_result(&s, UINT32_MAX - 20, 30, 100), "tick wrap");
	zassert_equal(s.st.win_miss, 1);
	kws_sched_reset_stats(&s);
	zassert_equal(s.st.win_miss, 0);
	zassert_equal(s.st.win_run, 0);
}

/*
 * Discrete-event run of the real ring + scheduler, 1 ms ticks.
 * Producer: one frame every 10 ms (timer ISR). Consumer: 1 ms of front-end work per frame,
 * inference runs synchronously and takes t_inf ms. Phase 1: t_inf = 400 ms (overload: 40 frames
 * arrive per inference, more than the 32-slot ring holds, so the ring drops), phase 2: t_inf = 20 ms
 * (normal). Expect drops, skips and gap windows in phase 1, every window run in phase 2, backlog back
 * to <= stride, rx == proc + drop + level throughout, and every ring drop counted as lost once drained.
 */
#define SIM_CAP 32 /* the app's CONFIG_KWS_RING_SLOTS default */
static struct kws_frame sim_slots[SIM_CAP];
static struct kws_ring sim_ring;

ZTEST(kws_sched, test_skip_then_recover)
{
	kws_ring_init(&sim_ring, sim_slots, SIM_CAP);
	uint32_t seq = 0, busy_until = 0, max_backlog_p2 = 0, skip_p1 = 0, gap_runs_p1 = 0;
	uint32_t run_p2_before = 0, skip_p2_before = 0;
	const uint32_t p2_start = 3000, p2_settle = 4000, end = 8000;

	for (uint32_t t = 0; t < end; t++) {
		if (t == p2_settle) {
			skip_p1 = s.st.win_skip;
			run_p2_before = s.st.win_run;
			skip_p2_before = s.st.win_skip;
		}
		if (t % 10 == 0) { /* producer ISR */
			struct kws_frame *f = kws_ring_produce_begin(&sim_ring);

			if (f == NULL) {
				kws_ring_produce_drop(&sim_ring, seq++);
			} else {
				f->seq = seq++;
				f->t_rx = t;
				kws_ring_produce_commit(&sim_ring);
			}
		}
		if (t < busy_until) {
			continue;
		}
		const struct kws_frame *f = kws_ring_consume_peek(&sim_ring);

		if (f == NULL) {
			continue;
		}
		uint32_t q = f->seq, t_rx = f->t_rx;

		kws_ring_consume_release(&sim_ring);
		struct kws_frame_verdict v = kws_sched_on_frame(&s, q);

		busy_until = t + 1;
		if (v.boundaries > 0) {
			uint32_t backlog = kws_ring_level(&sim_ring);

			if (t >= p2_settle) {
				max_backlog_p2 = MAX(max_backlog_p2, backlog);
			}
			if (kws_sched_decide(&s, v.full, backlog, q) == KWS_RUN) {
				uint32_t t_inf = (t < p2_start) ? 400 : 20;

				if (t < p2_start && kws_sched_window_has_gap(&s, q)) {
					gap_runs_p1++;
				}
				busy_until = t + 1 + t_inf;
				kws_sched_on_result(&s, t_rx, busy_until, 100);
			}
		}
		struct kws_ring_snap rs;

		kws_ring_snapshot(&sim_ring, &rs);
		zassert_equal(rs.rx, rs.released + rs.drop + rs.level, "t=%u invariant", t);
	}
	struct kws_ring_snap rs;

	kws_ring_snapshot(&sim_ring, &rs);
	TC_PRINT("sim: rx=%u drop=%u proc=%u lost=%u gaps=%u run=%u skip=%u miss=%u gap_runs_p1=%u "
		 "max_backlog_p2=%u\n", rs.rx, rs.drop, s.st.proc, s.st.lost_seq, s.st.gaps, s.st.win_run,
		 s.st.win_skip, s.st.win_miss, gap_runs_p1, max_backlog_p2);
	zassert_true(rs.drop > 0, "overload must fill the ring and drop frames");
	zassert_true(skip_p1 > 0, "overload must skip windows");
	zassert_true(gap_runs_p1 > 0, "windows over a ring-drop hole must run (as gap windows)");
	zassert_equal(rs.level, 0, "ring drained before the drop count is compared");
	zassert_equal(s.st.win_skip, skip_p2_before, "no skips after recovery");
	zassert_equal(s.st.win_run - run_p2_before, (end - p2_settle) / 100, "every window runs");
	zassert_true(max_backlog_p2 <= STRIDE, "backlog drained (%u)", max_backlog_p2);
	zassert_equal(s.st.proc, rs.released);
	zassert_equal(s.st.lost_seq, rs.drop, "every ring drop shows up as a sequence hole");
	zassert_true(s.st.win_miss > 0, "400 ms inference misses the 100 ms deadline");
}

ZTEST(kws_sched, test_stats_invariant)
{
	/* After warm-up, every boundary is either run or skipped. */
	uint32_t post_warm = 0;

	for (uint32_t q = 0; q < 2000; q++) {
		if (q % 97 == 50) {
			q += q % 13; /* inject holes of varying size */
		}
		struct kws_frame_verdict v = kws_sched_on_frame(&s, q);

		if (v.boundaries == 0) {
			continue;
		}
		bool warm = s.clock >= WINDOW;
		enum kws_action a = kws_sched_decide(&s, v.full, q % 23, q);

		if (warm) {
			post_warm += v.boundaries;
		}
		if (a == KWS_RUN && (q % 3) != 0) {
			kws_sched_on_result(&s, 0, 1, 100);
		}
	}
	zassert_equal(s.st.win_run + s.st.win_skip, post_warm);
	/* Seq 0 with holes inside the first window: one closed window per stride after warm-up. */
	zassert_equal(s.st.win_run + s.st.win_skip,
		      (s.st.proc + s.st.lost_seq) / STRIDE - (WINDOW / STRIDE - 1),
		      "run + skip == (proc + lost) / 10 - 9");
	zassert_true(s.st.win_skip > 0);
	zassert_true(s.st.win_run > 0);

	/* The same identity for one hole [a, a + h) that starts in warm-up and ends before, at or
	 * past the first full window (the stream above never crosses the end of warm-up in a gap).
	 */
	const uint32_t end = 250;

	for (uint32_t a = 1; a < WINDOW; a++) {
		for (uint32_t h = 1; a + h < end && h < 150; h += 7) {
			kws_sched_init(&s, STRIDE, WINDOW, SKIPB);
			for (uint32_t q = 0; q < end; q++) {
				if (q == a) {
					q += h;
				}
				struct kws_frame_verdict v = kws_sched_on_frame(&s, q);

				if (v.boundaries > 0U && kws_sched_decide(&s, v.full, 0, q) == KWS_RUN &&
				    (q % 3) != 0) {
					kws_sched_on_result(&s, 0, 1, 100);
				}
			}
			zassert_equal(s.st.lost_seq, h);
			zassert_equal(s.st.win_run + s.st.win_skip, end / STRIDE - (WINDOW / STRIDE - 1),
				      "hole [%u, %u): run %u skip %u", a, a + h, s.st.win_run,
				      s.st.win_skip);
		}
	}
}

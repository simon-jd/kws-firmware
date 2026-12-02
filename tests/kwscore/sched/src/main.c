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

	/* Starts at seq 5, so the warm-up count includes phase0. 5..54, then 159 (55..158 missing):
	 * boundaries at 59..159 (11), full from 109 (6). run + skip is still (proc + lost) / 10 - 9.
	 */
	kws_sched_init(&s, STRIDE, WINDOW, SKIPB);
	feed(5, 55); /* seqs 5..54 */
	v = kws_sched_on_frame(&s, 159); /* 55..158 missing */
	zassert_equal(v.missing, 104);
	zassert_equal(v.boundaries, 11, "seqs 59, 69, ..., 159");
	zassert_equal(v.full, 6, "seqs 109, 119, 129, 139, 149 and 159");
	zassert_equal(kws_sched_decide(&s, v.full, 0, 159), KWS_RUN);
	zassert_equal(s.st.win_skip, 5, "warm-up boundaries inside the gap are not skips");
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
	kws_sched_reset_stats(&s, false, 0);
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

/* Prime next_seq and a full window clock. `next` may sit just after a uint32 wrap. */
static void load_seq(uint32_t next)
{
	kws_sched_init(&s, STRIDE, WINDOW, SKIPB);
	feed(next - WINDOW, next);
	zassert_true(s.have_seq);
	zassert_equal(s.next_seq, next);
	zassert_equal(s.clock, WINDOW, "primed through a full window");
}

static struct kws_frame_verdict accept_frame(struct kws_sched *sched, uint32_t seq)
{
	struct kws_frame_verdict v = kws_sched_on_frame(sched, seq);

	if (v.boundaries > 0U) {
		(void)kws_sched_decide(sched, v.full, 0, seq);
	}
	return v;
}

/* Window fields that a drop marker must not change. */
static void same_window(const struct kws_sched *a, const struct kws_frame_verdict *va,
			const struct kws_sched *b, const struct kws_frame_verdict *vb, uint32_t seq)
{
	zassert_equal(va->discard, vb->discard, "seq %u discard", seq);
	zassert_equal(va->start, vb->start, "seq %u start", seq);
	zassert_equal(va->missing, vb->missing, "seq %u missing", seq);
	zassert_equal(va->boundaries, vb->boundaries, "seq %u boundaries", seq);
	zassert_equal(va->full, vb->full, "seq %u full", seq);
	zassert_equal(a->clock, b->clock, "seq %u clock", seq);
	zassert_equal(a->st.win_run, b->st.win_run, "seq %u run", seq);
	zassert_equal(a->st.win_skip, b->st.win_skip, "seq %u skip", seq);
	zassert_equal(kws_sched_window_has_gap(a, seq), kws_sched_window_has_gap(b, seq),
		      "seq %u gap window", seq);
}

/*
 * One hole from the primed next_seq. The plain scheduler records no drop, so it counts the
 * whole hole. lost, gaps and whether the marker is still set follow have/marker; missing,
 * boundaries, full, the clock, win_run/win_skip and the gap window must match the plain one.
 */
static void check_hole(uint32_t seq, bool have, uint32_t marker, uint32_t lost, uint32_t gaps,
		       bool mark_after)
{
	struct kws_sched plain = s;
	struct kws_sched marked = s;
	struct kws_frame_verdict vp, vm;

	kws_sched_reset_stats(&plain, false, 0);
	kws_sched_reset_stats(&marked, have, marker);
	vp = accept_frame(&plain, seq);
	vm = accept_frame(&marked, seq);
	same_window(&plain, &vp, &marked, &vm, seq);
	zassert_false(vp.discard, "seq %u", seq);
	zassert_true(vp.missing > 0U, "seq %u is a hole", seq);
	zassert_equal(plain.st.lost_seq, vp.missing, "seq %u whole hole", seq);
	zassert_equal(plain.st.gaps, 1, "seq %u", seq);
	zassert_equal(marked.st.lost_seq, lost, "seq %u lost", seq);
	zassert_equal(marked.st.gaps, gaps, "seq %u gaps", seq);
	zassert_equal(marked.drop_mark, mark_after, "seq %u marker", seq);
}

/*
 * Reset records the newest frame the ring had dropped. Missing seqs at or before that seq are
 * not added to lost_seq. A hole that straddles it counts only the newer part, and gaps counts
 * the hole only when some of it is counted. The marker clears once an accepted frame is at or
 * past it, and a stream restart clears it. With no dropped seq the argument is ignored.
 * An earlier reset's mark stays in force through a reset without drops. Comparisons use the
 * same signed 32-bit difference as sequence deltas, including across 2^32.
 */
ZTEST(kws_sched, test_reset_drop_mark)
{
	struct kws_sched plain, marked;
	struct kws_frame_verdict vp, vm;

	/* next_seq = 100. Each check_hole starts again from that primed scheduler. */
	load_seq(100);

	/* 100..119 all <= 150. Nothing counted; frame 120 has not reached the marker. */
	check_hole(120, true, 150, 0, 0, true);

	/* 100..139 straddles 110: 100..110 uncounted (11), 111..139 counted (29). */
	check_hole(140, true, 110, 29, 1, false);

	/* 100..129 starts after marker 50, so the whole hole counts. */
	check_hole(130, true, 50, 30, 1, false);

	/* 100..119 ends on the marker. Frame 120 is past it, so the marker clears. */
	check_hole(120, true, 119, 0, 0, false);

	/* 100..119 starts at marker + 1. */
	check_hole(120, true, 99, 20, 1, false);

	/* The first missing seq is the marker: 100 uncounted, 101..119 counted (19). */
	check_hole(120, true, 100, 19, 1, false);

	/* Nothing was dropped: the seq argument must not suppress the hole. */
	check_hole(120, false, 119, 20, 1, false);

	/*
	 * The marker stays set while holes end before it, then clears once a frame passes it.
	 * The next hole is counted in full. next_seq starts at 40, marker is 100.
	 *   60:  40..59 <= 100, lost 0, marker stays
	 *   90:  61..89 <= 100, lost 0, marker stays
	 *   130: 91..100 uncounted (10), 101..129 counted (29), marker clears
	 *   145: 131..144 counted (14); lost 43, gaps 2
	 */
	load_seq(40);
	plain = s;
	marked = s;
	kws_sched_reset_stats(&plain, false, 0);
	kws_sched_reset_stats(&marked, true, 100);

	vp = accept_frame(&plain, 60);
	vm = accept_frame(&marked, 60);
	same_window(&plain, &vp, &marked, &vm, 60);
	zassert_equal(vp.missing, 20);
	zassert_equal(marked.st.lost_seq, 0);
	zassert_equal(marked.st.gaps, 0);
	zassert_true(marked.drop_mark);
	zassert_equal(plain.st.lost_seq, 20);

	vp = accept_frame(&plain, 90);
	vm = accept_frame(&marked, 90);
	same_window(&plain, &vp, &marked, &vm, 90);
	zassert_equal(vp.missing, 29);
	zassert_equal(marked.st.lost_seq, 0);
	zassert_equal(marked.st.gaps, 0);
	zassert_true(marked.drop_mark, "90 is still before the marker");
	zassert_equal(plain.st.lost_seq, 49);

	vp = accept_frame(&plain, 130);
	vm = accept_frame(&marked, 130);
	same_window(&plain, &vp, &marked, &vm, 130);
	zassert_equal(vp.missing, 39);
	zassert_equal(marked.st.lost_seq, 29);
	zassert_equal(marked.st.gaps, 1, "a straddling hole is one gap");
	zassert_false(marked.drop_mark, "seq 130 is past the marker");
	zassert_equal(plain.st.lost_seq, 88);

	vp = accept_frame(&plain, 145);
	vm = accept_frame(&marked, 145);
	same_window(&plain, &vp, &marked, &vm, 145);
	zassert_equal(vp.missing, 14);
	zassert_equal(marked.st.lost_seq, 43);
	zassert_equal(marked.st.gaps, 2);
	zassert_false(marked.drop_mark);
	zassert_equal(plain.st.lost_seq, 102);

	/* A restart forgets the marker. Seqs 1..29 would be uncounted if marker 400 remained. */
	load_seq(250);
	plain = s;
	marked = s;
	kws_sched_reset_stats(&plain, false, 0);
	kws_sched_reset_stats(&marked, true, 400);
	vp = accept_frame(&plain, 0);
	vm = accept_frame(&marked, 0);
	same_window(&plain, &vp, &marked, &vm, 0);
	zassert_true(vm.start);
	zassert_equal(vm.missing, 0);
	zassert_equal(marked.st.restarts, 1);
	zassert_equal(marked.st.lost_seq, 0);
	zassert_false(marked.drop_mark, "a restart clears the drop marker");
	vp = accept_frame(&plain, 30);
	vm = accept_frame(&marked, 30);
	same_window(&plain, &vp, &marked, &vm, 30);
	zassert_equal(vm.missing, 29);
	zassert_false(vm.start);
	zassert_equal(marked.st.lost_seq, 29, "the new stream counts its own hole");
	zassert_equal(marked.st.gaps, 1);
	zassert_equal(plain.st.lost_seq, 29);

	/* A second reset replaces the marker: 200 would hide 50..69, 55 counts 56..69 (14). */
	load_seq(50);
	plain = s;
	marked = s;
	kws_sched_reset_stats(&plain, false, 0);
	kws_sched_reset_stats(&marked, true, 200);
	kws_sched_reset_stats(&marked, true, 55);
	vp = accept_frame(&plain, 70);
	vm = accept_frame(&marked, 70);
	same_window(&plain, &vp, &marked, &vm, 70);
	zassert_equal(vp.missing, 20);
	zassert_equal(plain.st.lost_seq, 20);
	zassert_equal(marked.st.lost_seq, 14, "56..69 are after the replacement marker");
	zassert_equal(marked.st.gaps, 1);
	zassert_false(marked.drop_mark);

	/* The hole crosses 2^32. next 0xFFFFFFE0, marker 0xFFFFFFF0, frame 0x20:
	 * 64 missing, 17 of them at or before the marker, 47 counted.
	 */
	load_seq(0xFFFFFFE0U);
	check_hole(0x20U, true, 0xFFFFFFF0U, 47, 1, false);

	/* Entirely before the marker, across the wrap. Frame 0x10 has not reached 0x30. */
	load_seq(0xFFFFFFF0U);
	check_hole(0x10U, true, 0x30U, 0, 0, true);

	/* Entirely after the marker, across the wrap: 16 missing seqs, all counted. */
	load_seq(0xFFFFFFF8U);
	check_hole(8U, true, 0xFFFFFFF0U, 16, 1, false);

	/* Marker is UINT32_MAX. The hole is 26 seqs; the 10 after the wrap are counted. */
	load_seq(0xFFFFFFF0U);
	check_hole(10U, true, 0xFFFFFFFFU, 10, 1, false);

	/*
	 * A second reset with no new drop keeps the first reset's marker. next_seq is 40,
	 * marker is 100. The seq passed to the second reset must not clear or replace it.
	 *   60:  40..59 <= 100, lost 0, marker stays
	 *   130: 61..100 uncounted (40), 101..129 counted (29), marker clears
	 */
	load_seq(40);
	plain = s;
	kws_sched_reset_stats(&plain, false, 0);
	kws_sched_reset_stats(&s, true, 100);
	kws_sched_reset_stats(&s, false, 7);
	vp = accept_frame(&plain, 60);
	vm = accept_frame(&s, 60);
	same_window(&plain, &vp, &s, &vm, 60);
	zassert_equal(vp.missing, 20);
	zassert_equal(s.st.lost_seq, 0, "40..59 are at or before the kept marker");
	zassert_equal(s.st.gaps, 0);
	zassert_true(s.drop_mark, "a reset without drops keeps the marker");
	zassert_equal(s.drop_mark_seq, 100);
	zassert_equal(plain.st.lost_seq, 20);

	vp = accept_frame(&plain, 130);
	vm = accept_frame(&s, 130);
	same_window(&plain, &vp, &s, &vm, 130);
	zassert_equal(vp.missing, 69);
	zassert_equal(s.st.lost_seq, 29, "101..129 are after the kept marker");
	zassert_equal(s.st.gaps, 1);
	zassert_false(s.drop_mark, "seq 130 is past the kept marker");
	zassert_equal(plain.st.lost_seq, 89);

	/* A later reset with a newer drop moves the marker forward: 55 becomes 90. */
	load_seq(50);
	plain = s;
	kws_sched_reset_stats(&plain, false, 0);
	kws_sched_reset_stats(&s, true, 55);
	kws_sched_reset_stats(&s, true, 90);
	zassert_true(s.drop_mark);
	zassert_equal(s.drop_mark_seq, 90, "the newer marker replaces the older one");
	vp = accept_frame(&plain, 80);
	vm = accept_frame(&s, 80);
	same_window(&plain, &vp, &s, &vm, 80);
	zassert_equal(vp.missing, 30);
	zassert_equal(plain.st.lost_seq, 30);
	zassert_equal(s.st.lost_seq, 0, "50..79 are at or before the newer marker");
	zassert_equal(s.st.gaps, 0);
	zassert_true(s.drop_mark, "seq 80 has not reached marker 90");
	zassert_equal(s.drop_mark_seq, 90);
}

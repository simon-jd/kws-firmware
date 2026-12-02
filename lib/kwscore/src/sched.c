/* Consumer-side sequence accounting and window-level overload policy: see include/kws/sched.h. */
#include <string.h>
#include <zephyr/sys/__assert.h>

#include <kws/sched.h>

void kws_sched_init(struct kws_sched *s, uint32_t stride, uint32_t window, uint32_t skip_backlog)
{
	__ASSERT(stride > 0 && window >= stride, "bad stride/window");
	memset(s, 0, sizeof(*s));
	s->stride = stride;
	s->window = window;
	s->skip_backlog = skip_backlog;
}

/* How many seqs in [lo, hi) are strictly after marker. lo/hi differ by at most 2^31-1 (a forward
 * hole). Comparison is the same signed 32-bit difference as a sequence delta, so it wraps.
 */
static uint32_t lost_after_drop_mark(uint32_t lo, uint32_t hi, uint32_t marker)
{
	uint32_t after = marker + 1U; /* first seq that still counts */

	if ((int32_t)(hi - after) <= 0) {
		return 0U; /* the hole ends at or before the marker */
	}
	if ((int32_t)(after - lo) <= 0) {
		return hi - lo; /* the hole starts after the marker */
	}
	return hi - after; /* [lo, marker] stays uncounted; (marker, hi) counts */
}

struct kws_frame_verdict kws_sched_on_frame(struct kws_sched *s, uint32_t seq)
{
	struct kws_frame_verdict v = {0};
	int32_t d = s->have_seq ? (int32_t)(seq - s->next_seq) : 0; /* wrap-safe */

	if (d < -(int32_t)s->window) {
		/* New stream: forget the old one, keep the counters. A new host session from seq 0
		 * lands here only when the old one got more than one window ahead; after a shorter
		 * session its frames are old (below) until seq reaches next_seq, and the old stream
		 * continues.
		 */
		s->st.restarts++;
		s->have_seq = false;
		s->clock = 0U;
		s->gap_seen = false;
		s->drop_mark = false; /* the old stream's drops do not apply to the new one */
		d = 0;
	} else if (d < 0) {
		s->st.seq_old++;
		v.discard = true;
		return v;
	}
	if (!s->have_seq) {
		/* First frame after init, or the frame that just started a new stream. */
		v.start = true;
		/* Align boundaries to seq % stride == stride - 1 so window numbering follows seq. */
		s->phase = seq % s->stride;
	} else if (d > 0) {
		v.missing = (uint32_t)d;
		uint32_t counted = v.missing;

		/* Seqs at or before a pre-reset drop were already in that drop total. */
		if (s->drop_mark) {
			counted = lost_after_drop_mark(s->next_seq, seq, s->drop_mark_seq);
		}
		s->st.lost_seq += counted;
		if (counted > 0U) {
			s->st.gaps++;
		}
		s->gap_seen = true;
		s->last_gap_seq = seq - 1U;
	}
	s->have_seq = true;
	s->next_seq = seq + 1;
	s->st.proc++;

	uint32_t adv = v.missing + 1;
	uint32_t room = s->window - s->clock;
	uint32_t clock0 = s->clock;
	uint32_t phase0 = s->phase;

	s->clock += (adv < room) ? adv : room;
	/* phase < stride, so this cannot overflow unless missing is near 2^32 (then it is clamped). */
	uint64_t p = (uint64_t)phase0 + adv;

	v.boundaries = (uint32_t)(p / s->stride);
	s->phase = (uint32_t)(p % s->stride);
	/* Boundary k (1-based) falls after k * stride - phase0 frames. It is full when the clock at
	 * that frame is >= window. Counted from the pre-step clock and phase, so a long hole is O(1).
	 */
	if (v.boundaries == 0 || clock0 >= s->window) {
		v.full = v.boundaries;
	} else {
		uint64_t warm = ((uint64_t)(s->window - clock0) + phase0 - 1) / s->stride;

		v.full = (warm >= v.boundaries) ? 0 : v.boundaries - (uint32_t)warm;
	}
	/* This frame is at or past the newest pre-reset drop, so later holes count in full. */
	if (s->drop_mark && (int32_t)(seq - s->drop_mark_seq) >= 0) {
		s->drop_mark = false;
	}
	return v;
}

enum kws_action kws_sched_decide(struct kws_sched *s, uint32_t full, uint32_t backlog,
				 uint32_t last_seq)
{
	if (full == 0) {
		return KWS_INGEST;
	}
	/* Only the newest full window can still run; older full windows closed inside this step. */
	s->st.win_skip += full - 1;
	if (backlog > s->skip_backlog || s->inflight) {
		s->st.win_skip++;
		return KWS_SKIP;
	}
	s->st.win_run++;
	s->inflight = true;
	s->inflight_seq = last_seq;
	return KWS_RUN;
}

bool kws_sched_on_result(struct kws_sched *s, uint32_t t_last_rx, uint32_t t_result, uint32_t deadline)
{
	bool miss = (uint32_t)(t_result - t_last_rx) > deadline;

	s->inflight = false;
	if (miss) {
		s->st.win_miss++;
	}
	return miss;
}

bool kws_sched_window_has_gap(const struct kws_sched *s, uint32_t last_seq)
{
	/* The window ending at last_seq holds seqs (last_seq - window, last_seq]. */
	return s->gap_seen && (uint32_t)(last_seq - s->last_gap_seq) < s->window;
}

bool kws_sched_inflight(const struct kws_sched *s)
{
	return s->inflight;
}

void kws_sched_reset_stats(struct kws_sched *s, bool have_drop_seq, uint32_t seq)
{
	memset(&s->st, 0, sizeof(s->st));
	if (have_drop_seq) {
		s->drop_mark = true;
		s->drop_mark_seq = seq;
	}
}

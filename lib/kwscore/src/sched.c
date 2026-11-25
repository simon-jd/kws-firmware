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

struct kws_frame_verdict kws_sched_on_frame(struct kws_sched *s, uint32_t seq)
{
	struct kws_frame_verdict v = {0};
	int32_t d = s->have_seq ? (int32_t)(seq - s->next_seq) : 0; /* wrap-safe */

	if (d < -(int32_t)s->window) {
		/* New stream (e.g. a new host session from seq 0): forget the old one, keep the counters. */
		s->st.restarts++;
		s->have_seq = false;
		s->clock = 0U;
		s->gap_seen = false;
		d = 0;
	} else if (d < 0) {
		s->st.seq_old++;
		v.discard = true;
		return v;
	}
	if (!s->have_seq) {
		/* Align boundaries to seq % stride == stride - 1 so window numbering follows seq. */
		s->phase = seq % s->stride;
	} else if (d > 0) {
		v.missing = (uint32_t)d;
		s->st.lost_seq += v.missing;
		s->st.gaps++;
		s->gap_seen = true;
		s->last_gap_seq = seq - 1;
	}
	s->have_seq = true;
	s->next_seq = seq + 1;
	s->st.proc++;

	uint32_t adv = v.missing + 1;
	uint32_t room = s->window - s->clock;

	s->clock += (adv < room) ? adv : room;
	/* phase < stride, so this cannot overflow unless missing is near 2^32 (then it is clamped). */
	uint64_t p = (uint64_t)s->phase + adv;

	v.boundaries = (uint32_t)(p / s->stride);
	s->phase = (uint32_t)(p % s->stride);
	return v;
}

enum kws_action kws_sched_decide(struct kws_sched *s, uint32_t boundaries, uint32_t backlog,
				 uint32_t last_seq)
{
	if (boundaries == 0 || s->clock < s->window) {
		return KWS_INGEST;
	}
	/* Only the newest window can still run; the others closed inside this step. */
	s->st.win_skip += boundaries - 1;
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

void kws_sched_reset_stats(struct kws_sched *s)
{
	memset(&s->st, 0, sizeof(s->st));
}

/*
 * Consumer-side bookkeeping and the window-level overload policy.
 *
 * The consumer feeds every frame it takes from the ring to kws_sched_on_frame(). The scheduler
 *  - checks sequence continuity: a jump forward means frames were lost before reaching the consumer
 *    (ring drops or input-path loss); the hole is counted (lost_seq) and the caller fills it with
 *    silence so windows stay time-aligned. A frame with an old/duplicate seq at most one window behind
 *    is discarded (seq_old); further behind it starts a new stream (restarts++, warm-up again), e.g. a
 *    new host session from seq 0. The verdict's `start` is true on that restart frame and on the first
 *    frame after init, so the caller can reset feature state; it is false for a discarded frame and it
 *    adds no counter (`restarts` still counts only the restarts). Stride boundaries follow seq: they
 *    fall on seq % stride == stride - 1.
 *  - advances the window clock (real + silence-filled frames, saturating at `window`) and reports how
 *    many stride boundaries this step crossed (`boundaries`), and how many of those had a full window
 *    (`full`). A boundary has a full window when, at the frame it falls on, frames since start (real +
 *    silence) are >= `window`.
 * The caller passes `full` to kws_sched_decide() for the newest full window:
 *  - full == 0 -> KWS_INGEST (not a skip). Warm-up boundaries, including ones inside a silence-filled
 *    gap, are ingest;
 *  - otherwise full-window boundaries inside that gap, past the newest, can never run, so
 *    win_skip += full - 1. The newest full window is KWS_SKIP (win_skip++) when backlog > skip_backlog
 *    or an inference is still in flight, else KWS_RUN (win_run++), and one inference is marked in flight.
 * kws_sched_on_result() closes the in-flight inference and counts a deadline miss when
 * t_result - t_last_rx > deadline (all in the same tick unit, wrap-safe).
 * kws_sched_reset_stats() zeros the counters. Pass the ring's newest dropped seq when the
 * ring had dropped frames: holes at or before that seq are not counted in lost_seq again.
 */
#ifndef KWS_SCHED_H_
#define KWS_SCHED_H_

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

enum kws_action {
	KWS_INGEST = 0, /* not a window boundary, or warm-up */
	KWS_RUN,
	KWS_SKIP,
};

struct kws_stats {
	uint32_t proc;     /* frames accepted by the consumer */
	uint32_t lost_seq; /* frames missing in the sequence: every seq of each hole, although the
			    * consumer fills at most one window of a hole with silence; after a reset with
			    * a drop mark, seqs at or before it are not counted again */
	uint32_t seq_old;  /* frames discarded as old/duplicate (at most one window behind) */
	uint32_t restarts; /* sequence restarts: a frame more than one window behind starts a new stream */
	uint32_t gaps;     /* number of distinct sequence holes */
	uint32_t win_run;
	uint32_t win_skip;
	uint32_t win_miss;
};

struct kws_frame_verdict {
	bool discard;        /* old/duplicate seq: do not feed it to the feature pipeline */
	bool start;          /* first frame of a stream: after init, or the frame that restarts it */
	uint32_t missing;    /* frames missing before this one (the consumer fills at most a window) */
	uint32_t boundaries; /* window boundaries crossed by (missing + this frame) */
	uint32_t full;       /* of those, boundaries with frames since start >= window */
};

struct kws_sched {
	uint32_t stride;       /* frames per inference stride */
	uint32_t window;       /* frames per window */
	uint32_t skip_backlog; /* skip a window when backlog > this */
	bool have_seq;
	uint32_t next_seq;
	uint32_t clock;        /* frames (real + silence) since start, saturating at window */
	uint32_t phase;        /* frames since the last boundary */
	bool gap_seen;
	uint32_t last_gap_seq; /* seq of the last missing frame */
	bool inflight;
	/* Last frame seq of the window being inferred, valid while `inflight`.
	 * Read only from a debugger, and kept for the debugging episode.
	 */
	uint32_t inflight_seq;
	struct kws_stats st;
	/* Set by kws_sched_reset_stats when the ring had dropped frames. Missing seqs at or
	 * before drop_mark_seq are not added to lost_seq. Cleared once an accepted frame is at
	 * or after that seq, and on a stream restart.
	 */
	bool drop_mark;
	uint32_t drop_mark_seq;
};

void kws_sched_init(struct kws_sched *s, uint32_t stride, uint32_t window, uint32_t skip_backlog);
struct kws_frame_verdict kws_sched_on_frame(struct kws_sched *s, uint32_t seq);
/* Call once per kws_frame_verdict with boundaries > 0, after the frame has been ingested.
 * `full` is v.full: boundaries whose window was full. 0 is warm-up, so the result is KWS_INGEST.
 */
enum kws_action kws_sched_decide(struct kws_sched *s, uint32_t full, uint32_t backlog,
				 uint32_t last_seq);
/* Returns true if the result missed its deadline. */
bool kws_sched_on_result(struct kws_sched *s, uint32_t t_last_rx, uint32_t t_result, uint32_t deadline);
/* True if the window ending at last_seq contains a silence-filled hole. */
bool kws_sched_window_has_gap(const struct kws_sched *s, uint32_t last_seq);
bool kws_sched_inflight(const struct kws_sched *s);
/* Zero the counters in s->st. Sequence position, the window clock and in-flight state stay.
 *
 * If have_drop_seq is true, seq is the newest frame the ring had dropped. Missing seqs at or
 * before it are not added to lost_seq: they belong to the drop count this reset just cleared.
 * A hole that straddles seq counts only the frames after it, and gaps counts that hole only
 * when at least one of those frames is counted. The mark clears once an accepted frame's seq
 * is at or after it, and a stream restart clears it too. With have_drop_seq false an earlier
 * reset's mark stays in force; with no mark, later holes count in full. Comparisons are the
 * signed 32-bit sequence delta, so they wrap at 2^32. Window accounting is unchanged: missing,
 * boundaries, full, the clock, win_run/win_skip and gap windows still describe the real hole.
 */
void kws_sched_reset_stats(struct kws_sched *s, bool have_drop_seq, uint32_t seq);

#ifdef __cplusplus
}
#endif
#endif /* KWS_SCHED_H_ */

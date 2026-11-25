/*
 * Consumer-side bookkeeping and the window-level overload policy.
 *
 * The consumer feeds every frame it takes from the ring to kws_sched_on_frame(). The scheduler
 *  - checks sequence continuity: a jump forward means frames were lost before reaching the consumer
 *    (ring drops or input-path loss); the hole is counted (lost_seq) and the caller fills it with
 *    silence so windows stay time-aligned. A frame with an old/duplicate seq at most one window behind
 *    is discarded (seq_old); further behind it starts a new stream (restarts++, warm-up again), e.g. a
 *    new host session from seq 0. Stride boundaries follow seq: they fall on seq % stride == stride - 1.
 *  - advances the window clock (real + silence-filled frames) and reports how many window boundaries
 *    (every `stride` frames) were crossed.
 * At a boundary the caller asks kws_sched_decide(backlog) whether to run inference on the newest window:
 *  - warm-up: fewer than `window` frames seen since start -> KWS_INGEST (not a skip);
 *  - backlog > skip_backlog frames, or an inference is still in flight -> KWS_SKIP (win_skip++);
 *  - otherwise -> KWS_RUN (win_run++), the scheduler marks one inference in flight.
 * Boundaries crossed inside one silence-filled gap beyond the first are windows that can never run;
 * they count as skipped.
 * kws_sched_on_result() closes the in-flight inference and counts a deadline miss when
 * t_result - t_last_rx > deadline (all in the same tick unit, wrap-safe).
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
	uint32_t lost_seq; /* frames missing in the sequence (filled with silence) */
	uint32_t seq_old;  /* frames discarded as old/duplicate (at most one window behind) */
	uint32_t restarts; /* sequence restarts: a frame more than one window behind starts a new stream */
	uint32_t gaps;     /* number of distinct sequence holes */
	uint32_t win_run;
	uint32_t win_skip;
	uint32_t win_miss;
};

struct kws_frame_verdict {
	bool discard;        /* old/duplicate seq: do not feed it to the feature pipeline */
	uint32_t missing;    /* frames to fill with silence before this one */
	uint32_t boundaries; /* window boundaries crossed by (missing + this frame) */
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
	uint32_t inflight_seq; /* last frame seq of the window being inferred */
	struct kws_stats st;
};

void kws_sched_init(struct kws_sched *s, uint32_t stride, uint32_t window, uint32_t skip_backlog);
struct kws_frame_verdict kws_sched_on_frame(struct kws_sched *s, uint32_t seq);
/* Call once per kws_frame_verdict with boundaries > 0, after the frame has been ingested. */
enum kws_action kws_sched_decide(struct kws_sched *s, uint32_t boundaries, uint32_t backlog,
				 uint32_t last_seq);
/* Returns true if the result missed its deadline. */
bool kws_sched_on_result(struct kws_sched *s, uint32_t t_last_rx, uint32_t t_result, uint32_t deadline);
/* True if the window ending at last_seq contains a silence-filled hole. */
bool kws_sched_window_has_gap(const struct kws_sched *s, uint32_t last_seq);
bool kws_sched_inflight(const struct kws_sched *s);
void kws_sched_reset_stats(struct kws_sched *s);

#ifdef __cplusplus
}
#endif
#endif /* KWS_SCHED_H_ */

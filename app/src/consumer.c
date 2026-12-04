/*
 * Inference thread: the only consumer of the frame ring.
 *
 * For each frame: sequence check (kws_sched_on_frame) -> on a new stream, reset the front end and align its
 * column phase to seq -> silence for missing frames (re-align when the fill is capped) -> an MFCC
 * column on every odd seq into a 49-column feature ring -> release the slot. At each 100 ms boundary
 * kws_sched_decide() picks
 * RUN (INT8 DS-CNN on the newest 1 s window, inline: at most one inference in flight by construction) or SKIP
 * (backlog above KWS_SKIP_BACKLOG). Results, counter snapshots and a copied `kws features` window go to the
 * report thread through a message queue; a full queue makes the post wait for the report thread (report.c), and
 * that time becomes backlog like any other. The report thread prints the KWS F line; this thread does not.
 *
 * Window numbering matches app/audio/expected_results.csv: window w ends at sample 16000 + 1600 w of the input
 * stream, i.e. its last frame has seq = 10 w + 99; for the 12 s clip compare with row w mod 120.
 */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include <kws/features.h>
#include <kws/ring.h>
#include <kws/sched.h>

#include "kws_app.h"
#include "labels.h"

BUILD_ASSERT((CONFIG_KWS_RING_SLOTS & (CONFIG_KWS_RING_SLOTS - 1)) == 0, "ring slots: power of two");
/* The scheduler reads the backlog after releasing the current frame's slot, so it sees at most slots - 1 frames
 * (slots only if the producer commits in between). With a threshold at or above slots - 1 the skip rule (backlog >
 * threshold) practically never fires: an overload then sheds load only through ring drops, whose frames are still
 * silence-filled at a real frame's front-end cost.
 */
BUILD_ASSERT(CONFIG_KWS_SKIP_BACKLOG < CONFIG_KWS_RING_SLOTS - 1,
	     "skip backlog must be below the ring size minus one");
BUILD_ASSERT(KWS_IN_ROWS == KWS_FE_COLUMNS && KWS_IN_COLS == KWS_FE_COEFFS, "model input != feature shape");
BUILD_ASSERT(IS_ENABLED(CONFIG_TIMER_HAS_64BIT_CYCLE_COUNTER),
	     "absolute timestamps need a 64-bit cycle counter");

static struct kws_frame slots[CONFIG_KWS_RING_SLOTS];
struct kws_ring kws_ring;
K_SEM_DEFINE(kws_frame_sem, 0, K_SEM_MAX_LIMIT);

static struct kws_sched sched;
static struct kws_fe fe;
static float fring[KWS_FE_COLUMNS][KWS_FE_COEFFS]; /* feature ring, oldest at fhead */
static uint32_t fhead;
static int8_t in_q[KWS_FE_COLUMNS * KWS_FE_COEFFS];
static int8_t out_q[KWS_NUM_LABELS];

static atomic_t ctl;
#define CTL_STATS    BIT(0)
#define CTL_RESET    BIT(1)
#define CTL_FEATURES BIT(2)
static atomic_t inject_ms = ATOMIC_INIT(CONFIG_KWS_INJECT_DELAY_MS);

#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
/* Baselines at the last reset (0 at boot, so the first interval starts there).
 * t_fe and t_inf accumulate cycles over the interval; the others are deltas.
 */
static uint64_t stage_up0;
static uint64_t stage_busy0;
static uint64_t stage_rep0;
static uint64_t stage_fe;
static uint64_t stage_inf;
#endif

/* Restart the five stage counters at the same point as the other counters. */
static void stage_reset(void)
{
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	k_thread_runtime_stats_t st;

	/* Same order as the snapshot below, so the gap between the wall read
	 * and the non-idle total cancels in the two deltas.
	 */
	stage_up0 = k_cycle_get_64();
	(void)k_thread_runtime_stats_all_get(&st);
	stage_busy0 = st.total_cycles; /* non-idle: all threads minus idle */
	stage_fe = 0;
	stage_inf = 0;
	stage_rep0 = kws_report_print_cycles();
#endif
}

static void stage_fill(struct kws_msg *m)
{
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	k_thread_runtime_stats_t st;
	uint64_t now = k_cycle_get_64();

	(void)k_thread_runtime_stats_all_get(&st);
	m->s.t_up = k_cyc_to_us_floor64(now - stage_up0);
	m->s.t_busy = k_cyc_to_us_floor64(st.total_cycles - stage_busy0);
	m->s.t_fe = k_cyc_to_us_floor64(stage_fe);
	m->s.t_inf = k_cyc_to_us_floor64(stage_inf);
	m->s.t_rep = k_cyc_to_us_floor64(kws_report_print_cycles() - stage_rep0);
#else
	m->s.t_up = 0;
	m->s.t_busy = 0;
	m->s.t_fe = 0;
	m->s.t_inf = 0;
	m->s.t_rep = 0;
#endif
}

K_THREAD_STACK_DEFINE(consumer_stack, CONFIG_KWS_CONSUMER_STACK);
static struct k_thread consumer_thread;

/* Producer t_rx is the low 32 bits of the cycle counter. A frame sits in the ring for far less than
 * one 32-bit wrap (2^32/clk: about 29 s at 150 MHz), so extend that stamp against a 64-bit now.
 */
static uint64_t extend(uint64_t now, uint32_t stamp)
{
	return now - (uint32_t)((uint32_t)now - stamp);
}

void kws_ctl_request_stats(void)
{
	atomic_or(&ctl, CTL_STATS);
	k_sem_give(&kws_frame_sem);
}

void kws_ctl_request_reset(void)
{
	atomic_or(&ctl, CTL_RESET);
	k_sem_give(&kws_frame_sem);
}

void kws_ctl_request_features(void)
{
	atomic_or(&ctl, CTL_FEATURES);
}

void kws_ctl_set_inject(uint32_t ms)
{
	atomic_set(&inject_ms, (atomic_val_t)ms);
}

uint32_t kws_ctl_inject(void)
{
	return (uint32_t)atomic_get(&inject_ms);
}

uint32_t kws_consumer_stack_unused(void)
{
	size_t unused = 0;

	(void)k_thread_stack_space_get(&consumer_thread, &unused);
	return (uint32_t)unused;
}

static void post_stats(void)
{
	struct kws_ring_snap rs;
	struct kws_msg m = {.type = KWS_MSG_STATS};
	/* The producer (timer ISR, or the stream thread on this single core) cannot run: consistent rx/drop/level. */
	unsigned int key = irq_lock();

	kws_ring_snapshot(&kws_ring, &rs);
	irq_unlock(key);
	m.s.rx = rs.rx;
	m.s.proc = rs.released;
	m.s.drop = rs.drop;
	m.s.lvl = rs.level;
	m.s.lost = sched.st.lost_seq;
	m.s.hwm = rs.hwm;
	m.s.run = sched.st.win_run;
	m.s.skip = sched.st.win_skip;
	m.s.miss = sched.st.win_miss;
	m.s.arena = kws_infer_arena_used();
	m.s.stack_min = kws_consumer_stack_unused();
	m.s.old = sched.st.seq_old;
	m.s.rst = sched.st.restarts;
	m.s.dfirst = rs.drop_first_seq;
	m.s.dlast = rs.drop_last_seq;
	kws_producer_counters(&m.s.rx_bad, &m.s.rx_ovr);
	stage_fill(&m);
	kws_report_post(&m);
}

static void reset_stats(void)
{
	struct kws_ring_snap rs;
	unsigned int key = irq_lock();

	/* Newest dropped seq first, then clear, while the producer cannot run. Queued frames
	 * stay. Holes at or before that seq must not be counted again: those drops were part
	 * of the total this reset discards.
	 */
	kws_ring_snapshot(&kws_ring, &rs);
	kws_ring_reset_counters(&kws_ring);
	irq_unlock(key);
	kws_sched_reset_stats(&sched, rs.drop > 0U, rs.drop_last_seq);
	stage_reset();
}

/* Shell requests. Reset before stats, so a paired request reports the cleared counters.
 * Serviced on wake and after every frame: under overload the ring never drains, and a
 * request must not wait for that.
 */
static void service_requests(void)
{
	atomic_val_t req = atomic_and(&ctl, ~(atomic_val_t)(CTL_STATS | CTL_RESET));

	if ((req & CTL_RESET) != 0) {
		reset_stats();
	}
	if ((req & CTL_STATS) != 0) {
		post_stats();
	}
}

static void push_samples(const int16_t *pcm)
{
	float col[KWS_FE_COEFFS];
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	uint64_t t0 = k_cycle_get_64();
#endif

	if (kws_fe_push(&fe, pcm, KWS_FRAME_SAMPLES, col)) {
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
		stage_fe += k_cycle_get_64() - t0;
#endif
		memcpy(fring[fhead], col, sizeof(col));
		fhead = (fhead + 1U) % KWS_FE_COLUMNS;
	}
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	else {
		stage_fe += k_cycle_get_64() - t0;
	}
#endif
}

/* New stream: drop the previous session's columns and put the hop phase on this seq. */
static void reset_front_end(uint32_t seq)
{
	kws_fe_init(&fe);
	memset(fring, 0, sizeof(fring));
	fhead = 0U;
	kws_fe_align(&fe, seq);
}

static void build_input(void)
{
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	uint64_t t0 = k_cycle_get_64();
#endif

	for (uint32_t i = 0; i < KWS_FE_COLUMNS; i++) {
		kws_fe_quantize(fring[(fhead + i) % KWS_FE_COLUMNS], KWS_FE_COEFFS, KWS_IN_SCALE, KWS_IN_ZP,
				&in_q[i * KWS_FE_COEFFS]);
	}
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	stage_fe += k_cycle_get_64() - t0;
#endif
}

/* Window ending with frame seq (a boundary: seq = 10 w + 99). */
static uint32_t window_index(uint32_t seq)
{
	return (seq + 1U) / KWS_STRIDE_FRAMES - KWS_WINDOW_FRAMES / KWS_STRIDE_FRAMES;
}

static void run_window(uint32_t seq, uint32_t t_rx)
{
	struct kws_msg m = {.type = KWS_MSG_RESULT};
	uint64_t t0, t1, t_last;
	uint32_t ms;
	atomic_val_t req;
	int infer_rc;

	build_input();
	/* Copy before t0, same window as the result posted below. Printing stays on the
	 * report thread. A request that arrives while that print still holds the buffer
	 * waits for a later window instead of overwriting it.
	 */
	req = atomic_and(&ctl, ~(atomic_val_t)CTL_FEATURES);
	if ((req & CTL_FEATURES) != 0 &&
	    kws_features_dump_submit(window_index(seq), in_q, ARRAY_SIZE(in_q)) == -EBUSY) {
		atomic_or(&ctl, CTL_FEATURES);
	}
	t0 = k_cycle_get_64();
	infer_rc = kws_infer_run(in_q, out_q);
	if (infer_rc != 0) {
		printk("KWS E infer failed seq=%u\n", seq);
	}
	t1 = k_cycle_get_64();
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	/* t0..t1 is kws_infer_run (the input copy, Invoke and the output
	 * copy; a failing call returns before the copies that follow the
	 * failure) and, when it fails, the error print. The inject sleep
	 * below moves t1 (and so inf_us) and is not part of t_inf. The
	 * arg-max runs after that.
	 */
	stage_inf += t1 - t0;
#endif
	ms = kws_ctl_inject();
	if (ms > 0U) {
		k_msleep(ms); /* debug: a slow consumer, so the ring backs up */
		t1 = k_cycle_get_64();
	}
	if (infer_rc != 0) {
		/* No result: these scores were not produced for this window.
		 * The scheduler and the periodic stats line still run. The
		 * failure is posted before that line so the report thread sees
		 * this window, then its S line. The self-test counts it as a
		 * mismatch; there is still no KWS R line.
		 */
		struct kws_msg fail = {.type = KWS_MSG_INFER_FAIL};

		fail.r.w = window_index(seq);
		fail.r.seq = seq;
		kws_report_post(&fail);
		(void)kws_sched_on_result(&sched, t_rx, (uint32_t)t1,
					  k_us_to_cyc_ceil32(KWS_DEADLINE_US));
		if (CONFIG_KWS_STATS_EVERY > 0 && (sched.st.win_run % CONFIG_KWS_STATS_EVERY) == 0U) {
			post_stats();
		}
		return;
	}
	t_last = extend(t1, t_rx);

	uint32_t top = 0;

	for (uint32_t i = 1; i < KWS_NUM_LABELS; i++) {
		if (out_q[i] > out_q[top]) {
			top = i;
		}
	}
	m.score = out_q[top];
	if (IS_ENABLED(CONFIG_KWS_SELFTEST_FAULT)) {
		top = (top + 1U) % KWS_NUM_LABELS; /* fault injection: wrong label mapping */
	}
	m.top = (uint8_t)top;
	m.gap = kws_sched_window_has_gap(&sched, seq) ? 1U : 0U;
	m.miss = kws_sched_on_result(&sched, t_rx, (uint32_t)t1, k_us_to_cyc_ceil32(KWS_DEADLINE_US)) ? 1U : 0U;
	m.r.w = window_index(seq);
	m.r.seq = seq;
	m.r.inf_us = (uint32_t)k_cyc_to_us_floor64(t1 - t0);
	m.r.t_last_us = k_cyc_to_us_floor64(t_last);
	m.r.t_res_us = k_cyc_to_us_floor64(t1);
	kws_report_post(&m);
	if (CONFIG_KWS_STATS_EVERY > 0 && (sched.st.win_run % CONFIG_KWS_STATS_EVERY) == 0U) {
		post_stats();
	}
}

static void handle_frame(const struct kws_frame *f)
{
	static const int16_t silence[KWS_FRAME_SAMPLES];
	struct kws_frame_verdict v = kws_sched_on_frame(&sched, f->seq);
	uint32_t seq = f->seq;
	uint32_t t_rx = f->t_rx;

	if (v.discard) {
		kws_ring_consume_release(&kws_ring);
		return;
	}
	if (v.start) {
		reset_front_end(seq);
	}
	/* Silence keeps windows time-aligned; beyond one window the old content is gone anyway.
	 * The fill stops at one window, so a longer hole can leave an odd number of frames unpushed
	 * and the column phase (one column every two frames) no longer ends on an odd seq.
	 * kws_fe_align puts it back on this frame without inserting a sample: a capped fill is already
	 * longer than the FFT window, so this column matches one extra silence frame, and the windows
	 * after the gap contain only real frames on the seq grid.
	 */
	for (uint32_t i = 0; i < MIN(v.missing, (uint32_t)KWS_WINDOW_FRAMES); i++) {
		push_samples(silence);
	}
	if (v.missing > 0U) {
		kws_fe_align(&fe, seq);
	}
	push_samples(f->pcm);
	kws_ring_consume_release(&kws_ring); /* slot back to the producer: the samples now live in fe */

	if (v.boundaries > 0U) {
		uint32_t backlog = kws_ring_level(&kws_ring);

		if (kws_sched_decide(&sched, v.full, backlog, seq) == KWS_RUN) {
			run_window(seq, t_rx);
		}
	}
}

static void consumer(void *a, void *b, void *c)
{
	ARG_UNUSED(a);
	ARG_UNUSED(b);
	ARG_UNUSED(c);

	for (;;) {
		(void)k_sem_take(&kws_frame_sem, K_FOREVER);
		kws_flash_cache_restore(); /* a flash write while this thread was blocked held the caches cleared */
		service_requests();

		const struct kws_frame *f;

		while ((f = kws_ring_consume_peek(&kws_ring)) != NULL) {
			handle_frame(f);
			service_requests();
		}
	}
}

void kws_consumer_start(void)
{
	kws_ring_init(&kws_ring, slots, CONFIG_KWS_RING_SLOTS);
	kws_sched_init(&sched, KWS_STRIDE_FRAMES, KWS_WINDOW_FRAMES, CONFIG_KWS_SKIP_BACKLOG);
	kws_fe_init(&fe);
	k_thread_create(&consumer_thread, consumer_stack, K_THREAD_STACK_SIZEOF(consumer_stack), consumer, NULL,
			NULL, NULL, CONFIG_KWS_CONSUMER_PRIO, 0, K_NO_WAIT);
	k_thread_name_set(&consumer_thread, "kws_infer");
}

/* Low-priority report thread: prints one KWS R line per result, KWS S counter lines,
 * and KWS F feature dumps copied by the inference thread.
 *
 * Only the inference thread posts. A post that finds the queue full waits up to
 * KWS_REPORT_WAIT_MS for a slot: with the CPU saturated the inference thread always has
 * work, and this thread, below it, prints only while it waits. The wait shows up as
 * backlog, so the scheduler skips windows (win_skip) rather than results being dropped
 * after they were computed. rep_lost counts the messages for which no slot freed in time.
 */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include <kws/features.h>

#include "kws_app.h"
#include "labels.h"

static const char *const labels[] = KWS_LABELS;
static uint32_t report_lost; /* messages for which no queue slot freed within KWS_REPORT_WAIT_MS */

#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
/* print() time, in cycles, since boot. A 64-bit add is not atomic on Cortex-M33,
 * and the consumer reads this at the S snapshot, so both sides take the lock.
 */
static uint64_t print_cycles;
static struct k_spinlock print_cycles_lock;

uint64_t kws_report_print_cycles(void)
{
	k_spinlock_key_t key = k_spin_lock(&print_cycles_lock);
	uint64_t cycles = print_cycles;

	k_spin_unlock(&print_cycles_lock, key);
	return cycles;
}

static void account_print(uint64_t cycles)
{
	k_spinlock_key_t key = k_spin_lock(&print_cycles_lock);

	print_cycles += cycles;
	k_spin_unlock(&print_cycles_lock, key);
}
#else
uint64_t kws_report_print_cycles(void)
{
	return 0;
}
#endif

/* One feature dump. The inference thread fills it and posts KWS_MSG_FEATURES; this
 * thread prints it and then clears feat_busy. The queue message carries no bytes.
 */
static int8_t feat_dump[KWS_FE_COLUMNS * KWS_FE_COEFFS];
static uint32_t feat_w;
static atomic_t feat_busy;

K_MSGQ_DEFINE(report_q, sizeof(struct kws_msg), 32, 8);

/* Thread context only (the wait blocks). */
static int post(const struct kws_msg *m)
{
	if (k_msgq_put(&report_q, m, K_MSEC(CONFIG_KWS_REPORT_WAIT_MS)) != 0) {
		report_lost++;
		return -ENOMSG;
	}
	return 0;
}

int kws_features_dump_submit(uint32_t w, const int8_t *v, uint32_t n)
{
	struct kws_msg m = {.type = KWS_MSG_FEATURES};

	if (v == NULL || n != ARRAY_SIZE(feat_dump)) {
		return -EINVAL;
	}
	/* Claim the buffer before the copy. A failed post must drop the claim: the
	 * report thread will never see this message, and the next request has to work.
	 */
	if (!atomic_cas(&feat_busy, 0, 1)) {
		return -EBUSY;
	}
	memcpy(feat_dump, v, sizeof(feat_dump));
	feat_w = w;
	if (post(&m) != 0) {
		atomic_set(&feat_busy, 0);
		return -ENOMSG;
	}
	return 0;
}

void kws_report_post(const struct kws_msg *m)
{
	(void)post(m);
}

/* `KWS F w=<w>` then one INT8 value per model input, oldest column first. */
static void print_features(void)
{
	printk("KWS F w=%u", feat_w);
	for (uint32_t i = 0; i < ARRAY_SIZE(feat_dump); i++) {
		printk(" %d", feat_dump[i]);
	}
	printk("\n");
	/* The line is out. The next dump may reuse the buffer. */
	atomic_set(&feat_busy, 0);
}

static void print(const struct kws_msg *m)
{
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	k_thread_runtime_stats_t before;
	k_thread_runtime_stats_t after;

	/* Execution cycles of this thread, not wall time. The consumer preempts
	 * print(), and a wall-clock delta would count that time here as well as
	 * in t_fe / t_inf. The stats call folds in the current slice and leaves
	 * out time this thread was scheduled out.
	 */
	(void)k_thread_runtime_stats_get(k_current_get(), &before);
#endif
	if (m->type == KWS_MSG_RESULT) {
		printk("KWS R w=%u seq=%u top=%u lbl=%s score=%d t_last=%llu t_res=%llu inf_us=%u gap=%u miss=%u\n",
		       m->r.w, m->r.seq, m->top, labels[m->top], m->score, (unsigned long long)m->r.t_last_us,
		       (unsigned long long)m->r.t_res_us, m->r.inf_us, m->gap, m->miss);
		if (IS_ENABLED(CONFIG_KWS_SELFTEST)) {
			kws_selftest_on_result(m);
		}
	} else if (m->type == KWS_MSG_FEATURES) {
		print_features();
	} else if (m->type == KWS_MSG_INFER_FAIL) {
		/* The E line was printed by the consumer. Nothing else is printed here. */
		if (IS_ENABLED(CONFIG_KWS_SELFTEST)) {
			kws_selftest_on_failed(m);
		}
	} else {
		/* Stage times, microseconds over one interval: the last `kws reset`
		 * (or boot) to this snapshot, taken in the consumer.
		 * t_up   wall time, from the 64-bit cycle counter
		 * t_busy CPU time outside the idle thread. total_cycles from
		 *        k_thread_runtime_stats_all_get is all threads minus idle.
		 *        Interrupt time is counted the way the kernel counts it:
		 *        usage is sampled at context switch, not at IRQ entry, so
		 *        cycles spent in an ISR stay with the thread that was
		 *        current (busy when that thread is not idle).
		 * t_fe   consumer time in kws_fe_push (real frames and silence
		 *        fill) and in build_input (quantisation of the window)
		 * t_inf  consumer time in kws_infer_run, plus the error print when
		 *        it fails (not the `kws inject` sleep, not the arg-max)
		 *        t_fe and t_inf are wall time, like inf_us: an interrupt
		 *        or the stream thread preempting the consumer is included.
		 * t_rep  report-thread execution time in print(), every message
		 *        type, including feature dumps
		 * None of the three overlaps another, so
		 * t_busy - t_fe - t_inf - t_rep is the rest: the consumer outside
		 * those stages (ring and sequence bookkeeping, run decisions, the
		 * feature-dump copy, arg-max, posting results and stats, shell
		 * requests), the other threads (shell, stream input while the
		 * consumer waits, the report thread outside print()), the
		 * scheduler and interrupts that land in them. The timer producer
		 * is an interrupt, so it falls mostly in idle or in t_fe/t_inf.
		 */
		printk("KWS S rx=%u proc=%u drop=%u lvl=%u lost=%u hwm=%u run=%u skip=%u miss=%u ram_arena=%u "
		       "stack_min=%u rx_bad=%u rx_ovr=%u old=%u rst=%u rep_lost=%u dfirst=%u dlast=%u "
		       "t_up=%llu t_busy=%llu t_fe=%llu t_inf=%llu t_rep=%llu\n",
		       m->s.rx, m->s.proc, m->s.drop, m->s.lvl, m->s.lost, m->s.hwm, m->s.run, m->s.skip, m->s.miss,
		       m->s.arena, m->s.stack_min, m->s.rx_bad, m->s.rx_ovr, m->s.old, m->s.rst, report_lost,
		       m->s.dfirst, m->s.dlast, (unsigned long long)m->s.t_up, (unsigned long long)m->s.t_busy,
		       (unsigned long long)m->s.t_fe, (unsigned long long)m->s.t_inf,
		       (unsigned long long)m->s.t_rep);
	}
#if IS_ENABLED(CONFIG_KWS_STAGE_TIMING)
	(void)k_thread_runtime_stats_get(k_current_get(), &after);
	account_print(after.execution_cycles - before.execution_cycles);
#endif
}

static void report(void *a, void *b, void *c)
{
	ARG_UNUSED(a);
	ARG_UNUSED(b);
	ARG_UNUSED(c);
	struct kws_msg m;

	for (;;) {
		if (k_msgq_get(&report_q, &m, K_FOREVER) == 0) {
			print(&m);
		}
	}
}

K_THREAD_STACK_DEFINE(report_stack, 2048);
static struct k_thread report_thread;

void kws_report_start(void)
{
	k_thread_create(&report_thread, report_stack, K_THREAD_STACK_SIZEOF(report_stack), report, NULL, NULL, NULL,
			CONFIG_KWS_REPORT_PRIO, 0, K_NO_WAIT);
	k_thread_name_set(&report_thread, "kws_report");
}

/* Low-priority report thread: prints one KWS R line per result, KWS S counter lines,
 * and KWS F feature dumps copied by the inference thread.
 */
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk.h>

#include <kws/features.h>

#include "kws_app.h"
#include "labels.h"

static const char *const labels[] = KWS_LABELS;
static uint32_t report_lost; /* messages that did not fit the queue */

/* One feature dump. The inference thread fills it and posts KWS_MSG_FEATURES; this
 * thread prints it and then clears feat_busy. The queue message carries no bytes.
 */
static int8_t feat_dump[KWS_FE_COLUMNS * KWS_FE_COEFFS];
static uint32_t feat_w;
static atomic_t feat_busy;

K_MSGQ_DEFINE(report_q, sizeof(struct kws_msg), 32, 8);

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
	if (k_msgq_put(&report_q, &m, K_NO_WAIT) != 0) {
		report_lost++;
		atomic_set(&feat_busy, 0);
		return -ENOMSG;
	}
	return 0;
}

void kws_report_post(const struct kws_msg *m)
{
	if (k_msgq_put(&report_q, m, K_NO_WAIT) != 0) {
		report_lost++;
	}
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
	if (m->type == KWS_MSG_RESULT) {
		printk("KWS R w=%u seq=%u top=%u lbl=%s score=%d t_last=%llu t_res=%llu inf_us=%u gap=%u miss=%u\n",
		       m->r.w, m->r.seq, m->top, labels[m->top], m->score, (unsigned long long)m->r.t_last_us,
		       (unsigned long long)m->r.t_res_us, m->r.inf_us, m->gap, m->miss);
		if (IS_ENABLED(CONFIG_KWS_SELFTEST)) {
			kws_selftest_on_result(m);
		}
	} else if (m->type == KWS_MSG_FEATURES) {
		print_features();
	} else {
		printk("KWS S rx=%u proc=%u drop=%u lvl=%u lost=%u hwm=%u run=%u skip=%u miss=%u ram_arena=%u "
		       "stack_min=%u rx_bad=%u rx_ovr=%u old=%u rst=%u rep_lost=%u dfirst=%u dlast=%u\n",
		       m->s.rx, m->s.proc, m->s.drop, m->s.lvl, m->s.lost, m->s.hwm, m->s.run, m->s.skip, m->s.miss,
		       m->s.arena, m->s.stack_min, m->s.rx_bad, m->s.rx_ovr, m->s.old, m->s.rst,
		       report_lost, m->s.dfirst, m->s.dlast);
	}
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

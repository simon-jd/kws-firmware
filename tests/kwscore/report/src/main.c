/*
 * ztest: the report queue under CPU overload (app/src/report.c).
 *
 * At 2x stream rate on the board the inference thread always has work, and the report thread, below it,
 * runs only when the inference thread blocks. Here a poster thread at the inference thread's priority posts
 * more messages than the queue holds and blocks on nothing else, as the inference thread does at 2x. Every
 * message must reach the console: a post that finds the queue full waits for the report thread to take one.
 * The wait is bounded (KWS_REPORT_WAIT_MS): a console that needs longer than that for one line makes the
 * post give up, and that message is counted in rep_lost.
 *
 * The console is watched through the printk hook: R lines are counted, rep_lost is read from an S line
 * posted while the queue is empty.
 */
#include <stdlib.h>
#include <string.h>
#include <zephyr/kernel.h>
#include <zephyr/sys/printk-hooks.h>
#include <zephyr/ztest.h>

#include "kws_app.h"

#define QUEUE_LEN 32 /* report_q in app/src/report.c */

static printk_hook_fn_t console_out;
static char line[256];
static size_t line_len;
static atomic_t r_lines;
static atomic_t s_lines;
static atomic_t s_rep_lost = ATOMIC_INIT(-1);
static atomic_t stall_w = ATOMIC_INIT(-1); /* the R line of this window takes stall_ms to print */
static uint32_t stall_ms;

static void on_line(void)
{
	line[line_len] = '\0';
	if (strncmp(line, "KWS R w=", 8) == 0) {
		if ((atomic_val_t)strtoul(&line[8], NULL, 10) == atomic_get(&stall_w)) {
			k_busy_wait(stall_ms * 1000U); /* a console that cannot take the line any faster */
		}
		atomic_inc(&r_lines);
	} else if (strncmp(line, "KWS S ", 6) == 0) {
		const char *p = strstr(line, " rep_lost=");

		atomic_set(&s_rep_lost, p != NULL ? (atomic_val_t)strtoul(&p[10], NULL, 10) : -1);
		atomic_inc(&s_lines);
	}
}

static int hook(int c)
{
	if (c == '\n') {
		on_line();
		line_len = 0;
	} else if (line_len < sizeof(line) - 1U) {
		line[line_len++] = (char)c;
	}
	return console_out != NULL ? console_out(c) : c;
}

/* Wait until *v reaches n or ms pass, then a little longer: lines beyond n would show up too. */
static void wait_until(atomic_t *v, atomic_val_t n, uint32_t ms)
{
	for (uint32_t t = 0; t < ms && atomic_get(v) < n; t += 10U) {
		k_msleep(10);
	}
	k_msleep(50);
}

/* rep_lost as the report thread prints it. The queue is empty here, so this S message cannot be lost. */
static atomic_val_t rep_lost_now(void)
{
	struct kws_msg m = {.type = KWS_MSG_STATS};
	atomic_val_t s0 = atomic_get(&s_lines);

	kws_report_post(&m);
	wait_until(&s_lines, s0 + 1, 2000);
	zassert_equal(atomic_get(&s_lines), s0 + 1, "the S line did not appear");
	zassert_true(atomic_get(&s_rep_lost) >= 0, "no rep_lost on the S line");
	return atomic_get(&s_rep_lost);
}

K_THREAD_STACK_DEFINE(poster_stack, 1024);
static struct k_thread poster;
static uint32_t n_post;
static int64_t post_ms;

/* The inference thread's part: one result message per window, nothing between them that blocks. */
static void post_all(void *a, void *b, void *c)
{
	ARG_UNUSED(a);
	ARG_UNUSED(b);
	ARG_UNUSED(c);
	int64_t t0 = k_uptime_get();

	for (uint32_t w = 0; w < n_post; w++) {
		struct kws_msg m = {.type = KWS_MSG_RESULT};

		m.r.w = w;
		m.r.seq = 10U * w + 99U;
		kws_report_post(&m);
	}
	post_ms = k_uptime_get() - t0;
}

static void run_poster(uint32_t n)
{
	n_post = n;
	k_thread_create(&poster, poster_stack, K_THREAD_STACK_SIZEOF(poster_stack), post_all, NULL, NULL, NULL,
			CONFIG_KWS_CONSUMER_PRIO, 0, K_NO_WAIT);
	zassert_ok(k_thread_join(&poster, K_SECONDS(30)), "the poster did not finish");
}

ZTEST(kws_report, test_a_poster_that_never_yields_loses_no_message)
{
	BUILD_ASSERT(CONFIG_KWS_CONSUMER_PRIO < CONFIG_KWS_REPORT_PRIO, "the poster must preempt the report thread");
	atomic_val_t lost0 = rep_lost_now();
	atomic_val_t r0 = atomic_get(&r_lines);

	run_poster(3U * QUEUE_LEN);
	wait_until(&r_lines, r0 + 3 * QUEUE_LEN, 10000);
	zassert_equal(atomic_get(&r_lines) - r0, 3 * QUEUE_LEN, "%ld of %d results printed",
		      (long)(atomic_get(&r_lines) - r0), 3 * QUEUE_LEN);
	zassert_equal(rep_lost_now() - lost0, 0, "results lost in the report queue");
}

ZTEST(kws_report, test_a_console_slower_than_the_wait_costs_one_counted_line)
{
	atomic_val_t lost0 = rep_lost_now();
	atomic_val_t r0 = atomic_get(&r_lines);

	/* w=0 goes straight to the waiting report thread, w=1..32 fill the queue, and w=33 waits while the
	 * report thread prints w=0, which takes stall_ms: the post gives up after KWS_REPORT_WAIT_MS.
	 */
	stall_ms = 2U * CONFIG_KWS_REPORT_WAIT_MS + 100U;
	atomic_set(&stall_w, 0);
	run_poster(QUEUE_LEN + 2U);
	zassert_true(post_ms >= CONFIG_KWS_REPORT_WAIT_MS && post_ms < stall_ms,
		     "the poster took %lld ms (wait %d ms, console %u ms)", post_ms, CONFIG_KWS_REPORT_WAIT_MS,
		     stall_ms);
	wait_until(&r_lines, r0 + QUEUE_LEN + 1, stall_ms + 5000U);
	atomic_set(&stall_w, -1);
	zassert_equal(atomic_get(&r_lines) - r0, QUEUE_LEN + 1, "%ld results printed",
		      (long)(atomic_get(&r_lines) - r0));
	zassert_equal(rep_lost_now() - lost0, 1, "the one post that gave up is not counted once");
}

static void *setup(void)
{
	console_out = __printk_get_hook();
	__printk_hook_install(hook);
	kws_report_start();
	return NULL;
}

/* Start each test with an idle report thread: a test that fails stops early and can leave the queue full. */
static void before(void *fixture)
{
	ARG_UNUSED(fixture);
	atomic_val_t n;

	atomic_set(&stall_w, -1);
	do {
		n = atomic_get(&r_lines);
		k_msleep(2 * CONFIG_KWS_REPORT_WAIT_MS + 200);
	} while (atomic_get(&r_lines) != n);
}

ZTEST_SUITE(kws_report, NULL, setup, before, NULL, NULL);

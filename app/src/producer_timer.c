/*
 * Timer input path: a k_timer fires every 10 ms and, in ISR context, copies the next 160 samples of the known clip
 * (looping) into a ring slot. Ring full -> the incoming frame is dropped and counted (drop-newest). Nothing else
 * happens here: no allocation, no logging, no inference.
 */
#include <string.h>
#include <zephyr/kernel.h>

#include "kws_app.h"

static uint32_t seq;
static uint32_t pos;
static const int16_t *clip;
static uint32_t clip_n;

static void tick(struct k_timer *t)
{
	ARG_UNUSED(t);
	struct kws_frame *f = kws_ring_produce_begin(&kws_ring);

	if (f == NULL) {
		kws_ring_produce_drop(&kws_ring, seq);
	} else {
		memcpy(f->pcm, &clip[pos], sizeof(f->pcm));
		f->seq = seq;
		f->flags = 0U;
		f->t_rx = k_cycle_get_32();
		kws_ring_produce_commit(&kws_ring);
		k_sem_give(&kws_frame_sem);
	}
	seq++;
	pos += KWS_FRAME_SAMPLES;
	if (pos >= clip_n) {
		pos = 0U;
	}
}

K_TIMER_DEFINE(frame_timer, tick, NULL);

void kws_producer_counters(uint32_t *rx_bad, uint32_t *rx_ovr)
{
	*rx_bad = 0U;
	*rx_ovr = 0U;
}

int kws_producer_start(void)
{
	clip = kws_clip_samples(&clip_n);
	k_timer_start(&frame_timer, K_MSEC(10), K_MSEC(10));
	return 0;
}
